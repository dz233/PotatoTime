# 第三方组件许可

薯时 PotatoTime 的应用代码采用 MIT。以下组件遵循各自的许可证：

| 组件 | 许可与来源 |
| --- | --- |
| Python 3.13 | PSF License，见 `licenses/Python.txt`；https://docs.python.org/3/license.html |
| PySide6 / Shiboken6 6.12 | LGPLv3 开源许可；https://doc.qt.io/qtforpython-6/licenses.html |
| Qt 6.12 | 各模块及其第三方组件遵循对应上游许可；https://doc.qt.io/qt-6/licensing.html |
| FFmpeg 音频库 | 当前打包的 DLL 声明 LGPL 2.1 或以后版本；https://ffmpeg.org/legal.html |
| PyInstaller 引导程序 | GPLv2，带引导程序分发例外，允许打包应用使用自己的许可；https://pyinstaller.org/en/stable/license.html |
| SQLite | Public Domain；https://sqlite.org/copyright.html |

GPL / LGPL 文本随包放在 `licenses` 文件夹中。Qt 与 FFmpeg 动态库保留在 `_internal`，可以替换为兼容的动态库。本项目使用未修改的上游 Python、PySide6、Shiboken6 和 FFmpeg 运行库。

上游源代码：

- Python：https://github.com/python/cpython
- PySide6 / Shiboken6：https://code.qt.io/cgit/pyside/pyside-setup.git/
- Qt：https://code.qt.io/cgit/qt/
- FFmpeg：https://git.ffmpeg.org/ffmpeg.git

内置音效和图标由项目代码生成。界面使用操作系统已有字体，应用不分发字体文件；用户导入的音频由用户自行选择和使用。
