"""按磁盘根目录下的顶级目录分类汇总空间占用。"""

import os

from tools.common import format_size, get_dir_size, normalize_root

# 盘点时优先展示的系统目录（存在即统计，不存在则忽略）
SYSTEM_DIRS = [
    "Users",
    "Windows",
    "Program Files",
    "Program Files (x86)",
    "ProgramData",
]


def _list_top_dirs(root):
    """列出根目录下的所有一级目录，系统目录排前，其余按名称排序。"""
    names = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        names.append(entry.name)
                except (PermissionError, OSError):
                    continue
    except (PermissionError, OSError):
        return []

    def sort_key(name):
        lowered = name.lower()
        for index, known in enumerate(SYSTEM_DIRS):
            if lowered == known.lower():
                return (0, index, lowered)
        return (1, 0, lowered)

    return sorted(names, key=sort_key)


def categorize_folders(root: str = "C:\\", min_size_mb: float = 1, progress=None) -> str:
    """按顶级目录分类汇总磁盘空间占用。

    root：盘符，'C' / 'C:' / 'C:\\\\' 均可。
    min_size_mb：小于该体积的目录不进结果，避免报告里全是几 MB 的噪音。
    progress：可选回调，用于把「正在统计 xxx」推给 Web 端进度条。
    """
    root = normalize_root(root)
    print(f" 正在分类汇总 {root} 下的目录...")

    if not os.path.isdir(root):
        return f" 磁盘 {root} 不可访问。"

    dirs = _list_top_dirs(root)
    if not dirs:
        return f" 无法读取 {root} 的目录列表（权限不足或磁盘未就绪）。"

    results = []
    for name in dirs:
        path = os.path.join(root, name)
        if progress:
            try:
                progress(f"  统计: {path}")
            except Exception:
                pass
        print(f"  统计: {path}")
        size = get_dir_size(path)
        if size >= min_size_mb * 1024 * 1024:
            results.append((path, size))

    if not results:
        return f"{root} 未找到超过 {min_size_mb:g} MB 的目录。"

    results.sort(key=lambda x: x[1], reverse=True)

    lines = [f"磁盘 {root} 根目录分类汇总（按大小排序）:"]
    for path, size in results:
        lines.append(f"  {path}: {format_size(size)}")
    return "\n".join(lines)
