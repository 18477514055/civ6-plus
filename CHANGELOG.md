# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 的风格，版本号遵循语义化版本。

## 2.0.0 — 2026-12-23

首个公开版本。此前的 `2.0.0rc1`–`2.0.0rc3` 为内部预发行版本；公开版在其基础上移除宿主专属与示意模组专属内容，并完成去个人化整理。

### Added

* 统一的单进程 stdio MCP 服务：合并原社区工具 77 项、开局与增强工具 73 项、顾问 17 项、视角工具 2 项，共 169 项工具；提供 41 种单位指令和 59 种综合玩家动作的目录、预览与回执。
* 战略顾问系统：`advisor_turn`、`advisor_victory`、`advisor_city`、`advisor_districts`、`advisor_expansion`、`advisor_front`、`advisor_plan` 等玩家视角顾问，以及 `advisor_campaign`、`advisor_wonder`、`advisor_religion`、`advisor_royal_society`、`advisor_great_person`、`advisor_production_switch`、`advisor_field_review` 等离线决策工具。
* 本地攻略库：68 张核心卡与 459 张带来源的攻略卡，共 527 张；覆盖 50 个官方文明的 75 组领袖画像；来源索引 `docs/sources.csv`。
* 三档检索：离线关键词、可选本机 ONNX 向量与重排、可选的 OpenAI 兼容云端向量与重排；失败时显式告警并只退回关键词。
* 与游戏调试开关独立的 AI 视角：默认 `player`，以及需要显式选择、仅限本机单人的 `omniscient`。
* 玩家操作指南（`skills/civ6-player/SKILL.md`）、离线测试、GitHub Actions CI、本贡献与安全文档。

### Changed

* 状态变更走「预览 → 确认 → 执行 → 回读」的票据流程；未确认或结果未知时不自动重发。
* 正常游戏模式只关闭 Tuner 与调试菜单；前端注入可独立休眠与还原。
* 文档改为同一文件内的英文与中文两节。

### Fixed

* 区域相邻读取改用引擎实际判定；旧式选址顾问不再硬编码工业区相邻或过滤水域。
* 空存档目录不再触发自动连接；存档序号与文件不一致的问题已修复。
* 普通对局回合推进、弹窗检查、终点判定与回执去重的多项健壮性问题。
* 公司命名校验改用显式 ASCII 控制字节判断，不再受 Lua `%c` 字符类在非中文区域设置下的误判影响。
