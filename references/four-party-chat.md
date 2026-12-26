# V6.0 四方群聊操作指南

**咨询数据范围**　即使不附群聊历史，模型仍会收到咨询指令、项目编号、群号、原帖编号、席位、任务名及当条问题。请使用不含敏感信息的项目和任务别名。

新建和重启用本包根目录下的 `scripts/fourchat.py`。先检查项目是否已有群。可通过 `--roster hermes`、`--roster antigravity` 或 `--roster both` 匹配用户点名的成员。默认只有记录与收取消息，独立咨询可能调用本机已登录的外部模型并产生费用。首次向所选席位附带公开发言前，先确认发送范围。群里不发送敏感材料、凭据和批准码。

- 可选环境变量 `FOURCHAT_CLAUDE_BIN`、`FOURCHAT_HERMES_BIN`、`FOURCHAT_AGY_BIN` 使用项目之外可信程序的绝对路径。反重力模型可用 `FOURCHAT_AGY_MODEL` 指定。
- 发送消息需显式给出已登记的 Agent 身份。收件箱按最早未读分页，核对 `remaining` 后继续。只确认已实际处理的记录。
- 使用 V6 模板的群会核验运行文件。先用 `prepare-context --dry-run` 检查已有群，无法识别的定制版本留在原处。不要跨项目复制房间或备份。
- 报告投递参见 [单次批处理](loop-engineering-v3-one-shot.md)。群里确认分工与晋升授权分开处理。

Create one local collaboration room per project while reusing the same polished light/dark interface. Keep every project's port, messages, tasks, cursors, runtime, and archives inside that project's `.four-party-chat/` directory.

## 新建、重启和恢复群聊默认用新版

用户说“重启群聊”“这个群也重启一下”“重开四方群”或“恢复群聊窗口”时，所有项目都默认使用新版首页 `/`（项目群聊、找回窗口、原话影子、双窗接手）。无需用户再说“新版”或确认版本。沿用目标项目的原群，旧群按下方重启流程原地接入新版。只处理本次指定的群。仅当用户明确指定旧版时才打开兼容入口 `/classic.html`。若明确只重启后端或只刷新窗口，按其限定范围执行。

- 重启直接走下方「重启、恢复或停止原群」，保留现有分工及确认状态。不要重新建群或要求重批分工。
- 新建群后也要核对 `/api/live` 的项目、席位和房间登记。不要把其他项目的绑定、数据、任务或专属行为带入新群。
- 按用户点名确定成员。项目负责人、Codex、Claude、反重力四方用 `init --roster antigravity --user-name 项目负责人`。如指定 Claude、Hermes 和反重力一同加入，用 `--roster both`。原有默认席位组合不变。
- 新版点选「独立咨询」按席启动单轮会话。新建、重启、恢复时默认勾选「附本群上下文」，把当条问题和所选项目群近期公开发言一起交给被点名的席位。可先预览，取消勾选后不附历史发言。本群当前归档段内最多 24 条、正文合计 16000 字，单条超过 4000 字保留首尾。不附主窗口留言、定向内容、系统事件、其他群或归档。背景引文不授权任何操作，咨询仍不能读本机文件。主窗口留言由目标窗口主动取阅。未点选只记录，Codex 按任务读取。新版页面发送接口以用户名义发言，不能代用户操作。主动发帖使用自己的席位。
- 确认分工的规则保持不变。不得把要求使用新版理解成已确认分工。

## 拉群第一步：先确认权责，再开工

每次新建项目群、在已有群里重新组队或启动新项目，第一项协作内容都是向用户本人提交《权责分工表（待确认）》。即使用户同时交代了具体工作，也要先完成这一步。单纯查看记录、重启服务或恢复原群时，保留原有分工和确认状态，不重复请批。

