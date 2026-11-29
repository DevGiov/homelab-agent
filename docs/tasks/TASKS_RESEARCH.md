# Async tasks, delegation and "projects" for a personal assistant agent

Research date: 2026-11-30. Every fact below was read on the cited page on that date unless marked otherwise.

Confidence tags:
- **[O]** official spec or vendor documentation
- **[V]** vendor blog or announcement
- **[T]** third-party (blog, forum, mirror)
- **[U]** not verified on a primary page; treat as a lead only

Pages rarely carry a date. When a page shows none, the version is given instead (spec revision, CLI version named on the page), or "undated, read 2026-11-30".

---

## 1. Delegation protocols and their task lifecycle

### 1.1 A2A (Agent2Agent)

- **Version and governance.** Spec 1.0.0 is "latest released", after 0.3.0, 0.2.6 and 0.1.0. [O] https://a2a-protocol.org/latest/specification/ (undated). v1.0, the first stable spec, shipped in March 2026. Google donated A2A to the Linux Foundation after launching it in April 2025. On 2026-08-17 it became a hosted project of the Agentic AI Foundation (AAIF), the Linux Foundation body that also hosts MCP. [V] https://aaif.io/blog/a2a-joins-aaif (2026-08-17). IBM's *Agent Communication Protocol* (also "ACP", not to be confused with Zed's) merged into A2A in Aug 2025. [V] https://research.ibm.com/projects/agent-communication-protocol (search snippet only, page not opened) [T/U]
- **Task states** (`TaskState`): `SUBMITTED`, `WORKING`, `INPUT_REQUIRED`, `AUTH_REQUIRED` (non-terminal; the last two are "interrupted" states), and the terminal `COMPLETED`, `FAILED`, `CANCELED`, `REJECTED`. `REJECTED` means the agent declined to do the task. [O] spec 1.0
- **Methods (1.0, PascalCase on every binding):** `SendMessage` (blocking by default, `returnImmediately` for non-blocking), `SendStreamingMessage`, `GetTask`, `ListTasks`, `CancelTask`, `SubscribeToTask` (replaces the old `tasks/resubscribe`; its first event is the current Task, and the stream ends at a terminal state), `GetExtendedAgentCard`, and `Create/Get/List/DeleteTaskPushNotificationConfig`. [O] spec 1.0 §9
- **Streaming** uses SSE (`text/event-stream`), and each event is a `StreamResponse`. `TaskStatusUpdateEvent` carries taskId, contextId, status and metadata, with no `final` flag in 1.0. `TaskArtifactUpdateEvent` carries `append` and `lastChunk`. [O]
- **Push notifications** are webhook POSTs with `Content-Type: application/a2a+json` and an `Authorization` header built from `AuthenticationInfo{scheme, credentials}`. Delivery is at-least-once: clients must be idempotent and validate the task id. The agent must set `pushNotifications: true` in its Agent Card. [O]
- **Cancel** is best effort. A terminal task returns `TaskNotCancelableError`, and repeating a cancel is idempotent. [O]
- **Modify or continue.** `contextId` groups the tasks of one conversation. Sending a message with an existing `taskId` continues or refines that task, for example to answer `INPUT_REQUIRED`. A client cannot mint a taskId to create a task. A mismatched contextId/taskId pair must be rejected. Use `referenceTaskIds` to point at related tasks, for example "redo task X with this change". [O]

### 1.2 MCP Tasks (long-running tool calls)

The design changed between two spec revisions, so check which one a server speaks.

- **2025-11-25 revision:** Tasks are part of the core spec and marked **experimental**. [O] https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks
  - Negotiation: a capability `tasks.requests.tools.call` plus a per-tool `execution.taskSupport` of `required`, `optional` or `forbidden`.
  - Creation: the requestor adds `task: {ttl}` to `tools/call`, and the server returns `CreateTaskResult` at once with `taskId`, `status: working` and `pollInterval`.
  - Methods: `tasks/get` (poll), `tasks/result` (blocks until terminal), `tasks/list`, `tasks/cancel`. The optional notification is `notifications/tasks/status`, which clients must not rely on.
  - States: `working`, `input_required`, and the terminal `completed`, `failed`, `cancelled`.
  - Cancel: the server must move the task to `cancelled` before responding, and it stays `cancelled` even if the execution goes on to finish.
  - A provisional `_meta` key, `io.modelcontextprotocol/model-immediate-response`, lets the server give the model an immediate placeholder result. This is exactly the "return control to the model while the job runs" pattern.
