"""单层目录浏览 —— 前端 Treemap 下钻的数据源。

只回答一个问题：**这个目录的直接子项各占多少空间？**

三条设计约束（对应「像 SpaceSniffer 一样快」的目标）：

1. **只构建一层节点**。子目录体积用 measure_dir 迭代累加，但不会把整棵
   目录树保留在内存里 —— 否则浏览 C:\\Windows 会吃掉几百 MB。
2. **有预算**。时间到 / 条目数到就停，返回已统计部分并标记 truncated，
   宁可少算也不要让前端转圈等到超时。
3. **按路径缓存**。同一目录第二次点击是字典命中，耗时 0 ms；扫描前会
   整体清空，避免读到上次的旧数据。

子目录体积用 6 条线程并发统计：这是 IO 密集型任务，Python 在 scandir/stat
期间会释放 GIL，并发能把 SSD 的顺序等待摊掉，首屏扫描通常快 2–3 倍。

散落文件（目录下直接躺着的文件）会被聚合成一个虚拟节点，否则
「子项之和」永远小于父目录本身，Treemap 的面积就不可信。
"""

import ntpath
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from tools.common import SKIP_DIR_NAMES, format_size, measure_dir, normalize_root

# 虚拟节点的名字。前端据此判断「不可下钻」。
FILES_GROUP_NAME = "[散落文件]"
REMAINDER_NAME = "[未统计]"

GB = 1024 ** 3

# 并发统计子目录的线程数。再高对单块磁盘没有收益，反而堆积随机 IO。
MEASURE_WORKERS = 6

# 未统计差额超过 max(64 MB, 总量的 1%) 才补一个 [未统计] 块，
# 否则测量误差也会长出一个莫名其妙的方块。
REMAINDER_MIN_BYTES = 64 * 1024 * 1024
REMAINDER_RATIO = 0.01

MAX_CACHE_ENTRIES = 1500

dir_cache = {}   # path.lower() -> payload（进程内唯一缓存，扫描前整体清空）
_hints = {}      # path.lower() -> bytes（作为父目录子项时测到的体积）
_flights = {}    # path.lower() -> {"event": Event, "payload": dict|None}，用于合并并发请求
_lock = threading.Lock()


# ============================================================
# 路径处理
# ============================================================
def _norm(path):
    """'d' / 'D:' / 'D:/a/../b/' → 'D:\\b'（绝对、无反斜杠冗余）。"""
    text = normalize_root(path)
    text = ntpath.normpath(text)
    if len(text) == 2 and text[1] == ":":
        text += "\\"
    return text


def _is_root(path):
    return len(path) <= 3 and len(path) >= 2 and path[1] == ":"


def _label(path):
    """根目录显示盘符，其余显示最后一段。"""
    if _is_root(path):
        return path
    return ntpath.basename(path.rstrip("\\")) or path


def _parent(path):
    if _is_root(path):
        return None
    return ntpath.dirname(path.rstrip("\\")) or None


# ============================================================
# 缓存
# ============================================================
def _decorate(payload, cached):
    out = dict(payload)
    out["cached"] = cached
    return out


def clear_cache():
    """整盘重扫前调用：尺寸会变，旧缓存必须作废。"""
    with _lock:
        dir_cache.clear()
        _hints.clear()


def cache_info():
    with _lock:
        return {"entries": len(dir_cache), "hints": len(_hints), "flights": len(_flights)}


def invalidate(path):
    """某个目录被删除后调用：清掉它自己、它的整棵子树，以及所有祖先。

    祖先必须一起失效 —— 否则上级 treemap 仍然按删除前的体积显示，
    用户会看到「明明删了 2 GB，图上的父目录一点没变」。
    """
    root = _norm(path)
    key = root.lower()
    prefix = key.rstrip("\\") + "\\"

    with _lock:
        for k in [k for k in dir_cache if k == key or k.startswith(prefix)]:
            dir_cache.pop(k, None)
        for k in [k for k in _hints if k == key or k.startswith(prefix)]:
            _hints.pop(k, None)

        parent = ntpath.dirname(root.rstrip("\\"))
        while parent and len(parent) >= 2 and parent[1] == ":":
            pk = parent.lower()
            dir_cache.pop(pk, None)
            _hints.pop(pk, None)
            nxt = ntpath.dirname(parent)
            if not nxt or nxt == parent or len(parent) <= 3:
                break
            parent = nxt

    return root


