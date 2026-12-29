"""在原句的静音边界内重录，确认无截断后才更新工作副本。"""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable

import numpy as np
from scipy.io import wavfile

if __package__:
    from .acoustic_review import listen, spoken_key
else:
    from acoustic_review import listen, spoken_key


def _trim_prefix(path: Path, prefix: str, text: str, data: np.ndarray, sr: int) -> np.ndarray:
    words = [json.loads(line) for line in path.read_text("utf8").splitlines()]
    words = [w for w in words if w.get("type") == "WordBoundary" and spoken_key(w["text"])]
    keys = [spoken_key(w["text"]) for w in words]
    if "".join(keys) != spoken_key(prefix + text):
        raise ValueError("重录词时间不能完整覆盖原句")
    if not prefix:
        return data
    for i in range(1, len(keys)):
        if "".join(keys[:i]) == spoken_key(prefix):
            a = (words[i-1]["offset"] + words[i-1]["duration"]) / 1e7
            b = words[i]["offset"] / 1e7
            if b - a >= .16:
                cut = round((a+b)*sr/2)
                if 0 < cut < len(data) and _quiet(data[cut:cut + sr//50]):
                    return data[cut:]
    raise ValueError("找不到可安全分离引导语的停顿")


def _quiet(data: np.ndarray) -> bool:
    return bool(len(data) and np.max(np.abs(data.astype(float))) < 450)


def _fit(old: np.ndarray, new: np.ndarray, sr: int) -> np.ndarray:
    """只调整首尾留白。不能安全容纳完整新句时拒绝替换。"""
    edge = sr//100
    if not (_quiet(old[:edge]) and _quiet(old[-edge:])):
        raise ValueError("原句边界仍有发音")
    mono = np.max(np.abs(new.astype(float)), axis=1) if new.ndim == 2 else np.abs(new.astype(float))
    voiced = np.flatnonzero(mono > 120)
    if not voiced.size:
        raise ValueError("重录为空")
    core = new[max(0, voiced[0] - 3*edge):voiced[-1] + 5*edge]
    if len(core) > len(old) or not _quiet(core[:edge]) or not _quiet(core[-edge:]):
        raise ValueError("重录无法完整放入原句时段")
    result = np.zeros_like(old)
    start = (len(old) - len(core)) // 2
    result[start:start + len(core)] = core
    return result


def _accept_take(row, results, *, repaired=False):
    if not results or any(r["status"] not in {"match", "vowel_match"} for r in results):
        return False
    row["repaired"] = repaired
    row["audio_status"] = "repaired" if repaired else "verified"
    if any(r["status"] == "vowel_match" for r in results):
        row["audio_status"] = "review_recommended"
    return True


def _retry_text(row):
    chars = list(row["speak"])
    positions = [i for i, c in enumerate(chars) if spoken_key(c)]
    for target in row["checks"]:
        if target.get("retry_char") and 0 <= target["index"] < len(positions):
            pos = positions[target["index"]]
            if chars[pos] == target["char"]:
                chars[pos] = target["retry_char"]
    return "".join(chars)


def _anchors(path: Path | None, text: str) -> dict:
    """只用能还原本次朗读文本的实测词时间，不按字数均分音节。"""
    if not path:
        return {}
    found = {}
    key = ""
    try:
        for line in path.read_text("utf8").splitlines():
            word = json.loads(line)
            if word.get("type") != "WordBoundary":
                continue
            token = spoken_key(word["text"])
            if token == "得":
                found[len(key)] = (word["offset"]/1e7, word["duration"]/1e7)
            key += token
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}
    return found if key == spoken_key(text) else {}


def _local_anchors(anchors, idx, t0, length):
    return {i-idx: (sec-t0, dur) for i, (sec, dur) in anchors.items() if idx <= i < idx + length}


def review_block(wav: Path, segment: dict, times: list, offset: float, *,
                 synthesize: Callable | None, edge: bool, events: Path | None = None) -> None:
    if not any(r["checks"] for r in segment["clauses"]):
        return
    sr, data = wavfile.read(wav)
    if synthesize is not None and data.dtype != np.int16:
        raise ValueError("重录需要 16 位 PCM WAV，避免错误估算静音边界")
    changed = False
    anchors = _anchors(events, segment["speak"])
    cursor = 0
    for row, timing in zip(segment["clauses"], times, strict=True):
        length = len(spoken_key(row["speak"]))
        local = _local_anchors(anchors, cursor, timing.start_sec - offset, length)
        cursor += length
        if not row["checks"]:
            continue
        a = max(0, round((timing.start_sec - offset) * sr))
        b = min(len(data), round((timing.end_sec - offset) * sr))
        if b <= a:
            raise ValueError(f"{row['id']} 没有可复核的录音区间")
        row.pop("audio_status", None)
        audio = data[a:b]
        attempts = row["audio_attempts"] = []
        readings = listen(audio, sr, row, local)
        attempts.append(dict(source="initial", readings=readings))
        if _accept_take(row, readings):
            continue
        if synthesize is not None:
            text = _retry_text(row)
            prefixes = ["", "你说，"] if edge else [""]
            if edge and any(t["index"] == 0 and t["reading"] == "dei3" for t in row["checks"]):
                prefixes = ["你说，", "你再想想，"]
            with TemporaryDirectory(dir=wav.parent) as tmp:
                for i, prefix in enumerate(prefixes, 1):
                    attempt = dict(source="retry", speak=text, context=prefix)
                    attempts.append(attempt)
                    try:
                        path = Path(tmp) / f"take_{i}.wav"
                        synthesize(prefix + text, path)
                        rate, new = wavfile.read(path)
                        if rate != sr or data.shape[1:] != new.shape[1:]:
                            raise ValueError("重录采样格式与原音不符")
                        retry_anchors = {}
                        if edge:
                            metadata = path.with_suffix(".words.jsonl")
                            trimmed = _trim_prefix(metadata, prefix, text, new, sr)
                            removed = len(new) - len(trimmed)
                            new = trimmed
                        candidate = _fit(audio, new, sr)
                        if edge:
                            def onset(x):
                                return np.nonzero(np.abs(x.astype(float)) > 120)[0][0]
                            shift = (removed + onset(new) - onset(candidate)) / sr
                            retry_anchors = _local_anchors(_anchors(metadata, prefix + text),
                                                          len(spoken_key(prefix)), shift, length)
                        attempt["readings"] = listen(candidate, sr, row, retry_anchors)
                        if _accept_take(row, attempt["readings"], repaired=True):
                            data[a:b] = candidate
                            changed = True
                            break
                    except (OSError, ValueError, RuntimeError, KeyError) as exc:
                        attempt["error"] = str(exc)
        if not row.get("audio_status"):
            row["audio_status"] = "blocked"
            target = "、".join(f"{t['word']}({t['reading']})" for t in row["checks"])
            raise ValueError(f"{segment['id']} {row['id']} 第 {timing.start_sec:.2f} 秒 {target} 读音未确认")
    if changed:
        wavfile.write(wav, sr, data)
