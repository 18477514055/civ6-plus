<sub>English · <a href="#zh">中文</a></sub>

# civ6 plus

A local MCP server for Sid Meier's Civilization VI, version **3.0.0**. One stdio entry point exposes **169 tools** tagged into four groups (`[玩家]`, `[顾问]`, `[全知]`, `[作弊]`): 77 community tools, 75 setup/enhancement/lab tools, 16 cohesive real-time advisors, and 1 omniscient map tool. The game connection, turn state, preview tickets and advisors share a single process. No separate community server, launcher server, HTTP service, vector database or model server is required.

civ6 plus is an independent, modified distribution — not an official Firaxis or upstream release. Install Civilization VI and the required DLC separately. Full setup is validated for Windows / Steam / DX12 / Gathering Storm; other platforms have not been fully verified. Advisors never issue orders: the player or agent connected to the MCP client decides whether to execute any suggestion.

## What's new in 3.0.0

- **Four tool groups (`[玩家]` / `[顾问]` / `[全知]` / `[作弊]`), zero runtime perspective lock.** Removed the runtime `perspective` lock and `ai_play_mode`; tool visibility is controlled cleanly via your MCP client's tool gate. `lab_*` works in any local single-player turn with explicit `confirm=true` and writes an audit record (`lab_audit/`).
- **Dual-track real-time advisor redesign (16 cohesive tools, zero hand-copied required fields).** Consolidated 5 fragmented offline worksheets into `advisor_city` (wonder/switch/royal society), `advisor_front` (tactical move/fire ordering + siege campaign math), and `advisor_turn` (7-step playbook + field review); added 4 daily gameplay coaches (`advisor_policies`, `advisor_research`, `advisor_builders`, `advisor_diplomacy`); upgraded `advisor_great_person` and `advisor_religion` with dedicated live Lua 5.1 probes (manual overrides always win; offline mode degrades gracefully to pure calculation).
- **Event-driven one-shot push in `end_turn` + active cloud guide linkage.** `end_turn` runs matching real-time advisors directly on engine turn-transition events (within a strict 6s budget) while keeping non-event state checks cleanly on `advisor_turn` / `get_live_snapshot`. Active guide linkage uses configured `cloud` semantic search and falls back directly to `keyword` (never auto-loading heavy local ONNX while the game is running).

## What's new in 2.1.0

- **Rich mid-turn live snapshot & 3-turn columnar evolution (`get_live_snapshot`).** One read-only probe captures units, cities, yields, diplomacy and pending popups/blockers, issues a `snapshot_id`, persists a 3-turn sliding evolution trail per game `boot`, and explicitly declares `covered` / `not_covered` boundaries.
- **Deterministic snapshot auto-fill (manual inputs always win).** Offline advisor calculators accept `auto=true` or `snapshot_id` and echo `filled_inputs` / `missing_fields`; write tools accept optional `snapshot_id` for chained optimistic locking without relaxing safety checks or adding auto-agency.
- **Lab 2.0 sandbox (`lab_prepare` / `lab_apply` / `lab_scenario`).** Expanded from 19 to **50 single-player lab actions** (era/prereq tech & civic unlocks, city/district/building/wonder placement, map reveal, diplomacy/religion setup, target unit/GP/hero spawning) plus 6 ready-made scenario presets, strictly isolated to `omniscient` + `lab=true` sessions.
- **Standard local extension hooks (`extensions.py`).** Mount device-local custom profiles, credential providers, advisor tools, play actions and presets via `settings.json` (`extensions`) or `CIV6PLUS_EXTENSIONS` while keeping the open-source core clean.
- **Faster turns, reconnect persistence & critical Lua 5.1 fixes.** Adaptive server-side `end_turn` wait (early-exiting on blockers with strict zero auto-agency), short TTL `refresh_lua_states` cache, persistent pending-turn and ticket receipts, port 4318 conflict PID diagnostics, community write readbacks, and fixes for multi-slot `set_policies` Lua 5.1 syntax, `Claimant == me` great person recruitment/rejection, DLC popup dismissal, and `VALUE_EXCLUSIVE` tech/civic switching.

## Core capabilities (since 2.0.0)

- **One process, one registration.** The original 150 tools and the advisor system run behind one stdio server. No external loopback HTTP service is needed.
- **Player-perspective advisors.** 17 advisor tools cover the turn loop, six victory routes, cities, districts, expansion, fronts, campaigns, wonders, religion, plans, royal-society contributions, great people, production switches and field reviews.
- **A tiered strategy & encyclopedia library of 3,636 cards.** 68 original core cards plus 3,568 sourced guide & reference cards (2,507 strategy-tier decision/mechanic cards + 1,129 reference-tier encyclopedia lookup cards for techs/eurekas, civics/inspirations, policies, units, promotions, governors, projects, resources, wonders and great people), compiled from public guides, wikis and community discussions. Sources are listed in [docs/sources.csv](docs/sources.csv). Built-in opening profiles cover the 50 official Gathering Storm civilizations and their 75 leader combinations.
- **Three retrieval modes.** `keyword` works fully offline. `local` uses ONNX embedding and reranking models you choose to download. `cloud` calls an OpenAI-compatible embeddings and rerank endpoint you configure. Both semantic modes fall back to keyword search with an explicit warning.
- **Player / omniscient perspectives, independent of the game's developer switch.** Normal play reports only what the player can see. An explicit, single-player `omniscient` perspective is available for observation and review. See below.
- **Safer execution model.** Preview, explicit confirmation and idempotent receipts for state-changing actions; player-session checks around turn advancement; no automatic retry after an unknown outcome.

