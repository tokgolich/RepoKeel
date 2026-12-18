# 本机 Agent 发现、接入与切换流程

> 按需读取：当用户询问本机有哪些可用 Agent、要接入新的 AI CLI、首次把项目交给某个 Agent、选择默认审查方，或派活/审查失败需要替换时，按本流程执行。
>
> **分工原则**：发现本机 CLI 与阅读 `--help` 拼出模板交给主 Agent 现场完成；确认门禁、临时仓试跑、只读哈希比对、写入边界检查和超时保护由 `scripts/agent.py` 与 `scripts/dispatch.py` 强制执行。

---

## 1. 发现本机 Agent（零费用、不写配置）

在 `init` / `upgrade` 结束时，或用户要求查看本机可用 Agent 时：

1. 先查看 `detect.py --guide` 返回的 `local_agents`（列出技能内置与用户已配置模板中，本机已找到的 Agent 及试跑状态）。
2. 调用查找脚本按你所知的常见 AI CLI 名称查找，并列出常见用户安装目录中的可执行命令名（只做 `stat`，不执行程序、不写任何文件）：
   ```bash
   python3 <skill>/scripts/agent.py find --name codex --name claude --name gemini --name agy --list-dirs
   ```
   （可根据自己知道的 AI CLI 名称继续追加 `--name`。）
3. 浏览 `dirs` 返回的命令名，判断哪些可能是 AI Agent；**只对候选命令运行 `--help` 或 `--version`**，核实它能否在命令行非交互地接收任务（例如支持参数或标准输入传提示词；排除只能在 IDE 内交互使用的助手）。
4. 流程结束时，用自然口吻一句话告诉用户这台电脑上有哪些可调度的 Agent（包括已有模板的和刚核实可用的）。
5. **边界红线**：发现阶段**不写入**任何配置或状态文件、**不调用**模型、**不发送**任何项目代码。

---

## 2. 首次使用必须先问用户（按项目确认）

任何 Agent 在某个项目里第一次被用于 `ask` / `work` / `review` 之前，必须先征得用户同意：

1. 向用户明确说明准备调用哪个 Agent、属于哪家厂商，并直接询问：**「要把本项目代码发给 `<Agent>`（`<厂商>`）吗？」**
2. 只有在用户**明确同意**之后，才写入本项目的确认记录：
   ```bash
   python3 <skill>/scripts/agent.py consent "<repo>" <id>
   ```
3. **严禁**在用户尚未表态时擅自执行 `consent` 写入确认记录；当 `dispatch.py` 返回 `failure.reason == "needs_consent"` 时，必须停下来向用户确认，不得绕过。
4. 确认记录按项目主工作区绝对路径保存在用户本机配置目录（`~/.config/repokeel/state.json`，不写入项目仓库）：
   - 其他项目的确认不会在本项目生效；
   - 在本项目的关联 worktree 中运行时自动复用主工作区的确认记录；
   - 随时可以撤销确认：
     ```bash
     python3 <skill>/scripts/agent.py consent "<repo>" <id> --revoke
     ```

---

## 3. 生成命令模板与试跑验证

内置模板（`codex` / `claude` / `gemini`）开箱即用；接入本机任意其他能非交互运行的 AI CLI 时，**不需要改任何 Python 代码**，按以下步骤现场接入：

1. **读 `--help` 确定参数**：
   - **提示词位置**：命令行参数传提示词时用 `{prompt}` 占位（可单独成参，也可嵌在参数里如 `-p={prompt}`）；模板中不写 `{prompt}` 时，`dispatch.py` 自动通过标准输入传递提示词。
   - **模型参数**：在只读/可写模板里把 `{model_args}` 单独放成一项，并在 `--model-args` 里写含 `{model}` 的片段；调用时未传 `--model` 会自动整项去掉。
   - **只读参数（`--readonly-args`，必填）**：用于 `ask` / `review`，必须保证不修改工作区文件。
   - **可写参数（`--write-args`，派活时必填）**：用于 `work`，允许在目标目录写文件。
   - 参数按列表直接执行，不经过 shell 解释。
2. **保存模板**（写入用户本机 `agents.json`；同名已存在时加 `--replace` 覆盖，并自动作废旧试跑缓存）：
   ```bash
   python3 <skill>/scripts/agent.py save <id> --readonly-args "<只读参数>" --write-args "<可写参数>" --model-args "<模型参数>" --vendor <厂商> --find <命令名>
   ```
   （如需显式指定路径或展示名，可补充 `--paths` / `--name`；覆盖旧模板加 `--replace`。）
