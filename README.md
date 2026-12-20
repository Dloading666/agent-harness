# harness：从零实现的最小可用命令行 Agent

一个从零实现的命令行 Agent（Agent harness）。不依赖 LangGraph / OpenHands / OpenClaw 等现成 Agent 框架：核心 runtime——agent loop、工具注册与执行、输出解析、session 管理、上下文组装与压缩、trace——全部自己实现。模型只负责决定“直接回答还是调用工具”，循环与状态都由本仓库的代码完成。

默认模型是 `deepseek-flash`，默认协议是 DeepSeek 的 [Responses API](https://api-docs.deepseek.com/zh-cn/guides/responses_api/)；也可以切换到 OpenAI-compatible 的 `chat_completions` 协议，换任意兼容的模型与服务地址。

## 安装

一行命令下载并安装（需要 Python 3.11+ 和 git）。

macOS / Linux：

```bash
curl -fsSL https://raw.githubusercontent.com/Dloading666/agent-harness/main/install.sh | sh
```

Windows（PowerShell）：

```powershell
irm https://raw.githubusercontent.com/Dloading666/agent-harness/main/install.ps1 | iex
```

装好后编辑 `~/.harness/config.toml`（Windows 是 `%USERPROFILE%\.harness\config.toml`）填入你的 API Key，然后运行 `harness` 即可。细节见下面「快速开始」。

## 题目要求对照

| 要求 | 实现 | 代码位置 |
| --- | --- | --- |
| 从零完成，不依赖现成 Agent 框架 | 自研 runtime，仅用 Python 标准库 + Textual（界面） | `harness/runtime.py` |
| 基本循环：推理 → 工具 → 回填 → 再推理 | 输出含 `function_call` 就执行工具并按 `call_id` 回填 `function_call_output`，否则输出最终答复 | `harness/runtime.py`、`harness/parser.py` |
| 工具调用失败重试 | 联网类工具自动重试（次数可配置、指数退避），重试过程发事件并写 trace；参数校验失败不重试 | `harness/tools/registry.py` |
| 最大步数限制且可配置 | `runtime.max_steps`（默认 8），超限停止并说明 | `harness/config.py` |
| 工具注册机制与参数 Schema | `ToolRegistry` + `ToolSpec`，Schema 由注册表统一生成并下发给模型 | `harness/tools/registry.py` |
| 至少一个 web search 工具 | `web_search` 真联网搜索（Bing RSS 主通道、DuckDuckGo 回退，无需 Key），返回标题/摘要/链接 | `harness/tools/search.py` |
| 多用户、多 session，上下文独立 | 按 `user_id` 分区落盘，同名 session 互不干扰；`--user` 切换用户 | `harness/session.py` |
| Session 持久化，重启不丢 | 历史、待办、摘要落盘到 `.harness/sessions/<user_id>/` | `harness/session.py` |
| Context 压缩策略 | 轮数或 token 预算任一超限即压缩：保留最近几轮原文，更早内容收进摘要 | `harness/context.py` |
| Token 计数或估算 | 本地估算（中文约 1 token/字、其余约 4 字符/token），`/context` 可查用量与预算 | `harness/context.py` |
| 可运行的前端界面 | Textual TUI 对话窗口，也支持逐行模式与一次性任务 | `harness/tui.py`、`harness/cli.py` |
| 流式输出推理与工具过程 | runtime 发事件，界面实时显示思考、工具调用、重试与最终答复 | `harness/events.py` |
| 可配置并切换 LLM（OpenAI-compatible） | `harness.toml` 配置协议、地址、模型名；支持 `responses` 与 `chat_completions` | `harness/config.py`、`harness/llm.py` |
| 代码中不写入 API Key | Key 只从配置文件/环境变量读取，`harness.toml` 与 `.env` 已被 `.gitignore` 排除 | `.gitignore`、`harness.toml.example` |
| 至少三个测试用例 | 47 个测试，脚本化假模型，不访问网络、不需要 Key | `tests/` |

AI prompt 与自己解决的问题单独记录在 `PROMPTS.md`，不在本 README 中展开。

架构设计思考见 [`架构设计题.md`](架构设计题.md)，共五题，每个模块选一题：

- 一、Context / Performance（模块一 · 第 2 题）：聊了 200 轮，上下文快满了怎么办
- 二、Memory（模块二 · 第 1 题）：半个月后用户又问了以前问过的问题
- 三、Task（模块三 · 第 1 题）：长程任务做着做着，模型把目标忘了
- 四、Tool / Session Runtime（模块四 · 第 2 题）：正忙的时候用户又发消息，或者异步工具完成了
- 五、Agent Runtime 架构对比（模块五 · 第 1 题）：Claude Code 的工具输出，和 OpenAI-compatible function calling 有什么不同

## 快速开始

需要 Python 3.11+ 和 git。一行命令下载并安装。

macOS / Linux：

```bash
curl -fsSL https://raw.githubusercontent.com/Dloading666/agent-harness/main/install.sh | sh
```

Windows（PowerShell）：

```powershell
irm https://raw.githubusercontent.com/Dloading666/agent-harness/main/install.ps1 | iex
```

脚本会把代码下载到 `~/.local/share/agent-harness`（Windows 是 `%LOCALAPPDATA%\agent-harness`），建虚拟环境、装依赖，并把 `harness` 命令放进 `~/.local/bin` 并确保它在 `PATH` 里。再次运行同一行命令即可更新到最新版。

装好后编辑配置文件 `~/.harness/config.toml`，把 `api_key` 填成你的密钥，然后在任意终端运行：

```bash
harness
```

想手动装也可以：

```bash
git clone https://github.com/Dloading666/agent-harness.git
cd agent-harness
python3 -m venv .venv
.venv/bin/pip install -e .
cp harness.toml.example harness.toml   # 填入你的 API Key
mkdir -p ~/.local/bin
ln -sf "$PWD/bin/harness" ~/.local/bin/harness
chmod +x bin/harness
```

`bin/harness` 会解析软链找到项目根目录，所以用软链而不是复制。也可以不装命令，直接在项目目录运行 `.venv/bin/python -m harness`。

## 使用

打开后直接进入一个新的对话：顶部是品牌和当前会话，中间是欢迎卡（能力清单和示例问法），底部依次是活动状态、模型名与思考强度刻度、输入框和快捷键提示。以前的会话用 `/resume` 回去，弹窗里会显示每个会话的轮数、待办数和更新时间。

对话区里，用户消息以 `❯` 开头加粗显示，助手回复以 `●` 开头并渲染常用 Markdown（标题、加粗、行内代码、列表、引用、代码块）；工具调用收成一行状态，运行中转圈、完成后打勾并缩进显示结果摘要（长结果截断，完整记录看 `/trace`），失败重试也会实时显示。输入 `/` 会弹出命令提示面板。Enter 发送，`Ctrl+C` 退出。

一次性任务和多用户：

```bash
harness -s window-1 "杭州天气怎么样，并记一条待办：带伞"
harness --user alice -s window-1 "我上次记了什么待办"
harness --plain    # 逐行交互模式，不打开 TUI
```

交互命令：

| 命令 | 作用 |
| --- | --- |
| `/help` | 显示帮助 |
| `/think` / `/think none\|low\|high\|max` | 查看 / 调整模型思考程度 |
| `/new` | 新建会话 |
| `/resume` | 弹出历史对话，上下键选择，Enter 进入 |
| `/resume <id\|编号>` | 直接回到指定会话 |
| `/session <id>` | 切换会话，不存在则新建 |
| `/sessions` | 列出当前用户的已保存会话 |
| `/todos` | 查看当前会话待办 |
| `/context` | 查看上下文 token 估算与预算 |
| `/trace` | 查看最近的工具调用记录 |
| `/exit` | 退出 |

## 工具

| 工具 | 作用 | 失败重试 |
| --- | --- | --- |
| `web_search` | 联网搜索网页，返回标题、摘要和链接 | 是 |
| `calculator` | 计算算术表达式（只接受数字与运算符） | 否 |
| `weather` | 联网查询城市实时天气（wttr.in，中文地名可查） | 是 |
| `todo` | 当前 session 的待办增删查改 | 否 |
| `read_docs` | 读取工作区内的文本文件或目录（不能越界） | 否 |

`session_id` 由 runtime 注入工具上下文，不交给模型填写，模型无法跨 session 访问待办。

## 系统设计

```text
对话窗口 / CLI
 └─ AgentRuntime
      ├─ SessionStore     按 user_id + session_id 保存历史、待办、摘要
      ├─ Memory.recall    每轮请求前召回当前 session 状态
      ├─ Context          组装 instructions + 状态块 + 历史，估算 token 并压缩
      ├─ ModelClient      按 protocol 走 /responses 或 /chat/completions，流式解析
      ├─ Parser           拆出思考、工具调用、最终文本
      └─ ToolRegistry     按 Schema 校验并执行工具，失败重试，结果写回历史
```

一轮对话的判断方式：

1. 把当前 session 历史和工具 Schema 发给模型，`tool_choice` 为 `auto`。
2. 如果输出里有 `function_call`，执行工具，按 `call_id` 写入 `function_call_output`，再请求一次。
3. 如果没有工具调用，把助手文本当作本轮答案。
4. 超过最大步数就停止，避免工具循环；工具失败先按配置重试，重试耗尽才把错误回给模型。

Responses API 是无状态的，所以每次请求都会重发完整 `input`。因为请求带了 `tools`，历史里的 `reasoning` item 也会一并回传（不回传接口会返回 400）。`chat_completions` 协议下，runtime 内部仍保存 Responses 风格历史，发送前才转换成 `messages` / `tool_calls`。

### Memory 的召回时机与放置方式

召回时机：每一次向模型发请求之前，也就是用户消息已经写入当前 session 之后。

放置方式：

1. `instructions` 放稳定规则，例如何时调用工具、待办属于当前 session。
2. `input` 的第一条 system 消息放当前 session 快照：用户与窗口 id、较早对话摘要、当前待办。
3. 后面才是这个 session 的原始历史，包括用户输入、思考 item、工具调用和工具结果。

其他用户、其他 session 的历史和待办不会被召回。窗口 1 记的待办，窗口 2 看不到；alice 的待办，bob 也看不到；之后回到原窗口仍然可以继续。

### 上下文压缩与 token 估算

历史轮数超过 `runtime.max_history_turns`，或估算 token 超过 `runtime.max_context_tokens`（默认 24000）时触发压缩：按完整 turn 切分，保留最近几轮原文，把更早的用户问题、工具调用和最终答复收进摘要，摘要本身也受预算约束。token 用本地估算（中文约 1 token/字、其余约 4 字符/token），不依赖具体模型的 tokenizer；真实用量以接口返回的 usage 为准，已写入 trace。`/context` 可以随时查看当前估算与预算。

## 配置

复制 `harness.toml.example` 为 `harness.toml` 后填写。查找顺序：`--config` 指定的路径、`./harness.toml`、项目根目录的 `harness.toml`、`~/.harness/config.toml`。

```toml
[model]
api_key = "你的密钥"
protocol = "responses"          # 或 chat_completions
base_url = "https://api.deepseek.com"
name = "deepseek-flash"
reasoning = "high"              # none / low / high / max

[runtime]
max_steps = 8                   # 单轮最多工具循环次数
tool_retries = 2                # 联网类工具失败后的重试次数
max_context_tokens = 24000      # 上下文 token 预算（估算）
user_id = "local"               # 多用户隔离的用户 id
timeout = 120
```

| 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `model.api_key` | 无 | 必填，不要提交到 Git |
| `model.protocol` | `responses` | `responses` 或 `chat_completions` |
| `model.base_url` | `https://api.deepseek.com` | 服务地址，不要带具体接口路径 |
| `model.name` | `deepseek-flash` | 模型名字 |
| `model.reasoning` | `high` | `none` / `low` / `high` / `max` |
| `runtime.max_steps` | `8` | 单轮最多工具循环次数 |
| `runtime.tool_retries` | `2` | 联网类工具失败后的重试次数 |
| `runtime.max_context_tokens` | `24000` | 上下文 token 预算（估算），超限压缩 |
| `runtime.user_id` | `local` | 多用户隔离的用户 id，`--user` 可覆盖 |
| `runtime.timeout` | `120` | 请求超时秒数 |

优先级：终端里已有的环境变量，然后是配置文件，最后才是 `.env`。可用覆盖变量包括 `HARNESS_API_KEY`、`HARNESS_PROTOCOL`、`HARNESS_BASE_URL`、`HARNESS_MODEL`、`HARNESS_MAX_STEPS`、`HARNESS_TOOL_RETRIES`、`HARNESS_MAX_CONTEXT_TOKENS`、`HARNESS_USER`。旧的 `DEEPSEEK_*` 变量也还能用。

运行数据保存在 `.harness/`（会话、trace、偏好），已被 `.gitignore` 排除。

## 测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```

共 47 个测试，使用脚本化的假模型，不访问网络，也不需要 API Key。覆盖：直接回答与工具回填、工具失败重试与耗尽、联网搜索解析与通道回退、最大步数、非法工具参数、窗口与多用户隔离、session 持久化、token 估算与按预算压缩、命令、配置解析、TUI 渲染、任务清单与历史弹窗、天气结果解析。

## 目录结构

```text
harness/
  cli.py          命令行入口（TUI / 逐行 / 一次性任务）
  tui.py          Textual 对话窗口
  runtime.py      agent loop 与事件、trace
  llm.py          模型客户端（Responses / Chat Completions，流式）
  parser.py       模型输出解析
  context.py      上下文组装、token 估算与压缩
  memory.py       当前 session 状态召回
  session.py      多用户 session 持久化
  commands.py     / 命令
  events.py       界面事件与工具旁白
  trace.py        调用记录（jsonl）
  config.py       配置文件与环境变量
  tools/          工具注册表与五个工具
tests/            单元测试
bin/harness       终端命令入口
PROMPTS.md        AI prompt 与自己解决的问题记录
架构设计题.md      架构设计思考（Context、Memory、Task、Runtime、架构对比）
```
