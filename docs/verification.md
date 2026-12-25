# civ6 plus 2.1.0 · 验收与贡献

本发行版面向单人 Windows Steam DX12。开发协议是“一套注册、一个游戏连接、一份回执”。运行时不依赖旧项目或外部回环 HTTP 服务，游戏本身的 FireTuner 除外。推荐从干净的源码包复测。

## 本地离线回归

Python 3.14 是本版测试基线。首次安装依赖可能需要网络。请在独立环境运行，不要在游戏运行中测试。PowerShell：

```powershell
uv venv .venv --python 3.14
uv pip install --python .venv/Scripts/python.exe '.[test]'
$env:PYTHONUTF8='1'
$env:PYTHONPATH=(Resolve-Path src)
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests
.venv/Scripts/python.exe -B -m hatchling build
uv venv .verify --python 3.14
uv pip install --python .verify/Scripts/python.exe dist/civ6_plus-2.1.0-py3-none-any.whl
uv pip check --python .verify/Scripts/python.exe
.venv/Scripts/python.exe -I -B -X utf8 tests/test_unified.py .verify/Scripts/python.exe
.verify/Scripts/civ6-plus.exe doctor
```

## 证据与边界

`tests/test_perspective.py` 与 `tests/test_view_*.py`、`tests/plus/test_view_map.py` 验证入口拒绝、日记过滤、地图采样前后身份、隐藏敌军和资源等。`tests/advisor/test_library_modes.py` 检查九包引用、工具名、官方 50 个文明 75 组领袖组合、旧规则排除、离线与增量缓存。公开来源列表见 [sources.csv](sources.csv)。459 张有来源卡共 1,029 处引用，376 张有两个以上来源，83 张为单来源。单来源、同源转载、攻略估算与跨模式推断均不能当作游戏内核证明。

另行实测云端时用公开问句，不在持续集成中读取个人凭据。先 `advisor_status` 确认 `cloud.ready=true`，后查“攻城塔能配骑兵吗”确认默认 GS 不包含 `war-siege-tower-old`，`backend=cloud`、`dimensions=1024` 且 `reranked>0`。第三方模型和排序会变，首位不作永久保证。实际引擎与人类画面逐字段一致性、整局表现仍需单独验收。

| 测试 | 能证明什么 | 不能证明什么 |
|---|---|---|
| `tests/test_unified.py` 的 stdio 子进程 | SDK 完整握手，空目录、独立数据根、禁用 Dashboard；安装测试用 `-I` 仅从 site-packages 引入。拦截 socket 与 asyncio 的外部连接，允许 Windows 自用唤醒管道。核对原 150 个名字和输入结构、41 种单位与原 59 种综合操作参数指纹，另验 17 个顾问与 171 个工具总数；实际调用目录、诊断、预览、检索与计算。 | 并未逐个在真实局执行全部写操作。指纹包含 SDK 生成的 schema，升级 MCP/Pydantic 后应逐字段审查差异，不可直接重算放行。 |
| `tests/test_unified.py` 的 Lua 世界 | 一个模拟世界通过内存 ASGI 接到新 MCP；观察、领袖特性、地图 PNG、港口水格、预览改名、只执行一次、跨回合基准和计划。 | 不是原生引擎帧时序或真实战斗。 |
| `tests/community`、`tests/plus` | 原接口回归、票据、议会、模式、重连与终局；`tests/scripts` 为隔离的上游辅助夹具，不由服务启动。 | 不需要也不应同时运行旧版服务或独立原生测试器。 |
| `tests/advisor` | 战略优先级、卡片名称和问法、官方 50 个文明 75 个组合、Lua 区域/城市/战线、风险、行动约束、SQLite 分叉、模型模拟与降级。 | 画像不是通关保证，已知读数不足时不能把排序当作胜率。语义接口模拟不代表第三方账号连通。 |

原工具的输入兼容性基于 1.3 本地双服务注册表，非上游任意版本。新版本保留调用接口，同时修正相邻、空存档目录触发连接、存档序号与文件不一致等行为。为防误用，默认不开服务端口，显式开启的仪表盘只开放基本查询。环境可选项 `CIV_MCP_AUTO_DECISIONS`、`CIV_MCP_AUTO_DISMISS_POPUPS` 不应在普通验收中设为 `1`。

## 用户决定实测后

1. 退出游戏、备份存档，确保上一次写入和启动票据已结算。关闭两个旧服务进程，只连新版；核验 `civ6_status` 和 `advisor_status`，确认三路由可用。未确认需要新局时到此为止。
2. 按 README 显式切换、预检、启动。第一次进图核实新 boot、领袖、地图、速度、8/12、八项设置及运行能力。双种子由服务内部核对，不在玩家回执里公开。`READY` 之外不可视为成功。检查是否发生数据库回滚。
3. 不使用 lab。选一个滨海城市交叉核对 `get_district_advisor`、`advisor_districts` 与游戏放置镜片；再查工业区、水渠、特色替代，落地后用 `inspect_city` 复核。对照 `advisor_front` 与 `get_siege_panel` 的可见墙血、单位、过河；不确定的值保留未知。逐次执行、回执与实况比对。跨回合确认计划到期、阶段转换及回执去重。
4. 将战略质量与功能连通分开：多领袖、同种子对照，记录科研文化、可工作人口、空队列、丢城、军损、计划按期完成率、胜利类型和回合。保留失败局，不能用单个样本证明普遍优于人类。
5. 完成后先确认启动器休眠，再退出游戏切正常模式。未明确委托不要删除存档、变更连接器、开新局或启动旧服务。

Windows 的本地检索还须在真正的 stdio 服务里试一次 `advisor_search(mode="local",query="工业区大坝相邻怎么摆")`，应为 `backend=local-onnx`。命令行能执行 ONNX 不证明工作线程首次导入 NumPy 不会阻塞。检测到已安装的可选依赖和模型文件后，在启动 stdio 之前导入原生运行库，模型权重仍按需加载。运行中首次另装本地依赖或权重后，请重连服务；只用云端可设置 `CIV6PLUS_NEURAL=off` 禁用本机档。

## 贡献检查

* 新增工具要有参数校验、只读/预览/执行语义、错误回执和测试。游戏状态只能从统一连接读取。禁止在导入、列工具、顾问检索或离线诊断时探测 Tuner。未知结果不自动重试。
* `src/civ_mcp/advisor` 内的 Lua 应先校验当前可见格、再判单位可见性，不遍历未遇对手单位。`Members()` 使用泛型迭代器。读数、预测和建议分别标记。测试覆盖缺 DLC、缺 API、跨回合漂移和断线。
* 分发时用源码发行包而非整个工作目录。保留 MIT 与署名；不包含游戏资源、模组数据库、个人配置、存档、密钥、用户目录、票据、原始战报或虚拟环境。新增依赖、素材、发布名与平台商标在正式公开前另行复核。
