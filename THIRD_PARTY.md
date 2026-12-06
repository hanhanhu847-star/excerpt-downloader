# 第三方组件

发布 ZIP 只有项目源码、资源和安装脚本，不包含 Python、Python wheel、FFmpeg、FFprobe、Node.js、浏览器或账号会话。下载到安装目录的组件另受各自条款约束，不因应用自身许可改变。

| 组件 | 来源和说明 |
| --- | --- |
| CPython 3.13.17 amd64（含 Tcl/Tk） | [Python.org 官方版本页](https://www.python.org/downloads/release/python-31317/)；采用其[安装管理器清单](https://www.python.org/ftp/python/3.13.17/windows-3.13.17.json)中的完整 ZIP 和 SHA-256；解压后的原始许可证文件保留。 |
| FFmpeg / FFprobe 9.0.2 Essentials | [FFmpeg 官方下载页](https://ffmpeg.org/download.html)列出的[Gyan Windows 构建](https://www.gyan.dev/ffmpeg/builds/)；使用作者公布的[归档 SHA-256](https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.0.2-essentials_build.zip.sha256)，并保留归档许可证。项目不再分发这些二进制。 |
| Python wheels | 由 [PyPI](https://pypi.org/) 获取；版本及单个 Windows x64 wheel 哈希见 `requirements-lock.txt`，许可证、作者与项目链接见已安装包中的 `*.dist-info`。 |
| Node.js（可选） | 不由安装器安装，不随包分发；仅在已经位于 PATH 时供 YouTube 实验功能选用。B 站主流程不要求 Node.js。 |

启动脚本不修改机器 PATH、注册表、应用关联或代理；临时 PowerShell 启动参数仅作用于本次引导进程，不能覆盖组织的安全策略。首次安装需要访问 python.org、gyan.dev 和 PyPI，之后依赖不自动更新；实际摘录仍需要目标站点网络。