## Install and migrate

Python 3.12–3.14 is recommended, inside a dedicated virtual environment. **Do not install into the Python environment of an older community server** — both provide a `civ_mcp` module. The following PowerShell commands run from the unpacked project root (with Python and `uv` installed):

```powershell
uv venv .venv --python 3.14
uv pip install --python .venv/Scripts/python.exe .
.venv/Scripts/civ6-plus.exe doctor
.venv/Scripts/civ6-plus.exe list
```

To install a release wheel instead of the source tree, replace the trailing `.` with the path to the downloaded `civ6_plus-3.0.0-py3-none-any.whl`. `python -m venv .venv` followed by `.venv/Scripts/python.exe -m pip install .` also works. A fresh environment defaults to offline keyword search; existing settings are kept. `doctor` does not connect to the FireTuner, start the game or change its configuration. Expected values include `community=77, plus=75, tool_count=169, unit_orders=41, actions=59`, with all three routes `true` and 16 advisor tools. **Upgrading:** update the package inside the same environment, then reconnect `civ6-plus` in your MCP client. Do not re-add the old servers.

1. Finish or abandon any pending operation in the old server, then exit the game before switching. Stop any running old control server process first — hiding its tools does not release the FireTuner connection. Do not delete old directories. **Never run two controllers at the same time and do not probe port 4318 separately.**
2. Optional migration: replace `OLD_DATA` with the `data` directory of the old launcher. Preview first, confirm only if the plan is what you want. Files are added one by one; existing targets are never overwritten. The migration copies final preferences, custom presets, observation snapshots and verifiable original backups. It does not copy executable scripts, old tickets or lab authorizations. You do not need to migrate just to start a new game. Old diaries and replays keep using the user archive directory by default. Migration is not a multi-file transaction; if interrupted, preview again.

```powershell
.venv/Scripts/civ6-plus.exe migrate 'OLD_DATA'
.venv/Scripts/civ6-plus.exe migrate 'OLD_DATA' --confirm
```

3. Register exactly one **stdio** MCP server in your client; the suggested name is `civ6-plus`. In Claude Desktop, Cursor or any MCP host that supports stdio servers, set `command` and `args` as below and replace `C:/Tools/civ6-plus` with the real absolute path of your checkout. No `cwd` is needed:

```json
{
  "mcpServers": {
    "civ6-plus": {
      "command": "C:/Tools/civ6-plus/.venv/Scripts/python.exe",
      "args": ["-I", "-X", "utf8", "-m", "civ_mcp", "serve"]
    }
  }
}
```

4. Call `civ6_status`, `advisor_status`, `play_action_catalog`, `unit_order_catalog` and `civ6_preset(action="list")` in the new server. In normal mode, `OFFLINE` is expected, not a failure. If your client limits the number of tools, check `tools/list` and do not mistake client-side truncation for missing capabilities. Scripts that hard-coded `mcp__civ6__` or `mcp__civ6boot__` need the prefix shown by your host; tool names and input schemas are unchanged.
5. Rollback: close the new server before restoring the old ones. If you need to roll back data, keep the new user directory as a backup, and never replay tickets issued by the new server against an old one. For an unsettled write, inspect the actual game state first.

## AI perspective is independent of the game switch

| Situation | Game switch | AI perspective |
|---|---|---|
| You play yourself with debugging off | `normal` | No effect on the game; the MCP server cannot control a match through the FireTuner in this mode |
| AI plays from the player's view | `developer` | `player` (default) |
| Single-player observation and full-map review | `developer` | `omniscient`, using `get_omniscient_map` |

Run these commands from the project root. `settings` only changes preferences for the current Python environment; it never touches the game switch or starts the game. The `ai_play_mode()` MCP tool is read-only and has no mode-changing argument.

```powershell
.venv/Scripts/python.exe -I -m civ_mcp settings
.venv/Scripts/python.exe -I -m civ_mcp settings --perspective player --confirm
# Run the next line only for single-player observation.
.venv/Scripts/python.exe -I -m civ_mcp settings --perspective omniscient --confirm
```

`player` blocks direct Lua, lab grants, live omniscient views and replays, developer briefs, raw logs and static unlock planning. Legacy victory panels fall back to public data for you and civilizations you have met. Site selection and front lines do not treat fog-of-war information as known. Diaries only return entries tagged for the player, for your side, and no later than the current turn. Old historical plans and other observers' plans are not mixed into player plans. To avoid leaks some panels are deliberately more conservative than the in-game UI — for example distant trade-route endpoints and explored cities currently outside vision. An empty or unobserved value does not mean the entity does not exist.

`omniscient` never silently turns the normal map or advisors into full-map tools: the live omniscient map is a separate entry point that requires a valid Plus `boot`, a local single human player, no hot-seat, and identity/turn checks before and after sampling. Omniscient replays still use `get_map_view(perspective="replay", run_id=..., turn=...)`. Selecting omniscient alone grants no lab privileges. The perspective is read at the start of each call, so finish in-flight operations before switching. Switching cannot erase chat history or information already seen; for fair play use a new conversation and a new game. These restrictions apply to MCP calls, not to clients with direct filesystem or terminal access.

