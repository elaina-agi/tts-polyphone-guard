# tts_guard.py — 现代汉语多音字低噪扫描 + 固定词组/英文符号读音替换 + 音频校验工具
import argparse, json, re, subprocess, sys
from collections import Counter, defaultdict
from pathlib import Path

try:
    from pypinyin import pinyin, Style
    from pypinyin.phrases_dict import phrases_dict
    from pypinyin.style import convert
    HAS_PYPINYIN = True
except ImportError:
    HAS_PYPINYIN = False

SKILL_DIR = Path(__file__).resolve().parent.parent
DICT_PATH = SKILL_DIR / "polyphone_dict.json"

_MODERN_POLY_CACHE = None

def get_modern_polyphones():
    """从 pypinyin 4万+ 现代词组库自动统计真正现代常用的多音字（自动剔除康熙古音假警报）"""
    global _MODERN_POLY_CACHE
    if _MODERN_POLY_CACHE is not None:
        return _MODERN_POLY_CACHE
    if not HAS_PYPINYIN:
        _MODERN_POLY_CACHE = {}
        return _MODERN_POLY_CACHE

    counts = defaultdict(Counter)
    for word, pys in phrases_dict.items():
        if len(word) == len(pys):
            for ch, py_list in zip(word, pys):
                r = convert(py_list[0], Style.TONE3, strict=False)
                counts[ch][r] += 1

    # 至少有 2 种读音在现代词组中各出现 >= 2 次，才认定为现代高信号多音字
    modern = {}
    for ch, ctr in counts.items():
        common = [r for r, c in ctr.most_common() if c >= 2]
        if len(common) >= 2:
            modern[ch] = common
    _MODERN_POLY_CACHE = modern
    return modern

def load_dict():
    return json.loads(DICT_PATH.read_text(encoding="utf-8"))

def save_dict(data):
    DICT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def replace_en_terms(text: str, en_map: dict):
    """按词长降序替换英文/符号术语（英文纯单词用词边界，避免误伤子串）"""
    applied = []
    out = text
    for src in sorted(en_map.keys(), key=len, reverse=True):
        dst = en_map[src]
        if not src or src == dst:
            continue
        if re.fullmatch(r"[A-Za-z0-9_]+", src):
            pat = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(src) + r"(?![A-Za-z0-9_])")
            if pat.search(out):
                out = pat.sub(dst, out)
                applied.append(f"{src} -> {dst}")
        else:
            if src in out:
                out = out.replace(src, dst)
                applied.append(f"{src} -> {dst}")
    return out, applied

def apply_fix(text: str, data=None, use_en=True):
    """返回 (speak_text, applied_list, warnings_list)"""
    if data is None:
        data = load_dict()
    repl = data.get("replacements", {})
    en_map = data.get("en_pronunciations", {}) if use_en else {}
    safe = sorted(data.get("safe_words", []), key=len, reverse=True)
    ignore_chars = set(data.get("ignore_chars", ""))
    fallback_chars = set(data.get("fallback_risk_chars", ""))
    modern_poly = get_modern_polyphones()

    speak = text
    applied = []

    # 1. 中文固定词组同音替换（按词长降序）
    for src in sorted(repl.keys(), key=len, reverse=True):
        dst = repl[src]
        if src in speak and src != dst:
            speak = speak.replace(src, dst)
            applied.append(f"{src} -> {dst}")

    # 2. 英文/技术符号读音规范替换
    if en_map:
        speak, en_applied = replace_en_terms(speak, en_map)
        applied.extend(en_applied)

    # 3. 低噪全量扫描：仅扫描现代高频真多音字（剔除已替换词、白名单词与康熙古音）
    ctx_reads = [x[0] for x in pinyin(speak, style=Style.TONE3, errors=lambda s: list(s))] if HAS_PYPINYIN else []
    scan_txt = speak
    for w in safe:
        scan_txt = scan_txt.replace(w, " " * len(w))
    for dst in sorted(repl.values(), key=len, reverse=True):
        if dst:
            scan_txt = scan_txt.replace(dst, " " * len(dst))

    warnings = []
    for idx, ch in enumerate(scan_txt):
        if not ("一" <= ch <= "鿿") or ch in ignore_chars:
            continue
        if HAS_PYPINYIN:
            readings = modern_poly.get(ch, [])
            is_poly = len(readings) >= 2
            pred = ctx_reads[idx] if idx < len(ctx_reads) else ""
        else:
            readings, pred = [], ""
            is_poly = ch in fallback_chars
        if is_poly:
            lo = max(0, idx - 2)
            hi = min(len(speak), idx + 3)
            ctx = speak[lo:hi].strip()
            warnings.append({"char": ch, "pred": pred, "readings": readings[:3], "context": ctx})

    return speak, applied, warnings

