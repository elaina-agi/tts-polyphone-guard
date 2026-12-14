---
name: tts-polyphone-guard
description: 中文技术讲解视频在调用 edge-tts（或其他免费 TTS）前的全量多音字检测、语境预审、固定词组同音替换与音频校验闭环。凡是为技术讲解/科普/面试八股视频生成中文配音时自动启用。
---

# TTS Polyphone Guard（全量多音字检测 + 同音替换 + 语音校验）

## 适用场景
- 使用 `edge-tts` 或其他不支持 `<phoneme>` 拼音标签的中文 TTS 合成技术讲解、科普、面试八股配音。
- 必须保持**屏幕字幕 100% 专业术语原貌**，同时保证**口播发音准确**。

## 三层防御体系（低噪、数据驱动、不靠写死列表）
1. **Layer 1 · 现代汉语多音字低噪扫描**：启动时从 `pypinyin` 内置 4 万+ 现代词组库自动提取真正现代高频多音字（自动剔除康熙古音假警报），仅输出未覆盖多音字的「上下文 + 预测读音 + 候选读音」。
2. **Layer 2 · Agent 合成前语境预审**：由 Agent 逐条核对中文多音字与中英混排术语（如 `MySQL`、`Nginx`、`O(log n)`、`C++`、`kubectl`），将易读偏的词组写入 `replacements` 或 `en_pronunciations`，日常安全词写入 `safe_words`。
3. **Layer 3 · 经验库双轨替换 + 合成后完整性审计**：按词组长度从长到短只替换 `speak` 轨（严禁改动 `display` 屏幕字幕）；合成后跑 `audit` 校验音频存在性与时长，并对残余未覆盖多音字单句提示人工定向抽听（说明：`audit` 负责完整性检查与抽听定位，不做声学语音识别）。

## 硬规则
- **双轨分离**：每句严格区分 `display`（屏幕字幕）与 `speak`（同音替换后喂给 TTS 的文本）。
- **只替完整词组，绝不单字替换**，严禁在专业术语中间插停顿或改成别扭口语。
- **先过本 Skill 审完音频，再启动耗时视频渲染**。

## 标准命令

> 将 `<skill-dir>` 替换为本 Skill 所在目录（例如 `~/.agents/skills/tts-polyphone-guard` 或 `~/.claude/skills/tts-polyphone-guard`）。

```bash
# 1. 合成前：词典替换 + 现代多音字低噪扫描（输出预测读音、候选读音与上下文）
python <skill-dir>/scripts/tts_guard.py prepare <segments.json> --out <prepared.json>

# 2. Agent 语境预审后：将高危中文/英文术语写入词典，或将安全词加入白名单
python <skill-dir>/scripts/tts_guard.py add "倒排索引" "道排索引"
python <skill-dir>/scripts/tts_guard.py add "MySQL" "My Sequel" --en
python <skill-dir>/scripts/tts_guard.py safe "数据模型"

# 3. 合成后：校验全部单句 WAV 完整性与时长，列出待抽听单句
python <skill-dir>/scripts/tts_guard.py audit <prepared.json> --audio-dir <audio/>
```
