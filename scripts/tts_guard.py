# tts_guard.py — 现代汉语多音字全量扫描 + 固定词组/英文符号读音替换 + 听音目标生成
from __future__ import annotations

import argparse, json, re, subprocess, sys
from collections.abc import Iterable, Mapping
from functools import lru_cache
from pathlib import Path

try:
    from pypinyin import pinyin, Style
    from pypinyin.pinyin_dict import pinyin_dict
    from pypinyin.style import convert
    HAS_PYPINYIN = True
except ImportError:
    HAS_PYPINYIN = False

SKILL_DIR = Path(__file__).resolve().parent.parent
DICT_PATH = SKILL_DIR / "polyphone_dict.json"

_SPOKEN_FORMAT = re.compile(r"[\s，。；：、,;:—…！？!?“”‘’「」『』《》]")
_CJK_ONLY = re.compile(r"[一-鿿]+")
_CJK_CHAR = re.compile(r"[一-鿿]")
_DE_PREFIXES = set("。！？，：；、 \n“「")


def spoken_key(text: str) -> str:
    """与项目 narration.spoken_key 完全一致，供 checks.index 对齐实际读音序列。"""
    return _SPOKEN_FORMAT.sub("", text or "")


def _at_least_two_cjk(text: str) -> bool:
    return len(_CJK_CHAR.findall(text)) >= 2


@lru_cache(maxsize=1024)
def _readings(char: str) -> frozenset[str]:
    if not HAS_PYPINYIN or not isinstance(char, str) or len(char) != 1:
        return frozenset()
    return frozenset(x for x in pinyin(char, style=Style.TONE3, heteronym=True)[0] if x)


def normalize_reading(reading: str) -> str:
    """统一为无空格小写数字声调；轻声保持 de。"""
    if not isinstance(reading, str):
        return ""
    raw = reading.strip().lower()
    if not raw or not HAS_PYPINYIN:
        return raw
    return convert(raw, Style.TONE3, strict=False)


def _homophones(src: str, dst: str) -> bool:
    if len(src) != len(dst) or not HAS_PYPINYIN:
        return False
    return all(a == b or bool(_readings(a) & _readings(b)) for a, b in zip(src, dst))


def valid_pronunciation_fix(word: str, speak: str, reading: str) -> bool:
    """只允许完整中文词内把一处多音字换成同调、单音字的同音字。"""
    if (not HAS_PYPINYIN or not isinstance(word, str) or not isinstance(speak, str)
            or len(word) != len(speak)
            or not re.fullmatch(r"[一-鿿]{2,}", word)
            or not re.fullmatch(r"[一-鿿]{2,}", speak)):
        return False
    changes = [(a, b) for a, b in zip(word, speak) if a != b]
    if len(changes) != 1:
        return False
    old, new = changes[0]
    target = normalize_reading(reading)
    old_readings = _readings(old)
    return (len(old_readings) > 1 and target in old_readings
            and _readings(new) == {target})

@lru_cache(maxsize=1)
def get_modern_polyphones():
    """枚举字典读音，不以成词频率或单字名单丢弃候选。"""
    if not HAS_PYPINYIN:
        return {}
    modern = {}
    for code, variants in pinyin_dict.items():
        if "," in variants:
            readings = list(dict.fromkeys(convert(r, Style.TONE3, strict=False) for r in variants.split(",")))
            if len(readings) > 1:
                modern[chr(code)] = readings
    return modern


@lru_cache(maxsize=32)
def _filter_entries(repl_items, en_items):
    pending = {}
    allowed = []
    for items in (repl_items, en_items):
        safe = {}
        for src, dst in items:
            if not isinstance(src, str) or not isinstance(dst, str):
                continue
            if len(src.strip()) < 2 or not dst.strip() or src == dst:
                continue
            if ((_CJK_ONLY.fullmatch(src) and not _homophones(src, dst))
                    or re.fullmatch(r"[\d,]+", src)):
                pending[src] = dst
            else:
                safe[src] = dst
        allowed.append(safe)
    return allowed[0], allowed[1], pending


