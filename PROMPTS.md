# AI Prompt 与问题解决记录

## 目标

从零实现一个最小可用的命令行 Agent：自己写 runtime，不依赖 LangGraph / OpenHands / OpenClaw。模型使用 `deepseek-flash`，接口使用 DeepSeek Responses API。

## 用过的 Prompt

1. 先阅读笔试题，确认必须覆盖的能力：agent loop、工具注册与 Schema、输出解析、session 隔离、追问、基础压缩、异常处理和 trace。
2. 单独确认“什么时候回复用户、什么时候调用工具”：模型根据工具 Schema 做选择，runtime 只根据输出里有没有 `function_call` 决定继续循环还是结束本轮。
3. 对照 DeepSeek Responses API 文档，确认这些约束后再写客户端：
   - `base_url` 为 `https://api.deepseek.com`，模型名为 `deepseek-flash`
   - API 无状态，多轮要把完整历史放进 `input`
   - function 工具的 `name` / `parameters` 在 tool 对象顶层
   - 工具结果用 `function_call_output` 和 `call_id` 配对
   - 带 `tools` 时必须回传 `reasoning` item
   - `previous_response_id` 不受支持
4. 要求实现 CLI、五个工具、窗口持久化、测试和 README，并且 API Key 只从环境变量读取。
5. 要求补一个类似 Claude Code 的对话窗口：底部输入框，过程中显示正在执行的工具和当前动作，最后给出结果。
6. 要求在终端用一行命令 `harness` 打开这个对话窗口。
7. 要求增加配置文件，可以自己填写 api_key、协议、地址和模型名字。
8. 要求在 CLI 里用 `/` 命令调整思考程度，并能新建会话或回到历史对话；同时优化界面，给 Agent 正在做的事加上动效。
9. `/resume` 弹出历史会话框，用上下键选择、Enter 进入；去掉和它重复的 `/history`。
10. 界面改得更简约，去掉没必要显示的内容。
11. 启动后直接进入新对话，以前的会话只通过 `/resume` 回去。
12. 空窗口不要只剩黑屏：加上框，并在中间提示可以帮你做什么。
13. 把模型名字放到输入框上方，同时显示思考强度，并把整个界面改得更好看。
14. 整个 CLI 界面重做样式：去掉套娃边框，改成顶栏 + 对话流 + 底部输入区；欢迎卡加示例问法，工具调用收成状态行，助手回复渲染 Markdown，命令提示改成面板，逐行模式同步配色。配色由我拍板换成蓝色。
15. 对照笔试题原文逐条核查完成度，补齐缺口：真联网搜索、工具失败重试、token 估算与按预算压缩、多用户 session 隔离、.gitignore 排除密钥文件。

## 解决过的问题

- Chat Completions 的 `messages` / `tool_calls` 和 Responses API 的 `input` / `function_call` 不能混用。runtime 内部统一保存 Responses 风格的历史，只有在 `protocol = "chat_completions"` 时才转换成 messages。
- 思考模式加工具调用时，如果下一轮不回传 reasoning，接口会返回 400。parser 会把 reasoning item 写回 session 历史。
- 工具参数可能不是合法 JSON。解析失败时不崩溃，把错误文本作为工具结果回给模型。
- 两个窗口必须隔离。待办列表挂在 session 上，召回时只注入当前窗口快照。
- 压缩不能把最近一轮拆开。实现按用户消息切 turn，超限后保留最近几轮，更早内容进入摘要。
- 测试不能依赖真实模型和网络。runtime 接受可替换的 client，测试用脚本化响应覆盖直接回答、工具回传、窗口隔离、追问、最大轮次和非法参数。
- 对话窗口需要实时状态。runtime 在思考、调用工具、工具结束时发出事件，界面据此更新输入框上方的状态栏和对话记录。
- 系统 Python 不能直接 pip install。项目使用 `.venv`，再把 `harness` 命令放到 `~/.local/bin`。
- API Key、协议、地址和模型名改到 `harness.toml`。这个文件不进 Git。终端环境变量可以覆盖它，`.env` 只在配置文件缺字段时补上。
- `/think` 只改当前运行时的 reasoning，并记到 `.harness/prefs.json`，不改配置文件里的密钥。
- 再次启动时如果已有历史会话，先进入选择页，避免每次都悄悄开一个空窗口。后来改成每次启动都开新对话，旧会话用 `/resume` 回去。还没有用户消息的空会话不进历史列表。
- 界面收得太干净后，空窗口只剩模型名和输入框。标题栏、对话区和输入框重新加上边框，中间放“我可以帮你”和能力提示。标题栏高度要把边框算进去，否则模型名会被裁掉。
- 原来的 search 是本地 mock 语料，不满足题目“至少一个 web search 工具”。改成真联网搜索：Bing RSS 为主通道（国内可达、无需 Key）、DuckDuckGo HTML 回退，两个通道都失败才抛异常，交给重试机制。
- 工具失败原来只把错误回给模型，没有重试。registry 增加可配置重试（`runtime.tool_retries`，指数退避），只对联网类工具启用；参数校验失败和本地确定性工具不重试，避免无意义等待。重试过程发事件并写 trace。
- 压缩原来只按轮数触发，没有 token 概念。增加本地 token 估算（中文约 1 token/字、其余约 4 字符/token），轮数或估算 token 任一超限都压缩，摘要本身也受预算约束；`/context` 可查看估算与预算。
- 多用户原来只有 session 维度。session 落盘按 user_id 分区（`.harness/sessions/<user_id>/`），`--user` 切换用户，同名会话和历史列表互不干扰；旧版平铺文件对默认用户仍可读。
- 项目缺 `.gitignore`，含 API Key 的 `harness.toml` 有被提交的风险。补上忽略规则（密钥、`.env`、`.harness/`、`.venv/`、缓存和 egg-info）。
- `bin/harness` 被复制到 `~/.local/bin` 后按自身路径找项目根目录会找错。改成解析符号链接（zsh `${0:A}`），README 的安装方式改为软链。
- 边框套边框显得笨重。最终去掉对话区和欢迎卡的外框，只保留输入框和弹窗的圆角边框，层级靠留白、字重和单个强调色区分；内容列限宽 112，宽终端里行长也不会失控。带边框的顶栏高度要算上边框行，否则文字会被裁掉。工具结果太长会刷屏，界面只显示前几行摘要，完整记录仍在 trace 里。逐行模式的颜色必须在非终端时自动关闭，否则管道输出会带转义码；历史选择框按终端显示宽度对齐，中文才不会错位。

## 我自己拍板和确认的部分

下面这些不是 AI 默认给的，是我在使用中发现问题后明确要求改的：

- 启动直接进入新对话，旧会话只通过 `/resume` 回去；`/resume` 要弹窗上下选择，去掉重复的 `/history`。
- 界面简约、去掉没必要显示的内容；空窗口要有框和能力提示，不能只剩黑屏。
- 模型名字放输入框上方并显示思考强度；整体配色最终选蓝色。
- 对照笔试题原文核查后，确认 mock search、无重试、无 token 估算、多用户缺失这几处不满足要求，要求逐项补齐再上交。
