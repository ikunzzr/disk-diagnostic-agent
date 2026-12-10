import os
import re
import json
from datetime import datetime

from llm_client import HelloAgentsLLM
from tool_executor import ToolExecutor


# run_structured 里根目录那一层扫描的预算。
# 首屏统计是「全盘一次」的量级，必须给足时间；点开子目录走的是 /api/browse 的短预算。
SCAN_BROWSE_TIMEOUT = 600.0
SCAN_MAX_ENTRIES = 8_000_000


REACT_PROMPT_TEMPLATE = """
请注意，你是一个专业的磁盘清理助手。

可用工具如下:
{tools}

请严格按照以下 JSON 格式回应，不要输出任何其他内容：

{{"thought": "你的思考过程", "action": "工具名", "input": "工具输入"}}

示例1（获取磁盘概览）：
{{"thought": "我需要先获取磁盘总体情况", "action": "DiskOverview", "input": "C:\\\\"}}

示例2（无参数工具）：
{{"thought": "我需要扫描清理目标目录", "action": "ScanTargets", "input": ""}}

示例3（多行输入，用 \\n 分隔）：
{{"thought": "对扫描结果进行分类", "action": "ClassifyCleanup", "input": "C:\\\\path1\\nC:\\\\path2\\nC:\\\\path3"}}

示例4（最终报告）：
{{"thought": "我已经收集到足够信息", "action": "Finish", "input": "磁盘体检报告：\\n总容量 200GB\\n建议清理 Temp 目录"}}

重要规则：
1. 必须输出合法 JSON，不要加任何 markdown 标记（如 ```json）
2. input 字段中，多行内容用 \\n 分隔
3. Windows 路径中的反斜杠要写成 \\\\
4. 每次只调用一个工具
5. 当需要输出最终报告时，action 用 "Finish"，input 是报告内容
6. 在 input 字段中，所有反斜杠 \\ 必须写成 \\\\，包括路径和普通文本中的反斜杠

任务清单（请按顺序完成，不要重复调用同一个工具）：
1. 调用 DiskOverview 获取磁盘概览
2. 调用 CategorizeFolders 分类汇总
3. 调用 ScanTargets 扫描清理目标
4. 对 ScanTargets 返回的所有大目录，一次性调用 ClassifyCleanup 分类
5. 调用 Finish 输出最终报告

注意：
- 每个工具最多调用 1-2 次，不要反复调用同一个工具
- 如果某个工具已经返回了结果，直接进入下一步
- 不要重复分析同一个路径
- 不要重复调用 ClassifyCleanup

现在，请开始解决以下问题:
Question: {question}
History: {history}
"""


