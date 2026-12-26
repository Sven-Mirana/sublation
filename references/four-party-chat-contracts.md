# Four-party room contracts

**咨询数据范围**　即使不附群聊历史，模型仍会收到咨询指令、项目编号、群号、原帖编号、席位、任务名及当条问题。请使用不含敏感信息的项目和任务别名。

Use this reference for existing-room upgrades, integrations, schemas, security, archival behavior and recovery.

## Default front end (2026-12-18)

New and restarted rooms default to the live UI at `/`. The shared-history classic UI is available at `/classic.html`. The room-local runtime adds `room_classic.py`, `room_live.py`, `window.py`, `seat_clients.py`, `antigravity_main.py`, `live-bindings.json`, `app/live.{js,css}` and the optional append-only `data/room-live.v1.jsonl`. Participants and cursors reflect the selected roster. Antigravity rooms add the corresponding inbox, webhook and local-only main-window endpoint. Never copy identity bindings between rooms.
The live snapshot at `/api/live` includes a per-process request token. Do not log that token. Live POSTs require it, the project and the room ID. Only explicit structured consultation selections invoke seats. Main-window messages and unaddressed posts do not launch a process. Preserve the original messages, request events, bindings and cursors on restart. For maintenance, check for outstanding calls before stopping a live room.

<a id="upgrade-existing-room"></a>
## 原群原地接入新版

### 新建与重启默认引用项目群聊

以本技能的 scripts/fourchat.py 为入口。新群从当前模板生成。已有普通群不再 init。先保护草稿，使用 prepare-context --project 项目绝对路径 --dry-run --json 检查范围，重启前核对专属通道、队列和进程。普通群已停时 start，在运行时 restart。专属管理器或自动通道须先确认无在途操作，由原管理器停妥，运行 prepare-context --project 项目绝对路径 --json，再用原管理器拉起。最后对同一项目执行 verify-live --require-context --json，并确认新版首页显示正常。

- 新版「独立咨询」默认勾选，首次向所选席位附带时需确认。附带范围为当前归档段内同群最近的公开 message 和 reply，最多 24 条、正文合计 16000 字。超过 4000 字的单帖保留首尾。预览后本次引用固定，新帖可点“更新到最新”再预览。取消勾选后不附历史发言，页面重新打开后默认开启。未点名只记录，主窗口留言仍定向。独立咨询只读所附文字，无法访问本机文件。引文只是参考，不触发点名、执行、授权或接手。
- 只发本群公开发言，定向留言、主窗口留言、系统事件、旧归档和其他项目均不附带。公开发言如有敏感信息，发送者可预览并取消附带。无可引用发言时不显示开关。前端仅提交 context_ids，服务端按同群可见范围重算校验，保存原始提问和 context_ids_v1。重试、原话核验和接手沿用同一组原帖。旧请求不补写引用，旧接口未提供该字段仍只发当条。页面刷新后再验，不在用户群代发测试。
- 升级只写当前群。运行程序与原登记的备份放在本群 .before-context-*，upgrade.json 保存程序指纹、日志长度、前缀哈希及编号。V6.0 按登记版本与运行文件摘要核验，已知旧模板按完整清单升级；未知改动停止并单独复核。下列旧流程中的模板一律取本技能当前版，不能按旧快照恢复旧的“只传当条”行为。
- 若原群为未知定制版、特殊席位或专属自动桥，先保留原运行文件，按以下步骤对该群适配。将同一模板的公开筛选、引用校验、重试原话校验和前端预览合入隔离副本，检查旧程序的专属席位、主窗口、历史消息和自动转发条件。验证不重复投递后原地接入，失败不得强盖或换群。完成前不宣称已更新。回退时如已出现带引用的咨询，保留能校验 context_ids_v1 的后端，暂停新引用和带引用的重试。不得还原或删改消息日志。
- 若普通群升级后的新进程验收失败，确认是本次启动且日志无增量才自动还原原程序及先前运行状态。有新记录时保留兼容后端和记录，自动暂停引用。需要人工暂停时，核对原群身份，在该群 .four-party-chat 目录运行 `mkdir .context-paused`。刷新，验证 verify-live 显示 context_paused 为 true 且 context_default 为 false。此时仍能单条咨询，已在途的调用不会被撤回。修复后保持暂停标记，按原管理方式重启，检查 verify-live 的 context_supported 和 context_paused 均为 true，且没有在途咨询。确认运行与浏览器无故障后，才运行本技能的 resume-context --project 项目绝对路径 --json。它在暂停期间对原进程两次核验，再持锁确认进程、程序、绑定与消息没有变化，最后才解除暂停。任何一项未通过都保留标记，命令成功仅表明已解除暂停。再执行 verify-live --require-context 并刷新验收。暂停状态不能算作默认引用验收通过。
- 浏览器验收、原管理器和专属启动器均由本次操作者负责检查。若自动检查后发现错页、漏项、预览不符，或原管理器拉起后验收失败，立即在核准的原群目录创建上述暂停标记，确认后端接受暂停，暂不进行咨询。若后端未响应或未支持暂停，不把创建标记当成已经生效。保留全部日志和在途请求，待原管理器确认空闲后停妥。有增量仅修复兼容程序，无增量且前缀、备份和程序指纹无误才按 upgrade.json 恢复原程序，由原管理器拉起再验。不得用旧后端读带引用的新回帖。若再次验收失败，维持暂停或立即重新暂停，报告尚未恢复。普通群使用 --foreground 时也先做同样的运行核验，由前台命令等待子进程，server.pid 登记实际服务进程。