## Game mode and new games

* **Playing yourself:** exit the game and confirm the launcher is asleep, preview `civ6_game_mode(mode="normal")`, then add `confirm=true` if desired. CLI equivalent: `civ6-plus mode normal --confirm`. Enabling or disabling debugging takes effect on the next launch and makes no promise about achievements in existing matches.
* **AI control:** exit the game, preview `civ6_game_mode(mode="developer")`, then confirm deliberately. Only `EnableTuner` and `EnableDebugMenu` are toggled, and a backup is written. `civ6_install` changes the game front end; do not reinstall when a normal injection exists. `civ6_seal` puts it to sleep; `civ6_uninstall` verifies originals and restores them, independently of the Tuner switch.
* `inspect_standard_game(include_leaders=true)` checks local configuration caches and components. `start_standard_game(leader="RANDOM")` previews only; pass a full leader Type to pick one. The preset is Gathering Storm, continents, standard map and speed, 8 civilizations, 12 city-states, Ancient era, all eight game modes, not a lab run. Old custom presets may need extra mods. Missing components are never reported as success.
* When you really want a new game, send `confirm=true` once, then poll with the returned `ticket` only. Only `READY` means verification passed; then read `get_session_state` and `get_enabled_game_modes`. If it fails or disconnects, inspect the current game and logs instead of launching again in the hope it works. More options: `civ6_options`, `civ6_preset`, `civ6_start_game` (the last one is a real launch action, not a preview).
* Old saves not created by Plus may lack `boot`; it is never fabricated. Ticket- or plan-based tools reject such sessions while raw generic tools remain available. The game's own autosave mechanism is separate; isolate saves you want to keep before any live test.
* Only a local test game created and identity-checked through `civ6_start_game(lab=true)` may use `lab_prepare` and `lab_apply`. Normal games receive no lab grants, and developer omniscience or historical replay is not used to make player decisions. `capture_screen` is only for explicit requests to look at the screen.

## Advisors at a glance

| Tool | Input and purpose |
|---|---|
| `advisor_status`, `advisor_search` | Inspect preferences, index state and 12 topics. 68 core cards + 3,568 sourced guide & reference cards (tiered strategy + encyclopedia lookup). Try “when should I attack a neighbour”, “industrial zone adjacency”, “Siege Tactics eureka” or a card ID. |
| `advisor_profile` | Look up civilization/leader Types offline, or read the current game's heritage when omitted. Built-in coverage: 50 official civilizations and 75 leader combinations. Unknown pairs receive generic advice. |
| `advisor_turn`, `advisor_victory` | Read the currently visible situation and rank agenda items by risk, payoff window and task deadlines. Six-route opportunity ranking with evidence, alternatives and rival warnings. `prior` records an existing route, it is not a forced choice. `advisor_turn(since=...)` compares snapshots from the same branch. |
| `advisor_plan` | Local SQLite strategic tasks and history, isolated by `boot` and turn, versioned, with completion evidence. Nothing is read or written without a game identity. |
| `advisor_city`, `advisor_districts` | Rank legal city projects and district tiles against danger, food/housing/power and route needs. Up to six district requests jointly avoid reserved tiles and same-tile conflicts; `detail=true` expands candidates. Current adjacency comes from the engine; mutual future bonuses are estimates, and population caps and build order must still be checked. |
| `advisor_expansion`, `advisor_front` | Visible candidate sites and risks around a settler, or a local order-of-battle view around coordinates. A remote city site is not a verified legality result. |
| `advisor_campaign`, `advisor_wonder`, `advisor_religion` | Pure offline calculators. You supply visible numbers; they compare attack timing and levy choices, wonder races and opportunity cost, or great-prophet competition and pivots. They do not fetch damage, rival production or unknown slots automatically. |
| `advisor_royal_society`, `advisor_great_person`, `advisor_production_switch`, `advisor_field_review` | Offline decision sheets for Royal Society builder contributions, great-person recruitment/patronage/pass trade-offs, temporary production switches with a return checkpoint, and field reviews of wonders, policies, war, recovery, food, science and diplomacy. |

Hand the agent the [player skill guide](skills/civ6-player/SKILL.md) as well; it describes the turn loop, worked examples, reviews and stop conditions. It is only a document and does not modify your host. Route weights are not win probabilities, campaigns use a linear damage model over the numbers you supply, district combination search is bounded, and meeting a civilization does not reveal the whole world. The current UI, rules and actual receipts always take precedence.

## Three retrieval modes and sources

`advisor_search` uses the mode selected in local settings when `mode` is omitted, or accepts a per-call override. `keyword` is offline lexical retrieval; `local` uses local ONNX embeddings, keyword fusion and reranking; `cloud` uses a cloud embedding and rerank endpoint with keyword fusion. When either semantic mode fails it warns explicitly and only falls back to keyword search; it never downloads models or switches to another backend on its own. Check the returned `backend` (`keyword`, `local-onnx`, `cloud`); the compatibility field `mode=local` does not mean the local neural model. `semantic=true/false` is the legacy alias for cloud/keyword and cannot be combined with `mode`.

