"""删除清理目标目录 —— 前端「删除」按钮的执行层。

一次删除要同时给出三个答案：删了什么、释放了多少、有没有删干净。
所以这里不调 shutil.rmtree（它不报数量、失败项也说不清），而是自己走一遍
后序遍历，边删边累加真实文件大小。

安全边界（任何一条不满足就拒绝，且不做任何尝试）：

1. 必须是绝对本地路径，不能是盘符根，不能是系统保护目录；
2. 风险等级必须落在 safe / confirm（复用 classify_cleanup 的规则）；
3. 调用方必须传入「本次扫描给出的建议路径集合」，路径必须在其中 ——
   这条最硬，等价于「只能删扫描器自己提议过的目录」，前端就算被改
   也构造不出一个任意路径。

删除用显式栈做后序遍历，不用递归：目录深度不可控（node_modules 能到
30 层以上），递归会在深树上抛 RecursionError，而那时已经删了一半。

符号链接与目录联接只删链接本身，绝不顺着它删到盘外 —— 否则一个指向
D:\\ 的联接就能把整块盘端掉。
"""

import ntpath
import os
import re
import stat
import time

from tools.classify_cleanup import classify_path
from tools.common import format_size, normalize_root

GB = 1024 ** 3

FILE_ATTRIBUTE_REPARSE_POINT = 0x400

# 风险等级里允许删除的两档
DELETABLE_LEVELS = ("safe", "confirm")

# 兜底黑名单：即使 classify_cleanup 的规则将来被改动，这几个也永远不动
PROTECTED_PATHS = {
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata",
    "c:\\users",
    "c:\\system volume information",
    "c:\\$recycle.bin",
}

# 错误明细最多回传这么多条，避免一次删除产生几千行 JSON
MAX_ERRORS = 20

# 单次删除的时间上限。到点就停，返回已删部分并标 partial，
# 剩下的留给用户重试（缓存目录删一半不会造成任何损坏）。
DEFAULT_TIMEOUT = 180.0


# ============================================================
# 路径与安全检查
# ============================================================
def _norm(path):
    text = normalize_root(path)
    text = ntpath.normpath(text)
    if len(text) == 2 and text[1] == ":":
        text += "\\"
    return text


def _is_root(path):
    return len(path) <= 3 and len(path) >= 2 and path[1] == ":"