def filter_dictionary(data=None):
    """过滤单字和无效中文改写，返回 (可安全送读的副本, 待人工复核条目)。"""
    if data is None:
        data = load_dict()
    repl_items = tuple((data.get("replacements") or {}).items())
    en_items = tuple((data.get("en_pronunciations") or {}).items())
    repl, en_map, pending = _filter_entries(repl_items, en_items)
    clean = dict(data)
    clean["replacements"] = dict(repl)
    clean["en_pronunciations"] = dict(en_map)
    return clean, dict(pending)

def load_dict():
    return json.loads(DICT_PATH.read_text(encoding="utf-8-sig"))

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
    data, _ = filter_dictionary(data)
    repl = data.get("replacements", {})
    en_map = data.get("en_pronunciations", {}) if use_en else {}
    safe = sorted((w for w in data.get("safe_words", [])
                   if isinstance(w, str) and len(w.strip()) >= 2), key=len, reverse=True)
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

    # 3. 扫描全部读音候选，兼容旧词典，只有完整词组可免预警；不读取 ignore_chars。
    ctx_reads = [x[0] for x in pinyin(speak, style=Style.TONE3, errors=lambda s: list(s))] if HAS_PYPINYIN else []
    scan_txt = speak
    for w in safe:
        scan_txt = scan_txt.replace(w, " " * len(w))
    warnings = []
    for idx, ch in enumerate(scan_txt):
        if ch.isspace():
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
            warnings.append({"char": ch, "pred": pred, "offset": idx, "readings": readings, "context": ctx})

    return speak, applied, warnings


def _field(obj, name, default=None):
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _clause_matches(obj, clause_id: str | None) -> bool:
    hint_id = _field(obj, "clause_id", "")
    if hint_id in (None, ""):
        return True
    return bool(clause_id) and str(hint_id) == str(clause_id)


def listening_targets(
    text: str,
    speak: str,
    data: dict | None = None,
    *,
    clause_id: str | None = None,
    checks: Iterable[Mapping | object] = (),
    fixes: Iterable[Mapping | object] = (),
    review: list[str] | None = None,
    use_en: bool = True,
) -> list[dict]:
    """生成按 spoken_key(speak) 定位的听音目标；规则与项目 _listening_targets 对齐。"""
    if data is None:
        data = load_dict()
    data, _ = filter_dictionary(data)
    if review is None:
        review = []
    text = text if isinstance(text, str) else ""
    speak = speak if isinstance(speak, str) else ""

    targets = {}
    for word, spec in (data.get("listening") or {}).items():
        if not isinstance(word, str) or not _at_least_two_cjk(word):
            continue
        if isinstance(spec, Mapping):
            char = spec.get("char", "")
            reading = spec.get("reading", "")
            retry = spec.get("retry", "")
        elif isinstance(spec, (list, tuple)) and len(spec) >= 3:
            char, reading, retry = spec[:3]
        else:
            continue
        if not isinstance(char, str) or len(char) != 1 or char not in word:
            continue
        reading = normalize_reading(reading)
        if not reading:
            continue
        char_offset = word.index(char)
        for hit in re.finditer(re.escape(word), text):
            # “跑得多大声”“记得去”中的得不是句首情态动词；精确语境可交给用户 checks。
            if char == "得" and hit.start() and text[hit.start() - 1] not in _DE_PREFIXES:
                continue
            targets[hit.start() + char_offset] = (
                word, char, reading, retry if isinstance(retry, str) else "")

    for hint in checks:
        if not _clause_matches(hint, clause_id):
            continue
        word = _field(hint, "word", "") or ""
        char = _field(hint, "char", "") or ""
        raw_reading = _field(hint, "reading", "") or ""
        reading = normalize_reading(raw_reading)
        if (not isinstance(word, str) or not _at_least_two_cjk(word) or not isinstance(char, str)
                or len(char) != 1 or word.count(char) != 1 or text.count(word) != 1
                or not reading or reading not in _readings(char)):
            shown = raw_reading if isinstance(raw_reading, str) else str(raw_reading)
            review.append(f"读音定位或拼音无效，需复核 {word} ({shown})")
            continue
        pos = text.index(word) + word.index(char)
        if pos not in targets or targets[pos][2] != reading:
            targets[pos] = (word, char, reading, "")

    for fix in fixes:
        if not _clause_matches(fix, clause_id):
            continue
        word = _field(fix, "word", "") or ""
        replacement = _field(fix, "speak", "") or ""
        reading = _field(fix, "reading", "")
        if (valid_pronunciation_fix(word, replacement, reading)
                and text.count(word) == 1 and replacement in speak):
            offset = next(i for i, (a, b) in enumerate(zip(word, replacement)) if a != b)
            target = next(iter(_readings(replacement[offset])))
            targets[text.index(word) + offset] = (
                word, word[offset], target, replacement)

    output = []
    speak_key = spoken_key(speak)
    text_key = spoken_key(text)
    mapping_data = data
    if not use_en:
        mapping_data = dict(data)
        mapping_data["en_pronunciations"] = {}
    for pos, (word, char, reading, retry) in sorted(targets.items()):
        if speak_key == text_key:
            index = len(spoken_key(text[:pos]))
        else:
            mapped_prefix = apply_fix(text[:pos], mapping_data, use_en=use_en)[0]
            index = len(spoken_key(mapped_prefix))
        if not 0 <= index < len(speak_key):
            review.append(f"读音定位或拼音无效，需复核 {word} ({reading})")
            continue
        retry_char = ""
        if retry and valid_pronunciation_fix(word, retry, reading):
            retry_char = retry[word.index(char)]
        output.append(dict(
            word=word,
            char=char,
            reading=reading,
            index=index,
            retry_char=retry_char,
        ))
    return output