```powershell
# Cloud mode: export the environment variables listed below for the server process first.
.venv/Scripts/python.exe -I -m civ_mcp settings --search cloud --confirm
.venv/Scripts/python.exe -I -m civ_mcp models cloud --confirm
# Keyword only:
.venv/Scripts/python.exe -I -m civ_mcp settings --search keyword --confirm
# Local ONNX models only for users who opt in to the extra download:
uv pip install --python .venv/Scripts/python.exe '.[neural]'
.venv/Scripts/python.exe -I -m civ_mcp models download --confirm
.venv/Scripts/python.exe -I -m civ_mcp models local --confirm
.venv/Scripts/python.exe -I -m civ_mcp settings --search local --confirm
```

A fresh environment starts in `keyword` mode. Cloud credentials are read from the process environment at call time; they are never stored in settings or written to diagnostics. The HTTP base URL must use HTTPS, except for loopback addresses.

| Variable | Meaning |
|---|---|
| `CIV6PLUS_AI_BASE_URL` | OpenAI-compatible API root, may include `/v1`, e.g. `https://api.siliconflow.cn/v1`; plain HTTP is allowed only for loopback addresses |
| `CIV6PLUS_AI_KEY` | Service credential supplied through the controlled environment |
| `CIV6PLUS_EMBED_MODEL` | Default `BAAI/bge-m3` |
| `CIV6PLUS_RERANK_MODEL` | Default `BAAI/bge-reranker-v2-m3`; cloud mode requires a rerank model too |

Building the cloud index sends the built-in guide-card texts to the configured endpoint. **Once `cloud` is the selected mode, natural-language searches that omit `mode` also go online**, sending the query and candidate card texts. Never put private information in a query. Advisors never send game state, logs, plans or saves to the retrieval model automatically. `advisor_status` checks configuration and index state offline; success is confirmed by `backend=cloud` and `reranked>0` in the search result. Settings and cloud caches live under `<sys.prefix>/share/civ6-plus/` by default; the cache keeps only card content hashes and vectors, not queries. Set `CIV6PLUS_SETTINGS` to choose another settings file. Optional local models and indexes live in `models/` under the same directory (override with `CIV6PLUS_MODEL_DIR`) and are never bundled. If you only use keyword or cloud retrieval you may move `models/` away after stopping the server.

Looking up a full card ID is always local. `ruleset="GS"` (default) excludes cards that apply only to older rulesets; `ruleset="all"` includes them for comparison. `sources_only=true` searches only sourced guide cards; `leader="LEADER_QIN_ALT"` restricts results to that leader variant. `advisor_profile` returns `guides`; `advisor_turn` returns `leader_guides` and a general `guide_query` for each entry, to be passed to search only if needed. The [source index](docs/sources.csv) lists 1,573 unique URLs with language and cited card IDs; these are not 1,573 independently verified long-form guides. Material includes wikis, official descriptions, community guides, play reports and translations. Source counts do not equal independent verification. Trust the current game panels and receipts.

## Engineering and privacy

* Code lives in `src/civ_mcp`. The original tools are registered by `server.py`; `unified.py` merges extensions and advisors. `plus/plus_api.py` forwards requests over an in-memory ASGI app with no external HTTP fallback. Only explicit `CIV6PLUS_DASHBOARD=1` enables a loopback dashboard data endpoint; internal action routes are not exposed. Loading an evaluation save automatically additionally requires `CIV6PLUS_ALLOW_AUTOBOOT=1`. Setting `CIV_MCP_DISABLE_LUA` hides `run_lua`.
* `CIV6PLUS_HOME` defaults to `~/.civ6-plus` and stores launch snapshots, backups, plans, observations and lab receipts. `CIV6PLUS_ARCHIVE` defaults to `~/.civ6-mcp` for legacy diaries, maps and local logs; point it at an empty directory for full separation. Overridable game paths: `CIV6PLUS_GAME_DIR` (game root), `CIV6PLUS_LOCAL_DIR` (contains `Cache`, `Logs`, `AppOptions.txt`), `CIV6PLUS_USER_DIR` (contains `Mods`, `Saves`). These variables do not change where the game itself writes saves.
* **Trusted local clients only.** The original tools include direct orders, arbitrary Lua and ending the game. Do not expose the server over a network. There is no external telemetry by default; do not inherit `CIV_MCP_TELEMETRY_BUCKET` or `CIV_MCP_ALERT_WEBHOOK` unless you need those optional sinks. Debug logs and archives may contain personal information; never commit them.
* Requirements: Python ≥ 3.12 (CI and release baseline: 3.14 on Windows). Tests run offline: `pytest -q tests` after installing `.[test]`. Release builds, verification scope and upstream notes: [verification](docs/verification.md), [NOTICE](NOTICE.md), [license](LICENSE), [changelog](CHANGELOG.md), [contributing](CONTRIBUTING.md) and [security](SECURITY.md).

## License

MIT. Copyright (c) 2026 Liam Wilkinson; additions Copyright (c) 2026 陈黛华 and civ6 plus contributors. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md). Civilization VI, Firaxis and Steam are marks of their respective owners; this project is independent and not endorsed by them.

---

<a name="zh"></a>

# civ6 plus · 中文版

<sub><a href="#civ6-plus">English</a> · 中文</sub>