def prewarm(paths, timeout=6.0, max_entries=200_000):
    """后台预热：把「最可能被点开的几个目录」先算好。

    只适合在扫描结束后丢进 daemon 线程跑，不要放进请求路径。
    """
    for path in paths or []:
        try:
            browse_dir(path, timeout=timeout, max_entries=max_entries)
        except Exception:
            continue


# ============================================================
# 主体
# ============================================================
def browse_dir(path, timeout=15.0, max_entries=1_000_000,
               use_cache=True, store=None, on_progress=None):
    """返回某个目录的直接子项及体积。

    结构：
        {
          "path": "D:\\DockerWSL", "name": "DockerWSL", "parent": "D:\\",
          "is_root": false, "size": 12.34, "size_str": "12.34 GB",
          "children": [
            {"name","path","size"(GB),"size_str","is_dir","kind","file_count"}
          ],
          "dir_count": 8, "file_count": 3, "item_count": 10,
          "truncated": false, "errors": 0, "scanned_entries": 15320,
          "elapsed_ms": 1840, "cached": false
        }

    kind 取值：dir（可下钻）/ files（散落文件聚合）/ remainder（未统计差额）。

    store：是否把结果写进缓存。默认跟随 use_cache —— 首屏扫描传
    use_cache=False, store=True，既跳过读缓存又为后续下钻铺好路。
    """
    root = _norm(path)
    key = root.lower()
    if store is None:
        store = use_cache

    if not use_cache:
        return _compute(root, timeout, max_entries, on_progress, cache=store)

    with _lock:
        hit = dir_cache.get(key)
        if hit is not None:
            return _decorate(hit, True)
        flight = _flights.get(key)
        owner = flight is None
        if owner:
            flight = {"event": threading.Event(), "payload": None}
            _flights[key] = flight

    if not owner:
        # 已有线程在算同一目录（典型场景：预热线程 + 用户点击），等它即可，
        # 不要再开一份 IO 把磁盘压死。
        flight["event"].wait(timeout + 1.0)
        with _lock:
            hit = dir_cache.get(key)
        if hit is not None:
            return _decorate(hit, True)
        payload = flight.get("payload")
        if payload is not None:
            # 别人刚算完的结果就是我要的，但它不是从缓存读出来的
            return _decorate(payload, False)
        # 对方失败或超时未落库：自己兜底算一次
        return _compute(root, timeout, max_entries, on_progress, cache=store)

    try:
        payload = _compute(root, timeout, max_entries, on_progress, cache=store)
        flight["payload"] = payload
        return _decorate(payload, False)
    finally:
        with _lock:
            _flights.pop(key, None)
        flight["event"].set()


