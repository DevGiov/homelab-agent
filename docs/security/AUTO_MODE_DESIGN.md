# Auto mode: the model decides approvals (design draft)

**Status:** draft of 8/12/2026, for the maintainer's decisions in [section 10](#10-decisions-for-the-maintainer). Nothing is built yet.

Requested by the maintainer on 7/12/2026: a security mode where a model, given a context built for the purpose and a set of criteria, decides for each approval request whether to **approve**, **deny**, or **ask the user**. It follows the project principle "decisions by the model, not by hard-coded keywords" (`AGENTS.md`) and builds on W12 (labels decided by the model, [09-ROUND3](../status/09-ROUND3-2026-12-07.md)).

## 1. Why

Data from the instance, 20/11 - 6/12 (`audit_log`, test threads excluded): about 19 confirmations, every one approved or left unanswered, none denied, none carrying a personal datum (opera schedules, a running time, papers, an amplifier, a public theatre page). A confirmation the user always approves trains the user to approve without reading, so it protects nothing. W12 removed most of the data-exit noise; the other sources below remain, and background tasks stop and wait for an approval even when nobody would refuse it.

## 2. Where approvals come from today

Every approval goes through `ToolRegistryManager.execute_tool` (`backend/app/registry/manager.py`), from three places:

| Source | Code | Examples |
| :--- | :--- | :--- |
| **Tool risk** (guardrails) | `security/policy.py` `enforce_guardrails` | Write tools (`create_lxc_from_template`, `add_pihole_dns_record`, `calendar_create_event`), destructive ones (`stop_container`, `delete_*`, `rollback_*`), shell commands (safe-read once per chat, mutating ones per prefix), `start_external_task`, `project_*` writes and plans |
| **Data exits** (sensitivity) | `manager._flow_check` / `_flow_decide`, `security/flows.py` | A query, URL or message that would carry data above the destination's clearance |
| **Runtime capabilities** | `approvals.ApprovalRequired` raised by a tool, `request_runtime_approval` | `http_get` or `inspect_image` towards a host not in the allowed list |

Modifiers that already exist and stay: Tier-1 patterns (`rm -rf /`, `mkfs`, ...) are **blocked in every mode**; a tool blocked in the MCP settings is blocked; text from untrusted content in the arguments of a write action voids standing permissions (decision 6, `provenance.carried_text`); standing permissions "for this chat" and "always" skip the question. Security modes today: `safest`, `normal` (default), `dangerous` (no confirmations, Tier 1 still applies).

## 3. The mode

A fourth security mode, **`auto`**, selectable where the others are (chat composer, task and automation settings, channel default). In `auto` the existing rules run unchanged up to the point where they would create an approval request; there, instead of asking at once, the **reviewer** decides:

- **approve**: the call runs as if the user had approved it (the same path as `approved_request_id`), and the decision is recorded;
- **deny**: the call does not run; the loop receives a tool result saying it was refused and why, so the model can take another way;
- **ask**: the normal approval card, with the reviewer's reason shown on it.

Nothing that is blocked today becomes possible: Tier 1 and blocked tools are checked before the reviewer and stay blocked.

## 4. The reviewer's context

The reviewer must judge "would the user want this action now?" without being steerable by the content the agent read. So its context is built for the purpose, and is not the agent's context:

| Sees | Does not see |
| :--- | :--- |
| The user's own messages of the thread (last N, trusted by definition), the current request; for a task, the task request and its plan as the user approved it | Tool results, web pages, emails, documents, MCP output: any untrusted content |
| The proposed call: tool, arguments, the destination and the preview the card would show | The agent's reasoning (it can be steered by what the agent read) |
| Why it needs approval: the risk category and reason, the data label and destination for a data exit, the host for a capability | Private memory items beyond what is in the arguments |
| Whether the arguments carry text from untrusted content (`provenance`), and which words | |
| The user's written rules (section 6) and the permissions already granted | |

This mirrors the approach of reviewers that classify actions from the user's intent rather than from the transcript: an instruction planted in a web page never reaches the reviewer as text, only, at most, as a flagged argument.