用于《席德·梅尔的文明 VI》的本地 MCP 服务，版本 **3.0.0**。一个 stdio 入口提供 **169 项工具**，统一标注 `[玩家]` / `[顾问]` / `[全知]` / `[作弊]` 四组标签（原社区工具 77 项、开局与增强/作弊工具 75 项、高内聚实时顾问 16 项、全知地图 1 项）。游戏连接、回合状态、预览票据与顾问共用同一个进程，不需要另起社区版、启动器服务、HTTP 服务、向量数据库或模型服务器。

这是独立修改版，不是 Firaxis 或任何上游项目的官方产品。请另行安装游戏及所需 DLC。完整开局流程以 Windows / Steam / DX12 / Gathering Storm 为目标，其他平台未做完整验证。顾问不是自动下令器，是否执行建议由 MCP 客户端中的玩家或智能体决定。

## 3.0.0 新增与重构

- **四组清晰标签，取消运行时 `perspective` 硬死锁。** 移除 `ai_play_mode` 与运行时视角硬拦截，权限隔离彻底交由客户端工具门控按组按需加载；保留唯一物理开关 `civ6_game_mode`；`lab_*` 解除必须 T1 开 `lab=true` 局的限制，任意本地单人局 `confirm=true` 即可用并自动写 `lab_audit/` 留痕。
- **顾问系统双轨高内聚重做（16 工具，零手抄必填）。** 5 个碎片离线表合并进 `advisor_city`（奇观/转产/皇家学会）、`advisor_front`（战术微操顺序+攻城算术）与 `advisor_turn`（7 步 Playbook+实地复核）；新增 4 大新手高频实战顾问（`advisor_policies`、`advisor_research`、`advisor_builders`、`advisor_diplomacy`）；`advisor_great_person` 与 `advisor_religion` 补齐专属 Lua 5.1 实时探针（手填永远优先，离线自动降级纯计算）。
- **事件流一步到位全推 + 3,636 卡分级攻略库云端主动联动。** `end_turn` 仅针对引擎回合事件流在 6 秒硬预算内一步到位推送对应顾问建议，非事件态严格留给主动拉取；顾问主动联动走 `cloud` 向量检索，断网直退 `keyword` 绝不自动加载重型本地 ONNX。

## 2.1.0 新增与改进

- **富中途快照与 3 回合纵向演进表（`get_live_snapshot`）。** 单次只读探测拉全单位、城市、产出、外交与待决阻塞，签发 `snapshot_id`，按对局 `boot` 持久化最近 3 回合变动轨迹，并显式声明 `covered` / `not_covered` 边界，不强制依赖快照。
- **机械自动填参（手填永远优先）。** 离线顾问计算器支持传 `auto=true` 或 `snapshot_id` 自动填参并回显 `filled_inputs` / `missing_fields`；写操作支持可选 `snapshot_id` 链式自动填 `boot`/`turn`/`from_x,y` 并保留乐观锁防漂移，严格零代操。
- **Lab 2.0 单人验收沙盒（`lab_prepare` / `lab_apply` / `lab_scenario`）。** 原子作弊动作由 19 种扩至 **50 种**（整时代与带前置科技市政、一键建城/区域/建筑/奇观、开全图、外交/宗教布置、敌我刷兵/伟人/英雄调试）并内置 6 套一键场景，严格隔离在 `omniscient` + `lab=true` 独立测试局内；`civ6_start_game` 支持 `async_mode=true` 异步票据。
- **标准本地扩展挂点（`extensions.py`）。** 支持通过 `settings.json` 或 `CIV6PLUS_EXTENSIONS` 挂载独立本地扩展（自定义凭据源、顾问、文明画像、综合动作与预设），保持开源本体纯净。
- **无损提速、状态持久化与关键 Bug 修复。** `end_turn` 服务端自适应等待、高频 `refresh_lua_states` 短缓存、未决过回合与票据落盘、FireTuner 4318 端口占用 PID 诊断、14 项社区写工具回读加固；修复多槽位 `set_policies` Lua 5.1 语法错、伟人 `Claimant == me` 误判 `CLAIMED`、DLC 弹窗漏清、`set_research` 切研究失效与 `kill_game` 空值崩溃。

## 核心能力（自 2.0.0 起）

- **一个进程、一次注册。** 原有 150 项工具与顾问系统合并在一个 stdio 服务后面，不再需要外部回环 HTTP 服务。
- **玩家视角顾问。** 17 项顾问工具覆盖回合循环、六条胜利路线、城市、区域、扩张、战线、战役、奇观、宗教、计划、皇家学会献工、伟人、临时转产与实地复查。
- **3,636 张分层攻略与百科卡。** 68 张原创核心卡 + 3,568 张带来源攻略/速查卡（策略决策层 2,507 张 + 百科查表层 1,129 张，覆盖全科技与尤里卡、全市政与鼓舞、政策卡、兵种与晋升、总督晋升、区域项目、资源、奇观与伟人），内容整理自公开攻略、百科与社区讨论，来源见 [docs/sources.csv](docs/sources.csv)。内置开局画像覆盖 GS 官方 50 个文明、75 组领袖组合。
- **三档检索。** `keyword` 完全离线；`local` 使用由你主动下载的 ONNX 向量与重排模型；`cloud` 调用你配置的 OpenAI 兼容向量与重排接口。两种语义检索失败都会明确警告并只退回关键词。
- **玩家 / 全知视角与游戏开发者开关相互独立。** 正常游玩只报告玩家可见信息；单人观察和复盘另有显式的 `omniscient` 入口。详见下文。
- **更安全的执行模型。** 状态变更操作支持预览、显式确认与幂等回执；推进回合前后核对玩家身份与会话；结果未知时不自动重试。