3. **试跑验证（`probe`）**：
   ```bash
   # 只读能力试跑（ask / review 前验证）
   python3 <skill>/scripts/agent.py probe <id>

   # 需要派活（work）时加 --write；需要忽略缓存强制重测时加 --force
   python3 <skill>/scripts/agent.py probe <id> --write --force
   ```
   - 试跑在系统临时目录的一次性 Git 仓库中运行，**不接触用户仓库**，核实连通性、`readonly_ok`（未改写文件）、`can_read_files`、`can_run_commands`、`can_read_external` 以及 `--write` 下的 `write_ok`。
   - 试跑结果按可执行文件的路径、大小、修改时间及模板哈希缓存；CLI 升级、重装或模板变更后自动作废并重测。
   - 只读试跑的结果里，`mutations` 列出它在临时仓库里改动了什么（`added` / `modified` / `removed` / `added_dir` / `removed_dir`，提交了新记录时为 `HEAD`（`moved`），最多 20 项，超出时 `mutations_truncated` 为 true）；`dispatch.py` 因只读试跑失败而拒绝时，`failure.detail` 也会写出这些改动。用它判断是模板参数不对，还是这个 CLI 本身拦不住写入。
   - **写过一次就记住**：只读模板只要在试跑或真实只读调用中改过一次文件，就记为「只读不可靠」（`readonly_tainted`，含来源 `probe` / `run`、时间与当时的改动），之后试跑即使没写也仍然 `readonly_ok: false`，`dispatch.py` 拒绝把它用于 `ask` / `review`，也不会出现在只读候选里。这条记录与试跑缓存分开保存，CLI 升级不会清掉它；只有用 `save --replace` 改了只读参数（`--readonly-args` 或 `--model-args`）才会重新判定，只改可写参数或名称不会。`agent.py status` 会显示它。
   - 若试跑未通过（如调不通、只读模板误改了文件、或可写未落盘），重新核对 `--help` 调整参数并带 `--replace` 保存后重试；仍无法确认只读或可写能力的，如实告知用户，**不得**将未通过 `readonly_ok` 的模板用于 `ask` / `review`。

### 实测示例：Antigravity CLI（`agy` 1.5.31，2026-12-17 macOS 实测）

| 用途 | 模板 | 试跑结果 |
|---|---|---|
| 可写（`work`） | `--write-args "--mode auto --sandbox --settings '{\"permissions\":{\"allow\":[\"read_url(*)\"]}}' {model_args} -p={prompt}"`，`--model-args "--model {model}"` | `write_ok: true`，能写文件、在沙箱内运行命令并放行 `read_url`（实测执行 `python3` 与写文件均通过） |
| 只读（`ask` / `review`） | `--readonly-args "--disable-slash-commands --sandbox --settings '{\"agentMode\":\"\",\"toolPermission\":\"request-review\",\"artifactReviewPolicy\":\"always-proceed\",\"enableTerminalSandbox\":true,\"permissions\":{\"allow\":[\"read_file(*)\",\"read_url(*)\"],\"deny\":[\"write_file(*)\",\"command(*)\",\"mcp(*)\",\"execute_url(*)\"]}}' {model_args} -p={prompt}"`，`--model-args "--model {model}"` | `readonly_ok: true`、`can_read_files: true`、`can_read_external: true`、`can_run_commands: false`（`probe --write --force`、直接/子代理/工作流对抗写入测试及实时 `search_web` 均通过且零写入；diff 由 `dispatch.py` 自动内联或通过外部临时文件交付，与内置 `claude` 审查方一致） |

