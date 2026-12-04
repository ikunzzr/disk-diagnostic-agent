import os


KNOWN_PATHS = {
    "Windows": "系统核心目录，包含操作系统文件，绝对不能删除。",
    "System32": "Windows 系统核心组件，删除会导致系统崩溃。",
    "Program Files": "已安装软件的目录，删除会导致软件无法运行。",
    "Program Files (x86)": "32位软件安装目录，删除会导致软件无法运行。",
    "ProgramData": "软件共享数据目录，一般不动。",
    "Users": "用户数据目录，包含文档、桌面、下载等个人文件。",
    "AppData": "应用程序数据目录。部分子目录（如 Cache、Temp）可清理。",
    "AppData\\Local\\Temp": "临时文件目录，通常可以安全清理。",
    "AppData\\Local\\Cache": "应用缓存目录，通常可以安全清理。",
    "AppData\\Local\\pip": "Python 包缓存，可重新下载，可安全清理。",
    "AppData\\Roaming\\npm-cache": "npm 包缓存，可重新下载，可安全清理。",
    "AppData\\Local\\hclaw-pyinstaller": "PyInstaller 打包残留，程序退出后可清理。",
    "Downloads": "下载目录，包含用户下载的文件，需用户自行判断。",
    "Documents": "文档目录，包含用户重要文档，不建议删除。",
    "Desktop": "桌面目录，包含用户桌面文件，不建议删除。",
    "Temp": "临时文件目录，通常可以安全清理。",
    "Cache": "缓存目录，通常可以安全清理。",
    "Logs": "日志目录，通常可以清理，但排查问题时可能有用。",
    "node_modules": "Node.js 项目依赖目录，可删除（重新 npm install 可恢复）。",
    "__pycache__": "Python 字节码缓存，可安全删除。",
    "OllamaSetup.exe": "Ollama 安装包缓存，安装完可删。",
    "Recycle.Bin": "回收站，清空即可释放空间。",
    "hiberfil.sys": "系统休眠文件，可通过命令关闭休眠释放，但会失去快速启动。",
    "pagefile.sys": "虚拟内存文件，不建议手动删除。",
    "SoftwareDistribution\\Download": "Windows 更新缓存，可清理。",
}


def analyze_file(path: str) -> str:
    print(f"正在分析 {path}...")

    if not os.path.exists(path):
        return f" 路径不存在: {path}"

    path_lower = path.lower()

    # 按 key 长度降序排序，优先匹配更具体的路径
    sorted_keys = sorted(KNOWN_PATHS.keys(), key=len, reverse=True)
    for key in sorted_keys:
        if key.lower() in path_lower:
            return f"【{key}】{KNOWN_PATHS[key]}"

    if os.path.isfile(path):
        ext = os.path.splitext(path)[1].lower()
        ext_desc = {
            ".tmp": "临时文件，通常可安全删除。",
            ".log": "日志文件，通常可删除。",
            ".cache": "缓存文件，通常可删除。",
            ".bak": "备份文件，确认无用后可删除。",
            ".zip": "压缩包，确认内容后可删除。",
            ".rar": "压缩包，确认内容后可删除。",
            ".iso": "光盘镜像文件，确认无用后可删除。",
            ".exe": "可执行程序，删除前请确认。",
            ".dll": "动态链接库，删除可能导致程序无法运行。",
            ".sys": "系统文件，不建议删除。",
        }
        if ext in ext_desc:
            return f"文件类型 {ext}: {ext_desc[ext]}"

    if os.path.isdir(path):
        return f"文件夹：{os.path.basename(path)}。无法确定具体用途，建议谨慎处理。"
    else:
        size = os.path.getsize(path) / 1024 / 1024
        return f"文件：{os.path.basename(path)}（{size:.1f}MB）。无法确定用途，建议谨慎处理。"