def _is_reparse(entry_stat):
    return bool(getattr(entry_stat, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def check_deletable(path, allowed_paths=None):
    """只做检查，不动文件。返回 (ok, code, message)。

    code 取值：ok / bad_path / root / protected / risk / not_allowed /
               missing / link
    """
    text = str(path or "").strip().strip('"').strip("'")
    if not text:
        return False, "bad_path", "缺少路径"

    path = _norm(text)
    if not re.match(r"^[A-Za-z]:\\", path):
        return False, "bad_path", f"只允许本地磁盘上的绝对路径：{path}"
    if _is_root(path):
        return False, "root", "不允许删除整个磁盘"
    if path.lower().rstrip("\\") in PROTECTED_PATHS:
        return False, "protected", f"{path} 是系统保护目录，不允许删除"

    level, desc = classify_path(path)
    if level not in DELETABLE_LEVELS:
        return False, "risk", f"风险等级为「{desc}」，不允许自动删除"

    if allowed_paths is not None:
        lowered = path.lower().rstrip("\\")
        if lowered not in allowed_paths:
            return False, "not_allowed", "该路径不在本次扫描的清理建议里，拒绝删除"

    if not os.path.lexists(path):
        return False, "missing", "目录已不存在（可能已被删除或移动）"

    try:
        if os.path.islink(path) or _is_reparse(os.lstat(path)):
            return False, "link", "该路径是符号链接或目录联接，为安全起见不删除"
    except OSError as e:
        return False, "missing", f"无法读取路径属性：{e}"

    return True, "ok", f"可删除（{desc}）"


# ============================================================
# 删除
# ============================================================
def _note(errors, message):
    if len(errors) < MAX_ERRORS:
        errors.append(message)


def _unlink_file(path, stats, errors):
    """删一个文件，遇到只读属性清掉后重试一次。"""
    try:
        size = os.stat(path, follow_symlinks=False).st_size
        os.unlink(path)
        stats["files"] += 1
        stats["bytes"] += size
        return True
    except OSError as first:
        try:
            os.chmod(path, stat.S_IWRITE)
            size = os.stat(path, follow_symlinks=False).st_size
            os.unlink(path)
            stats["files"] += 1
            stats["bytes"] += size
            return True
        except OSError as second:
            _note(errors, f"{path} · {second.strerror or second}")
            return False


def _rmdir(path, errors):
    try:
        os.rmdir(path)
        return True
    except OSError as first:
        try:
            os.chmod(path, stat.S_IWRITE)
            os.rmdir(path)
            return True
        except OSError as second:
            _note(errors, f"{path} · {second.strerror or second}")
            return False


def _remove_link(path, stats, errors):
    """符号链接 / 目录联接：只拆链接，不动目标。"""
    for func in (os.rmdir, os.unlink):
        try:
            func(path)
            stats["links"] += 1
            return True
        except OSError:
            continue
    _note(errors, f"{path} · 无法移除链接")
    return False


def _purge(root, stats, errors, deadline):
    """后序遍历删除整棵子树。返回 (完整删除, 是否超时)。"""
    stack = [(root, False)]
    while stack:
        path, expanded = stack.pop()

        if expanded:
            if _rmdir(path, errors):
                stats["dirs"] += 1
            continue

        if deadline is not None and time.monotonic() > deadline:
            return False, True

        try:
            with os.scandir(path) as iterator:
                entries = list(iterator)
        except OSError as e:
            # 读不出内容也还是试着把目录本身删掉（可能只是空目录权限问题）
            _note(errors, f"{path} · {e.strerror or e}")
            stack.append((path, True))
            continue

        stack.append((path, True))
        for entry in entries:
            try:
                entry_stat = entry.stat(follow_symlinks=False)
            except OSError:
                entry_stat = None

            if entry_stat is not None and _is_reparse(entry_stat):
                # 链接只拆链接本身，绝不顺着它删到盘外
                _remove_link(entry.path, stats, errors)
            elif entry.is_dir(follow_symlinks=False):
                stack.append((entry.path, False))
            else:
                _unlink_file(entry.path, stats, errors)

    return True, False


def delete_path(path, timeout=DEFAULT_TIMEOUT):
    """删除一个目录（或文件），返回结构化结果。不抛异常。

    返回：
        {
          "ok": True/False,          # 目标是否已彻底消失
          "path", "name",
          "freed_bytes": int,        # 真正删掉的文件字节数
          "freed_gb": float, "freed_str": "1.23 GB",
          "files", "dirs", "links", "items",
          "partial": bool,           # 有失败项或超时
          "timed_out": bool,
          "still_exists": bool,
          "errors": [最多 20 条], "error_count": int,
          "elapsed_ms": int
        }
    """
    root = _norm(path)
    started = time.monotonic()
    deadline = started + timeout if timeout else None

    stats = {"files": 0, "dirs": 0, "links": 0, "bytes": 0}
    errors = []
    timed_out = False

    try:
        info = os.lstat(root)
    except OSError as e:
        return {
            "ok": False, "path": root, "name": ntpath.basename(root.rstrip("\\")),
            "freed_bytes": 0, "freed_gb": 0.0, "freed_str": "0 B",
            "files": 0, "dirs": 0, "links": 0, "items": 0,
            "partial": False, "timed_out": False, "still_exists": False,
            "errors": [f"{root} · {e.strerror or e}"], "error_count": 1,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }

    if _is_reparse(info):
        _remove_link(root, stats, errors)
    elif stat.S_ISDIR(info.st_mode):
        _, timed_out = _purge(root, stats, errors, deadline)
    else:
        _unlink_file(root, stats, errors)
    still_exists = os.path.lexists(root)
    partial = timed_out or still_exists

    return {
        "ok": not still_exists,
        "path": root,
        "name": ntpath.basename(root.rstrip("\\")) or root,
        "freed_bytes": stats["bytes"],
        "freed_gb": round(stats["bytes"] / GB, 4),
        "freed_str": format_size(stats["bytes"]),
        "files": stats["files"],
        "dirs": stats["dirs"],
        "links": stats["links"],
        "items": stats["files"] + stats["dirs"] + stats["links"],
        "partial": partial,
        "timed_out": timed_out,
        "still_exists": still_exists,
        "errors": errors,
        "error_count": len(errors),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


if __name__ == "__main__":  # 手工验证：python -m tools.delete_dir "D:\some\cache"
    import json
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else ""
    ok, code, message = check_deletable(target)
    print(json.dumps({"check": ok, "code": code, "message": message},
                     ensure_ascii=False, indent=2))
    if ok and "--force" in sys.argv:
        print(json.dumps(delete_path(target), ensure_ascii=False, indent=2))