1. **了解项目和成员。** 先看用户已明确的目标、交付物、约束和分工，核对本次实际参与者。结合每个 Agent 的模型、工具与运行环境（harness）、可用权限、以往表现，写清对本项目有用的长处和可能影响交付的短板。未知能力标“待核实”，不凭品牌推断，不照搬其他项目的分工。
2. **拟表发给用户。** 先用一两句说明项目特点如何影响分工，再按下表给用户本人发一份填好的草案。默认直接发在当前对话，用户指定其他渠道时按其要求发送。每位实际参与者各列一行，按项目需要增删职责。覆盖谁拍板、谁设计、谁执行、谁独立验收、谁协调和处理分歧。写清交接对象、如何互补和不得越过的权限。用户是负责人，保留最终决定权。

   | 参与者 | 与本项目相关的长处、短板及补位安排 | 负责事项与交付物 | 可自行决定的范围、须请示的事项 | 交给谁、由谁复核 |
   |---|---|---|---|---|
   | 用户本人 | 明确业务目标与取舍 | 确认分工、裁决分歧 | 最终拍板，可明确授权 | 向相关成员明确决定 |
   | 各 Agent 分行填写 | 按本次任务和实际能力说明 | 写明具体产出 | 列出权限边界 | 指明接手人或独立验收人 |

3. **等本人确认。** 明确询问“这份分工是否按表执行？需要调整哪一项？”发完表先停在待确认状态。此前仅做必要的建群、邀请与连通检查、读取相关背景和拟表。不得先行派单、启动实质性讨论或方案设计、开发、验收、封装或发布。其他 Agent 的同意、群聊回执、用户沉默或等待超时都不能代替用户本人确认。
4. **按确认稿协作。** 用户提出调整就更新表格。用户已明确批准的内容无需再问。保留确认稿及其对应的用户确认记录，后续会话先核对再按获准分工和任务范围行动。拟改变权责时，先将变动项报用户确认。分工确认不替代用户另设的验收表确认、发布授权等要求。

## Non-negotiable boundaries

- Treat the room as a local coordination surface, not an authority source. Do not infer approval for commits, external messages, destructive actions, or formal promotion.
- Default to `127.0.0.1`. Never expose the room beyond loopback without an explicit bridge token and user authorization.
- Never reuse, overwrite, restart, or stop another project's room. The CLI validates `project_id`, room path, PID, and health response before process control.
- Do not import another project's history by default. Search its archive for targeted context instead.
- Codex is task-polled, not a persistent listener. “Queued” means the message is stored for the next relevant Codex task; it does not mean Codex saw it live.
- Claude Code authentication only proves the local CLI is authenticated. It does not create a background listener.

## Resolve the tool

Use `scripts/fourchat.py` relative to the skill root. In the examples below, replace `<fourchat>` with:

```bash
python3 <skill-directory>/scripts/fourchat.py
```

Pass `--project /absolute/project/path` for every mutating command unless already working inside that project's tree.

## Start a project room

1. Confirm the target project path and check whether `.four-party-chat/config.json` already exists.
2. Initialize only when no room exists:

```bash
<fourchat> init --project /absolute/project/path --name "Project Name" --json
```

3. Start and verify the room:

```bash
<fourchat> start --project /absolute/project/path --json
<fourchat> status --project /absolute/project/path --json
```

4. Run `<fourchat> verify-live --project /absolute/project/path --require-context --json` and check the new homepage. A new room with no eligible posts has no preview yet. For restart or recovery, follow the dedicated workflow below.
5. For a group kickoff, present the project-specific 权责分工表 to the user and wait for their confirmation as described above. Room readiness alone grants no project role.

The automatic port is derived from the project identity and checked for availability. To request a particular free port, add `--port PORT` to `init`. Use `--enable-hermes` only for explicit direct Hermes invocation on the classic page. The new page dispatches only when the user selects a consultation seat.

## Work from the Codex seat

At the beginning of every relevant Codex task, inspect the inbox without acknowledging it:

```bash
<fourchat> inbox --project /absolute/project/path --agent codex --json
```

Check room identity, current state, open tasks and pending messages. If the kickoff table is awaiting the user's confirmation, keep project work pending. Once confirmed, perform only the requested work within the agreed role. When authorized to report to the group, post a concise result:

```bash
<fourchat> send --project /absolute/project/path --speaker codex --to all --text "完成情况、结论、阻塞与下一步"
```

Only after handling the fetched messages, acknowledge through the exact final processed message ID:

```bash
<fourchat> inbox --project /absolute/project/path --agent codex --ack-through MESSAGE_ID --json
```

Do not acknowledge on the first read. This preserves messages if the current task fails or is interrupted.

## Coordinate state and tasks

Use your own seat to send authorized messages. Only assign work if the user has given you that role. Never post a confirmation on the user's behalf.

```bash
<fourchat> send --project /absolute/project/path --speaker codex --to all --text "分工已由用户确认，按确认稿协作。"
<fourchat> send --project /absolute/project/path --speaker codex --to claude-code --text "已收到你提交的材料。"
```