def _compute(root, timeout, max_entries, on_progress, cache=True):
    started = time.monotonic()
    deadline = None if not timeout else started + timeout
    budget = {"entries": 0, "truncated": False}

    children = []
    dirs = []            # [(name, path), ...] 顶层子目录，体积稍后并发统计
    loose_bytes = 0
    loose_files = 0
    errors = 0

    try:
        with os.scandir(root) as entries:
            for entry in entries:
                if deadline is not None and time.monotonic() > deadline:
                    budget["truncated"] = True
                    break
                name = entry.name
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if name in SKIP_DIR_NAMES:
                            continue
                        dirs.append((name, entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        loose_bytes += entry.stat(follow_symlinks=False).st_size
                        loose_files += 1
                except (PermissionError, OSError):
                    errors += 1
                    continue
    except (PermissionError, OSError):
        errors += 1

    sizes = _measure_all(dirs, deadline, max_entries, budget, on_progress)

    total_bytes = 0
    dir_count = 0
    for name, path in dirs:
        size = sizes.get(path, 0)
        # 跳过空目录 / 没扫到的目录 / 小到在图上没有面积的目录。
        # 判据用「四舍五入后的 GB」，保证 item_count 和实际画出来的方块数一致。
        if size <= 0 or round(size / GB, 4) <= 0:
            continue
        with _lock:
            _hints[path.lower()] = size
        children.append(_child(name, path, size, True))
        dir_count += 1
        total_bytes += size

    if loose_files and round(loose_bytes / GB, 4) > 0:
        children.append({
            "name": f"{FILES_GROUP_NAME} {loose_files} 个",
            "path": None,
            "size": round(loose_bytes / GB, 4),
            "size_str": format_size(loose_bytes),
            "is_dir": False,
            "kind": "files",
            "file_count": loose_files,
        })
        total_bytes += loose_bytes

    # 让「子项之和」尽量等于父目录：权限失败、跳过的系统目录、
    # 以及被 truncate 掉的兄弟目录，都收敛进一个 [未统计] 节点。
    expected = _expected_bytes(root)
    gap = expected - total_bytes
    if gap > 0 and gap > max(REMAINDER_MIN_BYTES, expected * REMAINDER_RATIO):
        children.append({
            "name": REMAINDER_NAME,
            "path": None,
            "size": round(gap / GB, 4),
            "size_str": format_size(gap),
            "is_dir": False,
            "kind": "remainder",
            "file_count": 0,
        })
        total_bytes = expected

    children.sort(key=lambda c: c["size"], reverse=True)

    payload = {
        "path": root,
        "name": _label(root),
        "parent": _parent(root),
        "is_root": _is_root(root),
        "size": round(total_bytes / GB, 4),
        "size_str": format_size(total_bytes),
        "children": children,
        "dir_count": dir_count,
        "file_count": loose_files,
        "item_count": len(children),
        "truncated": bool(budget["truncated"]),
        "errors": errors,
        "scanned_entries": budget["entries"],
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "cached": False,
    }

    # 截断的结果也缓存：同样预算重跑一次仍然是同样的截断，
    # 缓存下来至少能省掉一次十几秒的等待。truncated 标记会让前端如实提示。
    if cache:
        _store(root.lower(), payload)

    return payload


def _measure_all(dirs, deadline, max_entries, budget, on_progress):
    """并发统计一批目录的体积，返回 {path: bytes}。

    共享同一个 deadline / max_entries / budget，所以整体仍然受预算约束：
    超时后未开始的任务会立刻返回 0，已开始的会在下一个检查点停下。
    """
    if not dirs:
        return {}

    results = {}
    workers = min(MEASURE_WORKERS, len(dirs))
    if workers <= 1:
        for name, path in dirs:
            _emit(on_progress, f"  统计: {path}")
            try:
                results[path] = measure_dir(path, deadline, max_entries, budget)[0]
            except (PermissionError, OSError):
                results[path] = 0
        return results

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="browse") as pool:
        futures = {pool.submit(measure_dir, path, deadline, max_entries, budget): path
                   for name, path in dirs}
        for future in as_completed(futures):
            path = futures[future]
            try:
                results[path] = future.result()[0]
            except (PermissionError, OSError):
                results[path] = 0
            except Exception:
                results[path] = 0
            _emit(on_progress, f"  统计: {path}")

    return results


def _child(name, path, size, is_dir):
    return {
        "name": name,
        "path": path if is_dir else None,
        "size": round(size / GB, 4),
        "size_str": format_size(size),
        "is_dir": is_dir,
        "kind": "dir" if is_dir else "files",
        "file_count": 0,
    }


def _expected_bytes(root):
    """该目录「应有的体积」：父目录测过的值优先，根目录用磁盘已用空间。"""
    with _lock:
        hint = _hints.get(root.lower())
    if hint:
        return hint
    if _is_root(root):
        try:
            return shutil.disk_usage(root).used
        except OSError:
            return 0
    return 0


def _store(key, payload):
    with _lock:
        if len(dir_cache) >= MAX_CACHE_ENTRIES:
            # 简单 FIFO 淘汰：dict 保持插入序，砍掉最早的一批
            for stale in list(dir_cache)[: max(1, MAX_CACHE_ENTRIES // 10)]:
                dir_cache.pop(stale, None)
        dir_cache[key] = payload


def _emit(progress, message):
    if not progress:
        return
    try:
        progress(message)
    except Exception:
        pass


if __name__ == "__main__":  # 手工验证：python -m tools.browse_dir D:\
    import sys
    import json

    target = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SystemDrive", "C:") + "\\"
    data = browse_dir(target, timeout=60, use_cache=False)
    data["children"] = data["children"][:15]
    print(json.dumps(data, ensure_ascii=False, indent=2))