直连 Hermes 的旧群若存在无关联编号的 calling，不能用普通回复、超时推测或 webhook 抵消。先核实原进程及日志，确认没有在途请求再由原管理方式停止并按已停群 start 流程升级。不要删除残留记录或用时间推定已完成。

### 原登记和项目专属适配

使用本技能的 `scripts/fourchat.py verify-live --project /absolute/project/path --json` 只读检查。它核对正在运行的服务、房间登记、席位和首页资源，不发消息。另查项目自己的待处理队列和用户可见窗口。缺少 `room_ui` 标记不能单独判定版本。

1. 先区分旧程序、已装新版但进程未重启、浏览器仍停在旧页、已有新版文件损坏这几种情况。比对原服务和 `assets/room-template/`。已有新版优先恢复原运行文件和正确入口。切勿对已有目录执行 `init`。
2. 确认需要接入时，先备份本项目将变动的程序、前端、配置和已有登记，记下文件哈希和服务管理方式。保存消息与事件日志的字节长度、前缀哈希及 ID，保留任务、游标、归档、接手记录和在途回复。先在隔离副本验证，避免真实调用、重复投递或改写业务数据。
3. 对兼容的原服务，可把原处理器和首页保留为 `room_classic.py` 和 `app/classic.html`，保留配套资源，接入模板的 `server.py` 包装层、`room_live.py`、`seat_clients.py`、`window.py` 和 `app/{index.html,live.js,live.css}`。核对本群的端口、身份、角色、模型、授权、桥接、主窗口和启动参数。专用服务按实际接口适配，不能整目录覆盖、删席、降配或改用另一群。
4. 仅首次登记时，用 `room_live.binding` 从实际项目的 `.four-party-chat` 计算 `live-bindings.json` 的 `identity`，`legacy` 默认空对象。已有登记须核对并保留，任何旧回帖关联都需要本群可核实的依据。不要重写旧消息。按模板设置 `room_ui` 并检查服务与项目 CLI 的收件箱过滤，防止普通记录、独立咨询被旧适配器重复转发。留言由指定主窗口主动取阅。若原群启用了 `antigravity_auto`，先适配转发条件，验证每条消息只走预期通道，不静默关闭原功能或绕过重复调用保护。
5. 在切换前再次确认无进行中的调用，包括 `/api/live` 的 `requests[].jobs` 中的 `queued` 和 `running`。使用本项目原启动器，检查进程、历史前缀、绑定、`verify-live` 和可见首页。若发生故障，保留新增写入，仅回退与当前数据兼容的程序改动，修复后再验。

## Project layout

Initialization creates only this project-local tree:

```text
<project>/.four-party-chat/
├── config.json
├── server.py
├── app/
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── data/
│   ├── messages.jsonl
│   ├── tasks.jsonl
│   ├── workspace.md
│   ├── context.json
│   ├── session.json
│   ├── server.log
│   ├── cursors/{codex,hermes,claude-code}.json
│   └── archives/<archive-id>/
├── logs/server.log
└── run/server.pid
```

`config.json` binds the immutable project identity, real project path, loopback host, port, and optional Hermes adapter. `session.json` owns display names and visible room branding. Runtime data never belongs in the installed skill directory.

## Message contract

