# 参与贡献 / Contributing

欢迎提交 Issue 和 Pull Request。请先让改动保持聚焦；涉及新工具、游戏写入或顾问结论的改动，请附上可复现的离线测试。

## 开发环境

测试基线为 Windows 上的 Python 3.14（要求 ≥ 3.12）。在独立虚拟环境中安装 `.[test]`，然后运行：

```powershell
$env:PYTHONUTF8='1'
.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider --tb=short tests
```

测试应当完全离线：不启动游戏、不连接 FireTuner、不访问外网，也不读取个人凭据或存档。不要在普通验收中设置 `CIV_MCP_AUTO_DECISIONS`、`CIV_MCP_AUTO_DISMISS_POPUPS` 或 `CIV6PLUS_ALLOW_AUTOBOOT`。

## 改动约定

* 新工具必须有输入校验、只读 / 预览 / 执行语义、明确的错误回执和离线测试；执行阶段严格使用已确认的票据，结果未知时不要自动重试。
* 游戏状态只从统一连接读取；禁止在导入、列工具、顾问检索或离线诊断时探测 Tuner、启动游戏或修改配置。
* 顾问的读数、预测和建议要分开标记。权重不是胜率；缺失的观测不要补成零或默认值。
* 涉及玩家视角的入口不能泄露雾下信息，也不能因切换到全知而在普通路径中返回额外内容。
* 新增攻略卡必须标明来源（写入对应的 `guides/*.json` 与 `docs/sources.csv`），使用自己的中文概括，不要整段照抄第三方文章。不要把私人笔记、本机路径、实战存档或账号信息写进卡片和测试。
* 不要在仓库、Issue、日志或截图中放入 API Key、凭据、Cookie、个人存档或完整调试归档；云端检索凭据只通过环境变量 `CIV6PLUS_AI_KEY` 提供。

## 提交前检查

1. 相关测试与完整 `tests` 通过；改动发行配置时再从干净 sdist 复测。
2. 没有提交 `.venv/`、`build/`、`dist/`、缓存、模型权重、日志、SQLite 文件或本机配置文件。
3. 更新 `CHANGELOG.md`（面向用户的改动）；涉及行为或契约变化时同步更新 README 的中英文两节和 `docs/verification.md`。

安全问题请不要开公开 Issue，按 [SECURITY.md](SECURITY.md) 私下报告。
