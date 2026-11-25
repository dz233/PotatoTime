# GitHub 发布准备

## 已准备的本地文件

- MIT LICENSE、README、第三方组件说明、隐私说明、贡献说明。
- Bug 与功能建议模板。
- Windows CI 测试配置和手动构建配置；没有在 GitHub 上实际运行。
- `scripts/check_publication.py`：检查已跟踪文件、历史中的高风险数据路径及常见密钥格式，只报告位置，不打印密钥。

## 创建仓库与发布前

1. 确认自己的 GitHub 仓库地址，建议名称 `potatotime`。
2. 运行 `uv run python scripts/check_publication.py`，再人工核对文档、图片和 Git 历史中是否包含个人内容。
3. 整理 README 截图，使用合成的演示待办和记录；不要直接发布个人日志截图。
4. 在远程仓库运行 CI，再在干净 Windows 环境验收启动、缩放、音频、提醒、旧记录兼容和备份恢复。
5. 针对实际二进制包完成 THIRD_PARTY_NOTICES.md 中的全部发行许可工作。
6. 确定发行版本和源码提交，再创建对应标签。当前开发仍沿用 0.2.1，不把旧标签下的 exe 当作这些新功能的发行包。
7. 通过打包脚本产生完整 `PotatoTime` 目录和 ZIP，检查 `_internal` 未缺失；发布在 GitHub Releases，普通用户不需要安装 Python。
8. 发布说明包括新增功能、数据兼容、已验证 Windows 环境和已知限制。后续按需要加入安装器与代码签名。

本轮没有创建远程仓库、推送代码、上传附件或重新打包。GitHub 发布应在本地验收和发行材料齐备后进行。
