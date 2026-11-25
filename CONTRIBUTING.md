# 参与开发

请使用 Python 3.13 与 uv，不使用 Conda：

```powershell
uv sync --locked
uv run python -m unittest discover -s tests -v
uv run python scripts/verify_improvements.py
uv run python scripts/verify_potatotime.py
```

Windows 本机界面检查可在两个脚本后加 `--native`。测试使用临时数据；不要用自己的真实学习数据库做回归测试。计时改变应验证暂停、重启恢复、任务分配和跨午夜统计。

提交应说明问题、修改行为及验证结果。不要提交 `.venv`、打包产物、数据库、真实笔记、密钥或个人测试截图。应用源码许可为 MIT；新增第三方组件需要更新第三方许可说明。