- **2026-07-28 revision (the current one per the versioning page):** Tasks moved out of core into an official extension, `io.modelcontextprotocol/tasks` (spec in github.com/modelcontextprotocol/ext-tasks). [O] https://modelcontextprotocol.io/specification/2026-07-28/changelog and https://modelcontextprotocol.io/specification/2026-07-28/basic/utilities/tasks
  - Removed: blocking `tasks/result` and `tasks/list`. Kept: polling with `tasks/get`, whose terminal response now holds `result` or `error`.
  - New: `tasks/update` carries `inputResponses` for `input_required`, using the `inputRequests` map in `tasks/get`.
  - The server decides per request whether to return a task (`resultType: "task"`), with no per-tool opt-in. Push updates use `notifications/tasks` through `subscriptions/listen`.
  - Cancel is cooperative: the server acknowledges, but the task may still end non-`cancelled`.
  - Same revision: protocol sessions and the `initialize` handshake are removed, Roots/Sampling/Logging are deprecated (pass directories as tool parameters instead of Roots), and SSE resumability is removed.
  - Client support varies; the client matrix is at https://modelcontextprotocol.io/extensions/client-matrix (not opened) [U].
- **Claude Code** documents "MCP tasks that run on the server" and the automatic backgrounding of long MCP calls. In `-p` mode a remote task keeps running, but an auto-backgrounded call's result is lost when the run exits. [O] https://code.claude.com/docs/en/headless

### 1.3 ACP (Agent Client Protocol, Zed) for driving coding agents

- **Protocol.** JSON-RPC over stdio, `protocolVersion: 1`. [O] https://agentclientprotocol.com/protocol/session-setup and https://agentclientprotocol.com/protocol/prompt-turn (undated)
  - Sessions: `session/new {cwd (absolute), mcpServers[]}`; `session/load` (needs `loadSession`, replays history as `session/update`); `session/resume` (needs `sessionCapabilities.resume`, no replay); `session/close`.
  - Turn: `session/prompt` with ContentBlocks. Progress arrives as `session/update` notifications: `agent_message_chunk`, `agent_thought_chunk`, `plan`, `tool_call`, `tool_call_update`, plus `plan_update`, `usage_update`, `notice`, `compaction_update` and others.
  - Stop reasons: `end_turn`, `max_tokens`, `max_turn_requests`, `refusal`, `cancelled`.
  - Cancel: the client sends a `session/cancel` notification and must answer every pending `session/request_permission` with `cancelled`. The agent must end the turn with `stopReason: cancelled`, never with an error.
  - Permissions: `session/request_permission` goes from agent to client.
  - There is no "steer" method in the spec pages read: mid-turn redirection is cancel plus a new prompt. **[O, by absence; re-check the full schema]**
