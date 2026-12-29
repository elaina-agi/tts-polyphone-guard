---
name: tts-polyphone-guard
description: 为中文视频旁白、技术讲解、故事和科普配音检查多音字与中英文术语。适用于 Edge TTS 等语音合成的语境预审、字幕保真、实际录音复核与错音重录。
---

# TTS Polyphone Guard

## 口播要求

- 屏幕字幕、标题、分镜和剧本始终使用原文。只在朗读副本中按完整词组调整读音，禁止全局替换或忽略单字。已核实的固定词组可以加入 safe_words。
- 扫描 pypinyin 的多音字候选。先看完整上下文，再对照候选核对每条分句，尤其是开头、反转、数字、缩写和中英混排术语。读音候选可能包括古音，不能直接当作实际错音。
- 对有误读风险的词，记录分句编号 clause_id、能唯一定位的完整词组 word、目标字 char 和带调数字拼音 reading。轻声不标数字。在“也得听得见”里，“也得”读 dei3，“听得见”里的“得”读 de。“得到”读 de2，“得多大声”读 dei3。“催更”读 geng1，“更好”读 geng4。
- 使用 pronunciation_checks 提交需要核对的目标。有安全的同调单音字替代时，可另用 pronunciation_fixes 指定分句、原词、朗读词和读音。缺少可用同音字时保留原文，交给录音复核。上下文特例只用于当前稿件。
- 检查实际配音和完整性后再渲染。对高风险句使用声学复核或有针对性的回听。重录要保留完整原句并重新验证。无法核实时提示具体位置并停止交付。未设置声学目标的句子不能声称已核实发音。

## 标准命令

在本 Skill 目录运行。Python 3.10 及以上可使用 `python -m pip install -r requirements.txt`。音频转换和 Edge 重录还需要 ffmpeg。详细输入和报告格式见 [README.md](README.md)。

```bash
python scripts/tts_guard.py prepare segments.json --out prepared.json
python scripts/tts_guard.py audit prepared.json --audio-dir audio
python scripts/review_audio.py prepared.json --audio-dir audio --out report.json
```

`audit` 检查 WAV 文件和时长。声学复核由 `review_audio.py` 执行。默认只检查现有单句 WAV，首次使用会下载拼音模型，复核在本地执行。仅在允许使用 Edge 合成且原音色已知时使用下列重录命令，音色、语速和音调按任务设置。它把需要重录的文本发给 Edge，保留原音频，并要求结果目录尚不存在。

```bash
python scripts/review_audio.py prepared.json --audio-dir audio --edge-voice zh-CN-YunxiNeural --rate=+8% --pitch=-4Hz --output-dir reviewed --out review.json
```

出现 `review_recommended` 时请抽听标记句，韵母证据无法独立确认声调。遇到 `blocked` 时停止交付，检查失败报告中相应句子。报告保存在新音频目录之外。

从头合成可增加 `--synthesize`。需要存入通用词典的完整词组可用 `python scripts/tts_guard.py add "催更" "催耕"` 或 `python scripts/tts_guard.py add "MySQL" "My Sequel" --en`。只对经过核实且语境稳定的词使用 `safe`。
