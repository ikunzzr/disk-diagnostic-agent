import ntpath
import os
import re
import sys
import threading

from flask import Flask, jsonify, render_template, request

from llm_client import HelloAgentsLLM
from tool_executor import ToolExecutor
from react_agent import ReActAgent

from tools.common import drive_of, normalize_root
from tools.list_drives import list_drives
from tools.disk_overview import disk_overview
from tools.categorize_folders import categorize_folders
from tools.scan_targets import scan_targets
from tools.analyze_file import analyze_file
from tools.classify_cleanup import classify_cleanup
from tools.browse_dir import browse_dir, clear_cache as clear_browse_cache, prewarm

# ==========================================
# 核心修改点 1：动态获取模板路径，兼容打包后的环境
# ==========================================
if getattr(sys, 'frozen', False):
    # 如果是 PyInstaller 打包后的环境
    template_folder = os.path.join(sys._MEIPASS, 'templates')
    app = Flask(__name__, template_folder=template_folder)
else:
    # 本地开发环境
    app = Flask(__name__)

MAX_PROGRESS_LINES = 400

BROWSE_TIMEOUT = 15.0
BROWSE_MAX_ENTRIES = 1_000_000
PREWARM_TOP_N = 3
PREWARM_TIMEOUT = BROWSE_TIMEOUT

scan_state = {
    "running": False,
    "drive": None,
    "progress": [],
    "result": None,
    "error": None,
}


def scan_targets_tool(path=None):
    """工具适配层：模型可能传 'C:\\'，也可能传 'D:\\\\some\\dir'，统一收敛到盘符。"""
    if not path:
        return scan_targets()
    drive = drive_of(normalize_root(path))
    return scan_targets(drive + "\\" if drive else None)


def create_agent():
    """构造 Agent。LLM 客户端允许失败：Web 报告只走 run_structured()，不需要模型。"""
    try:
        llm = HelloAgentsLLM()
    except Exception as e:
        print(f"LLM 客户端初始化失败（不影响 Web 报告）：{e}")
        llm = None

    executor = ToolExecutor()
    executor.registerTool("DiskOverview", "获取磁盘总体情况。输入是盘符，如 C:\\", disk_overview)
    executor.registerTool("CategorizeFolders", "按顶级目录分类汇总。输入是盘符，如 C:\\", categorize_folders)
    executor.registerTool("ScanTargets", "扫描清理目标目录。输入是盘符，如 C:\\，可留空。", scan_targets_tool)
    executor.registerTool("AnalyzeFile", "分析文件用途。输入是路径。", analyze_file)
    executor.registerTool("ClassifyCleanup", "分类清理建议。输入是换行分隔的路径。", classify_cleanup)

    return ReActAgent(llm, executor, max_steps=15)


def run_scan(root):
    """后台线程：扫描指定磁盘，进度实时写入 scan_state。"""
    scan_state["running"] = True
    scan_state["drive"] = drive_of(root)
    scan_state["progress"] = []
    scan_state["result"] = None
    scan_state["error"] = None

    # 目录体积会变，上一次的浏览缓存必须整体作废，否则下钻会读到旧尺寸
    clear_browse_cache()

    def add_progress(message):
        lines = scan_state["progress"]
        lines.append(message)
        if len(lines) > MAX_PROGRESS_LINES:
            del lines[: len(lines) - MAX_PROGRESS_LINES]

    try:
        agent = create_agent()
        result = agent.run_structured(root, on_progress=add_progress)
        add_progress(f" 扫描完成 · {result.get('drive', root)}")
        scan_state["result"] = result
        threading.Thread(target=_prewarm_browse, args=(result,), daemon=True).start()
    except Exception as e:
        scan_state["error"] = str(e)
        add_progress(f"❌ 扫描失败: {e}")
    finally:
        scan_state["running"] = False


def _prewarm_browse(result):
    """把目录构成里最大的几个子目录预先算好（用户最可能先点它们）。"""
    try:
        children = (result.get("composition") or {}).get("children") or []
        dirs = [c for c in children if c.get("is_dir") and c.get("path")]
        dirs.sort(key=lambda c: c.get("size") or 0, reverse=True)
        prewarm([c["path"] for c in dirs[:PREWARM_TOP_N]],
                timeout=PREWARM_TIMEOUT, max_entries=BROWSE_MAX_ENTRIES)
    except Exception:
        pass


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/drives", methods=["GET"])
def api_drives():
    """返回本机可用磁盘列表，供前端下拉框使用。"""
    try:
        drives = list_drives()
    except Exception as e:
        return jsonify({"drives": [], "error": str(e)}), 500

    if not drives:
        return jsonify({"drives": [], "error": "未检测到可扫描的磁盘"}), 200
    return jsonify({"drives": drives})


@app.route("/api/scan", methods=["POST"])
def api_scan():
    global scan_state
    if scan_state["running"]:
        return jsonify({"status": "already_running", "drive": scan_state["drive"]})

    payload = request.get_json(silent=True) or {}
    raw_drive = payload.get("drive") or request.args.get("drive") or ""
    root = normalize_root(str(raw_drive).strip() or None)

    if len(root) < 2 or root[1] != ":" or not os.path.isdir(root):
        return jsonify({
            "status": "invalid_drive",
            "drive": str(raw_drive),
            "error": f"磁盘 {root} 不可访问",
        }), 400

    thread = threading.Thread(target=run_scan, args=(root,), daemon=True)
    thread.start()
    return jsonify({"status": "started", "drive": drive_of(root)})


def _resolve_browse_path(raw):
    """把前端传来的路径收敛成规范绝对路径，并做两道校验。"""
    text = str(raw or "").strip().strip('"').strip("'")
    if not text:
        return None, ({"error": "缺少 path 参数"}, 400)

    path = ntpath.normpath(normalize_root(text))
    if len(path) == 2 and path[1] == ":":
        path += "\\"

    if not re.match(r"^[A-Za-z]:\\", path):
        return None, ({"error": f"只允许浏览本地磁盘目录：{path}", "path": path}, 400)

    letter = path[0].upper() + ":"
    allowed = (scan_state.get("drive") or "").upper()
    if allowed and letter != allowed:
        return None, ({
            "error": f"路径不在本次扫描的 {allowed} 盘内",
            "path": path,
            "drive": allowed,
        }, 403)

    return path, None


@app.route("/api/browse", methods=["POST"])
def api_browse():
    """按需返回某个目录的直接子项（Treemap 下钻数据源）。"""
    payload = request.get_json(silent=True) or {}
    path, error = _resolve_browse_path(payload.get("path"))
    if error:
        body, code = error
        return jsonify(body), code

    if not os.path.isdir(path):
        return jsonify({"error": f"目录不存在或不可访问：{path}", "path": path}), 404

    try:
        data = browse_dir(
            path,
            timeout=BROWSE_TIMEOUT,
            max_entries=BROWSE_MAX_ENTRIES,
            use_cache=payload.get("refresh") is not True,
        )
    except Exception as e:
        return jsonify({"error": f"读取目录失败：{e}", "path": path}), 500

    return jsonify(data)


@app.route("/api/status", methods=["GET"])
def api_status():
    global scan_state
    return jsonify({
        "running": scan_state["running"],
        "drive": scan_state["drive"],
        "progress": scan_state["progress"],
        "result": scan_state["result"],
        "error": scan_state["error"],
    })


# ==========================================
# 核心修改点 2：剥离本地开发启动代码
# ==========================================
# 如果直接运行此文件，还是可以像以前一样在浏览器调试
# 如果打包，则不会执行到这里，而是交由 desktop_app.py 接管
if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)