`messages.jsonl` is append-only. Each line is one UTF-8 JSON object:

```json
{
  "v": 1,
  "id": "millis-random-speaker",
  "timestamp": "RFC3339 UTC timestamp",
  "project_id": "slug-pathhash",
  "speaker": "user|codex|hermes|claude-code|system",
  "audience": "all|user|codex|hermes|claude-code",
  "kind": "message|reply|room_created|archive_notice",
  "text": "message body",
  "source": "web|fourchat-cli|local adapter",
  "delivery": "recorded|queued|calling|replied"
}
```

Messages to an agent are `queued` until that agent reads them. Cursors are stored independently per agent and must advance only after handling. Agent-authored replies are not counted as that same agent's pending inbox.

## Task contract

`tasks.jsonl` is an append-only event log. The latest event for a `task_id` is its current value:

```json
{
  "v": 1,
  "id": "millis-random-task",
  "timestamp": "RFC3339 UTC timestamp",
  "event": "upsert|carry",
  "task_id": "task-random",
  "title": "work item",
  "status": "todo|doing|blocked|done|cancelled",
  "owner": "root|codex|hermes|claude-code",
  "note": "optional detail"
}
```

The active queue contains `todo`, `doing`, and `blocked`. Archive rotation with `--carry open` appends carry events after the new task cutoff.

## HTTP contract

Read endpoints:

- `GET /api/health`: process and project identity, path, counts, port, adapter status.
- `GET /api/snapshot`: recent active messages, state, rendered open tasks, session, and delivery states.
- `GET /api/{codex,hermes,claude-code}-inbox`: authenticated local adapter inbox.

Write endpoints:

- `POST /api/messages`: requires an explicit agent speaker. Browser users post via the live UI or /api/classic/send. Report retries must match the original message exactly. Direct agent targets return HTTP 202.
- `POST /api/hermes`: invoke Hermes only when the adapter is enabled.
- `POST /api/hermes-webhook` and `/api/claude-code-webhook`: append local adapter replies.

All API requests, including all GET and POST requests, require `FOURCHAT_BRIDGE_TOKEN` when configured. Non-loopback binding is rejected without a token. The bundled browser UI is designed for the default loopback mode; do not weaken the boundary to make LAN access convenient.

## Archive contract

An archive directory contains:

```text
MANIFEST.json
SHA256SUMS
messages.jsonl.gz
tasks.jsonl.gz
config.json
session.json
context.json
workspace.md
cursors/
```

The archive scope is the current active epoch, not the cumulative live log. `MANIFEST.json` records counts, cutoffs, raw archived payload hashes, UI/runtime hashes, task carry mode, and that live logs were untouched. `SHA256SUMS` covers every staged archive file except itself.

Archive creation must remain non-destructive:

1. Acquire `.four-party-chat/data/.lock`.
2. Parse and validate both live JSONL logs.
3. Materialize the current active epoch and current open tasks.
4. Stage gzip snapshots, metadata, and checksums in a temporary directory.
5. Verify every checksum and atomically publish the archive directory.
6. Atomically advance context cutoffs without truncating live logs.
7. Reset state unless `--keep-state`, append open-task carry events, then append an archive notice.

Never delete or truncate `messages.jsonl` or `tasks.jsonl` during ordinary rotation.

## Recovery

Use the least invasive recovery level:

1. Context recovery: list archives, search a narrow query, and read only matching lines.
2. UI recovery: first check the active tab and service identity. Follow the existing-room procedure above for a version mismatch. Restore only the affected matching runtime or UI files. Preserve active bindings and all data.
3. Data disaster recovery: require explicit user authorization. Stop the verified room, copy current data to a timestamped backup, verify `SHA256SUMS`, decompress into new temporary files, parse every JSONL line, and atomically replace only the confirmed damaged targets.

An archive is evidence and rollback material, not approval to restore, overwrite, delete, or publish anything.

## UI invariants

- No fixed project name, archive cutoff, old message ID, or fixed port.
- Initial active window: 60 messages; expansion step: 120.
- Messages over 600 characters are folded by default.
- Initial placement uses instant scrolling; loading earlier messages preserves viewport position.
- Theme key is `fourchat:<project_id>:theme`.
- Codex visibly says task-polled or shows the pending count; service health must never be presented as Codex live presence.
- Claude Code distinguishes authenticated CLI state from queue delivery.
- Missing Hermes or Claude tools degrades to queue-only without breaking snapshots.