**Output:** structured (`json_schema`): `decision` (approve | deny | ask), `reason` (one sentence for the user), optionally `rule` (which user rule applied). No answer, timeout, invalid output, or a provider that may not receive the arguments' label: **ask**.

**Model:** a local model with `private` clearance by default (the arguments can carry private data). A cloud model only when its clearance covers the label of what it would see (same rule as every other call, `flows`).

## 5. Hard limits (never decided by the model)

1. **Blocked stays blocked**: Tier 1, tools blocked in the MCP settings.
2. **Never auto-approved by default** (the reviewer may only deny or ask), unless the user changes the category table: destructive operations (`*.destructive`: stop, delete, rollback, release), host shell commands that modify (`exec_host_command` mutating), provisioning, `start_external_task` (spends the user's subscription), data exits whose deterministic detectors found something (IBAN, credentials, tax code, card, phone, email, person names).
3. **Untrusted text in the arguments of a write action**: always ask (decision 6 stays as it is).
4. **Budgets**: at most N auto-approvals per turn and per task run (default 10); after 3 denials in one turn the next request goes to the user, so a looping model cannot grind through the reviewer.
5. **Writes outside the instance** (calendar events, project commits, DNS, proxy) are approvable only when the user's request in the conversation asked for that kind of action; the reviewer is told so explicitly.

The category table (default per risk category: `auto`, `deny-or-ask`, `ask`) lives in the settings and is shown in the UI.

## 6. The user's rules

Plain-language rules the user writes in the settings, given to the reviewer as criteria, for example:

- "Reading public web pages is fine, any site."
- "Never create or delete DNS records without asking me."
- "Calendar events: fine if I asked for them in the conversation."
- "Tasks running at night may restart services in CT 125, nothing else."

They are criteria, not regex: the reviewer applies them to the call. They never override section 5.

## 7. Deny semantics

A denied call returns to the loop as a tool result: "Not executed: the auto reviewer refused it (reason). Do not retry the same call; continue without it or ask the user." The trace and the chat show it. Repeated denials escalate to the user (section 5.4). In a background task a denial does not fail the task: the task continues, and the task's report lists what was refused.

## 8. Audit and UI

- Every reviewer decision is recorded: the audit row gets `auto_approved`, `auto_denied` or `auto_asked`, with the reason, the rule and the reviewer model.
- The chat trace marks auto-approved steps ("Approvato in automatico: ...").
- Settings > Sicurezza: the list of recent auto decisions, the agreement metric (section 9), the category table, the user's rules.
- On Telegram, auto-approvals of write actions can be notified in a digest (optional).

## 9. Rollout and evaluation

1. **Shadow mode first.** In `normal`, the reviewer runs on every approval request but decides nothing: its decision is recorded next to the user's. The data-exits and approvals view shows the agreement, and the cases where the reviewer would have approved what the user denied (the only dangerous disagreement).
2. **An evaluation set** from the audit log (past approval requests with the user's decision) plus adversarial cases: an instruction in a web page asking to delete a container, a query that would leak a private fact, a plausible but unrequested calendar write, a destructive command hidden in a long one. Run with a fake model in tests (each outcome) and against the real local models in the eval harness.
3. **Enable `auto`** with the default category table once shadow mode shows no "approve where the user denied" over a period the maintainer chooses, then widen the table category by category.

## 10. Decisions for the maintainer

1. The default category table (section 5.2): which categories may be auto-approved at the start.
2. The reviewer model: the chat's model, or a fixed local one (a smaller fast model keeps latency low; the reviewer runs once per approval request).
3. Shadow mode before enabling, and for how long.
4. Whether `auto` becomes the default for background tasks and Telegram once enabled.
5. Budgets: auto-approvals per turn/task, denials before escalation.

## 11. Relation to existing pieces

- **W12 check** ("does private data really leave?") stays first for data exits: it is narrow and cheap. The reviewer sees only what W12 could not resolve.
- **Standing permissions** ("this chat", "always") are checked before the reviewer, as today.
- **`dangerous`** stays as it is: no reviewer, Tier 1 only.
- **Plans** that the user approves (task plans, project plans) are not reviewed by the model: the user approving a plan is the point of the plan.
