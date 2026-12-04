"""枚举本机磁盘，供前端下拉框选择扫描目标。"""

import ctypes
import os
import shutil
import string

from tools.common import normalize_root

# GetDriveTypeW 返回值
DRIVE_TYPES = {
    0: "unknown",
    1: "invalid",
    2: "removable",
    3: "fixed",
    4: "network",
    5: "cdrom",
    6: "ramdisk",
}

TYPE_LABELS = {
    "fixed": "本地",
    "removable": "可移动",
    "network": "网络",
    "cdrom": "光驱",
    "ramdisk": "内存",
    "unknown": "未知",
}


def _kernel32():
    """非 Windows 平台没有 windll，返回 None 让调用方走回退逻辑。"""
    try:
        return ctypes.windll.kernel32
    except AttributeError:
        return None


def _drive_letters():
    """优先用 GetLogicalDrives 取位掩码，比逐个探测 26 个盘符快且不会因断连的网络盘卡住。"""
    k32 = _kernel32()
    if k32 is not None:
        try:
            mask = int(k32.GetLogicalDrives())
            if mask:
                return [string.ascii_uppercase[i] for i in range(26) if mask & (1 << i)]
        except Exception:
            pass
    return [c for c in string.ascii_uppercase if os.path.exists(c + ":\\")]


def _drive_type(letter):
    k32 = _kernel32()
    if k32 is None:
        return "unknown"
    try:
        return DRIVE_TYPES.get(int(k32.GetDriveTypeW(f"{letter}:\\")), "unknown")
    except Exception:
        return "unknown"


def _volume_info(root):
    """返回 (卷标, 文件系统)。失败时返回空串，不影响主流程。"""
    k32 = _kernel32()
    if k32 is None:
        return "", ""
    try:
        label = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        ok = k32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), label, 261, None, None, None, fs, 261
        )
        if ok:
            return label.value.strip(), fs.value.strip()
    except Exception:
        pass
    return "", ""


def _system_letter():
    drive = os.environ.get("SystemDrive", "C:")
    return drive.strip().rstrip("\\").upper()[:2] or "C:"


def _gb(value):
    return round(value / 1024 / 1024 / 1024, 1)


def list_drives(include_network=True):
    """返回可直接 JSON 化的磁盘列表，按「系统盘优先、盘符升序」排序。

    每项字段：letter / root / label / filesystem / type / type_label
              / total / used / free / used_percent / is_system
    """
    system = _system_letter()
    drives = []

    for letter in _drive_letters():
        root = f"{letter}:\\"
        dtype = _drive_type(letter)
        if dtype == "invalid":
            continue
        if not include_network and dtype == "network":
            continue

        try:
            total, used, free = shutil.disk_usage(root)
        except (PermissionError, OSError):
            # 空光驱、断连的网络盘、无权限的卷：直接不展示
            continue
        if total <= 0:
            continue

        label, filesystem = _volume_info(root)
        drives.append({
            "letter": letter,
            "root": normalize_root(root),
            "label": label,
            "filesystem": filesystem,
            "type": dtype,
            "type_label": TYPE_LABELS.get(dtype, "未知"),
            "total": _gb(total),
            "used": _gb(used),
            "free": _gb(free),
            "used_percent": round(used / total * 100, 1),
            "is_system": f"{letter}:" == system,
        })

    drives.sort(key=lambda d: (not d["is_system"], d["letter"]))
    return drives


if __name__ == "__main__":
    for item in list_drives():
        print(item)