## 安装与迁移

建议 Python 3.12–3.14，使用独立虚拟环境。**不要安装到旧社区服务的 Python 环境中**，两者都提供 `civ_mcp` 模块。以下为 PowerShell，在解压后的工程根目录执行（已安装 Python 和 uv）：

```powershell
uv venv .venv --python 3.14
uv pip install --python .venv/Scripts/python.exe .
.venv/Scripts/civ6-plus.exe doctor
.venv/Scripts/civ6-plus.exe list
```

如用发行 wheel 替代源码，将安装命令末尾的 `.` 换成下载的 `civ6_plus-3.0.0-py3-none-any.whl` 路径。也可用 `python -m venv .venv` 和该环境的 `python -m pip install .`。全新环境默认离线关键词；已有设置会保留。`doctor` 不连接 Tuner、不启动游戏、不修改配置。预期值包括 `community=77, plus=75, tool_count=169, unit_orders=41, actions=59`，三条 routes 为 true，顾问工具 16 项。**从旧版升级**：只在同一环境中更新包，然后在 MCP 客户端重连 `civ6-plus`，不要重新添加旧服务。

1. 结束旧服务中的未决操作，并先退出游戏再换服务。先停掉旧控制端的实际进程——只隐藏工具不会释放连接。不要删除旧目录。**不要同时运行两个控制端，也不要另行探测 4318 端口。**
2. 可选迁移：把 `OLD_DATA` 换为旧启动器的 `data` 目录。先预览，确认符合预期后再加 `--confirm`。逐文件新增，已有目标不覆盖；迁移最后的配置、自定义预设、观察快照和可核验的原始备份，不复制可执行脚本、旧票据或测试局授权。只为开新局不必迁移。旧日记和回放默认继续使用用户归档目录。迁移不是多文件事务，中断后请重新预览。

```powershell
.venv/Scripts/civ6-plus.exe migrate 'OLD_DATA'
.venv/Scripts/civ6-plus.exe migrate 'OLD_DATA' --confirm
```

3. 在 MCP 客户端只注册一个 **stdio** 服务，连接名建议 `civ6-plus`。在 Claude Desktop、Cursor 或其他支持 stdio MCP 的客户端里填写 `command` 和 `args`，把示例中的 `C:/Tools/civ6-plus` 换成实际绝对路径，无需指定 `cwd`：

```json
{
  "mcpServers": {
    "civ6-plus": {
      "command": "C:/Tools/civ6-plus/.venv/Scripts/python.exe",
      "args": ["-I", "-X", "utf8", "-m", "civ_mcp", "serve"]
    }
  }
}
```

4. 只在新版中调用 `civ6_status`、`advisor_status`、`play_action_catalog`、`unit_order_catalog`、`civ6_preset(action="list")`。正常模式下 `OFFLINE` 不是失败。客户端若有工具数上限，请核对 `tools/list`，不要把客户端截断误判为能力缺失。旧脚本若写死 `mcp__civ6__` 或 `mcp__civ6boot__`，按宿主实际展示改服务前缀；工具名和输入结构不变。
5. 回退：关闭新端后再恢复旧服务。需要回退数据时保留新用户目录作备份，不要把新票据重放到旧端。未决写操作先核查该局实际状态。

## AI 视角与游戏开关独立

| 使用场景 | 游戏开关 | AI 视角 |
|---|---|---|
| 自己玩，关闭调试 | `normal` | 不影响游戏；此时 MCP 不能通过 Tuner 控制对局 |
| AI 按玩家视野下棋 | `developer` | `player`（默认） |
| 单人观察、全图复核 | `developer` | `omniscient`，调用 `get_omniscient_map` |

在工程根目录操作。`settings` 只更改当前 Python 环境的偏好，**不会改游戏开关**，也不启动游戏。MCP 中的 `ai_play_mode()` 只读，没有修改模式的参数。

```powershell
.venv/Scripts/python.exe -I -m civ_mcp settings
.venv/Scripts/python.exe -I -m civ_mcp settings --perspective player --confirm
# 仅单人观察时执行下一行
.venv/Scripts/python.exe -I -m civ_mcp settings --perspective omniscient --confirm
```

`player` 禁止直接 Lua、调试授予、全知实况和回放、开发者简报、原始日志及静态解锁规划等入口。旧胜利面板改用自己和已遇对手的公开项；选址和战线不把雾下动态信息当成已知。日记只回读带玩家标签、属于本方、不晚于当前回合的记录；历史旧计划和其他观察者的计划不混入玩家计划。为防泄露，部分面板比游戏界面更保守，例如远处商路端点与已探索但当前失去视野的城市。空值和未观察到都不等于不存在。

`omniscient` 不会悄悄把普通地图或顾问变成全知：实时全知图使用独立入口，要求有效的 Plus `boot`、本机人类单人、非热座，并在采集前后核对身份与回合；全知复盘仍用 `get_map_view(perspective="replay", run_id=..., turn=...)`。仅选择全知不获得 lab 授予资格。视角在每次调用开始时读取，切换前请完成在途操作；切换视角无法抹去聊天历史或已经看过的信息。公平游玩请使用新对话和没看过全图的新局。此限制作用于本服务的 MCP 调用，不是对有本机文件或终端权限的客户端建立操作系统沙箱。

