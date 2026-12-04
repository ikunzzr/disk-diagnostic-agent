"""扫描已知的清理目标目录（缓存、临时文件、回收站等）。"""

import os

from tools.common import drive_of, format_size, get_dir_size, is_on_drive, normalize_root

# 用户级缓存：无论扫描哪个盘，只有落在该盘上的才会被纳入
USER_CACHE_DIRS = [
    ("~\\AppData\\Local\\Temp", "用户临时文件"),
    ("~\\AppData\\Local\\Cache", "应用缓存"),
    ("~\\AppData\\Local\\pip\\Cache", "pip 包缓存"),
    ("~\\AppData\\Roaming\\npm-cache", "npm 包缓存"),
    ("~\\Downloads", "下载目录"),
    ("~\\AppData\\Local\\hclaw-pyinstaller", "PyInstaller 打包残留"),
]

# 盘内固定位置：按盘符拼出来，只有真实存在才扫描
DRIVE_LEVEL_DIRS = [
    ("$Recycle.Bin", "回收站"),
    ("Windows\\Temp", "系统临时文件"),
    ("Windows\\SoftwareDistribution\\Download", "Windows 更新缓存"),
    ("Temp", "临时文件"),
    ("temp", "临时文件"),
]


def candidate_targets(root):
    """给出该盘上值得扫描的清理目录及说明，已去重。"""
    root = normalize_root(root)
    drive = drive_of(root)

    candidates = []
    for sub, note in DRIVE_LEVEL_DIRS:
        candidates.append((os.path.join(root, sub), note))

    for template, note in USER_CACHE_DIRS:
        path = os.path.expanduser(template)
        if is_on_drive(path, drive):
            candidates.append((path, note))

    seen = set()
    unique = []
    for path, note in candidates:
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            continue
        seen.add(key)
        unique.append((path, note))
    return unique


def scan_targets(root: str = "C:\\", min_size_mb: float = 50, progress=None) -> str:
    """扫描该盘上已知的清理目标目录，返回超过阈值的大目录列表。

    只扫白名单目录，不做全盘遍历，所以速度可控。
    """
    root = normalize_root(root)
    print(f" 开始扫描 {root} 的清理目标目录...")

    results = []
    for path, _note in candidate_targets(root):
        if not os.path.exists(path):
            continue
        if progress:
            try:
                progress(f"  扫描: {path}")
            except Exception:
                pass
        print(f"  扫描: {path}")
        size = get_dir_size(path)
        if size > min_size_mb * 1024 * 1024:
            results.append((path, size))

    if not results:
        return f"未在 {root} 发现超过 {min_size_mb:g} MB 的可清理目录。"

    results.sort(key=lambda x: x[1], reverse=True)
    lines = [f"{root} 扫描结果（按大小排序）:"]
    for path, size in results:
        lines.append(f"  {path} —— {format_size(size)}")
    return "\n".join(lines)