def cmd_prepare(args):
    data = load_dict()
    raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
    segs = raw["segments"] if isinstance(raw, dict) and "segments" in raw else raw

    prepared = []
    total_applied = 0
    warn_rows = []
    for item in segs:
        sid = item.get("id", "")
        disp = item.get("display", item.get("text", ""))
        speak, applied, warns = apply_fix(disp, data, use_en=not args.no_en)
        total_applied += len(applied)
        row = dict(item)
        row["display"] = disp
        row["speak"] = speak
        row["applied_fixes"] = applied
        row["warnings"] = warns
        prepared.append(row)
        if warns:
            warn_rows.append((sid, warns, disp))

    out_obj = {"engine": "modern-poly-v2.1" if HAS_PYPINYIN else "fallback", "segments": prepared}
    if args.out:
        Path(args.out).write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    mode = f"现代多音字低噪引擎({len(get_modern_polyphones())}字)" if HAS_PYPINYIN else "兜底字符表"
    print(f"[prepare | {mode}] 共处理 {len(prepared)} 句，命中替换 {total_applied} 处。")
    for r in prepared:
        if r["applied_fixes"]:
            print(f"  ✓ {r['id']}: {', '.join(r['applied_fixes'])}")
    if warn_rows:
        print(f"[prepare] ⚠ 发现 {len(warn_rows)} 句含未覆盖现代多音字（请 Agent 语境预审）：")
        for sid, ws, disp in warn_rows:
            tags = ", ".join(f"{w['char']}[预测:{w.get('pred','?')}|{'/'.join(w['readings'])}]({w['context']})" for w in ws)
            print(f"  ! {sid}: {tags}")
    else:
        print("[prepare] ✓ 0 未覆盖高危多音字，可直接合成。")

def probe_dur(wav_path: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(wav_path)
    ]).decode().strip()
    return float(out)

def cmd_audit(args):
    raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
    segs = raw["segments"] if isinstance(raw, dict) and "segments" in raw else raw
    aud_dir = Path(args.audio_dir)

    errors = []
    listen_list = []
    for item in segs:
        sid = item["id"]
        wav = aud_dir / f"{sid}.wav"
        if not wav.exists() or wav.stat().st_size < 1024:
            errors.append(f"{sid}: 缺失或音频过小 ({wav})")
            continue
        dur = probe_dur(wav)
        if dur < 0.4:
            errors.append(f"{sid}: 时长异常过短 ({dur:.2f}s)")
        if item.get("warnings"):
            listen_list.append((sid, wav, item["warnings"]))

    if errors:
        print("[audit] ✕ 发现音频异常：")
        for e in errors:
            print("  -", e)
        sys.exit(1)

    print(f"[audit] ✓ 全部 {len(segs)} 条音频完整性与时长校验通过。")
    if listen_list:
        print(f"[audit] 🎧 建议定向抽听以下 {len(listen_list)} 条含未覆盖多音字的单句：")
        for sid, wav, ws in listen_list:
            tags = ", ".join(f"{w['char']}[{'/'.join(w['readings'])}]({w['context']})" for w in ws)
            print(f"  -> {wav}  [{tags}]")
    else:
        print("[audit] ✓ 所有现代多音字均已覆盖，可直接进入视频渲染。")

def cmd_add(args):
    data = load_dict()
    section = "en_pronunciations" if args.en else "replacements"
    data[section][args.src] = args.dst
    save_dict(data)
    print(f"[add:{section}] 已永久收录：{args.src} -> {args.dst}")

def cmd_safe(args):
    data = load_dict()
    if args.word not in data["safe_words"]:
        data["safe_words"].append(args.word)
        save_dict(data)
    print(f"[safe] 已加入安全白名单：{args.word}")

def main():
    ap = argparse.ArgumentParser(description="TTS 现代多音字低噪扫描、中英文读音替换与校验工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("prepare", help="批量替换 + 现代多音字低噪扫描")
    p1.add_argument("input", help="输入 segments JSON 路径")
    p1.add_argument("--out", help="输出 prepared JSON 路径")
    p1.add_argument("--no-en", action="store_true", help="跳过英文/符号读音替换")
    p1.set_defaults(func=cmd_prepare)

    p2 = sub.add_parser("audit", help="校验单句 WAV 完整性并列出定向抽听清单")
    p2.add_argument("input", help="prepared JSON 路径")
    p2.add_argument("--audio-dir", required=True, help="单句 WAV 所在目录")
    p2.set_defaults(func=cmd_audit)

    p3 = sub.add_parser("add", help="永久添加同音替换词条（加 --en 写入英文读音表）")
    p3.add_argument("src", help="原术语")
    p3.add_argument("dst", help="替换读音写法")
    p3.add_argument("--en", action="store_true", help="写入 en_pronunciations 英文/符号表")
    p3.set_defaults(func=cmd_add)

    p4 = sub.add_parser("safe", help="添加已验证读音正确的白名单词")
    p4.add_argument("word", help="白名单词组")
    p4.set_defaults(func=cmd_safe)

    args = ap.parse_args()
    args.func(args)

if __name__ == "__main__":
    main()
