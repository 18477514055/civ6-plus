# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 的风格，版本号遵循语义化版本。

## 3.0.0 — 2026-12-26

工具权限分组化重构 + 顾问系统交互全面重做（高内聚实时探针 + 双轨事件推送/状态拉取 + 云端攻略主动联动）。开源版共 **169 项工具**（社区 77 + 增强 75 + 高内聚顾问 16 + 全知地图 1）。

### Breaking Changes

* **移除运行时 `perspective` 硬拦截与 `ai_play_mode` 工具**：移除 `settings.perspective` 与 `--perspective` CLI 选项，权限隔离彻底交由宿主/客户端工具门控按 `[玩家]` / `[顾问]` / `[全知]` / `[作弊]` 四组标签按需加载；保留唯一物理开关 `civ6_game_mode`（`AppOptions.txt`）。
* **顾问工具高内聚合并（5 个碎片离线表单并入对应实时入口）**：
  * `advisor_wonder` + `advisor_production_switch` + `advisor_royal_society` → 并入 `advisor_city`（传 `wonder`/`switch`/`royal_society` 可选参数）；
  * `advisor_campaign` → 并入 `advisor_front`（升级战术微操顺序 + 敌城自动攻城算术）；
  * `advisor_field_review` → 并入 `advisor_turn`（传 `review` 可选参数 + 7 步回合 Playbook）。

### Added

* **四组工具描述标签（`tool_groups.py`）**：全量工具描述统一加 `[玩家]` / `[顾问]` / `[全知]` / `[作弊]` 前缀并在 `civ6_status` 输出分组清单。
* **4 大面向新手 AI 的高频实时顾问（`advisor/daily.py`）**：
  * `advisor_policies`：基于全城在造/区域/维护费/商路实时推荐最优政策卡组与 `set_policies` 参数，并权衡免费换卡 vs 花金提前解锁；
  * `advisor_research`：结合主线与军力压力推 Top-3 科技/市政，并预警 48%–68% 未触发尤里卡/鼓舞的防溢出项；
  * `advisor_builders`：按「修复 > 新奢侈 > 战略 > 加成/丘陵矿山/沿河农场」排序，自动标记 2 格内可见敌军危险格；
  * `advisor_diplomacy`：扫描多余奢侈/溢出战略卖金变现机会、代表团修补建议及城邦 1使/3使/夺宗主使者投向。
* **顾问双轨交互架构（`advisor/coach.py` + `advisor/events.py`）**：
  * **事件流轨道**：`end_turn` 推进回合后仅针对引擎事件流（市政/科技完工、伟人、使者、敌情、议会/英雄/时代）一步到位全推对应顾问结论（硬超时防线 ≤6s），绝不扫描非事件态；
  * **状态拉取轨道**：非事件态运营决策由 `advisor_turn` / `get_live_snapshot` 及各专项实时顾问承接；
  * **527+ 攻略库云端主动联动**：顾问主动走 `cloud` 向量+重排挂出最相关 1–2 条攻略要点（同回合缓存；断网直接降级 `keyword`，严禁自动加载重型本地 ONNX）。
* **零手抄专属实时探针**：`advisor_great_person`、`advisor_religion`、`advisor_city`、`advisor_front` 全部移除必填手抄 `required`，默认实时读游戏，手填永远优先，游戏离线自动降级为纯离线计算器。

### Changed

* **`lab_*` 解除 T1 `lab=true` 硬死锁**：任意本地单人玩家回合均可经 `confirm=true` 调用 `lab_prepare` / `lab_apply` / `lab_scenario` / `lab_advance`（`run` 参数可选），执行后写入 `lab_audit/` 留痕；多人局依然拦截。

## 2.1.0 — 2026-12-25

围绕长局实测暴露的语法、回读、弹窗阻塞、耗时与扩展性问题完成系统升级，工具总数增至 **171 项**（社区 77 + 增强 75 + 顾问 17 + 视角 2）。

### Added