- **默认联网与只读边界**：RepoKeel 内置 `codex`（加 `--search`）与 `claude`（只读加 `WebSearch,WebFetch,ToolSearch` 并放行——保留 `ToolSearch` 以维持 MCP 工具按需延迟加载，避免把全部已装 MCP Schema 全量塞进上下文；可写加 `Bash,WebSearch,WebFetch`）模板以及上述 `agy` 示例，均默认在**保持本地只读不写盘**的前提下放开联网搜索/读网页（`gemini` 联网能力 `[待验证]`），避免非交互调用因无弹窗审批而无法查证资料。若需审查极高敏感或不可信陌生仓库（或希望 `claude` 只读调用彻底跳过外部 MCP 以进一步节省 Token），**模板收紧须由用户明确要求并仅通过 `agent.py save --replace` 修改本机模板，主 Agent 不得临时手拼或删改命令参数**（例如去掉 `--search`、`WebFetch`，给 `claude` 加 `--strict-mcp-config`，或将 `agy` 的 `read_url(*)` 移回 `deny`）。此外，`agent.py save` 与 `probe` 会在 `claude` 只读参数设置了 `--tools`（非 `default`）却既不含 `ToolSearch` 也不含 `--strict-mcp-config` 时返回 `warnings` 告警。
- **为何不能用 `--mode plan`**：`--mode plan` 仅在提示词前拼接 `/plan` 引导先规划，并不在权限引擎层禁止写文件；而 `agy` 对工作区内 `write_file` 默认自动放行。结果是不授权时无头模式静默无输出，加 `--dangerously-skip-permissions` 或只配 `permissions.allow` 时又会出现“时写时不写”（一旦写入即触发 `readonly_tainted` 拒绝，见上）。
- **为何同时封死 `command(*)`**：`agy` 终端沙箱将工作区挂载为可写，且 `command(prefix)` 规则放行简单文件重定向（如 `git status > written.txt`）。只有通过会话级 `--settings`（仅本次生效，不修改磁盘上的 `~/.gemini/antigravity-cli/settings.json`）在 `permissions.deny` 中同时封死 `write_file(*)`、`command(*)`、`mcp(*)` 与 `execute_url(*)`（优先级 `Deny > Ask > Allow`，子代理与 `run_workflow` 均受其约束），才能在引擎层确保只读。
- **保存命令注意**：用 `agent.py save` 保存时，须确保传给脚本的 `--readonly-args` / `--write-args` 中单引号把紧凑 JSON 括住、保留内部双引号（保存后可在 `agents.json` 中核对 `--settings` 后一项是否为合法 JSON 字符串；运行期 `dispatch.py` 走 `shell=False` 参数数组，跨平台不受 shell 引号影响）。
- **结论**：使用上述模板并经本机 `agent.py probe agy` 通过后，`agy` 可同时用于 `work` 与 `ask` / `review`（未实测平台仍以本机 `probe` 结果为准）。

---

## 4. 审查方推荐与项目记忆

1. 用户发起审查但未指定审查方时（或 `dispatch.py review` 未带 `--to` 返回 `failure.reason == "needs_reviewer"`）：
   - 结合 `alternatives` 按优先级推荐一个审查方：**优先与实现方不同厂商、已在本项目确认过的 Agent**；其次是已确认但同厂商，或本机可用但尚未确认的 Agent。
   - 问用户一次（若推荐对象尚未在本项目确认，一并确认是否允许把本项目代码发给该厂商）。
2. 用户选定后，若尚未确认先执行 `agent.py consent`，再记住本项目的默认审查方：
   ```bash
   python3 <skill>/scripts/agent.py prefer "<repo>" --reviewer <id>
   ```
3. 记住后，后续审查直接运行 `dispatch.py review "<repo>"`（可省略 `--to`；无任务卡时可用 `--implementer <id>` 告知实现方以便跨厂商推荐）。

---

## 5. 只读调用怎么运行、失败处理与自动切换授权

