"""核对 prepare 的单句 WAV，按需用相同 Edge 音色重录，保留原文件。"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np
from scipy.io import wavfile

if __package__:
    from .speech_review import review_block, spoken_key
else:
    from speech_review import review_block, spoken_key


def edge_voice(args, rate: int, channels: int):
    """只有明确选择 Edge 时才联网。每次调用只发送需要合成的文本。"""
    def synthesize(text: str, dest: Path):
        import edge_tts

        mp3 = dest.with_suffix(".mp3")
        words = dest.with_suffix(".words.jsonl")
        job = edge_tts.Communicate(text=text, voice=args.edge_voice, rate=args.rate,
                                   pitch=args.pitch, boundary="WordBoundary")
        asyncio.run(asyncio.wait_for(job.save(str(mp3), str(words)), timeout=60))
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(mp3), "-ar",
                        str(rate), "-ac", str(channels), "-c:a", "pcm_s16le", str(dest)], check=True)
    return synthesize


def validate(row):
    sid = row.get("id")
    if not isinstance(sid, str) or not sid.strip() or sid in {".", ".."} or any(c in sid for c in "\\/:\0"):
        raise ValueError("需提供唯一的单句 id，不得包含路径")
    if not isinstance(row.get("checks"), list) or not row.get("speak"):
        raise ValueError(f"{sid} 缺少 speak 或 checks，请重新执行 prepare")
    key = spoken_key(row["speak"])
    for t in row["checks"]:
        if not isinstance(t.get("index"), int) or not 0 <= t["index"] < len(key) or not t.get("reading"):
            raise ValueError(f"{sid} 的目标读音位置无效")
    return sid


def run(args):
    report = args.out.resolve()
    result = args.output_dir.resolve() if args.output_dir else None
    if report == args.input.resolve() or report.suffix.lower() != ".json" or (result and result in report.parents):
        raise ValueError("请在输出音频目录之外使用独立的 JSON 报告路径")
    summary = {"segments": [], "checked": 0, "repaired": 0, "review_recommended": 0, "status": "blocked"}
    try:
        _review(args, result, summary)
    except Exception as exc:
        summary["error"] = str(exc)
        for row in summary["segments"]:
            if row.get("audio_status") in {"checking", "blocked"}:
                row.update(audio_status="blocked", error=str(exc))
        raise
    finally:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"{summary['status']}，共 {len(summary['segments'])} 句，核对 {summary['checked']} 句，"
          f"重录 {summary['repaired']} 句，建议抽听 {summary['review_recommended']} 句")


def _review(args, result, summary):
    source = args.audio_dir.resolve()
    payload = json.loads(args.input.read_text("utf-8-sig"))
    rows = payload["segments"]
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError("没有可复核的分句")
    summary["segments"] = rows
    for row in rows:
        for field in ("audio_attempts", "error", "repaired", "duration_sec"):
            row.pop(field, None)
        row["audio_status"] = "not_run"
    if (args.edge_voice or args.synthesize) and result is None:
        raise ValueError("合成和重录需要 --output-dir 指定新的输出目录")
    if args.synthesize and not args.edge_voice:
        raise ValueError("合成需要 --edge-voice")
    if result and result.exists():
        raise ValueError("输出目录已存在，请指定新目录以保留之前的录音")
    ids = set()
    for row in rows:
        row["audio_status"] = "checking"
        sid = validate(row).casefold()
        if sid in ids:
            raise ValueError(f"单句编号重复 {sid}")
        ids.add(sid)
        row["audio_status"] = "not_run"
    if result:
        result.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=result.parent if result else None) as tmp:
        output = Path(tmp) / "audio"
        output.mkdir()
        for row in rows:
            sid = row["id"]
            row["audio_status"] = "checking"
            wav = output / (sid + ".wav")
            events = None
            if args.synthesize:
                edge_voice(args, 24000, 1)(row["speak"], wav)
                events = wav.with_suffix(".words.jsonl")
            else:
                original = source / wav.name
                if original.resolve().parent != source:
                    raise ValueError(f"{sid} 音频路径超出输入目录")
                shutil.copyfile(original, wav)
                words = original.with_suffix(".words.jsonl")
                if words.exists():
                    events = words
            sr, data = wavfile.read(wav)
            dur = len(data) / sr
            if dur < .4 or not np.isfinite(data).all() or not np.any(data):
                raise ValueError(f"{sid} 音频过短、静音或无效")
            row["duration_sec"] = dur
            if not row["checks"]:
                row["audio_status"] = "no_targets"
                continue
            summary["checked"] += 1
            channels = 1 if data.ndim == 1 else data.shape[1]
            retry = edge_voice(args, sr, channels) if args.edge_voice else None
            try:
                review_block(wav, {"id": sid, "speak": row["speak"], "clauses": [row]},
                             [SimpleNamespace(start_sec=0, end_sec=dur)], 0,
                             synthesize=retry, edge=bool(retry), events=events)
            except Exception:
                row["audio_status"] = "blocked"
                raise
            summary["repaired"] += int(row.get("repaired", False))
            summary["review_recommended"] += int(row["audio_status"] == "review_recommended")
        if result:
            for file in output.iterdir():
                if file.suffix != ".wav":
                    file.unlink()
            output.rename(result)
    summary["status"] = "verified_targets" if summary["checked"] else "no_targets"
    if summary["review_recommended"]:
        summary["status"] = "review_recommended"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="tts_guard.py prepare 生成的 JSON")
    parser.add_argument("--audio-dir", type=Path, default=Path("audio"), help="输入目录，每个 id 对应一条 WAV")
    parser.add_argument("--out", type=Path, required=True, help="检查报告 JSON")
    parser.add_argument("--output-dir", type=Path, help="新建此目录保存复核后的 WAV")
    parser.add_argument("--edge-voice", help="允许用指定的 Edge 音色重录未通过的句子")
    parser.add_argument("--synthesize", action="store_true", help="从头用 Edge 合成，不读取已有 WAV")
    parser.add_argument("--rate", default="+0%")
    parser.add_argument("--pitch", default="+0Hz")
    args = parser.parse_args()
    try:
        run(args)
    except Exception as exc:
        parser.exit(1, f"复核失败，停止交付。{exc}\n")


if __name__ == "__main__":
    main()
