"""找出指定目录下体积最大的若干子目录（供报告页的目录构成图使用）。"""

import os

from tools.common import format_size, get_dir_size, normalize_root


def find_top_folders(root: str = "C:\\", max_depth: int = 2, top_n: int = 15,
                     progress=None) -> list:
    """返回 [{path, size(GB), size_str}, ...]，按体积降序。

    max_depth 限制递归深度，避免 C:\\Users 这类大目录把扫描拖到几分钟。
    """
    root = normalize_root(root)
    print(f" 正在扫描 {root} 下的子目录（深度 {max_depth}）...")

    if not os.path.isdir(root):
        return []

    results = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if progress:
                        try:
                            progress(f"  统计: {entry.path}")
                        except Exception:
                            pass
                    size = get_dir_size(entry.path, max_depth - 1)
                    if size > 0:
                        results.append({
                            "path": entry.path,
                            "size": size / 1024 / 1024 / 1024,
                            "size_str": format_size(size),
                        })
                except (PermissionError, OSError):
                    continue
    except (PermissionError, OSError):
        pass

    results.sort(key=lambda x: x["size"], reverse=True)
    return results[:top_n]
