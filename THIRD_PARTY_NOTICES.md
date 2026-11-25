# 第三方组件与发行说明

薯时 PotatoTime 的应用代码采用 MIT。依赖组件分别遵循自己的许可证。

| 组件 | 当前环境 | 许可与来源 |
| --- | --- | --- |
| Python | 3.13.15 | PSF License；https://docs.python.org/3/license.html |
| PySide6 / Shiboken6 | 6.12.0 | LGPL-3.0-only 或其他上游许可；本项目采用 LGPL 开源路径。https://doc.qt.io/qtforpython-6/licenses.html |
| Qt | 6.12.0 | 各模块许可分别核对，开源发行通常涉及 LGPLv3；https://doc.qt.io/qt-6/licensing.html |
| FFmpeg 音频运行库 | PySide6 wheel 中的 avutil-61、avcodec-63、avformat-63 | 2026-11-25 查询三个 DLL 的 license 函数，均返回 `LGPL version 2.1 or later`；https://ffmpeg.org/legal.html |
| PyInstaller 引导程序 | 6.22.3 | GPLv2-or-later，带引导程序分发例外；https://pyinstaller.org/en/stable/license.html |
| SQLite | Python 自带 | Public Domain；https://sqlite.org/copyright.html |

内置提示音由本项目代码合成，图标由本项目代码绘制。界面使用操作系统已有字体，不随应用分发字体文件。用户导入的音频由用户自行选择和使用。

## 公开二进制发行前

本文件记录依赖和发行工作，不能替代上游的完整许可证。发布 exe / ZIP 前必须针对实际打包内容补齐：

1. 包内 Python、Qt、PySide6、Shiboken6、FFmpeg 及其他 DLL 的许可证、版权和第三方声明。
2. 对应版本和实际构建的来源信息、获取相应源代码的方式及适用许可要求。不能只用本文件里的通用官网链接替代对应源代码安排。
3. 动态库替换与重新构建说明，遵循适用 LGPL 要求；目录式发行要保留 `_internal`，不要将库另行静态合并。
4. 重新检查实际 FFmpeg 构建配置和许可证，依赖更新后不能沿用本次 DLL 查询结果。

目前没有发布本轮的新二进制文件。上述核对是 GitHub Release 发布检查的一部分。
