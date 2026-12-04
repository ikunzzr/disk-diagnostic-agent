"""工具层公共函数：盘符归一化、目录体积统计、大小格式化。

三个扫描工具（categorize_folders / scan_targets / find_top_folders）原本各自
复制了一份 get_dir_size 与 format_size，这里统一收口，避免实现漂移。
"""

import os
import time

# Windows 上必然拒绝访问的目录名，递归时直接跳过，省掉大量异常开销。
# 注意不要跳过 $Recycle.Bin —— 它是常见的空间大户，报告需要如实统计。
SKIP_DIR_NAMES = {"System Volume Information", "Config.Msi"}


def normalize_root(value=None, default=None):
    """把 'd' / 'D:' / 'D:/' / 'D:\\\\' 统一成 'D:\\\\'；空值回落到系统盘。

    非盘符输入（如已经带子路径的 'C:\\\\Users'）原样保留，只统一盘符大小写。
    """
    if value is None or str(value).strip() == "":
        value = default or os.environ.get("SystemDrive", "C:")
    text = str(value).strip().strip('"').strip("'")
    if not text:
        text = default or os.environ.get("SystemDrive", "C:")
    if len(text) == 1 and text.isalpha():
        return text.upper() + ":\\"
    if len(text) >= 2 and text[1] == ":" and text[0].isalpha():
        return text[0].upper() + ":" + (text[2:].replace("/", "\\") or "\\")
    return text


def drive_of(path):
    """返回路径所在盘符，如 'C:'；无法判断时返回空串。"""
    text = str(path or "").strip()
    if len(text) >= 2 and text[1] == ":" and text[0].isalpha():
        return text[0].upper() + ":"
    drive, _ = os.path.splitdrive(text)
    return drive.upper() if drive else ""


def is_on_drive(path, drive):
    """判断路径是否位于指定盘符（不区分大小写）。"""
    return bool(drive) and drive_of(path).lower() == str(drive).lower()


def get_dir_size(path, max_depth=None, _skip_names=None):
    """递归计算目录大小。

    max_depth=None 表示不限深度；1 表示只算本级文件 + 下一级目录内的文件。
    权限异常一律静默跳过 —— Windows 下受保护目录必然抛异常，中断没有意义。
    """
    skip = SKIP_DIR_NAMES if _skip_names is None else _skip_names
    total = 0
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                    elif entry.is_dir(follow_symlinks=False):
                        if skip and entry.name in skip:
                            continue
                        if max_depth is None:
                            total += get_dir_size(entry.path, None, skip)
                        elif max_depth > 0:
                            total += get_dir_size(entry.path, max_depth - 1, skip)
                except (PermissionError, OSError):
                    continue
    except (PermissionError, OSError):
        pass
    return total


def format_size(size_bytes):
    """字节转可读体积。统一用 GB / MB 两种单位，便于下游文本解析。"""
    mb = size_bytes / 1024 / 1024
    gb = mb / 1024
    if gb >= 1:
        return f"{gb:.2f} GB"
    return f"{mb:.1f} MB"


def measure_dir(path, deadline=None, max_entries=None, budget=None):
    """迭代式统计目录体积（字节），可按时间 / 条目数提前中断。

    与 get_dir_size 的区别：

    - 用显式栈而不是递归 —— Windows 下几万层的深目录会撞 Python 递归上限，
      而且函数调用 + 异常捕获的开销比循环大；
    - 支持 deadline（time.monotonic 绝对值）与条目数上限，超限后返回
      已经统计到的字节数，并把 budget["truncated"] 置为 True。

    budget 是跨多次调用共享的可变 dict：{"entries": int, "truncated": bool}，
    这样浏览一个大目录时，多个子目录共用同一份配额。
    返回 (bytes, truncated)。
    """
    state = budget if budget is not None else {"entries": 0, "truncated": False}
    state.setdefault("entries", 0)
    state.setdefault("truncated", False)

    total = 0
    stack = [path]
    while stack:
        if state["truncated"]:
            break
        if deadline is not None and time.monotonic() > deadline:
            state["truncated"] = True
            break

        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    state["entries"] += 1
                    if max_entries is not None and state["entries"] > max_entries:
                        state["truncated"] = True
                        break
                    # 每 256 个条目查一次表，避免每条都调 monotonic()
                    if (deadline is not None and state["entries"] % 256 == 0
                            and time.monotonic() > deadline):
                        state["truncated"] = True
                        break
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name in SKIP_DIR_NAMES:
                                continue
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except (PermissionError, OSError):
                        continue
        except (PermissionError, OSError):
            continue

    return total, state["truncated"]