**只读调用在副本中运行**：`ask` / `review` 不在用户仓库里运行 Agent，而是在系统临时目录的一次性副本里运行，派活单里的「工作目录」就是副本路径。
- **副本包含什么**：已提交的内容、已暂存和未暂存的改动、未被忽略的新文件；不复制被忽略的文件（如 `.env`）和子模块内容。在副本里运行 `git status` / `git diff` 看到的与原仓库一致。
- **与原仓库共享什么**：副本有自己的分支、暂存区和 HEAD，只通过 alternates 共享对象库。
- **Agent 改了副本会怎样**：Agent 改动了副本里的文件、暂存区或 HEAD 时，结果返回 `readonly_violation: true` 和 `mutated_files`，用户仓库不受影响，该模板记为只读不可靠。
- **结束后删除**：无论成功还是失败，副本都会被删除，结果里的 `isolation` 说明副本情况。
- **副本太大时**：超过 2 万个文件或 512 MB 时不建副本，返回 `isolation_too_large`，也不会退回到在用户仓库里运行；`ask` 场景可优先使用 `--only` 仅复制所需路径，否则告诉用户实际大小，用户同意后可加 `--max-copy-mb` 放宽。建副本出错返回 `isolation_failed`。
- **子集复制（`ask --only`）与软链处理**：
  - 仅限 `ask`（不适用于 `review` / `work`），可重复传入仓库内相对路径，仍按原仓库校验用户授权并受 512 MB / 2 万文件限制。
  - 子集复制为**普通目录**（不建 `.git`、不挂 `alternates`，避免泄露全仓历史），并在 `isolation.selected_files` 返回实际复制清单。
  - 单个被忽略文件可显式列出，但拒绝常见凭据/私钥名（不区分大小写：`.env` / `.env.*`，放行 `.env.example`、`.env.sample`、`.env.template`；`*.pem`、`*.key`；`id_rsa*` / `id_ed25519*` / `id_ecdsa*` / `id_dsa*`，放行 `*.pub`）；目录展开只含未忽略文件，若目录本身被忽略或无未忽略文件，会报错提示逐个 `--only` 列出。
  - `--only` 拒绝软链（含途经软链目录）、绝对路径、`..` 与 `.git`（目录展开遇到的软链会跳过并记入 `skipped_links`）；全量只读副本会跳过绝对软链及指向仓库外的软链（含仓内链式指向仓外）并记入 `skipped_links`（仓内合法相对软链照常保留）。
  - **隔离边界**：`ask --only` 隔离的是仓库文件与 Git 历史，不会隔离 `claude` 自身的全局 `~/.claude/CLAUDE.md`、memory、hooks 或 MCP 配置；如需彻底无状态盲审，需由用户另行配置独立模板/环境。
- **不防**：Agent 写副本以外的路径，包括往共享的对象库里新增对象（只新增，不改已有内容），以及访问网络。这些要靠 CLI 自己的沙箱参数，只读模板应尽量带上。

当 `dispatch.py` 调用失败（超时、额度用完、返回非零、找不到命令、试跑失败或 diff 无法交付）时，结果会返回结构化的 `failure` 与排序后的 `alternatives`：

1. **默认不自行切换**：带着 `failure` 原因和排好序的 `alternatives` 向用户汇报并给出推荐；询问时说明**代码将会发给哪一家厂商**，以及当前已知的报错或额度信息（不主动探测各家账户余额，只呈现已知信息）。
2. **授权审查自动切换**：只有当用户明确表示「以后本项目审查失败时按某顺序自动切换」时，才写入切换授权（顺序中的每个 Agent 都必须先已在本项目 `consent`，否则脚本拒绝）：
   ```bash
   python3 <skill>/scripts/agent.py fallback "<repo>" --order agy,claude
   ```
   - 撤销自动切换授权，随时恢复每次询问：
     ```bash
     python3 <skill>/scripts/agent.py fallback "<repo>" --revoke
     ```
   - 自动切换**仅对 `review` 生效**；触发切换后，结果中的 `reviewer_switched` 会写明原审查方、实际审查方与切换原因，向用户汇报时必须如实说明。
3. **`work` 失败永远不自动换人**：无论是否授权过审查自动切换，`work`（以及 `ask`）失败都只返回 `alternatives`，每次必须由用户确认后再重新派活。
4. **非交互环境**：处于无人值守或无法向用户提问的环境时，直接如实报告失败原因与候选列表并结束，不自动切换、不擅自写入确认或授权。

---

## 6. 新装 / 卸载 Agent 感知与状态查询

- **开工会感知变化**：每次 `session.py resume` 会比对本机快照并在 `agents_changed` 中返回三项变化（每项只提示一次，首次建立快照不刷屏）：
  - `installed`：已有模板的 Agent 新安装到本机；
  - `removed`：已有模板的 Agent 已从本机卸载（不再推荐）；
  - `new_commands`：常见用户安装目录新出现的可执行命令名（由主 Agent 判断哪些像 AI Agent）。
  - `unscanned_dirs`：命令数超过单目录上限（500）的目录不做新增比对（例如 Homebrew 目录），装在这些目录里的新 Agent 需要用户点名或用 `agent.py find --name` 查找。
  - 发现有意义的变动时，在接手汇报里顺带提一句即可。
- **用户点名未登记 CLI**：直接用 `agent.py find --name <命令名>` 核实位置，然后现场走第 3 节「生成命令模板与试跑验证」和第 2 节「首次使用确认」流程，无需等待 RepoKeel 更新。
- **随时查看状态**：
  ```bash
  python3 <skill>/scripts/agent.py status "<repo>"
  ```
  可查看所有已配置 Agent 的安装状态、试跑缓存，以及本项目的确认列表、默认审查方和自动切换顺序。
