# tts-polyphone-guard 3.1

适用于中文视频、故事旁白和中英文混排技术讲解。原文保留在 display，口播副本写入 speak。项目中的脚本与个人 Skill 可分别运行。

## 安装

使用 Python 3.10 或更高版本。在 Skill 目录执行 `python -m pip install -r requirements.txt`。单独扫描文本只需 pypinyin。使用 audit 时需要 ffprobe，用 Edge 合成时需要 ffmpeg。

拼音识别在本机执行。初次使用时默认下载 [sherpa-onnx 普通话模型](https://github.com/k2-fsa/sherpa-onnx/releases/tag/kws-models) 并校验文件，后续复用用户目录下的 `.cache/dungeon-studio`。在离线环境把 TTS_GUARD_MODEL_DIR 指向解压后的 `sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01`。兼容 DUNGEON_PINYIN_DIR。模型适合做定向复核，方言、轻声、噪声、连读、外语和音节切分都可能影响判断。

## 输入与语境预审

每个分句用唯一的文件名标识，单句音频对应 `<id>.wav`。例如 segments.json 可以写成

```json
{
  "segments": [
    {"id": "q1", "display": "得多大声？"},
    {"id": "q2", "display": "也得听得见。"},
    {"id": "q3", "display": "你又来催更了。"},
    {"id": "q4", "display": "MySQL 长上下文性能调优。"}
  ],
  "pronunciation_checks": [
    {"clause_id":"q2","word":"也得","char":"得","reading":"dei3"},
    {"clause_id":"q2","word":"听得见","char":"得","reading":"de"}
  ]
}
```

```bash
python scripts/tts_guard.py prepare segments.json --out prepared.json
```

扫描器枚举 pypinyin 收录的多音字，保留位置和候选。Agent 应依据全稿语义审查 warnings 和 review，把高风险词写回输入的 pronunciation_checks，再执行 prepare。只运行 CLI 不会自动调用大语言模型。输出的 checks 包含按实际送读文字定位的音节序号。候选多并不意味着录音存在错误。

## 检查和重录

已有录音建议先执行完整性检查，再对目标音节做声学核对。若存在同名 `.words.jsonl`，会用 Edge 的 WordBoundary 信息帮助定位同句异读。

```bash
python scripts/tts_guard.py audit prepared.json --audio-dir audio
python scripts/review_audio.py prepared.json --audio-dir audio --out report.json
```

要用 Edge 从头合成并验证，可使用下列命令。处理已有录音时去掉 `--synthesize`，指定 `--audio-dir audio`。只在音色参数与素材匹配、允许联网发送重录文本时启用。输出使用全新目录。重录已有音频需要 16 位 PCM WAV。

```bash
python scripts/review_audio.py prepared.json --synthesize --edge-voice zh-CN-YunxiNeural --rate=+8% --pitch=-4Hz --output-dir reviewed --out review.json
```

- verified_targets 表示指定目标通过校验。repaired 表示句子经过重录和复核。no_targets 表示未设置声学目标，不能据此推断读音都正确。
- review_recommended 表示有目标仅获得韵母支持（vowel_match），请抽听相应句子确认声调。逐句布尔值 repaired 可查看该句是否重录。失败时，逐句 blocked 表示核对失败，not_run 表示未执行。报告路径需要与输入文件分开，并放在新音频目录之外。
- blocked 或非零退出码表示需要检查失败报告。核对原词、读音、分句时间和录音后再处理。原音频保持不变。重录最多尝试两次，不能完整放入原时段或分离前导语时拒绝替换。
- heard 保存拼音识别的原始候选。对于“得”，模型容易混淆 dé 与 děi，程序会结合定位后的元音频带能量比 ei_db 再判断。此项是启发式校验，不能单独测量声调。保留原始证据，便于定向回听。
- 项目中连续旁白按段落生成，用 Python 的 review_block 核对各分句，不必拆成独立文件。不要将项目整段 WAV 直接当作独立版的单句输入。

## 维护词典

```bash
python scripts/tts_guard.py add "催更" "催耕"
python scripts/tts_guard.py add "MySQL" "My Sequel" --en
python scripts/tts_guard.py safe "数据模型"
```

只录入读音稳定的完整词组，避免用单字规则吞掉其他语境。listening 中按词组保存目标字、预期拼音和可选的同音重录词。句首“得多大声”可以写为 `"得多大声": ["得", "dei3", ""]`。同一句有不同读音时优先用带分句编号的检查目标。修改通用词典前保留备份。

## License

本项目基于 [MIT License](https://opensource.org/licenses/MIT) 开源。
