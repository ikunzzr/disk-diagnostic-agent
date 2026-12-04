import sys

from llm_client import HelloAgentsLLM
from tool_executor import ToolExecutor
from react_agent import ReActAgent

from tools.common import drive_of, normalize_root
from tools.disk_overview import disk_overview
from tools.categorize_folders import categorize_folders
from tools.scan_targets import scan_targets
from tools.analyze_file import analyze_file
from tools.classify_cleanup import classify_cleanup


def scan_targets_tool(path=None):
    """工具适配层：模型可能传 'C:\\'，也可能传 'D:\\\\some\\dir'，统一收敛到盘符。"""
    if not path:
        return scan_targets()
    drive = drive_of(normalize_root(path))
    return scan_targets(drive + "\\" if drive else None)


def main():
    # 可选：python main.py D:   指定体检哪块盘，默认系统盘
    root = normalize_root(sys.argv[1] if len(sys.argv) > 1 else None)

    llm = HelloAgentsLLM()
    executor = ToolExecutor()

    executor.registerTool(
        "DiskOverview",
        "获取磁盘总体情况：总容量、已用、剩余、使用率。输入是盘符，如 C:\\",
        disk_overview
    )
    executor.registerTool(
        "CategorizeFolders",
        "按磁盘根目录下的顶级目录（Users、Windows、Program Files 等）分类汇总磁盘空间占用。输入是盘符，如 C:\\",
        categorize_folders
    )
    executor.registerTool(
        "ScanTargets",
        "扫描该盘上已知的清理目标目录（临时文件、缓存、回收站等），返回大目录列表。输入是盘符，如 C:\\",
        scan_targets_tool
    )
    executor.registerTool(
        "AnalyzeFile",
        "分析文件或文件夹是什么、有什么用。输入是路径。",
        analyze_file
    )
    executor.registerTool(
        "ClassifyCleanup",
        "对给定的路径列表进行分类：安全清理/需确认/不能动。输入是换行或逗号分隔的路径列表。",
        classify_cleanup
    )

    agent = ReActAgent(llm, executor, max_steps=15)

    print(f"\n 本次体检目标：{root}")
    question = input("\n请输入你的问题（直接回车使用默认任务）：\n> ").strip()
    if not question:
        question = f"帮我做一次 {root} 磁盘体检，生成一份完整的磁盘清理报告。"

    result = agent.run(question)
    print("\n" + "=" * 60)
    print("最终报告:")
    print("=" * 60)
    print(result)


if __name__ == "__main__":
    main()