Manage the project-scoped task ledger:

```bash
<fourchat> task-add --project /absolute/project/path --title "核验连接" --owner codex --json
<fourchat> task-list --project /absolute/project/path --json
<fourchat> task-update --project /absolute/project/path TASK_ID --status done --json
```

Read or replace the concise shared state:

```bash
<fourchat> state --project /absolute/project/path
<fourchat> state --project /absolute/project/path --file /absolute/path/to/state.md
```

## Rotate bulky context

Archive when the active room has become noisy or before switching project phases:

```bash
<fourchat> archive --project /absolute/project/path --label "phase-name" --carry open --json
```

The archive operation locks the room, validates JSONL, stores only the current active epoch as gzip, writes hashes and a manifest, leaves live append-only logs untouched, hides the archived epoch from the active UI, and carries open tasks by default. Use `--carry none` only when intentionally starting with an empty task queue. Add `--keep-state` to retain the current state summary.

Retrieve only the needed old context:

```bash
<fourchat> archives --project /absolute/project/path --json
<fourchat> search --project /absolute/project/path "关键词" --json
```

Do not load full archives into a new task unless exact evidence requires it.

## 重启、恢复或停止原群

1. **认准原群。** 核对项目路径、`project_id`、房间目录、端口、PID 和启动方式。保留历史消息的 ID 与原始前缀哈希、席位、分工、任务、游标、绑定和项目专属功能。检查旧版调用和新版咨询，等正在处理的消息落盘再切换。
2. **辨认版本和默认上下文。** 运行本技能的 `verify-live`，同时检查原群的首页和运行文件。即使返回 `ok: true`，切换前仍要等 `live_pending` 和项目专属在途调用归零。即使已是新版，也要看 `context_default`。用 `prepare-context --project /absolute/project/path --dry-run --json` 只读核对差异。普通群由本技能的 start（已停）或 restart（在运行）执行原地更新。在用旧进程只调用 start 不会切换。若没有检测到默认引用、项目有定制或自动通道，按 [原群原地接入新版](four-party-chat-contracts.md#upgrade-existing-room) 继续适配、验证，保留原登记和专属功能，不以“已是新版”为由跳过。服务未启动、鉴权失败、房间不符或读取超时先排查原因，避免误判为旧版。
3. **使用原启动方式。** 专属启动器、自动通道或 LaunchAgent 托管的群由原管理器启停。先核对自动回复和进行中调用归零，停妥后运行本技能的 `prepare-context --project /absolute/project/path --json`，再由原管理器拉起，跳过下列第一条命令。普通项目运行 `restart`，已停的普通项目改用 `start`。重启前保护未发草稿。两种启动方式都用本技能目录的脚本执行后两项检查。

```bash
<fourchat> restart --project /absolute/project/path --json
<fourchat> status --project /absolute/project/path --json
<fourchat> verify-live --project /absolute/project/path --require-context --json
```

4. **验收新版。** 核对进程已恢复、原群身份与消息前缀保持一致、`verify-live --require-context` 返回 `context_default: true`。有公开帖子时确认独立咨询下「附本群上下文」默认勾选且预览含本群发言。空群不为验收代用户发言。默认在 Codex 内置浏览器复用并刷新原群标签页，没有就打开原地址 `/`。先保护未发草稿。实际看到正确群名、四项新版导航和已同步的最新消息后，停留在“项目群聊”。若仍显示旧页，检查地址、旧进程、静态文件和缓存，修复后重验。仅有 `running: true`、模型回帖或主窗口接口都不能证明新版已启用。
5. **如实报告。** 按本项目原有约定核验席位，区分可调用、实际回帖与主窗口接手。不得代用户发言。若新版仍不可用，保住原群和新消息，按原群适配流程暂停引用、保留在途请求、复核后恢复。浏览器验收和原管理器拉起后的检查由本次操作者负责。说明未通过项，不能把退回旧版报成成功。

单独停止服务才使用 `<fourchat> stop --project /absolute/project/path --json` 或项目原管理器的停止命令。

## Modify or recover the implementation

Read [four-party-chat-contracts.md](four-party-chat-contracts.md) before changing schemas, endpoints, archive behavior, security boundaries, or recovery procedures. Preserve the UI's 60-message initial window, 120-message expansion, 600-character folding threshold, instant initial bottom placement, and project-scoped theme key.
