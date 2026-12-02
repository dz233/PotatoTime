# 参与开发

请使用 Python 3.13 与 uv

安装依赖并从源码启动：

```powershell
uv sync --locked
uv run python run_app.py
```

验证：

```powershell
uv sync --locked
uv run python -m unittest discover -s tests -v
uv run python scripts/verify_improvements.py
uv run python scripts/verify_potatotime.py
```

打包 Windows exe 与 ZIP：

```powershell
uv run --locked --group packaging python scripts/build.py
```

输出位于 `dist/v<版本>/PotatoTime`，分发时保留整个目录。自动生成的 ZIP 位于同级目录。
