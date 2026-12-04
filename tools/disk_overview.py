"""获取磁盘总体情况：总容量、已用、剩余、使用率。"""

import shutil

from tools.common import normalize_root


def disk_overview(path: str = "C:\\") -> str:
    """获取磁盘总体情况。

    输入是盘符，'C' / 'C:' / 'C:\\\\' 均可。
    """
    path = normalize_root(path)
    print(f"正在获取 {path} 磁盘概览...")
    try:
        total, used, free = shutil.disk_usage(path)
        total_gb = total / 1024 / 1024 / 1024
        used_gb = used / 1024 / 1024 / 1024
        free_gb = free / 1024 / 1024 / 1024
        used_percent = used / total * 100
        free_percent = free / total * 100

        return (
            f"磁盘 {path} 总体情况:\n"
            f"  总容量: {total_gb:.1f} GB\n"
            f"  已使用: {used_gb:.1f} GB\n"
            f"  剩余:   {free_gb:.1f} GB\n"
            f"  使用率: {used_percent:.1f}%\n"
            f"  剩余率: {free_percent:.1f}%\n"
        )
    except Exception as e:
        return f"❌ 获取磁盘概览失败: {e}"
