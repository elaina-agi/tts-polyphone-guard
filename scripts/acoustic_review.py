"""在本机解码普通话拼音，按限定的原词位置核对高风险音节。"""
from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import tempfile
import threading
import urllib.request
from functools import lru_cache
from pathlib import Path

import numpy as np
from pypinyin.contrib.tone_convert import to_tone3
from scipy.signal import resample_poly

if __package__:
    from .tts_guard import spoken_key
else:
    from tts_guard import spoken_key


_MODEL = "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{_MODEL}.tar.bz2"
_SHA256 = "b2f7c89690dc8ce4c6ed6afeab7cd800c36ad1421fb6b6302b4a4b194cf7f35f"
_FILES = {m: f"{m}-epoch-99-avg-1-chunk-16-left-64.onnx" for m in ("encoder", "decoder", "joiner")}
_FILES["tokens"] = "tokens.txt"
_LOCK = threading.RLock()
_INITIALS = set("b p m f d t n l g k h j q x zh ch sh r z c s y w".split())


def model_paths() -> dict[str, str]:
    """使用缓存或经校验的官方模型包。仅提取指定文件，音频不离开本机。"""
    configured = os.environ.get("TTS_GUARD_MODEL_DIR") or os.environ.get("DUNGEON_PINYIN_DIR")
    root = Path(configured or Path.home() / ".cache" / "dungeon-studio" / _MODEL)
    paths = {k: str(root / name) for k, name in _FILES.items()}
    if all(Path(v).is_file() for v in paths.values()):
        return paths
    if configured:
        raise FileNotFoundError(f"本地拼音模型缺少文件，请检查 {root}")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        archive = Path(tmp) / "model.tar.bz2"
        with urllib.request.urlopen(_URL, timeout=60) as src, archive.open("wb") as dest:
            shutil.copyfileobj(src, dest)
        with archive.open("rb") as src:
            digest = hashlib.sha256()
            for chunk in iter(lambda: src.read(1024 * 1024), b""):
                digest.update(chunk)
            if digest.hexdigest() != _SHA256:
                raise ValueError("拼音模型下载校验失败")
        with tarfile.open(archive, "r:bz2") as tar:
            for name in _FILES.values():
                member = tar.getmember(f"{_MODEL}/{name}")
                if not member.isfile():
                    raise ValueError(f"拼音模型内容异常 {name}")
                (Path(tmp) / name).write_bytes(tar.extractfile(member).read())
        for name in _FILES.values():
            os.replace(Path(tmp) / name, root / name)
    return paths


@lru_cache(maxsize=1)
def _recognizer():
    import sherpa_onnx

    return sherpa_onnx.OnlineRecognizer.from_transducer(**model_paths(), num_threads=1)


def _syllables(samples: np.ndarray, lead: int) -> list[str]:
    with _LOCK:
        model = _recognizer()
        stream = model.create_stream()
        stream.accept_waveform(16000, np.pad(samples, (lead, 6400)))
        stream.input_finished()
        while model.is_ready(stream):
            model.decode_stream(stream)
        tokens = model.tokens(stream)
    syllables = []
    initial = ""
    for token in tokens:
        if token in _INITIALS:
            initial = token
        else:
            syllables.append(to_tone3(initial + token))
            initial = ""
    return syllables


def _dei_evidence(samples: np.ndarray) -> float | None:
    """辅助区分已定位的 d+e 和 d+ei。不能独立判定声调或任意音节。"""
    if not len(samples):
        return None
    onset = np.flatnonzero(np.abs(samples) > max(.012, .055 * np.max(np.abs(samples))))
    if not len(onset):
        return None
    vowel = samples[onset[0]:onset[0] + 1920]  # 取起音后的 120ms
    if len(vowel) < 1920:
        return None
    spectrum = np.abs(np.fft.rfft(vowel * np.hanning(len(vowel)), 16000))
    high = np.linalg.norm(spectrum[1850:2650])
    low = np.linalg.norm(spectrum[1050:1700])
    return round(float(20 * np.log10((high + 1e-8) / (low + 1e-8))), 2)


def listen(data: np.ndarray, sr: int, row: dict, anchors: dict | None = None) -> list[dict]:
    """两种起始对齐交叉检查。缺字或歧义时返回未确认，不把文字预测当实测。"""
    if sr < 1 or not len(data):
        raise ValueError("复核音频缺失或时间位置无效")
    x = data.astype(np.float32)
    if x.ndim == 2:
        x = x.mean(axis=1)
    if data.dtype.kind in "iu":
        x /= np.iinfo(data.dtype).max
    x = resample_poly(x, 16000, sr)
    key = spoken_key(row["speak"])
    usable = len(x) >= 1600 and np.max(np.abs(x)) >= 0.005
    passes = [_syllables(x, lead) for lead in (0, 1440)] if usable else []
    results = []
    for target in row["checks"]:
        i, want = target["index"], target["reading"]
        hits = [seq[i] for seq in passes if len(seq) == len(key) and 0 <= i < len(seq)]
        result = dict(word=target["word"], expected=want, heard=hits, status="uncertain")
        if hits and len(set(hits)) == 1:
            if hits[0] == want:
                result["status"] = "match"
            elif len(hits) == 2:
                result["status"] = "mismatch"
        # 普通话小模型常把 děi 也转成 dé。此处“得”只有一个 ei 的词典读音。
        anchor = (anchors or {}).get(i)
        if target["char"] == "得" and want in ("de", "dei3") and hits and (i == 0 or anchor):
            start = max(0, round((anchor[0] + .045) * 16000)) if anchor else 0
            db = _dei_evidence(x[start:start + 4800] if anchor else x)
            result["ei_db"] = db
            if want == "dei3" and db is not None and any(h in {"de", "de2", "dei3"} for h in hits):
                result["method"] = "pinyin+vowel"
                result["status"] = "uncertain"
                if db >= 5:
                    # ei 只能佐证韵母，模型没有一致识别声调时提示回听。
                    result["status"] = "match" if set(hits) == {want} else "vowel_match"
                elif db <= -5:
                    result["status"] = "mismatch"
            elif (want == "de" and anchor and anchor[1] < .11 and db is not None and db < 4
                  and "de" in hits and set(hits) <= {"de", "de2"}):
                result["status"] = "match"
        results.append(result)
    return results