## 游戏模式和开局

* **自己玩：** 退出游戏并确认启动器已休眠，`civ6_game_mode(mode="normal")` 预览，再按需加 `confirm=true`。CLI 等价写法：`civ6-plus mode normal --confirm`。调试开关的启用或关闭在下次启动生效，不承诺既有对局的成就。
* **AI 操作：** 退出游戏，预览 `civ6_game_mode(mode="developer")`，确认后再执行。只切换 `EnableTuner` 与 `EnableDebugMenu`，并写入备份。`civ6_install` 会改动游戏前端；已有正常注入时不必重装。`civ6_seal` 休眠，`civ6_uninstall` 校验原件并还原，两者都与是否启用 Tuner 无关。
* `inspect_standard_game(include_leaders=true)` 核对本机配置缓存与组件。`start_standard_game(leader="RANDOM")` 只预览；指定领袖请传完整 Type。预设为 Gathering Storm、大陆、标准图速、8 文明 12 城邦、远古时代、八种模式，非 lab。旧的自定义预设可能需要额外模组。缺少组件时不会假装成功。
* 确定要开新局时，同参加 `confirm=true` 只提交一次，然后只传返回的 `ticket` 查询。只有 `READY` 表示核验通过，再读取 `get_session_state` 和 `get_enabled_game_modes`。若失败或断连，先检查当前对局和日志，不要再次发送启动请求碰运气。更多配置使用 `civ6_options`、`civ6_preset`、`civ6_start_game`；最后一项是真实启动操作，不是预览。
* 非 Plus 创建的旧档可能缺少 `boot`，不允许伪造。依赖对局标识的票据与计划工具会拒绝，原始通用工具仍保留。游戏自身的自动存档机制独立存在；开始实机测试前请自行隔离要保留的存档。
* 只有通过专用 `civ6_start_game(lab=true)` 创建并核验身份的本地测试局才允许 `lab_prepare` → `lab_apply`。普通对局不做调试授予，也不用开发者全知或历史回放替玩家做决策。`capture_screen` 只在用户明确要求查看画面时使用。

## 顾问从哪里开始

| 工具 | 输入和用途 |
|---|---|
| `advisor_status`、`advisor_search` | 检查偏好、索引状态与 12 个主题。68 张核心卡 + 3,568 张带来源的策略与百科卡（分级检索）。例：“什么时候该打邻居”“工业区相邻”“Writing 尤里卡”或卡片 ID。 |
| `advisor_profile` | 用文明/领袖 Type 离线查询，或留空读取本局传承。内置 50 个官方文明、75 组官方领袖，未知组合给通用建议。 |
| `advisor_turn`、`advisor_victory` | 读取当前可见局势，按风险、收益窗口与任务期限列议程，给出六条路线的机会排序、证据、替补和对手预警。`prior` 表示原路线，不是强迫选线。`advisor_turn(since=...)` 对比同分支的玩家简报。 |
| `advisor_plan` | 本机 SQLite 战略任务与历史，按 `boot` 和回合隔离，带版本号与完成证据。没有对局标识时不读写。 |
| `advisor_city`、`advisor_districts` | 按合法候选、危险、粮房电力及路线需要给城市项目和区域落点排序。最多六个区域请求可联合规划，排除保留格和同格冲突，`detail=true` 展开候选。当前相邻读自引擎；未来互相加成是推算，人口上限和施工顺序仍须核对。 |
| `advisor_expansion`、`advisor_front` | 开拓者附近的可见候选与风险，或按坐标查看局部战线。远处城址不是已验证的落城许可。 |
| `advisor_campaign`、`advisor_wonder`、`advisor_religion` | 纯离线计算器。调用者提供可见数字，比较集结、征兵与撤军，奇观竞速与机会成本，或先知竞争与转向。不会自动获取伤害、对手产能或未探明名额。 |
| `advisor_royal_society`、`advisor_great_person`、`advisor_production_switch`、`advisor_field_review` | 离线决策单：皇家学会跨城献工、伟人招募/赞助/放弃的取舍、临时转产与回切复查点，以及奇观、政策、战和、灾后恢复、粮食、航天与外交的实地复查。 |

建议把 [玩家操作指南](skills/civ6-player/SKILL.md) 一并交给智能体，其中包含回合循环、情景示例、复查和停止标准。它只是文件，不会自动修改宿主。路线权重不是胜率；战役按给定伤害做线性建模；区域组合搜索有限；遇到某个文明不代表了解全世界。当前界面、规则与实际回执始终优先。

## 三档检索与来源

`advisor_search` 省略 `mode` 时使用本机设置，也可以单次指定。`keyword` 是离线关键词检索；`local` 使用本机 ONNX 向量、关键词融合与重排；`cloud` 使用云端向量、关键词融合与重排。后两者失败会明确警告并只退回关键词，绝不自行下载模型或切换另一种后端。用返回的 `backend` 区分 `keyword`、`local-onnx`、`cloud`；不要把兼容字段 `mode=local` 当成本机神经模型。`semantic=true/false` 分别兼容云端/关键词，不能与 `mode` 同时传入。

