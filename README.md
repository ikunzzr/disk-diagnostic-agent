# 磁盘体检助手 · Disk Diagnostic Agent

> 用 **ReAct 范式**从零手写的磁盘空间诊断智能体：LLM 负责“想”，工具负责“看”，Web 页面负责“讲”。
> 支持任选本机磁盘（C / D / 移动硬盘），**扫描全程只读**；清理动作必须由用户对着具体路径二次确认后才会执行。

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Platform](https://img.shields.io/badge/Platform-Windows-lightgrey)
![Flask](https://img.shields.io/badge/Web-Flask-black)
![LLM](https://img.shields.io/badge/LLM-OpenAI%20Compatible-green)

---

## 目录

- [项目简介](#项目简介)
- [核心特性](#核心特性)
- [界面与报告内容](#界面与报告内容)
- [整体架构](#整体架构)
- [目录结构](#目录结构)
- [快速开始](#快速开始)
- [三种使用方式](#三种使用方式)
- [HTTP 接口](#http-接口)
- [风险分级模型](#风险分级模型)
- [性能设计](#性能设计)
- [已知限制](#已知限制)
- [与教程的关系](#与教程的关系)
- [免责声明](#免责声明)

---

## 项目简介

C 盘告急是 Windows 用户的常见困境，但这个困境几乎不提供可操作信息：

- **不知道空间去哪了** —— “系统占用 60G”无法指导任何操作；
- **知道哪些能删，但不敢删** —— `Windows`、`Program Files`、`ProgramData` 误删就是重装系统；
- **常规清理软件太黑盒** —— 用户看不到判定依据，只能选择“信任”。

这个项目用智能体的方式重新组织这件事：

1. **先用工具把事实测出来**（容量、目录占用、缓存大小），而不是让模型凭印象猜；
2. **再用模型把事实讲成人话**（这是什么、有什么用、能不能删）；
3. **最后把“建议”与“执行”彻底切开** —— 系统只输出建议。

代码风格刻意保持**透明、扁平、无魔法**：没有抽象基类、没有依赖注入容器、没有装饰器注册，数据怎么流动一眼能看完。同时它也是《hello-agents》第四章 ReAct 章节的配套实例，用来演示“不依赖 LangChain 等框架，手写一个完整 Agent”。

---

## 核心特性

| 特性 | 实现位置 | 说明 |
| --- | --- | --- |
| ReAct 循环 | `react_agent.py` `run()` | Thought → Action → Observation，最多 15 步；连续 3 次 JSON 解析失败即熔断 |
| 双执行模式 | `run()` / `run_structured()` | CLI 走 LLM 自由推理；Web 走固定流水线直调工具，结果确定、可复现、**不消耗 token** |
| 多磁盘支持 | `tools/list_drives.py` + 前端下拉框 | 自动枚举本机磁盘（卷标 / 容量 / 类型），可任选一块体检，默认系统盘 |
| 工具注册表 | `tool_executor.py` | 名字 + 自然语言描述 + 可调用对象，描述直接拼进 Prompt |
| 5 个领域工具 | `tools/` | 容量概览、顶级目录归类、清理目标扫描、路径释义、风险分级 |
| JSON 容错解析 | `react_agent.py` | 多级降级策略，能吞下 markdown 包裹、反斜杠转义错误、字段顺序错乱的模型输出 |
| 流式输出 | `llm_client.py` | `stream=True`，终端实时打印模型 token |
| 三级风险分类 | `tools/classify_cleanup.py` | 可安全清理 / 需用户确认 / 绝对不能动，附白名单例外 |
| 异步扫描 + 轮询 | `web_app.py` | 后台线程跑扫描，前端每秒轮询 `/api/status`，避免 HTTP 超时 |
| 可下钻目录浏览器 | `tools/browse_dir.py` + `POST /api/browse` | 点击方块只看下一层，并发统计 + 进程内缓存，命中即毫秒级返回 |
| 可视化报告页 | `templates/index.html` | 环形图、横向条形图、可下钻 Treemap（自绘面包屑）、明细表格、可折叠 Markdown 报告 |
| 数据自洽校验 | `index.html` | 前端校验 `total = used + free`，不成立时按 `total - used` 重算并告警 |
| 会话恢复 | `index.html` `restoreSession()` | 刷新页面后自动接管上次结果或正在进行的扫描，报告不会凭空消失 |
| 逐项删除 | `tools/delete_dir.py` + `POST /api/delete` | 建议表每行一个删除按钮 → 二次确认弹窗 → 后端五道校验 → 结果弹窗回执（释放空间 / 文件数 / 失败项） |
| 删除后就地重算 | `web_app.py` `_apply_deletion()` | 删完立刻扣减概览 / 树形体积 / 建议表，并重算分类文本与报告，不需要重扫 |
| 桌面端打包 | `desktop_app.py` | 用 `pywebview` 套一层原生窗口，PyInstaller 可打成单个 exe |

---

## 界面与报告内容

Web 报告页是一条单列滚动的报告流，共五个区块：

| 区块 | 内容 |
| --- | --- |
| **容量概览** | 总容量 / 已用 / 剩余 / 使用率环形图，配合“可安全清理”头条数字 |
| **空间去向** | 顶级目录占用横向条形图（超出可视化高度时折叠为“其余 N 项”） |
| **目录构成** | 可下钻 Treemap：点方块进入下一层，左上角面包屑返回；散落文件聚合成虚拟节点 |
| **可清理目录** | 表格：路径、体积、风险等级、判定理由、删除按钮；默认只把 `safe` 计入可释放空间 |
| **完整报告** | 扫描时生成的 Markdown 报告，可折叠展开，前端本地渲染 |

顶部还提供磁盘下拉框（带卷标与剩余空间）、开始扫描按钮、实时进度日志，以及扫描耗时与时间戳。

---

## 整体架构

```
                        ┌───────────────────────────────┐
   用户输入 ──────────▶ │  交互层                        │
                        │  CLI (main.py) / Web (Flask)   │
                        └───────────────┬───────────────┘
                                        │
                        ┌───────────────▼───────────────┐
                        │  智能体层                      │
                        │  ReActAgent                   │
                        │  ├─ run()             LLM 驱动 │
                        │  └─ run_structured()  固定流水线│
                        └───────────────┬───────────────┘
                                        │ 工具调用（文本协议）
                        ┌───────────────▼───────────────┐
                        │  工具层 tools/                 │
                        │  disk_overview / categorize_*  │
                        │  scan_targets / analyze_file   │
                        │  classify_cleanup / browse_dir │
                        └───────────────┬───────────────┘
                                        │
                        ┌───────────────▼───────────────┐
                        │  系统层（只读）                 │
                        │  os.scandir / shutil / ctypes  │
                        └───────────────────────────────┘
```

关键点：**工具返回的是自然语言文本**，不是 JSON。这是为了让同一批工具既能喂给 LLM 阅读，也能被前端解析后画图 —— 代价是需要一层文本解析器（见 `react_agent.py` 的 `_parse_*` 函数）。

---

## 目录结构

```
hello-agents/
├── main.py                   # CLI 入口：注册工具 + 读问题 + 跑 ReAct
├── web_app.py                # Flask 入口：路由 + 后台扫描线程 + 下钻接口
├── desktop_app.py            # 桌面端入口：pywebview 套壳（打包用）
├── llm_client.py             # LLM 客户端封装（流式调用）
├── tool_executor.py          # 工具注册表（注册 / 查找 / 生成描述）
├── react_agent.py            # 核心：ReAct 循环 + 结构化流水线 + 文本解析器
├── templates/
│   └── index.html            # 单文件前端报告页（HTML/CSS/JS + ECharts）
├── tools/
│   ├── common.py             # 路径归一化、体积统计（可中断）、大小格式化
│   ├── browse_dir.py         # 目录浏览器：单层子项 + 并发统计 + 进程内缓存
│   ├── delete_dir.py         # 删除执行层：五道安全校验 + 后序遍历删除 + 结构化回执
│   ├── list_drives.py        # 枚举本机磁盘（下拉框数据源）
│   ├── disk_overview.py      # 磁盘总容量 / 已用 / 剩余 / 使用率
│   ├── categorize_folders.py # 根目录下各顶级目录的递归体积统计（CLI 用）
│   ├── scan_targets.py       # 缓存 / 临时 / 回收站等清理目标扫描
│   ├── analyze_file.py       # 路径用途释义（查表 + 扩展名兜底）
│   ├── classify_cleanup.py   # 路径风险三级分类（含白名单例外）
│   ├── find_top_folders.py   # 旧版内部工具，已被 browse_dir 取代
│   └── find_large_files.py   # 预留，未实现
├── 项目介绍.md               # 完整设计与数据契约文档（约 1400 行）
└── README.md
```

---

## 快速开始

### 1. 环境要求

- **Windows 10 / 11**（目录语义与磁盘枚举均为 Windows 专属）
- **Python 3.10+**（开发机实测 3.13）

### 2. 安装依赖

```bash
pip install flask openai python-dotenv
```

> 桌面端另需 `pip install pywebview`。仓库暂未提供 `requirements.txt`，以上三条即为完整依赖。

### 3. 配置模型（仅 CLI 模式需要）

在项目根目录创建 `.env`：

```ini
LLM_API_KEY="sk-..."
LLM_MODEL_ID="deepseek-chat"
LLM_BASE_URL="https://api.deepseek.com/v1"
LLM_TIMEOUT=180
```

任何 OpenAI 兼容服务都能用（官方 API、DeepSeek、通义、本地 vLLM / Ollama 等）。

### 4. 启动

```bash
python web_app.py       # 浏览器打开 http://127.0.0.1:5000
```

---

## 三种使用方式

### 方式一：Web 报告页（推荐）

```bash
python web_app.py
```

选一块盘 → 点击“开始扫描” → 20 秒到 1 分钟后得到完整图表报告。选择会被记住，刷新页面可恢复上次结果。

> Web 模式走 `run_structured()`，**完全不调用 LLM**。即使 `.env` 缺失或密钥无效，报告依然能出。

### 方式二：命令行（LLM 驱动）

```bash
pip install flask openai python-dotenv
python main.py          # 默认体检系统盘
python main.py D:       # 指定体检 D 盘
```

终端会打印每一步的思考、动作与工具观察结果，最后输出 Markdown 报告：

```
--- 第 1 步 ---
正在调用 xxx 模型...
思考: 我需要先获取磁盘总体情况
行动: DiskOverview[C:\]
观察:
磁盘 C:\ 总体情况:
  总容量: 200.0 GB
  ...
```

### 方式三：桌面端

```bash
pip install pywebview
python desktop_app.py
```

或用 PyInstaller 打包成单文件 exe（参考 `C盘体检助手.spec`）。

---

## HTTP 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/` | 报告页 |
| `GET` | `/api/drives` | 枚举可扫描磁盘（卷标 / 文件系统 / 类型 / 容量 / 是否系统盘） |
| `POST` | `/api/scan` | 启动后台扫描，请求体 `{"drive": "D"}`，兼容 `D` / `D:` / `D:\` |
| `GET` | `/api/status` | 轮询扫描状态：`running` / `drive` / `progress[]` / `error` / `result` |
| `POST` | `/api/browse` | 按需下钻单层目录，请求体 `{"path": "D:\\yy"}` |
| `POST` | `/api/delete` | 删除一条清理建议，请求体 `{"path": "...", "confirm": true}`；必须带确认标记，且路径在本次建议清单内 |

`/api/browse` 的核心字段：

```json
{
  "path": "D:\\yy", "name": "yy", "is_root": false,
  "size": 23.392, "size_str": "23.39 GB",
  "children": [
    { "name": "jave", "path": "D:\\yy\\jave", "size": 3.931, "is_dir": true, "kind": "dir" },
    { "name": "[散落文件] 133 个", "path": null, "size": 8.612, "is_dir": false, "kind": "files" },
    { "name": "[未统计]", "path": null, "size": 0.42, "is_dir": false, "kind": "remainder" }
  ],
  "truncated": false, "cached": false, "elapsed_ms": 441
}
```

- `size` 恒等于 `sum(children)`，面积守恒；根目录时等于磁盘已用空间；
- `kind` 为 `dir` / `files` / `remainder`，前端据此给不同 tooltip；
- 直接子文件过多时聚合成 `[散落文件] N 个` 虚拟节点，避免 Treemap 被碎片撑爆；
- 超时或超出条目上限时返回 `truncated: true`，差额进 `[未统计]`；
- `cached: true` 表示命中进程内缓存。

完整的请求/响应契约、字段级说明与错误码，见 [`项目介绍.md`](./项目介绍.md) 第 10 章。

---

## 风险分级模型

`tools/classify_cleanup.py` 把每个候选路径分成三级：

| 等级 | 含义 | 典型路径 |
| --- | --- | --- |
| `safe` | 可安全清理，再生成本极低 | 浏览器缓存、`Temp`、缩略图缓存、包管理器缓存 |
| `confirm` | 需用户确认，删了会丢数据但不影响系统 | 下载目录、`$Recycle.Bin`、聊天记录缓存 |
| `dangerous` | 绝对不能动 | `Windows`、`Program Files`、`ProgramData`、`System32` |

判定顺序为 **白名单例外 → 危险关键字 → 安全关键字 → 用户目录特征 → 未知**。白名单的意义在于避免误杀：例如 `C:\Windows\Temp` 命中 `Windows` 关键字，但它本身是临时目录，会被白名单提前放行。

前端只把 `safe` 求和后作为“可安全清理”的头条数字，`confirm` / `unknown` 只出现在表格里，不计入承诺值。

### 删除的安全边界

删除能力被单独隔离在 `tools/delete_dir.py`，扫描链路里没有任何写操作；同时：

- **模型拿不到删除能力**：`delete_dir` 不在工具注册表里，Prompt 里写“帮我删掉 C 盘”只会得到一段建议；
- **必须带 `confirm: true`**：这个字段只可能由“人点了确认按钮”产生，缺了直接 400；
- **只能删建议清单里的目录**：后端拿本次扫描的 `cleanup_targets` 做白名单比对，前端被改写也构造不出任意路径；
- **五道闸门**：本地绝对路径 → 非盘符根 → 不在系统保护黑名单 → 风险等级属于 `safe`/`confirm` → 在建议清单内；
- **链接只拆链接**：符号链接与目录联接不跟随，避免一个指向 `D:\` 的联接把整块盘端掉；
- **不进回收站**：确认弹窗里写明“永久移除、无法通过本程序恢复”。

删除完成后接口返回重算过的完整结果：概览走一次 `disk_usage()` 校准，树形体积按归属扣减，建议表摘掉该条，分类文本与 Markdown 报告一起重写 —— 所以页面不需要重扫，也不会出现“表格里已删、报告里还在建议删它”的矛盾。

---

## 性能设计

全盘扫描是重 IO 操作，项目做了这些取舍：

| 问题 | 做法 | 效果 |
| --- | --- | --- |
| 单线程遍历磁盘过慢 | `browse_dir` 用线程池并发统计各子目录 | D 盘根目录 17s → 4.3s |
| 用户每点一次就全量重扫 | 单层扫描 + 只算直接子项 | 点击只看下一层，不递归整棵树 |
| 重复点击同一路径 | 进程内 `dir_cache`（路径小写为键） | 命中即毫秒级，含 `cached` 标记 |
| 首屏等待久 | 扫描完成后预热 Top 3 大目录 | 第一次点击就有缓存 |
| HTTP 请求超时 | 后台线程 + 每秒轮询 `/api/status` | 前端不会因长任务断连 |
| 超大目录（如 `C:\Users` 40 万条目） | 并发 + 时间/条目预算 + `truncated` 标记 | 宁可给出“已统计 X%”，也不无限等待 |

预算参数集中在 `web_app.py` 顶部（`BROWSE_TIMEOUT` / `BROWSE_MAX_ENTRIES` / `PREWARM_TOP_N`）与 `react_agent.py` 顶部（`SCAN_BROWSE_TIMEOUT` / `SCAN_MAX_ENTRIES`），修改即可调优。

---

## 已知限制

- **仅 Windows 可完整运行**：盘符已参数化，但目录语义（`AppData\Local`、`$Recycle.Bin`、`Windows\SoftwareDistribution`）与磁盘枚举都是 Windows 专属；
- **无 `requirements.txt`**：需手动安装依赖；
- **缓存不持久化**：`dir_cache` 在进程内，重启即失效；失效粒度是整个目录树（删除后父链与子树一起清）；
- **无权限目录会被跳过**：`errors > 0` 表示有目录因权限被计入未统计差额；
- **文本解析有理论风险**：工具返回自然语言，`_parse_*` 依赖固定格式，改动工具输出必须同步改解析器；
- **不提供一键全清**：删除只能逐项确认，且仅限报告列出的目录 —— 风险不对称，省下的几次点击不值得赔上整机可用性。
- **删除不进回收站**：缓存动辄几 GB，回收站装不下会静默失败；代价是删除不可恢复，确认弹窗里已明确提示。

---

## 与教程的关系

本项目是《hello-agents》第四章《智能体经典范式构建》的配套代码，位于 `docs/chapter4/hello-agents`。

书中 4.1 节给出 `HelloAgentsLLM` / `ToolExecutor` / `ReActAgent` 三个基础组件的通用实现，本项目在此基础上做了一次“领域实例化”改造：

- 泛化的工具描述 → 磁盘清理领域的 5 个具体工具；
- 通用 ReAct 循环 → 加入“固定任务清单”的强约束提示词，抑制模型乱序 / 重复调用；
- 纯终端输出 → 增加 `run_structured()` 确定性采集路径，以及一个 ECharts 可视化报告页。

---

## 免责声明

本项目为学习与演示用途。扫描全程只读；删除操作需要用户在页面上逐项二次确认，且仅限报告列出的目录，删除后不可恢复。磁盘清理有风险，动手前请自行确认目标路径的含义，并做好数据备份。
