"""对清理目标做三级风险分类：安全清理 / 需确认 / 不能动。"""

# ── 白名单例外：位于系统目录内、但明确可以清理的子目录 ──────────────
# 必须优先于 DANGEROUS 判定，否则 "Windows" 这个关键词会先把
# C:\Windows\Temp 拦成"绝对不能动"，与扫描结果自相矛盾。
PATH_EXCEPTIONS = [
    ("\\windows\\temp", "Windows 临时目录，系统与程序退出后的残留，可清理"),
    ("\\windows\\softwaredistribution\\download",
     "Windows 更新下载缓存，已安装的更新不受影响，可清理"),
    ("\\windows\\prefetch", "预读取缓存，删除后系统会重建，可清理但收益有限"),
]

SAFE_TO_CLEAN = [
    ("Temp", "临时文件目录，程序退出后残留，可安全清理"),
    ("pip\\Cache", "Python 包缓存，可重新下载，可安全清理"),
    ("npm-cache", "npm 包缓存，可重新下载，可安全清理"),
    ("hclaw-pyinstaller", "PyInstaller 打包残留，程序已退出可清理"),
    ("OllamaSetup.exe", "Ollama 安装包缓存，安装完可删"),
    ("SoftwareDistribution\\Download", "Windows 更新缓存，可清理"),
    ("Thumbnails", "缩略图缓存，可重建"),
    ("Logs", "日志文件，可清理"),
    ("Cache", "缓存目录，可清理"),
    ("__pycache__", "Python 字节码缓存，可安全删除"),
]

NEED_CONFIRM = [
    ("$Recycle.Bin", "回收站，清空后误删文件找不回"),
    ("hiberfil.sys", "休眠文件，关闭休眠可释放，但会失去快速启动"),
    ("pagefile.sys", "虚拟内存文件，不建议手动删除"),
    ("Downloads", "下载目录，包含用户主动下载的文件"),
]

DANGEROUS = [
    ("Windows", "系统核心目录，绝对不能动"),
    ("Program Files", "已安装软件目录，删除会导致软件无法运行"),
    ("Program Files (x86)", "32位软件目录，删除会导致软件无法运行"),
    ("ProgramData", "软件共享数据目录，一般不动"),
]

LEVELS = ("safe", "confirm", "dangerous", "unknown")

LEVEL_LABELS = {
    "safe": "可安全清理",
    "confirm": "需用户单项确认",
    "dangerous": "绝对不能动",
    "unknown": "无法判断，需用户确认",
}


def _matches(path_lower, pattern):
    """带目录边界的关键词匹配，避免 'Temp' 命中 'Temperature' 这类误判。"""
    if path_lower.endswith(pattern):
        return True
    return (pattern + "\\") in path_lower


def classify_path(path):
    """返回 (level, 说明)。level 取值见 LEVELS。"""
    text = str(path or "").strip()
    if not text:
        return "unknown", "空路径"
    lowered = text.lower()

    for pattern, desc in PATH_EXCEPTIONS:
        if _matches(lowered, pattern):
            return "safe", desc

    for pattern, desc in DANGEROUS:
        if pattern.lower() in lowered:
            return "dangerous", desc

    for pattern, desc in NEED_CONFIRM:
        if pattern.lower() in lowered:
            return "confirm", desc

    for pattern, desc in SAFE_TO_CLEAN:
        if pattern.lower() in lowered:
            return "safe", desc

    return "unknown", "无法确定安全性，需用户判断"


def split_paths(paths):
    """支持换行、逗号分隔的路径列表输入。"""
    result = []
    for line in str(paths or "").split("\n"):
        for part in line.split(","):
            part = part.strip()
            if part:
                result.append(part)
    return result


def classify_cleanup(paths: str) -> str:
    """对给定的路径列表进行分类：安全清理 / 需确认 / 不能动。

    输入是换行分隔或逗号分隔的路径列表。
    """
    print("📋 正在对路径进行分类...")

    path_list = split_paths(paths)
    if not path_list:
        return "未提供需要分类的路径。"

    buckets = {"safe": [], "confirm": [], "dangerous": [], "unknown": []}
    icons = {"safe": "✅", "confirm": "⚠️", "dangerous": "🚫", "unknown": "❓"}

    for path in path_list:
        level, desc = classify_path(path)
        buckets[level].append(f"  {icons[level]} {path}\n     {desc}")

    lines = []
    if buckets["safe"]:
        lines.append("✅ L1 安全清理（可再生的缓存/垃圾）:")
        lines.extend(buckets["safe"])
    if buckets["confirm"] or buckets["unknown"]:
        lines.append("\n⚠️ 需用户单项确认:")
        lines.extend(buckets["confirm"])
        lines.extend(buckets["unknown"])
    if buckets["dangerous"]:
        lines.append("\n🚫 绝对不能动:")
        lines.extend(buckets["dangerous"])

    return "\n".join(lines) if lines else "未提供需要分类的路径。"