- **Agents listed on agentclientprotocol.com/overview/agents** (52 entries, read 2026-11-30) [O]:
  - Through an adapter: Claude Agent (Zed's `claude-agent-acp`), Codex CLI (`codex-acp`), Pi, Bub.
  - No adapter noted: Gemini CLI, OpenCode, Goose, Cline, Cursor, GitHub Copilot (preview), Junie, Kiro CLI, Kimi CLI, Qwen Code, Mistral Vibe, OpenHands, Factory Droid, Augment, Docker cagent, Hermes Agent, OpenClaw and others.
  - Grok Build appears only as a link next to Cursor, so its native support is unknown [U]. Antigravity CLI is not on the list [U].
- **Gemini CLI** starts with `gemini --acp` (an older reference uses `--experimental-acp`). It supports initialize, authenticate, newSession, loadSession, prompt, cancel, `setSessionMode` (approval level) and `unstable_setSessionModel`. [O] https://geminicli.com/docs/cli/acp-mode/ (updated 2026-04-10). The same page says Gemini CLI was **replaced by Antigravity CLI for the unpaid tier and Google One users on 2026-06-18**.
- **OpenCode** starts with `opencode acp`. It supports session create/load/resume/fork/list/close/delete, permission prompts, forms, cancellation, stdio and HTTP MCP from the client, and forwards child-session (subagent) updates. Limits: one prompt per session at a time, and only `session/load` replays history. [O] https://opencode.ai/docs/acp/ (undated)

### 1.4 Native control protocols (richer than ACP for steering)

- **Codex App Server** speaks JSON-RPC 2.0 over stdio (default), a Unix socket, or WebSocket (experimental). [O] https://learn.chatgpt.com/docs/app-server (undated; developers.openai.com/codex/* now redirects to learn.chatgpt.com)
  - Methods: `thread/start`, `thread/resume`, `turn/start`, `turn/steer` (adds input to the active turn and needs a matching `expectedTurnId`), `turn/interrupt`.
  - Approvals: server-to-client requests such as `item/commandExecution/requestApproval`.
  - `turn/completed` reports a status of `completed`, `interrupted` or `failed`.
  - Auth modes: `apikey`, `chatgpt`, `chatgptDeviceCode`, `chatgptAuthTokens` (experimental).
  - The summary also reported a note that app-server auth "has never been permitted for commercial or hosted services". **[U: wording not checked verbatim]**
- **Claude Agent SDK streaming input.** A message sent during tool calls reaches Claude after those calls finish, within the same turn, and the `SDKUserMessage.priority` field sets when it is read. `interrupt()` ends the response with `error_during_execution`, and messages Claude had not yet read are delivered after it. Messages correlate to results through `uuid` and `user_message_uuids`. [O] https://code.claude.com/docs/en/agent-sdk/streaming-vs-single-mode
- **OpenCode server HttpApi (experimental).** [O] https://opencode.ai/docs/server/
  - `POST /api/session/{id}/prompt` queues a message and returns at once.
  - `POST /api/session/{id}/interrupt`: `resume=true` continues with pending "steer items".
  - Durable event log: `GET /api/experimental/session/{id}/log?follow=true`.
  - Permission replies: `POST /api/session/{id}/permission/{requestID}/reply`.
  - Pairing auth: `POST /api/pair`.

### 1.5 Which fits where (recommendation, my judgement)

- **(a) Our own sub-agents (same codebase).** Do not put a wire protocol between the manager and in-process workers. Use a **durable task table whose state machine copies A2A's**: submitted, working, input_required, auth_required, completed, failed, canceled, rejected. Give it A2A's `contextId`/`taskId`/`referenceTaskIds` and an append-only event log that the channels subscribe to (SSE for the web UI, push for Telegram and voice). That keeps the option open to expose a worker as an A2A agent later, for example on another host. Use **MCP Tasks** only where the boundary is already MCP (homelab MCP servers with long jobs). Target the 2026-07-28 extension shape, which is poll `tasks/get` plus `tasks/update`, and keep a fallback for 2025-11-25 servers.
- **(b) External coding CLIs.** Use **ACP as the common adapter**. One client can drive Gemini CLI, OpenCode, Claude (through `claude-agent-acp`) and Codex (through `codex-acp`), and ACP already covers sessions, cwd, MCP injection, plans, tool-call updates, permission requests and cancel. Where mid-run **steering** matters, use the native path: Codex `turn/steer`, Agent SDK streaming input with `priority`, or OpenCode steer items. ACP alone gives only cancel and re-prompt. Antigravity has no ACP entry, so drive it through `agy -p --output-format stream-json`, subject to the policy limits in §6.

---

## 2. "User sends a new message while a run is in progress"

### 2.1 LangGraph / LangSmith Agent Server "double texting"

This is a server feature, not part of open-source LangGraph. [O] https://docs.langchain.com/langsmith/double-texting (undated). The parameter is `multitask_strategy`:

| Strategy | What it does | What happens to the first run |
|---|---|---|
| `enqueue` (**default**) | Runs the new input after the current run | Finishes normally |
| `reject` | Refuses the new run | Finishes normally |
| `interrupt` | Stops execution, keeps the progress so far, inserts the new input and continues | Kept in the DB with status `interrupted`. The graph must cope with half-done tool calls |
| `rollback` | Stops and reverts all progress, including the original input, then runs the new input from the initial state | "completely deleted from the database and cannot be restarted" |

Sources: [O] https://docs.langchain.com/langsmith/interrupt-concurrent and https://docs.langchain.com/langsmith/rollback-concurrent

### 2.2 Coding agents

- **Claude Code (interactive)** [O] https://code.claude.com/docs/en/interactive-mode (versions on page up to v2.1.314)
  - **Queueing:** Enter while Claude works queues the message. If Claude is running tool calls, the message is passed in **as soon as those calls finish, within the same turn**. Commands and `!` shell commands wait for the end of the turn.
  - **Send now:** `Ctrl+Enter` / `Ctrl+X Ctrl+S` (v2.1.275+) sends the queue at once, interrupting the turn when needed.
  - **Interrupt:** Esc stops the response mid-turn, "Claude keeps the work done so far", and then sends the queue.
  - **Take back:** Up takes queued entries back for editing.
  - **Side questions:** `/btw` asks one with no tools and does not interrupt the turn.
- **Claude Code subagents** [O] https://code.claude.com/docs/en/sub-agents
  - Running subagents are steered with `SendMessage`, and stopped with `TaskStop` or the SDK's `stop_task`.
  - A subagent stopped by the user does not auto-resume.
  - A completed subagent can be resumed with its full history.
- **Codex CLI:** Enter steers (injects into the current turn), Tab queues for the next turn. The default reportedly changed in early 2026, and the IDE extension's default differs. [T] https://codex.danielvaughan.com/2026/03/29/codex-cli-mid-turn-steering/ and https://www.memorylake.ai/en/blogs/codex-steer-vs-queue. The protocol-level equivalent `turn/steer` is [O] (§1.4).
- **GitHub Copilot SDK.** [O] https://docs.github.com/en/copilot/how-tos/copilot-sdk/features/steering-and-queueing
  - `mode: "enqueue"` (default) is FIFO, one full turn per item.
  - `mode: "immediate"` is injected before the next LLM request in the current turn. It is best effort, and if a tool call has already started it applies after that call.
  - A steer message still pending when the turn ends moves to the front of the queue.
  - The docs advise aborting and starting fresh for a big change of direction.
- **OpenAI Agents SDK (Python).** [O] https://openai.github.io/openai-agents-python/streaming/ and https://openai.github.io/openai-agents-python/human_in_the_loop/
  - `result.cancel()` is immediate; `result.cancel(mode="after_turn")` lets the turn finish first.
  - New input arriving before a resume: `result.to_state()`, then `state.add_input(...)`, then resume. "The runner admits the staged input immediately before the next model call."
  - Approvals use `needs_approval` and `result.interruptions`. For long waits, `RunState.to_string()` / `from_string()` serialise the state, which is unauthenticated and must be stored server-side.
- **Claude Managed Agents.** [O] https://platform.claude.com/docs/en/managed-agents/events-and-streaming (beta header `managed-agents-2026-04-01`)
  - A `user.message` sent while the agent runs is **queued**; its `processed_at` stays null until it is consumed.
  - `user.interrupt` followed by `user.message` redirects. A model response stops immediately, but the interrupt "can take longer to apply while tool calls are running". The idle event then reports `stop_reason.type: end_turn`.
  - Idle stop reasons: `end_turn`, `requires_action`, `budget_reached`.
- **OpenHands SDK:** `Conversation.send_message()` adds the message to the event list at once, and the next `Agent.step()` processes it. [O] https://docs.openhands.dev/sdk/guides/convo-send-message-while-running (undated)
- **Devin API:** sessions report the status `blocked` (waiting for the user). Sending a message to a suspended session resumes it. [O, search snippets of] https://docs.devin.ai/api-reference/v3/sessions/post-organizations-sessions-messages [partly U]

### 2.3 Semantics: modify, restart, cancel, revert (synthesis)

The products above converge on four distinct operations. Model them explicitly:

1. **Steer (amend)** adds an instruction to the running task. The worker sees it at its next model call, after any in-flight tool call (Claude Code, Copilot, Codex `turn/steer`, OpenAI `add_input`). It is cheap and keeps the work done so far. It suits refinements ("also invite Marco").
2. **Queue** runs the message after the current task. It is LangGraph's default and Claude Code's for commands.
3. **Interrupt and continue** stops now, keeps the partial state, and continues with the new input (LangGraph `interrupt`, Managed Agents `user.interrupt`). The worker must handle half-done tool calls.
4. **Cancel / rollback** throws the run away. LangGraph `rollback` deletes the run's state, but **it does not undo external side effects**: a calendar event already created stays created.

Undoing real-world effects needs **compensation**, not rollback. [O] Microsoft, Compensating Transaction pattern: https://learn.microsoft.com/en-us/azure/architecture/patterns/compensating-transaction (ms.date 2026-04-16, updated 2026-11-24)

- Record each completed step together with its undo action.
- Compensations are application-specific, may run in a different order or in parallel, and must be idempotent and resumable.
- Retry transient errors before compensating.
- Define **points of no return** and put irreversible steps after all validations.
- Put a human in the loop for high-impact or ambiguous cases.

For the assistant this means:

- Every side-effecting tool (calendar, Home Assistant, email, git push) declares whether it is reversible and what its inverse is ("delete event id X").
- The task log stores `{step, effect_id, compensation}`.
- "Revert that" runs the compensations newest-first after confirming with the user.
- Irreversible tools (sending email, payments) require confirmation before execution, never after.
- Cancellation is cooperative everywhere: A2A, MCP and ACP all make it best effort. The task record therefore needs a `cancel_requested` flag that is separate from the final `canceled` state, and the UI must handle "cancelled, but step 3 had already run".

---

## 3. Background sub-agents in practice: what the manager holds and what the worker gets

- **Claude Code subagents.** [O] https://code.claude.com/docs/en/sub-agents
  - **Context:** a normal subagent starts with a fresh context. It does not see the conversation; it gets its own system prompt, the task message the parent wrote, the CLAUDE.md files (unless `omitClaudeMd`), a git status snapshot, the skills listed for it, and a roster of named agents. A **fork** inherits the whole parent conversation instead.
  - **Background mode:** subagents run concurrently. Their permission prompts surface in the main session, and they get a smaller tool set.
  - **Results:** a background result arrives as a **completion notification in a later turn**, and the parent does not invent progress meanwhile.
  - **Worktree isolation:** `isolation: worktree` gives the subagent a temporary git worktree branched from the default branch.
  - **Headless runs:** a `claude -p` run waits up to 10 minutes of idle time for background work (`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS`). [O] https://code.claude.com/docs/en/headless
- **Claude Managed Agents** (beta). [O] https://platform.claude.com/docs/en/managed-agents/overview
  - Concepts: Agent, Environment (cloud or self-hosted sandbox), Session, Events (SSE).
  - Sessions are stateful, can be steered or interrupted, take a `budget` (they idle with `budget_reached`), and support scheduled deployments (cron).
  - Outputs are written to `/mnt/session/outputs/` and fetched with the Files API (`scope_id` = session).
  - **Outcomes** [O] https://platform.claude.com/docs/en/managed-agents/define-outcomes:
    - `user.define_outcome {description, rubric (markdown, required), max_iterations (default 3, max 20)}`.
    - A grader in a **separate context** evaluates after each iteration.
    - `span.outcome_evaluation_end.result` is one of `satisfied`, `needs_revision`, `max_iterations_reached`, `failed` or `interrupted`.
    - One outcome at a time; outcomes can be chained.
  - This is a ready-made "definition of done" format for project tasks. Not eligible for ZDR, except when self-hosted.
- **LangGraph / LangSmith.** Background runs: `runs.create` returns at once, then `runs.join` / `runs.get` (status `pending`, then `success`), with a `webhook` field in the payload. [O] https://docs.langchain.com/langsmith/background-run. Crons: `crons.create_for_thread` (each run appends to the thread) or `crons.create` (a new thread each time, deleted by default; `on_run_completed`). Times are UTC. [O] https://docs.langchain.com/langsmith/cron-jobs
- **Letta.**
  - Sleep-time agents share memory blocks with the primary agent and run every N steps (`sleeptime_agent_frequency`, default 5). [T/U] search snippets of https://docs.letta.com/guides/agents/architectures/sleeptime/index.md; research blog 2025-04-21 https://letta.com/blog/sleep-time-compute [V, not opened].
  - The current page at that URL is titled "Memory & dreaming": background subagents "review recent conversations, consolidate useful lessons, and update memory without interrupting your active work", on a step count or at compaction, stored in a git-backed MemFS. [O] https://docs.letta.com/guides/agents/architectures/sleeptime (undated)
  - The API has evidently changed. Check before use.
- **Codex.** `codex cloud` (experimental, alias `cloud-tasks`) browses and runs Codex Cloud tasks from the terminal. `codex apply` applies the latest diff from a cloud task locally. [O, search snippet of] https://developers.openai.com/codex/cli/reference [partly U]. Cloud features reportedly need ChatGPT sign-in rather than an API key. [T]
- **Devin:** v1 asks for `structured_output` by putting a JSON schema in the prompt, and the result is read from the session object. [O snippet, partly U]

**Handoff pattern (synthesis).**

- **The manager keeps:** the user conversation, preferences and memory, the task registry, and the channel subscriptions.
- **The worker gets a self-contained brief:** goal, definition of done (rubric), workspace path, allowed tools, budget, and pointers to files rather than pasted content. This is how Claude Code subagents, Managed Agents outcomes and ACP `session/new {cwd, mcpServers}` all work.
- **The worker returns:** a final digest, artifacts as files, and a structured status. Claude Code, Codex and Antigravity can each enforce structured output with `--json-schema` or `--output-schema`.
- **The manager re-phrases the result** for the channel.
- **The MCP 2026-07-28 deprecation of Roots** points the same way: pass directories explicitly.

---

## 4. Voice agents and long-running tools

- **LiveKit Agents, async tools.** [O] https://docs.livekit.io/agents/logic/tools/async (rendered 2026-11-29)
  - A tool becomes non-blocking at its first `ctx.update()`, and the agent waits for that first update so the user hears an acknowledgement.
  - `ctx.update(msg)` puts progress into the chat context and the LLM voices it. `ctx.with_filler()` plays filler audio without the LLM.
  - The return value is announced as a follow-up reply **once the agent is idle**, with a different template if newer messages have arrived since.
  - Cancellation: `ToolFlag.CANCELLABLE` gives the LLM `get_running_tasks` and `cancel_task`.
  - Filler plays only in quiet pauses. `ctx.foreground()` blocks other agent speech for interactive steps.
- **Pipecat.** [O] https://docs.pipecat.ai/pipecat/learn/function-calling (undated)
  - `cancel_on_interruption=False` makes a call async: the conversation is not held while it runs.
  - Progress: `FunctionCallResultProperties(is_final=False)`. Per-call `timeout_secs`; on timeout the bot can say the call did not finish.
  - `cancellable_by_llm=True` adds a `cancel_<name>` tool and replaces `enable_async_tool_cancellation`, which is deprecated and removed in 2.0.0.
  - A late result is injected as a developer message that triggers new inference. `run_llm=False` or returning `None` finishes silently.
  - Filler: push a `TTSSpeakFrame` from the handler.
- **OpenAI Realtime.** gpt-realtime (2025-08-28): "Long-running function calls will no longer disrupt the flow of a session." [V] https://openai.com/index/introducing-gpt-realtime/. Developers report that a `function_call_output` item does not trigger a reply by itself; send `response.create` separately. [T] community.openai.com threads
- **Home Assistant Assist.**
  - `assist_satellite.announce` (speak a message), `assist_satellite.start_conversation` (speak, then listen: `start_message` or `start_media_id`, `extra_system_prompt`, `preannounce`, `preannounce_media_id`), and `assist_satellite.ask_question` (ask and return the answer). [O] https://www.home-assistant.io/actions/assist_satellite.start_conversation/ and https://www.home-assistant.io/integrations/assist_satellite/ (the Assist Satellite entity dates from 2024.10)
  - `start_conversation` needs a pipeline whose conversation agent supports conversations (an LLM agent such as OpenAI or Google); the built-in Assist agent does not yet. [O]
  - A tool timeout: pipeline debug traces show `timeout: 300` on the runner. [T/U]

**Pattern for our voice channels (synthesis).**

1. On delegation, answer within about 1 s with a short acknowledgement that names the task ("OK, I'm adding the three events; I'll tell you when it's done"), then end the voice turn so the satellite stops listening.
2. Speak no progress unless asked or unless the task needs input. For `input_required`, use `ask_question` / `start_conversation` with an `extra_system_prompt` naming the task id, so a short "yes" maps to it.
3. On completion, call `announce` with a one-sentence digest, or hold it in a "pending notifications" list that the manager reads out at the start of the next voice turn when the user is mid-conversation or in do-not-disturb. This is LiveKit's "deliver when idle, re-template if newer messages arrived" rule.
4. Mirror every announcement to Telegram or the web UI as the durable record.

---

## 5. "Projects": planning workspaces and task graphs

- **Beads (`bd`)** [O] https://github.com/steveyegge/beads (README, undated)
  - A graph issue tracker for agents, stored in **Dolt** (a versioned SQL database): embedded under `.beads/embeddeddolt/` with one writer, or a `dolt sql-server` for several writers. `.beads/issues.jsonl` is only an export.
  - Dependency types: blocks, parent-child, related, relates-to, duplicates, supersedes, replies-to.
  - `bd ready` lists unblocked work, `bd update <id> --claim` claims a task atomically, `bd prime` gives workflow context, and `bd remember` stores project facts. Output can be JSON.
- **Taskmaster** (`task-master-ai`) [O] https://github.com/eyaltoledano/claude-task-master (README, undated)
  - `parse-prd` turns a PRD into tasks with dependencies; `next` and `expand` (into subtasks) follow, and complexity analysis is available through MCP.
  - It runs as an MCP server (`npx -y task-master-ai`) for Cursor, Windsurf, VS Code, Claude Code, Amazon Q and others. PRD at `.taskmaster/docs/prd.txt`.
- **Claude Code Tasks** (`TaskCreate`/`TaskGet`/`TaskUpdate`/`TaskList`, statuses pending, in_progress, completed, deleted). [O] https://code.claude.com/docs/en/agent-sdk/todo-tracking
  - Since v2.1.268 they are **on by default only for Opus 4.7, Sonnet 4.6, Haiku 4.5 and earlier**, because "newer models track multi-step work without a written todo list". Opt in with `CLAUDE_CODE_ENABLE_TODO_TOOLS=1`.
  - Sharing a list across sessions with `CLAUDE_CODE_TASK_LIST_ID` and `blockedBy` dependencies are described only by third parties. [T] https://dev.classmethod.jp/articles/claude-code-tasks-system/
- **Managed Agents outcomes:** a rubric is a markdown "definition of done" graded in a separate context (§3).
- **Spawning external agents in a shared workspace:**
  - ACP `session/new` takes an absolute `cwd` and `additionalDirectories`.
  - Claude Code: `--add-dir`, `isolation: worktree`, and `--bare` to skip ambient config.
  - Codex: `-C <dir>`, `--sandbox workspace-write`, and `--trust` before project config loads.
  - OpenCode: config is resolved from the working directory.
  - Antigravity: `--sandbox` and `permissions.allow` (e.g. `write_file(src/)`).

**Recommendation (synthesis).** Use a hybrid.

- Keep the **task graph and states in the database** (the assistant already has a backend). It must be queryable by every channel, support atomic claims, and drive notifications, which is the reason Beads moved from JSONL to Dolt.
- Keep **context in files** in a per-project workspace directory, because every external CLI reads files natively and they diff well in git: `AGENTS.md` (rules), `plan.md` (ordering and rationale), `specs/` and `research/` (gathered context), and `tasks/<id>/brief.md` and `report.md`.
- Each task record points to its brief, and a worker is spawned with `cwd` set to the project directory, or to a git worktree for code tasks.
- "Research and plan before executing" becomes a project state (draft, researched, planned, approved, executing, done) gated by user approval, with the plan stored as a file the user can edit.

---

## 6. Headless and unattended use policies (current, sourced)

- **Claude Code / Agent SDK** (Anthropic)
  - Headless is `claude -p`, with `--output-format json|stream-json`, `--json-schema`, `--resume <session_id>`, `--permission-mode auto|dontAsk|acceptEdits`, and `--permission-prompts none` (v2.1.259+) for unattended runs. Since v2.1.302 a `-p` run starts in Manual mode when nothing sets a mode. [O] https://code.claude.com/docs/en/headless
  - `--bare` is recommended for scripted calls and will become the `-p` default. It **never reads OAuth or keychain credentials**, so it needs `ANTHROPIC_API_KEY`, an `apiKeyHelper`, or Bedrock/Vertex/Foundry credentials.
  - Policy: OAuth is "intended exclusively for purchasers of Claude Free, Pro, Max, Ultra, Team, and Enterprise subscription plans and is designed to support ordinary use of Claude Code and other native Anthropic applications". Developers building products, including Agent SDK products, should use API-key or cloud-provider auth. Third parties may not offer Claude.ai login or route requests through consumer plan credentials on behalf of users. "Advertised usage limits for Pro, Max, and Ultra plans assume ordinary, individual usage of Claude Code and the Agent SDK." Anthropic may enforce without notice. [O] https://code.claude.com/docs/en/legal-and-compliance
  - The Agent SDK overview repeats: "Unless previously approved, Anthropic does not allow third party developers to offer claude.ai login or rate limits for their products, including agents built on the Claude Agent SDK." [O] https://code.claude.com/docs/en/agent-sdk/overview
  - **My reading:** a personal assistant that spawns workers unattended should run Claude Code on **Bedrock credentials** (already in use) or an API key. Driving the subscription from our own orchestrator is a grey area at best.
- **Antigravity CLI (`agy`)** (Google)
  - Headless: `agy -p` with `--output-format text|json|stream-json` (events `init`, `step_update`, `result`), `--input-format stream-json` for multi-prompt over stdin, `--json-schema`, `--print-timeout`, `--sandbox`, `--continue` / `--conversation <id>`, and status values SUCCESS, ERROR, CANCELED, INTERRUPTED, INVALID, WAITING, RUNNING.
  - It uses credentials cached by an interactive login, and in CI without them it fails with `authentication required`. Unapprovable actions are soft-denied with exit 0. Page references v1.5.7. [O] https://antigravity.google/docs/cli/headless
  - Policy (FAQ, undated): headless "is intended for direct scripting and CI workflows". "Wrapping `agy` inside third-party coding agents or applications, or automating account rotation, is not supported under consumer plans." Using third-party software to access Antigravity violates the ToS. For third-party agents use a Gemini Enterprise or AI Studio API key. [O] https://antigravity.google/docs/faq
  - Forum threads disagree about local orchestration on consumer accounts; no reply from identified staff was verified. [T] https://discuss.ai.google.dev/t/is-external-orchestration-of-antigravity-cli-headless-mode-supported-with-account-based-usage/183051
  - Earlier builds had bugs with stdout in non-TTY runs. [T] GitHub issues #76 and #318 on google-antigravity/antigravity-cli (search snippets only)
- **Gemini CLI:** `gemini --acp` as in §1.3. It was replaced by Antigravity CLI for unpaid and Google One users on 2026-06-18. [O] geminicli.com
- **Codex** (OpenAI) [O] https://learn.chatgpt.com/docs/non-interactive-mode (undated)
  - Flags: `codex exec` with `--json` (JSONL events), `-o/--output-last-message`, `--output-schema`, `--sandbox read-only|workspace-write|danger-full-access` (default read-only), `--ephemeral`, `--trust`, and `resume --last|<id>`. **`--full-auto` is removed**: use `--sandbox workspace-write` or `--approve-for-me`.
  - Auth: **an API key (`CODEX_API_KEY`, set per invocation) is the recommended default for automation**. ChatGPT-managed auth in CI is "advanced", for trusted runners, and "Do not use this workflow for public or open-source repositories". Treat `~/.codex/auth.json` as a password.
- **OpenCode** (open source, uses your own provider keys)
  - `opencode run` for scripts and CI. A shared background server by default, `--standalone`, or `--server <url>`. [O] https://opencode.ai/docs/cli/
  - The experimental HttpApi uses pairing auth (§1.4) [O]. Default port and `OPENCODE_SERVER_PASSWORD` were not confirmed on the pages read [U].
  - No provider-side policy beyond the chosen model provider's terms.
- **Grok CLI:** not researched in this pass. Grok Build's ACP support and its headless policy are **unverified**.

---

## Gaps and things to re-check before building

- MCP Tasks extension: read the ext-tasks repo and the client matrix to see which clients (Claude Code, LangChain MCP adapters) support the 2026-07-28 shape.
- ACP: confirm in the schema that there is no steer or "append to turn" method, and whether `claude-agent-acp` passes Claude Code's queueing through.
- Codex app-server: verify the exact sentence about auth for commercial or hosted services.
- Letta: current API for sleep-time / dreaming.
- Grok CLI headless and policy.
- Home Assistant: the conversation-agent and tool timeout for an external (custom integration) agent.
