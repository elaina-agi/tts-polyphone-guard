<div align="center">

# 🎙️ tts-polyphone-guard

**面向中文技术讲解视频的离线 TTS 多音字防错 & 英文读音规范 Skill**

*专治 `edge-tts` 等免费 TTS 引擎的专业术语读错、吞符号与中英混排翻车*

[![Offline](https://img.shields.io/badge/100%25-Offline-0071E3?style=flat-square)](#)
[![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#)
[![Agent Skill](https://img.shields.io/badge/Agent-Skill-10B981?style=flat-square)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](#license)

</div>

---

## 💡 为什么需要它？

用免费中文 TTS（如 `edge-tts`）做技术科普、面试八股视频时，经常会踩两类坑：
1. **中文专业复合词分词翻车**：例如把「**长**上下文」读成 `zhǎng 上下文`、「**行**锁」读成 `xíng 锁`、「方法**重**载」读成 `zhòng 载`。
2. **英文缩写与技术符号吞字乱读**：例如把 `C++` 吞掉加号只读 `C`、`O(log n)` 读成 `零 日志 N`、`Nginx` 按字母乱念。

而免费 `edge-tts` 并不支持自定义 `<phoneme>` 拼音标签。本 Skill 用 **「字幕 / 口播双轨分离 + 数据驱动多音字雷达 + 可成长经验库」** 彻底解决这一问题：

| 轨道 | 原文示例 | 实际效果 |
| :--- | :--- | :--- |
| 🖥️ **屏幕字幕 (`display`)** | `MySQL 倒排索引和 Nginx 负载均衡配合 O(log n)，解决长上下文问题。` | **100% 保持专业原貌，绝不妥协** |
| 🔊 **TTS 口播 (`speak`)** | `My Sequel 道排索引和 Engine X 负载均横配合 欧 洛格 N，解决常上下文问题。` | **发音准确自然，零怪异停顿** |

---

## 🛡️ 三层防御架构

```text
配音原稿 (segments.json)
   │
   ├─► Layer 1 · 现代汉语低噪扫描
   │     从 pypinyin 4万+ 现代词组库自动统计 ~399 个现代高频多音字
   │     自动剔除康熙古音假警报，输出「语境预测读音 + 候选读音 + 上下文」
   │
   ├─► Layer 2 · Agent 合成前语境预审
   │     逐条核对未覆盖多音字与中英混排术语，提前写入经验库或安全白名单
   │
   └─► Layer 3 · 双轨替换 + 合成后定向审计
         按词组长度降序只替换 speak 轨 → 合成单句 WAV → audit 校验完整性与抽听清单
         ✅ 全部通过后再启动耗时视频渲染，避免渲染 5 分钟后返工！
```

---

## ✨ 核心特性

- **🔒 100% 纯离线 & 跨平台**：零联网、零 API Key，支持 Windows / macOS / Linux。
- **🎯 低噪不靠写死**：不靠手写十几个高危字凑数，也不拿古音刷屏，精准定位真正容易读偏的现代多音字。
- **🌐 中英/符号双表管理**：
  - `replacements`：内置 40+ Java / MySQL / OS / 网络 / AI Agent 高频中文多音术语。
  - `en_pronunciations`：内置 `MySQL`、`Nginx`、`kubectl`、`O(log n)`、`C++`、`CI/CD` 等 20+ 英文与符号读音规范，支持按个人口音自定义或用 `--no-en` 一键关闭。
- **📈 越用越准**：踩到新坑一条命令永久收录进 `polyphone_dict.json`，以后所有视频永久免疫。

---

## 📦 快速安装

### 1. 安装依赖（可选但强烈推荐）
```bash
pip install -r requirements.txt
```
> 未安装 `pypinyin` 时会自动降级到内置兜底字符表，仍可正常执行替换。  
> 若使用 `audit` 命令检查 WAV 时长，请确保本机已安装 `ffmpeg` / `ffprobe`。

### 2. 作为 Agent Skill 安装
将本仓库目录放到对应 Agent 的 skills 目录即可自动生效：

| 工具 | 安装路径 |
| :--- | :--- |
| **Codex / 通用 Agent** | `~/.agents/skills/tts-polyphone-guard` |
| **Claude Code** | `~/.claude/skills/tts-polyphone-guard`（或建软链接指向 `~/.agents/skills/tts-polyphone-guard`） |

---

## 🚀 使用方式

### 1. 准备输入文件 `segments.json`
```json
{
  "segments": [
    { "id": "s01", "text": "MySQL 间隙锁和长上下文缓存怎么做性能调优？" },
    { "id": "s02", "text": "使用 Nginx 负载均衡与 O(log n) 倒排索引。" }
  ]
}
```

### 2. 合成前预处理 & 扫描
```bash
python scripts/tts_guard.py prepare segments.json --out prepared.json
```
示例输出：
```text
[prepare | 现代多音字低噪引擎(399字)] 共处理 2 句，命中替换 6 处。
  ✓ s01: 长上下文 -> 常上下文, 性能调优 -> 性能条优, 间隙锁 -> 见隙锁, MySQL -> My Sequel
  ✓ s02: 负载均衡 -> 负载均横, 倒排索引 -> 道排索引, O(log n) -> 欧 洛格 N, Nginx -> Engine X
[prepare] ✓ 0 未覆盖高危多音字，可直接合成。
```

### 3. 合成后完整性校验与抽听定位
```bash
python scripts/tts_guard.py audit prepared.json --audio-dir audio/
```

### 4. 一键沉淀新词条（越用越准）
```bash
# 添加中文多音字词组替换
python scripts/tts_guard.py add "重排序" "虫排序"

# 添加/覆盖英文或符号读音（如把 MySQL 改成按你习惯的读法）
python scripts/tts_guard.py add "MySQL" "My Sequel" --en

# 将已确认读音无误的词加入安全白名单
python scripts/tts_guard.py safe "长连接"
```

### 5. 在 Python 配音脚本中直接调用
```python
import sys
sys.path.insert(0, "/path/to/tts-polyphone-guard/scripts")
from tts_guard import apply_fix

speak_text, applied, warnings = apply_fix("MySQL 长上下文性能调优")
# speak_text -> "My Sequel 常上下文性能条优"
```

---

## 📁 目录结构

```text
tts-polyphone-guard/
├── SKILL.md              # Agent Skill 触发说明与标准三层工作流
├── README.md             # 项目文档
├── requirements.txt      # 可选依赖 (pypinyin>=0.50.0)
├── polyphone_dict.json   # 可持续扩展的中英文读音词典与安全白名单
├── .gitignore
└── scripts/
    └── tts_guard.py      # 核心引擎：CLI 工具 & Python 可导入模块
```

---

## 📄 License

本项目基于 [MIT License](https://opensource.org/licenses/MIT) 开源，欢迎 Fork 并维护你自己的行业发音词典。