* **富中途快照与 3 回合纵向演进表（`get_live_snapshot`）**：单次只读采集当前单位/城市/资源/外交/待决态，签发版本令牌 `snapshot_id`，按东亚显示宽对齐输出 3 回合滑动窗口的纵向演进轨迹（首行直出字段名与基线，后续事件行仅在同列正下方写新值、未变留空），按 `boot` 持久化至本地，并显式声明 `covered` / `not_covered` 边界，不强制依赖快照。
* **机械自动填参（`plus_autofill`）**：7 个手填型顾问（`advisor_religion`/`advisor_great_person`/`advisor_wonder`/`advisor_royal_society`/`advisor_campaign`/`advisor_production_switch`/`advisor_field_review`）支持传 `auto=true` 或 `snapshot_id` 自动读取最新局势并回显 `filled_inputs`（手填永远优先，缺项诚实标 `missing_fields`）；写操作支持传 `snapshot_id` 链式自动注入冻结的 `boot`/`turn`/`from_x,y` 并做 `STALE_SNAPSHOT` 乐观锁保护，严格零代操。
* **Lab 2.0 验收沙盒与一键场景套餐（`lab_scenario`）**：严格隔离在 `omniscient` + `lab=true` (`GC_PLUS_*`) 独立单人局内，原子动作由 19 种扩至 **50 种**（整时代与带前置科技/市政、尤里卡/鼓舞、精确设金/全战略资源/核弹/胜利点、一键建城/落区域/建筑/奇观/城血/忠诚、给任意玩家刷兵/伟人/加伟人点/英雄寿命充能、开全图/铺资源与改良、一键创教/洗城、外交结识/宣战/友谊/城邦使者、触发灾害），`lab_prepare` 上限 20→60 步，新增 6 套内置验收场景。
* **异步开局票据**：`civ6_start_game` 新增 `async_mode=true` 与 `ticket` 轮询，消除同步等待客户端超时。
* **标准本地扩展挂点（`extensions.py`）**：支持通过 `settings.json`（`extensions`）或 `CIV6PLUS_EXTENSIONS` / `civ6-plus settings --extension` 挂载独立本地扩展（自定义凭据源、顾问工具、文明画像、策略钩子、综合动作、开局预设目录），开源本体保持零私有残留。
* **战略顾问 7 项主动检测**：`advisor_turn` 新增闲置伟人扫描、高信仰积压变现、英雄余命 ≤5 回合预警、不友善/谴责邻国无城墙预警、可晋升单位 ID 与休眠建造者盘点、住房逼近上限减速预警、以及按游戏速度折算的扩张/科研节奏基准。
* **运行期状态持久化与端口冲突诊断（`runtime_state.py`）**：将 `_pending_end_turn`、单位/综合回执与异步开局票据原子落盘以防 MCP 重连丢失；Windows 下 FireTuner 4318 端口被其他客户端独占时直接诊断占用 PID。
* **Lua 5.1 编译门禁**：新增 `tests/community/test_lua51_compat.py` 与 `tests/plus/test_plus_lab_ext.py`、`tests/plus/test_phase1_to_4.py`，使用 `lupa.lua51` 对齐 Civ6 引擎语法。

### Changed

* **`end_turn` 无损自适应等待**：无阻塞纯 `AI_TURN` 时服务端内部自适应多等最多 10 秒早退，遇外交/弹窗/议会立即秒退且严格零代操，大幅减少空 `poll_only` 轮次；每 5 回合附轻量只读态势脉冲。
* **高频 `refresh_lua_states` 短缓存**：单位与综合写操作链路启用 `max_age=2.5s` 短缓存（断线/报错立即失效；无参调用仍强制刷新）。
* **回执无损增强**：`move_unit` 与 `execute_unit_order` 完整保留 `before`/`after`，额外附无损 `changes` 增量摘要与链式 `snapshot_id`；补充区域已放置不可搬迁、世界议会同选项按目标归票、战斗单位无 `sleep`、中立单位挡路、以及 `ready=false`/驻防态攻击 `UNCONFIRMED` 诊断说明。
* **14 项社区写工具补齐回读验真**：`upgrade_unit`、`purchase_tile`、`change_government`、`choose_pantheon`、`choose_dedication`、`appoint_governor`、`assign_governor`、`set_city_focus`、`spy_travel`、`remove_feature`、`remove_improvement`、`build_route` 增加有界只读回读（绝不重发写操作）。

### Fixed

* 修复 `set_policies` 一次设置 2 个及以上槽位时生成 Lua 5.1 非法双分号 `; ;` 导致语法报错的问题。
* 修复 `recruit_great_person` / `reject_great_person` 将玩家自身达标（`entry.Claimant == me`）误判为他人 `CLAIMED` 导致无法当回合招募或跳过伟人的问题。
* 修复 `dismiss_popup` 漏掉 `HeroesPopup` / `SecretSocietyPopup` / `TreatWithTribePopup` 及 `ClosePopup()` 兜底的问题。
* 修复 `set_research` / `set_civic` 缺少 `PARAM_INSERT_MODE = VALUE_EXCLUSIVE` 导致无法切换在研项的问题，并补齐回读等待与 `MISMATCH` 透出。
* 修复 `BLOCKING_TOOL_MAP` 缺失 `ENDTURN_BLOCKING_GOVERNOR_IDLE` 与 `CONSIDER_GOVERNMENT_CHANGE` 的 `review_notification` 指引。
* 修复 `set_city_production` 在 `GameCore_Tuner` 回读 `GetTurnsLeft()` 异常静默吞错导致 `no_readback` 的问题。
* 修复 `kill_game` / `is_game_running` 与 `_game_pids` 在 Windows `tasklist` 瞬态退出码或 `stdout=None` 时抛 `AttributeError` / 非零退出的问题；延长攻击回读窗口至 2.53 秒。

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