def _spoken_char_index(text: str, offset: int) -> int | None:
    """把 speak 原文中的字符偏移映射为 spoken_key 索引；非法偏移返回 None。"""
    if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset < len(text):
        return None
    if not spoken_key(text[offset]):
        return None
    return len(spoken_key(text[:offset]))


def _uncovered_warnings(speak, warnings, checks):
    """仅供 CLI 提示过滤：checks 已覆盖的位置不再重复显示，原始 warnings 保持不变。"""
    speak_text = speak if isinstance(speak, str) else ""
    checked = {
        (_field(target, "index"), _field(target, "char"))
        for target in (checks or ())
    }
    visible = []
    for warning in (warnings or ()):
        index = _spoken_char_index(speak_text, _field(warning, "offset"))
        if index is None or (index, _field(warning, "char")) not in checked:
            visible.append(warning)
    return visible


def cmd_prepare(args):
    data, pending = filter_dictionary(load_dict())
    raw = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
    if isinstance(raw, dict) and "segments" in raw:
        segs = raw["segments"]
        top_checks = raw.get("pronunciation_checks", [])
        top_fixes = raw.get("pronunciation_fixes", [])
    else:
        segs = raw
        top_checks, top_fixes = [], []
    if not isinstance(segs, list):
        sys.exit("输入需为 segments 数组，或包含 segments 数组的对象")
    top_checks = top_checks if isinstance(top_checks, list) else []
    top_fixes = top_fixes if isinstance(top_fixes, list) else []

    prepared = []
    total_applied = 0
    warn_rows = []
    for item in segs:
        sid = item.get("id", "")
        disp = item.get("display", item.get("text", ""))
        item_checks = item.get("pronunciation_checks", [])
        item_fixes = item.get("pronunciation_fixes", [])
        item_checks = item_checks if isinstance(item_checks, list) else []
        item_fixes = item_fixes if isinstance(item_fixes, list) else []
        scoped_checks = [
            hint for hint in top_checks
            if sid and _field(hint, "clause_id", "") == sid
        ] + list(item_checks)
        scoped_fixes = [
            fix for fix in top_fixes
            if sid and _field(fix, "clause_id", "") == sid
        ] + list(item_fixes)

        speak, applied, warns = apply_fix(disp, data, use_en=not args.no_en)
        review = [f"{src} -> {dst}" for src, dst in pending.items() if src in disp]
        for fix in scoped_fixes:
            if not _clause_matches(fix, sid):
                continue
            word = _field(fix, "word", "") or ""
            replacement = _field(fix, "speak", "") or ""
            reading = _field(fix, "reading", "")
            if not isinstance(word, str) or not word or word not in disp:
                continue
            if data.get("replacements", {}).get(word) == replacement:
                continue
            if (valid_pronunciation_fix(word, replacement, reading)
                    and disp.count(word) == 1 and speak.count(word) == 1
                    and word not in data.get("replacements", {})):
                speak = speak.replace(word, replacement, 1)
                applied.append(f"{word} -> {replacement}")
                warns = apply_fix(speak, data, use_en=not args.no_en)[2]
            else:
                shown = reading if isinstance(reading, str) else str(reading)
                review.append(f"{word} -> {replacement} ({shown})")

        checks = listening_targets(
            disp, speak, data,
            clause_id=sid,
            checks=scoped_checks,
            fixes=scoped_fixes,
            review=review,
            use_en=not args.no_en,
        )
        total_applied += len(applied)
        row = dict(item)
        row["display"] = disp
        row["speak"] = speak
        row["applied_fixes"] = applied
        row["review"] = review
        row["warnings"] = warns
        row["checks"] = checks
        prepared.append(row)
        visible_warns = _uncovered_warnings(speak, warns, checks)
        if visible_warns:
            warn_rows.append((sid, visible_warns, disp))

    out_obj = {
        "engine": "pypinyin-full" if HAS_PYPINYIN else "fallback",
        "dictionary_version": data.get("version"),
        "segments": prepared,
    }
    if args.out:
        Path(args.out).write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    mode = f"全量拼音字典({len(get_modern_polyphones())}字)" if HAS_PYPINYIN else "兜底字符表"
    print(f"[prepare | {mode}] 共处理 {len(prepared)} 句，命中替换 {total_applied} 处。")
    for r in prepared:
        if r["applied_fixes"]:
            print(f"  ✓ {r.get('id', '')}: {', '.join(r['applied_fixes'])}")
    if warn_rows:
        print(f"[prepare] ⚠ 发现 {len(warn_rows)} 句含未覆盖现代多音字（请 Agent 语境预审）：")
        for sid, ws, disp in warn_rows:
            tags = ", ".join(f"{w['char']}[预测:{w.get('pred','?')}|{'/'.join(w['readings'])}]({w['context']})" for w in ws)
            print(f"  ! {sid}: {tags}")
    else:
        print("[prepare] ✓ 0 未覆盖多音字提示。")
    check_count = sum(len(r["checks"]) for r in prepared)
    if check_count:
        print(f"[prepare] 已生成 {check_count} 个听音核对目标。")

def probe_dur(wav_path: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(wav_path)
    ]).decode().strip()
    return float(out)

def cmd_audit(args):
    raw = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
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
        visible_warnings = _uncovered_warnings(
            item.get("speak", ""), item.get("warnings"), item.get("checks")
        )
        if visible_warnings:
            listen_list.append((sid, wav, visible_warnings))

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
        print("[audit] ✓ 无待抽听提示。本命令只验证文件与时长，未核对录音读音。")

def cmd_add(args):
    if len(args.src.strip()) < 2:
        sys.exit("只能添加完整词组，不能全局替换单字")
    if not args.dst.strip():
        sys.exit("读音写法不能为空")
    if not args.en and _CJK_ONLY.fullmatch(args.src) and not _homophones(args.src, args.dst):
        sys.exit("中文替换必须保持等长且逐字同音；非同音改写请人工复核")
    data = load_dict()
    section = "en_pronunciations" if args.en else "replacements"
    data[section][args.src] = args.dst
    save_dict(data)
    print(f"[add:{section}] 已永久收录：{args.src} -> {args.dst}")

def cmd_safe(args):
    if len(args.word.strip()) < 2:
        sys.exit("安全词至少两个字，不能屏蔽单字")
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
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    main()