class ReActAgent:
    def __init__(self, llm_client: HelloAgentsLLM = None, tool_executor: ToolExecutor = None,
                 max_steps: int = 15):
        # llm_client 允许为 None：run_structured() 不调用模型，
        # 这样 Web 端在没配置 API Key 的环境里也能出报告。
        self.llm_client = llm_client
        self.tool_executor = tool_executor
        self.max_steps = max_steps
        self.history = []
        self.consecutive_failures = 0

    # ============================================================
    # 命令行模式：完整 ReAct 循环
    # ============================================================
    def run(self, question: str):
        if self.tool_executor is None:
            print(" 未注册任何工具，无法执行 ReAct 循环。")
            return None
        if self.llm_client is None:
            print(" 未配置 LLM 客户端，无法执行 ReAct 循环（可改用 run_structured）。")
            return None

        self.history = []
        self.consecutive_failures = 0
        current_step = 0

        while current_step < self.max_steps:
            current_step += 1
            print(f"\n{'='*60}")
            print(f"--- 第 {current_step} 步 ---")
            print(f"{'='*60}")

            tools_desc = self.tool_executor.getAvailableTools()
            history_str = "\n".join(self.history) if self.history else "无"
            prompt = REACT_PROMPT_TEMPLATE.format(
                tools=tools_desc,
                question=question,
                history=history_str
            )

            messages = [{"role": "user", "content": prompt}]
            response_text = self.llm_client.think(messages=messages)

            if not response_text:
                print(" 错误:LLM 未能返回有效响应。")
                break

            parsed = self._parse_json_response(response_text)
            if not parsed:
                self.consecutive_failures += 1
                print(f" JSON 解析失败（连续失败 {self.consecutive_failures} 次）")
                print(f"原始响应: {response_text[:200]}...")

                if self.consecutive_failures >= 3:
                    print(" 连续 3 次解析失败，强制终止。")
                    break

                self.history.append(f"响应: {response_text[:200]}")
                self.history.append(
                    "Observation: JSON 格式错误。请只输出合法 JSON，"
                    '格式为 {"thought": "...", "action": "...", "input": "..."}。'
                    "注意：input 中的所有反斜杠必须写成 \\\\。"
                )
                continue

            self.consecutive_failures = 0
            thought = parsed.get("thought", "")
            action = parsed.get("action", "")
            tool_input = parsed.get("input", "")

            if thought:
                print(f"\n 思考: {thought}")

            if action == "Finish":
                tool_input = tool_input.replace("\\n", "\n")
                print(f"\n 最终报告:\n{tool_input}")
                return tool_input

            print(f"\n 行动: {action}[{tool_input[:100]}{'...' if len(tool_input) > 100 else ''}]")

            tool_function = self.tool_executor.getTool(action)
            if not tool_function:
                observation = f"错误:未找到名为 '{action}' 的工具。"
            else:
                try:
                    if tool_input:
                        observation = tool_function(tool_input)
                    else:
                        observation = tool_function()
                except Exception as e:
                    observation = f"工具执行出错: {e}"

            print(f"\n 观察:\n{observation}")

            self.history.append(f"Action: {action}[{tool_input}]")
            self.history.append(f"Observation: {observation}")

        print("\n 已达到最大步数，流程终止。")
        return None

    # ============================================================
    # Web 模式：直接调用工具，返回结构化数据
    # ============================================================
    def run_structured(self, drive: str = "C:", on_progress=None):
        """按固定流水线扫描指定磁盘，不调用 LLM。

        drive：'C' / 'C:' / 'C:\\\\' 三种写法均可。
        on_progress：可选回调，用于把进度实时推给 Web 前端。
        """
        from tools.common import drive_of, normalize_root
        from tools.disk_overview import disk_overview
        from tools.browse_dir import browse_dir
        from tools.scan_targets import scan_targets
        from tools.classify_cleanup import classify_cleanup, classify_path

        root = normalize_root(drive)
        letter = drive_of(root)

        def emit(message):
            """只推给前端；工具内部的 print 已经负责终端输出，避免重复。"""
            if on_progress:
                try:
                    on_progress(message)
                except Exception:
                    pass

        def stage(message):
            print(message)
            emit(message)

        if not os.path.isdir(root):
            raise FileNotFoundError(f"磁盘 {root} 不可访问")

        stage(f" 正在读取 {root} 磁盘概览…")
        overview = self._parse_overview(disk_overview(root))

        # 首屏的目录构成必须和后续下钻的数据结构完全一致，
        # 所以这里直接用 browse_dir 扫一层，而不是解析 categorize_folders 的文本。
        stage(f" 正在统计 {root} 下的目录（这一步最慢）…")
        composition = browse_dir(
            root,
            timeout=SCAN_BROWSE_TIMEOUT,
            max_entries=SCAN_MAX_ENTRIES,
            use_cache=False,
            store=True,          # 首屏结果入缓存，点根目录时不必重扫一遍
            on_progress=emit,
        )
        folders = [
            {"name": child["path"], "size": child["size"]}
            for child in composition["children"]
            if child.get("is_dir") and child.get("path")
        ]

        stage(f" 正在扫描 {root} 的清理目标…")
        cleanup_targets = self._parse_targets(scan_targets(root, progress=emit))
        for target in cleanup_targets:
            level, desc = classify_path(target["path"])
            target["status"] = level
            target["status_desc"] = desc

        stage(" 正在评估清理风险…")
        paths_input = "\n".join(t["path"] for t in cleanup_targets)
        classify_text = (classify_cleanup(paths_input) if paths_input
                         else f"{root} 上未发现需要清理的大目录。")

        stage(" 正在生成报告…")
        report = self._build_report(overview, folders, cleanup_targets, classify_text, root)

        return {
            "drive": root,
            "drive_letter": letter,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "overview": overview,
            "folders": folders,
            "composition": composition,
            "cleanup_targets": cleanup_targets,
            "classify_text": classify_text,
            "report": report,
        }

    # ============================================================
    # 辅助方法：解析工具输出
    # ============================================================
    def _parse_overview(self, text: str) -> dict:
        """
        解析 disk_overview 的输出。
        必须按冒号前的键名精确匹配，不能用子串包含：
        "剩余率: 27.2%" 同样包含 "剩余" 两个字，用 in 判断会把剩余空间覆盖成百分比。
        """
        result = {"total": 0, "used": 0, "free": 0, "used_percent": 0}
        for line in text.split("\n"):
            line = line.strip()
            if ":" not in line:
                continue

            key, _, value = line.partition(":")
            key = key.strip()

            if key == "总容量":
                result["total"] = self._extract_number(value)
            elif key == "已使用":
                result["used"] = self._extract_number(value)
            elif key == "剩余":
                result["free"] = self._extract_number(value)
            elif key == "使用率":
                result["used_percent"] = self._extract_number(value)
        return result

    def _parse_targets(self, text: str) -> list:
        targets = []
        for line in text.split("\n"):
            line = line.strip()
            if "——" in line:
                parts = line.split("——")
                if len(parts) == 2:
                    path = parts[0].strip()
                    path = re.sub(r"^\d+\.\s*", "", path)
                    size_str = parts[1].strip()
                    size = self._parse_size(size_str)
                    targets.append({
                        "path": path,
                        "size": size,
                        "size_str": size_str,
                    })
        return targets

    def _parse_size(self, size_str: str) -> float:
        """'1.23 GB' / '512.0 MB' / '2.1 TB' → GB 数值。"""
        size_str = str(size_str or "").strip().upper()
        try:
            if "TB" in size_str:
                return float(size_str.replace("TB", "").strip()) * 1024
            if "GB" in size_str:
                return float(size_str.replace("GB", "").strip())
            if "MB" in size_str:
                return float(size_str.replace("MB", "").strip()) / 1024
            if "KB" in size_str:
                return float(size_str.replace("KB", "").strip()) / 1024 / 1024
        except ValueError:
            pass
        return 0

    def _extract_number(self, text: str) -> float:
        match = re.search(r"([\d.]+)", text)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                pass
        return 0

    def _build_report(self, overview, folders, cleanup_targets, classify_text, drive="C:\\"):
        safe_total = sum(t.get("size", 0) for t in cleanup_targets if t.get("status") == "safe")
        all_total = sum(t.get("size", 0) for t in cleanup_targets)

        lines = []
        lines.append(f"# 磁盘体检报告 · {drive}")
        lines.append("")
        lines.append("##  总体情况")
        lines.append(f"- 盘符: {drive}")
        lines.append(f"- 总容量: {overview['total']} GB")
        lines.append(f"- 已使用: {overview['used']} GB")
        lines.append(f"- 剩余: {overview['free']} GB")
        lines.append(f"- 使用率: {overview['used_percent']}%")
        lines.append("")

        lines.append("## 一、根目录全景")
        listed = folders[:15]
        for f in listed:
            lines.append(f"- {f['name']}: {f['size']} GB")
        if len(folders) > len(listed):
            rest_size = sum(f["size"] for f in folders[len(listed):])
            lines.append(
                f"- 另有 {len(folders) - len(listed)} 个目录，合计 {rest_size:.2f} GB（未逐项列出）"
            )
        lines.append("")

        lines.append("## 二、可清理目录")
        for t in cleanup_targets:
            lines.append(f"- {t['path']} ({t['size_str']})")
        lines.append("")
        lines.append(f"**可安全清理: {safe_total:.2f} GB · 合计待处理: {all_total:.2f} GB**")
        lines.append("")

        lines.append("## 三、清理建议")
        lines.append(classify_text)
        lines.append("")

        lines.append("## 四、安全声明")
        lines.append("本报告仅提供清理建议，程序不会自动删除任何文件。")
        lines.append("页面上的删除操作必须由用户逐项确认后才会执行，且仅限本报告列出的目录。")

        return "\n".join(lines)

    # ============================================================
    # JSON 解析（带容错）
    # ============================================================
    def _parse_json_response(self, text: str):
        if not text:
            return None

        cleaned = text.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        cleaned = cleaned.strip()

        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            pass

        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return None

        json_str = match.group(0)

        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            pass

        try:
            fixed = json_str.replace("\\\\", "\x00")
            fixed = fixed.replace("\\", "\\\\")
            fixed = fixed.replace("\x00", "\\\\")
            return json.loads(fixed)
        except json.JSONDecodeError:
            pass

        try:
            fixed = json_str.replace("\\", "/")
            return json.loads(fixed)
        except json.JSONDecodeError:
            pass

        try:
            thought_match = re.search(r'"thought"\s*:\s*"(.*?)"\s*,', json_str, re.DOTALL)
            action_match = re.search(r'"action"\s*:\s*"(.*?)"\s*,', json_str, re.DOTALL)
            input_match = re.search(r'"input"\s*:\s*"(.*)"\s*\}', json_str, re.DOTALL)

            if action_match:
                return {
                    "thought": thought_match.group(1) if thought_match else "",
                    "action": action_match.group(1),
                    "input": input_match.group(1) if input_match else "",
                }
        except Exception:
            pass

        return None