```powershell
# 云端档：先为服务进程导出下面表格中的环境变量。
.venv/Scripts/python.exe -I -m civ_mcp settings --search cloud --confirm
.venv/Scripts/python.exe -I -m civ_mcp models cloud --confirm
# 纯关键词：
.venv/Scripts/python.exe -I -m civ_mcp settings --search keyword --confirm
# 以下仅供主动选择本地向量的用户，在新环境安装和预建：
uv pip install --python .venv/Scripts/python.exe '.[neural]'
.venv/Scripts/python.exe -I -m civ_mcp models download --confirm
.venv/Scripts/python.exe -I -m civ_mcp models local --confirm
.venv/Scripts/python.exe -I -m civ_mcp settings --search local --confirm
```

全新环境默认 `keyword`。云端凭据在调用时从进程环境读取，不写入设置，也不进入诊断输出。接口根地址必须使用 HTTPS，回环地址除外。

| 变量 | 值 |
|---|---|
| `CIV6PLUS_AI_BASE_URL` | 兼容接口根地址，可含 `/v1`，如 `https://api.siliconflow.cn/v1`；HTTP 仅允许回环地址 |
| `CIV6PLUS_AI_KEY` | 通过受控环境传递的服务凭据 |
| `CIV6PLUS_EMBED_MODEL` | 默认 `BAAI/bge-m3` |
| `CIV6PLUS_RERANK_MODEL` | 默认 `BAAI/bge-reranker-v2-m3`；云端档要求同时配置重排模型 |

云端建库会把内置攻略文本发送到你配置的接口。**默认选 `cloud` 后，省略 `mode` 的自然语言搜索也会联网**，发送搜索词与候选卡文本，请勿在查询中夹带私人信息。顾问不会自动把局势、日志、计划或存档交给检索模型。`advisor_status` 离线检查配置与索引，实际成功以 `backend=cloud` 和 `reranked>0` 为准。设置与云端缓存默认在 `<sys.prefix>/share/civ6-plus/`；缓存只保存卡片内容哈希与向量，不保存问题。可用 `CIV6PLUS_SETTINGS` 单独指定设置文件。可选本机模型与索引位于同目录的 `models/`（可用 `CIV6PLUS_MODEL_DIR` 改位置），不随包分发。只用关键词或云端时，可以在停止服务后移走 `models/`。

用完整 ID 精确读取永远不联网。`ruleset="GS"`（默认）排除只适用于旧规则的卡，`ruleset="all"` 可用于对照历史规则。`sources_only=true` 只查带引文的攻略卡；`leader="LEADER_QIN_ALT"` 只查指定领袖版本。`advisor_profile` 返回 `guides`，`advisor_turn` 给出 `leader_guides` 和每条概述的通用 `guide_query`，只在需要时交给检索工具。[来源索引](docs/sources.csv) 汇总 1,573 个去重 URL、语言与引用卡号；它们不是 1,573 篇独立验证的长攻略。资料包括百科、官方说明、社区攻略、实战记录与译文；来源数量不等于独立验证次数。以本局面板与回执为准。

## 工程与隐私

* 代码在 `src/civ_mcp`。原工具由 `server.py` 注册，`unified.py` 合并扩展与顾问；`plus/plus_api.py` 通过内存 ASGI 传递请求，没有外部 HTTP 兜底。只有显式设置 `CIV6PLUS_DASHBOARD=1` 才启用回环仪表盘数据端点，内部操作路由不对外提供。自动载入评测存档还需要显式 `CIV6PLUS_ALLOW_AUTOBOOT=1`。设置 `CIV_MCP_DISABLE_LUA` 会主动隐藏 `run_lua`。
* `CIV6PLUS_HOME` 默认 `~/.civ6-plus`，保存启动快照、备份、计划、观测和测试局回执。`CIV6PLUS_ARCHIVE` 默认 `~/.civ6-mcp`，沿用历史日记、地图与本地日志；需要完全分离时请指向空目录。可覆盖游戏路径：`CIV6PLUS_GAME_DIR`（游戏根）、`CIV6PLUS_LOCAL_DIR`（含 `Cache`、`Logs`、`AppOptions.txt`）、`CIV6PLUS_USER_DIR`（含 `Mods`、`Saves`）。这些变量不改变游戏自身写档的位置。
* **仅供可信的本地客户端使用。** 原工具包含直接下令、任意 Lua 和结束游戏等高权限功能，不要把服务暴露到网络。默认不启用外部遥测；不需要时不要继承 `CIV_MCP_TELEMETRY_BUCKET` 或 `CIV_MCP_ALERT_WEBHOOK`。调试记录与归档可能含个人信息，请勿提交。
* 运行要求：Python ≥ 3.12（CI 与发版基线为 Windows 上的 3.14）。安装 `.[test]` 后可在离线环境运行 `pytest -q tests`。发版构建、验收边界与上游说明见 [验收与贡献](docs/verification.md)、[NOTICE](NOTICE.md)、[MIT 许可](LICENSE)、[更新日志](CHANGELOG.md)、[参与贡献](CONTRIBUTING.md) 和 [安全策略](SECURITY.md)。

## 许可

MIT。Copyright (c) 2026 Liam Wilkinson；新增与修改部分 Copyright (c) 2026 陈黛华 and civ6 plus contributors。详见 [LICENSE](LICENSE) 与 [NOTICE.md](NOTICE.md)。Civilization VI、Firaxis 与 Steam 是其各自权利人的商标，本项目独立开发且未获其背书。
