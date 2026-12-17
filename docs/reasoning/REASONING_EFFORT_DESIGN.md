# Reasoning effort per phase: native levels, task difficulty, mode and the user's choice (design draft)

**Status:** draft of 17/12/2026, for the maintainer's decisions ([section 7](#7-decisions-for-the-maintainer)). Nothing here is built yet.

Requested by the maintainer on 16-17/12/2026:

- Send the model's **native effort** (`low`, `high`, `xhigh`, ... depending on the model) instead of a token budget. A budget truncates the reasoning and degrades the answer ([REASONING_RESEARCH.md, section 8](REASONING_RESEARCH.md#8-livello-e-tetto-misure-del-2026-12-05)).
- The final synthesis cannot stay at `low`: after many tools and much data it must be able to reason more.
- Tool selection varies a lot: one tool named in the prompt with few arguments is easy, a complex tool with many arguments is not, and choosing the right tool is the core of the loop.
- Some service calls may benefit from a little reasoning too.
- The router could assign a **difficulty** to the request. Effort would then depend on the difficulty, the mode and, unless the user picked Auto, the effort chosen by hand.

External research for this design: [section 8](#8-research).

## 1. What happens today (verified in the code on 17/12/2026)

### 1.1 The calls of a turn

| Call | Role in the metrics | Reasoning today | Depends on the mode | Touched by the UI selector |
|---|---|---|---|---|
| Router | `route` | off | no | no |
| First web query, relevance filters | `prefetch` | off | no | no |
| Rolling summary of the conversation | `summarize` | off | no | no |
| Title | `title` | off | no | no |
| Rewrite of a data exit | `rewrite_exit` | off | no | no |
| Auto-mode reviewer | `auto_review` | off | no | no |
| Structured plan (JSON after the draft) | `plan` | off | no | no |
| Rollback plan | `rollback` | off | no | no |
| Memory consolidation (background) | `consolidate` | off | no | no |
| Image description | `vision` | always `medium` | no | no |
| **Answer** (direct answer, synthesis after tools) | `answer` | `low` in every mode | no | yes |
| **Tool selection** (each loop step) | `select_tool` / `answer` | ask `low`, act and plan `medium` | yes | yes |
| **Plan draft** | `plan` | `high` (plan mode only) | yes | yes |
| Synthesis after an approval | `answer` | **off** (an inconsistency) | no | no |

Source: `backend/app/agent/mode_policy.py` (`ThinkingPolicy`), the calls in `agent_loop.py`, `nodes/chat.py`, `nodes/plan.py`, `api/approval_resolution.py`, `registry/vision.py`.

### 1.2 Three facts that change the picture

1. **With native tool calling the final answer is written at the selection level.** In the native loop (`AgentLoop._native_step`) the same call either asks for tools or, when it stops asking, writes the answer. That call uses `thinking.select`: in ask the final answer is `low`, in act and plan `medium`. The `answer` level applies only to the structured path (models without native tools), to the answer after the loop ends without one, and to chat mode. Qwen4 GSQ uses the native path.
2. **The metrics cannot tell a selection step from a final answer.** Native steps are recorded with the role `answer`. Calls of Qwen4 GSQ since 10/12: 133 `answer` calls (median 387 completion tokens, p90 2,056, max 18,550; median 10.8 s, p90 41.6 s) and no `select_tool` call at all. The router: median 81 tokens, 3.1 s.
3. **A forced mode skips the router.** When the user picks Chat/Ask/Act/Plan by hand, the router is not called (`RouteDecision.effort` is then `None`). A difficulty from the router would be missing exactly in those turns.

### 1.3 How a level becomes request parameters

`backend/app/llm/reasoning.py`:

- A phase asks for an abstract level: `off`, `low`, `medium`, `high`.
- **Models with native levels** (Qwen3.8: `low`/`medium`/`xhigh`; Qwen4: `low`/`high`/`xhigh`) get the level in the chat template (`chat_template_kwargs.reasoning_effort`), plus a high cap against loops only (`EFFORT_CAPS`: 16K for `low`, 32K otherwise). Qwen4 mapping: `low`→`low`, `medium`→`high`, `high`→`xhigh`.
- **Models without levels** (Gemma 4, Qwen3.6, unknown) are dosed with a token budget: 512, 2,048, 8,192 (`LEVEL_BUDGETS`). Here the budget is the only control there is.
- **Cloud providers**: reasoning off. Since 15/12 a generic cloud service (OpenRouter) receives the lowest effort its listing declares (`reasoning.effort`); Bedrock receives nothing, so the model's default applies.
- **The UI selector** ("Per fase", "Spento", 2,048 / 8,192 / 32,768 tokens) replaces the *budget* of the three reasoning phases but leaves the *effort* of the phase: Qwen4 at 2,048 tokens gets `xhigh` for the plan and is cut at 2,048. This is the truncation to remove.

### 1.4 What already exists to build on

- The router already returns `effort: quick | long` (W16, for delegation): duration, not reasoning depth. Offline on 32 real requests it agreed with reality 24 times (75%), and it costs nothing extra (same call).
- Measures of 05/12 (REASONING_RESEARCH section 8): the level regulates length; **more level is not always better** (Qwen3.8 11/12 with `low`/`medium`, 9/12 with `xhigh`; Qwen4 8/12 with `low`, 10/12 with `high`); loops are real on quantized models (up to 58K tokens) and the cap stops them.
- Eval suites (`backend/app/evals/cases/`: routing, tools, planning, multistep, recall, rollback, memory, flows) and `make eval`: the way to measure each choice below per model.

## 2. The proposal, evaluated

**The idea.** effort(phase) = f(mode, difficulty, user's choice). The mode says which phases exist and their base; the difficulty raises or lowers them; a manual choice replaces the automatic part.

**What is right about it.**

- It matches how the vendors went: adaptive or per-request effort instead of fixed budgets (section 8).
- It puts reasoning where the turn needs it: an easy request stays fast, a hard one gets the depth for the synthesis and the selection.
- It costs no extra call: the router already runs (difficulty is one more field of the same JSON).

**Risks, from the data and the research.**

1. **Calibration.** A local model judging difficulty from one message is coarse: the similar `effort` field agrees 75% of the time, and misses follow-ups whose difficulty lives in the conversation. A wrong "easy" costs quality; a wrong "hard" costs latency.
2. **Difficulty is often known only later.** Whether a synthesis is hard depends on how much the tools returned; whether a step is hard depends on the tool and on a previous failure. A prediction made before any tool runs cannot see that.
3. **More effort is not monotonic.** On the 05/12 cases `xhigh` scored lower than `low`/`medium` on Qwen3.8; in agents long reasoning can replace acting and observing (overthinking). Raising every phase on "hard" is not automatically better.
4. **Latency multiplies in the loop.** Selection runs up to 10 (act) or 15 (plan) times: one level more on every step is felt; one level more on the final answer is paid once.
5. **Forced modes** have no router call (1.2.3).

**Assessment.** Keep the three inputs the maintainer proposed, and add a fourth that the research supports: **signals observed during the turn** (size of the tool results, a failed step). The router's difficulty sets the starting point; the turn can correct it where the prediction cannot see.

## 3. Proposed design

### 3.1 One abstract scale, mapped per model

Abstract levels: `off`, `low`, `medium`, `high`, `max`. Each model maps them to what it really has:

| Model / provider | `low` | `medium` | `high` | `max` | No levels? |
|---|---|---|---|---|---|
| Qwen4 (template `off/low/high/xhigh`) | `low` | `high` | `xhigh` | `xhigh` | — |
| Qwen3.8 (`low/medium/xhigh`) | `low` | `medium` | `xhigh` | `xhigh` | — |
| OpenRouter model with `supported_efforts` | nearest declared | nearest declared | nearest declared | highest declared | mandatory without levels: nothing to send |
| Bedrock / OpenAI-style `reasoning_effort` (gpt-oss, GPT) | `low` | `medium` | `high` | `high` (or `xhigh` where declared) | — |
| Gemma 4, Qwen3.6, unknown (llama.cpp) | budget 512 | 2,048 | 8,192 | 16,384 | **budget only**: the UI says so |

The budget stays only as a hidden cap against loops for models with levels. "Nearest declared" rounds up for the answer and plan, down for service calls.

### 3.2 The level of each phase

effort(phase) = clamp(base(mode, phase) + shift(difficulty) + adjustment(turn), floor(phase), ceiling(phase))

Starting table (to be measured, [section 6](#6-how-to-measure-it)):

| Phase | Chat | Ask | Act | Plan | Shift with difficulty | Turn adjustment |
|---|---|---|---|---|---|---|
| Final answer / synthesis | `low` | `low` | `medium` | `medium` | full | +1 when the tool results are large (e.g. above a token threshold or several sources) |
| Tool selection (each step) | — | `low` | `low` | `medium` | full on the first step, then at most +1 | +1 on the step after a failed one (invalid arguments, rejected or failed tool, pseudo-call retry), back after a success |
| Plan draft | — | — | — | `high` | full | — |
| Router | `off` (or `low` if measured better) | | | | none | — |
| Other service calls | `off`, per role, enabled only where the evals show a gain | | | | none | — |
| Image description | `medium` | | | | full | — |
| Synthesis after an approval | same as the final answer | | | | | |

With the native path the answer step and the selection step are the same call: the loop uses the selection level while it still calls tools and **re-asks the final answer at the answer level** when the selection level is lower (option A), or raises the level of the native call when the turn is expected to end (option B: not knowable in advance). Section 7, decision 4.

### 3.3 Difficulty from the router

A new field in the router JSON, decided by the model (project principle: decisions by the model, not keywords):

- `difficulty`: `easy` | `normal` | `hard`, with a one-line definition each in the router prompt (easy: one obvious tool or a known fact; normal: a few steps or some synthesis; hard: many sources, careful reasoning, code, maths, planning).
- shift: `easy` −1, `normal` 0, `hard` +1.
- It is separate from `effort` (quick/long), which measures duration for delegation: a long data collection can be easy to reason about, a short maths question hard.
- **Forced modes:** run the router anyway for its other fields (difficulty, tool groups), or use `normal`. Section 7, decision 3.
- If the field is missing (router failed, invalid value): `normal`.

### 3.4 The user's choice

Selector "Ragionamento": **Auto** · Spento · Basso · Medio · Alto · Massimo.

- **Auto**: the table above with the router's difficulty.
- **Basso / Medio / Alto / Massimo**: the user's choice replaces the difficulty and sets the level of the answer and the plan directly; selection follows the mode table shifted by the same amount, capped at one level above its base, so the loop does not slow down on every step. Section 7, decision 2.
- **Spento**: every phase off; for models whose reasoning is mandatory, their lowest level, and the chip says so.
- The chip under the message shows the effort actually used per phase (from the metrics, 3.5).

### 3.5 Observability

- Record per call the abstract level, the native value sent and the reasoning tokens (`llm_calls`: new columns `effort`, `effort_sent`, `reasoning_tokens`).
- Record native selection steps as `select_tool` and the final native answer as `answer`, so the two can be measured apart (1.2.2).
- The trace of a message shows difficulty, mode and the level of each call.

## 4. What this replaces

- `ThinkingPolicy` (three fixed levels per mode) becomes the base table plus the shift and adjustments.
- `reasoning_budget` in the API and the token options in the UI go; the API takes `reasoning_effort: auto | off | low | medium | high | max`.
- `EFFORT_CAPS` stays as the anti-loop cap; `LEVEL_BUDGETS` stays only for models without levels.

## 5. Risks and how the design limits them

| Risk | Limit |
|---|---|
| Wrong difficulty | Turn adjustments correct the synthesis and the selection; the user's choice overrides; the router decision is logged and measured offline (like `effort`) |
| Slower loop | Selection moves by at most one level after the first step; latency per phase is in the metrics |
| Overthinking in agents | Bases stay low for selection; `max` only by hand or on `hard` plan drafts |
| Loops on quantized models | The anti-loop cap stays; `presence_penalty` stays |
| Cloud cost | Effort follows the same table; the spending ceiling already applies |
| Prompt cache broken by a changing effort | If the template writes the effort near the start of the prompt (system part), a different level between two loop steps invalidates the reused KV cache and the whole prompt (≈ 25K tokens in act) is processed again; Anthropic documents the same for `output_config.effort`. To check on the Qwen4 template before allowing per-step changes; if it breaks the cache, the level changes only between turns or at the final answer |

## 6. How to measure it

1. **Offline difficulty calibration** on the real requests in the thread history (as for `effort`): agreement with the observed difficulty (steps, tokens, user's follow-up corrections).
2. **Per-phase sweeps** with the eval suites on the model in use (Qwen4 GSQ): `tools` and `multistep` at selection `off/low/medium/high`; synthesis at `low/medium/high` on cases with large tool results (a new small suite); `routing` with the router `off/low`.
3. **Latency budget**: median and p90 per phase before and after, from the new metric columns.
4. Change the starting table only where the numbers show a gain.

## 7. Decisions for the maintainer

1. **Scale and mapping:** five abstract levels (`off`, `low`, `medium`, `high`, `max`) mapped per model as in 3.1?
2. **The manual choice:** replaces the difficulty (proposed), or overrides every phase to the same level?
3. **Forced modes:** run the router anyway for the difficulty (≈ 1-3 s on Qwen4 GSQ), or use `normal`?
4. **Native final answer:** re-ask the final answer at the answer level when it is higher than the selection level (one extra call at the end of tool turns), or accept the selection level?
5. **Turn adjustments:** add them (synthesis +1 on large results, selection +1 after a failure)?
6. **Service calls:** keep them off and enable per role only after the evals (proposed)? The auto-mode reviewer is the first candidate for `low`.
7. **Order of work:** observability (3.5) and the prompt-cache check first, then measurements (6), then the new table and UI?

## 8. Research

Web research of 17/12/2026 (full digest, in Italian, with every source: kept by the orchestrator; the points below cite only sources read in full unless marked *summary only*).

**Native effort instead of a budget.**
- Vendors moved to effort levels as the main control: Anthropic recommends `effort` with adaptive thinking and calls it "a behavioral signal, not a strict token budget" ([Claude docs, effort](https://platform.claude.com/docs/en/build-with-claude/effort)); Gemini 3 uses `thinkingLevel` and deprecates `thinkingBudget` (*summary only*, [Vertex AI thinking](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/thinking)).
- Qwen3.8-27B: `reasoning_effort` = `xhigh` (default), `medium`, `low`; no `high`, `minimal` or `max`, no thinking budget documented ([model card](https://huggingface.co/Qwen/Qwen3.8-27B)). Our Qwen4 template has `off/low/high/xhigh` (REASONING_RESEARCH, section 5.7).
- No controlled study compares native effort and forced budget on the same model. Budget forcing (s1, [arXiv 2501.19393](https://arxiv.org/abs/2501.19393)) was tested on a model fine-tuned for it, so it does not justify truncating Qwen or Gemma. Our own measure (section 8 of REASONING_RESEARCH: a case solved without a cap fails at 2,048 tokens) remains the best local evidence.

**Difficulty and adaptive allocation.**
- Trained approaches (AdaptThink, EMNLP 2025, *summary only*) do not transfer to a prompted router. Predicting success before generation loses accuracy as the reasoning budget grows (ICLR 2026 probe study, *summary only*).
- Nothing was found on the reliability of a small model's self-declared difficulty: treat the router's value as a low-confidence hint, measure it, and correct it with what the turn shows (escalation on failure). This is what Anthropic's adaptive thinking does per step: the model decides at each request, and requests that only process tool results may skip thinking ([Claude docs, effort](https://platform.claude.com/docs/en/build-with-claude/effort)).

**Tool selection.**
- Thinking variants score higher on tool benchmarks (Qwen3-32B: BFCL v3 70.4 vs 62.8, τ-bench Retail 48.7 vs 40.0, *summary only*, third-party table); these compare variants, not effort levels.
- At low effort Anthropic's models make fewer, terser tool calls and are more likely to skip a search or a check in long agentic prompts ([Claude docs, effort](https://platform.claude.com/docs/en/build-with-claude/effort)). No per-step effort benchmark was found: our `tools` and `multistep` suites are the way to decide.

**Final synthesis.** No direct evidence was found on low versus high effort when synthesising many tool results; only that reasoning degrades with context length. The maintainer's concern is plausible and untested: it needs the internal A/B of section 6.

**Service calls.** Practical guides advise low or no reasoning for classification, extraction and summaries, raising only where it fails ([SSD Nodes guide, 12/10/2026](https://www.ssdnodes.com/learn/reasoning-effort-settings-local-llm)); strict JSON output can cost reasoning quality (*summary only*). Gemma 4 has only on/off thinking ([Gemma docs](https://ai.google.dev/gemma/docs/capabilities/thinking)).

**Mapping across providers.** OpenRouter takes `reasoning.effort`, maps it to the nearest level a model supports, and for Claude turns it into a budget as a share of the output limit (0.2 low … 0.95 xhigh/max) ([OpenRouter docs](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens-providers)). Changing the effort between requests invalidates Anthropic's prompt cache ([Claude docs, effort](https://platform.claude.com/docs/en/build-with-claude/effort)). llama.cpp accepts per-request `reasoning_effort`, but a level the template does not define can raise a template error (*summary only*): the per-model table of 3.1 must list only the levels each template has.
