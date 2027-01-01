# Reasoning effort per phase: native levels, task difficulty, mode and the user's choice (design draft)

**Status:** design approved on 17/12/2026, with the maintainer's decisions ([section 7](#7-decisions-of-the-maintainer-17122026)). Built on 17/12/2026: observability (3.5), the levels per phase with difficulty, user choice and turn corrections, the final re-ask, configurable service calls and the UI selector ([section 10](#10-as-built-17122026)). The prompt-cache check is done ([section 9](#9-prompt-cache-what-the-qwen4-template-does)). By the maintainer's choice (17/12) the measurements of section 6, the cache investigation and any change to the model presets come at the end: the starting table may change with them.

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
| Gemma 4, Qwen3.6, unknown (llama.cpp) | budget 8,192 | 16,384 | 32,768 | 32,768 | **budget only**: the UI says so |

The budget stays only as a hidden cap against loops for models with levels. "Nearest declared" rounds up for the answer and plan, down for service calls.

**Budgets for models without levels (decision 1).** A low budget truncates the reasoning, which is the case to avoid. The budgets follow the lengths measured on 05/12 without loops (`low` up to 7.8K tokens, `medium` up to 7K, `xhigh` up to 28K), so they work as ceilings rather than doses. The price is that on these models the levels differ less: Gemma 4 has only on and off, and the budget is its only lever.

### 3.2 The level of each phase

effort(phase) = clamp(base(mode, phase) + shift(difficulty) + adjustment(turn), floor(phase), ceiling(phase))

Starting table (to be measured, [section 6](#6-how-to-measure-it)):

| Phase | Chat | Ask | Act | Plan | Shift with difficulty | Turn adjustment |
|---|---|---|---|---|---|---|
| Final answer / synthesis | `low` | `low` | `medium` | `medium` | full | +1 when the tool results are large (e.g. above a token threshold or several sources) |
| Tool selection (each step) | — | `low` | `low` | `medium` | full on the first step, then at most +1 | +1 after a failed step (invalid arguments, rejected or failed tool, pseudo-call retry), kept until the end of the turn (section 9) |
| Plan draft | — | — | — | `high` | full | — |
| Router | `off` (or `low` if measured better) | | | | none | — |
| Other service calls | `off`, per role, enabled only where the evals show a gain | | | | none | — |
| Image description | `medium` | | | | full | — |
| Synthesis after an approval | same as the final answer | | | | | |

With the native path the answer step and the selection step are the same call: the loop uses the selection level while it still calls tools and **re-asks the final answer at the answer level** when the selection level is lower (decision 4). Its cost and its interaction with the stream: section 9.

### 3.3 Difficulty from the router

A new field in the router JSON, decided by the model (project principle: decisions by the model, not keywords):

- `difficulty`: `easy` | `normal` | `hard`, with a one-line definition each in the router prompt (easy: one obvious tool or a known fact; normal: a few steps or some synthesis; hard: many sources, careful reasoning, code, maths, planning).
- shift: `easy` −1, `normal` 0, `hard` +1.
- It is separate from `effort` (quick/long), which measures duration for delegation: a long data collection can be easy to reason about, a short maths question hard.
- **Forced modes:** the router runs anyway (decision 3). The mode stays the one the user picked; the router gives the difficulty and its other fields (tool groups).
- If the field is missing (router failed, invalid value): `normal`.

### 3.4 The user's choice (decision 2)

Selector "Ragionamento": **Auto** · Spento · Basso · Alto · Massimo.

The manual choice does not override the phases, and it does not replace the difficulty: it is a second shift, stronger than the difficulty, added to it.

shift = difficulty (`easy` −1, `normal` 0, `hard` +1) + choice (Basso −1, Auto 0, Alto +1, Massimo +2)

The sum moves every phase from its base (3.2), clamped to the floor and ceiling of the phase. This reproduces the maintainer's examples:

| Choice \ difficulty | `easy` (−1) | `normal` (0) | `hard` (+1) |
|---|---|---|---|
| Basso (−1) | −2, clamped to the floor: little or no effect | −1 | 0: lowers |
| Auto (0) | −1 | 0 | +1: not lowered |
| Alto (+1) | 0: raises anyway | +1 | +2 |
| Massimo (+2) | +1 | +2 | +3, clamped to the ceiling |

- A "Medio" choice would be the same as Auto (shift 0), so the selector shows Auto in its place.
- Floors: `low` for the answer and the selection (without reasoning Qwen4 got a simple calculation wrong, REASONING_RESEARCH section 8). Ceiling: `max`.
- **Spento**: every phase off; for models whose reasoning is mandatory, their lowest level, and the chip says so.
- The chip under the message shows the effort actually used (from the calls, 3.5): "Ragionamento basso", or "basso → medio" when the answer used a higher level than the tool selection; nothing when the model did not reason; "minimo: questo modello ragiona sempre" when "Spento" could not be honoured. On a phone it is shortened; a tap opens the phases, their reasoning tokens, the difficulty and the choice.

### 3.5 Observability (built on 17/12/2026)

- Record per call the abstract level, the native value sent and the reasoning tokens (`llm_calls`: new columns `effort`, `effort_sent`, `reasoning_tokens`).
- Record native selection steps as `select_tool` and the final native answer as `answer`, so the two can be measured apart (1.2.2).
- As built: `llm_calls.effort` is the abstract level the phase asked for; `effort_sent` is what the request carried (the template level, `budget:N`, `off`, the cloud effort floor, `on`/`off` for Ollama, or nothing); `reasoning_tokens` is the count the server declares (`completion_tokens_details`) or, for llama.cpp, an estimate from the share of reasoning text. A call that offers tools and gets tool calls back is recorded as `select_tool`, whatever role the caller used. The metrics page shows reasoning tokens and levels per role.
- Each agent message keeps in its metrics (`metrics.reasoning`, so old messages simply lack it) the choice, the difficulty and, for the phases `select`, `answer` and `plan`, the level of the last successful call, the value sent, the summed reasoning tokens and `first`, the level of the first call when it differs (`app/agent/reasoning_record.py`). Service calls are left out. A turn resumed after an approval carries the phases done before it, in the checkpoint. The level `min` means reasoning although `off` was asked; `default` means no control was sent and the model reasoned anyway (a cloud service).

## 4. What this replaces

- `ThinkingPolicy` (three fixed levels per mode) becomes the base table plus the shift and adjustments.
- `reasoning_budget` in the API and the token options in the UI go; the API takes `reasoning_effort: auto | off | low | high | max` (no `medium`: it would equal `auto`, 3.4).
- `EFFORT_CAPS` stays as the anti-loop cap; `LEVEL_BUDGETS` stays only for models without levels.

## 5. Risks and how the design limits them

| Risk | Limit |
|---|---|
| Wrong difficulty | Turn adjustments correct the synthesis and the selection; the user's choice overrides; the router decision is logged and measured offline (like `effort`) |
| Slower loop | Selection moves by at most one level after the first step; latency per phase is in the metrics |
| Overthinking in agents | Bases stay low for selection; `max` only by hand or on `hard` plan drafts |
| Loops on quantized models | The anti-loop cap stays; `presence_penalty` stays |
| Cloud cost | Effort follows the same table; the spending ceiling already applies |
| Prompt cache broken by a changing effort | If the template writes the effort near the start of the prompt (system part), a different level between two loop steps invalidates the reused KV cache and the whole prompt (≈ 25K tokens in act) is processed again; Anthropic documents the same for `output_config.effort`. Checked: the Qwen4 template writes it on the first line, so the level changes only at the start of a turn, once after a failure, and at the final re-ask (section 9) |

## 6. How to measure it

1. **Offline difficulty calibration** on the real requests in the thread history (as for `effort`): agreement with the observed difficulty (steps, tokens, user's follow-up corrections).
2. **Per-phase sweeps** with the eval suites on the model in use (Qwen4 GSQ): `tools` and `multistep` at selection `off/low/medium/high`; synthesis at `low/medium/high` on cases with large tool results (a new small suite); `routing` with the router `off/low`.
3. **Latency budget**: median and p90 per phase before and after, from the new metric columns.
4. Change the starting table only where the numbers show a gain.

### 6.1 Final answer of `act`, measured on 23/12/2026

Suite `synthesis` (`evals/cases/synthesis.json`): the tool results are given, only the final answer is asked, and its last line is compared with the computed solution. Qwen4-35B-A3B (IQ2_S) on NInfer, 3 runs per case. The first nine cases need one step (a filter, a sum, a cause in a log); the other six need several (indirect dependencies, first matching firewall rule, clocks in different time zones, sums per group, ads with conditions, a common free slot).

| Level (sent to Qwen4 as) | 9 simple cases | 6 harder cases | Reasoning tokens, simple / harder | Answer tokens, simple / harder |
|---|---|---|---|---|
| `low` (`low`) | 27/27 | 15/18 | 660 / 1,643 | 781 / 864 |
| `medium` (`high`) | 27/27 | 17/18 | 910 / 2,086 | 846 / 952 |
| `high` (`xhigh`) | not run | 16/18 | - / 3,466 | - / 923 |

- `low` loses the indirect dependencies (1/3) and a firewall rule (2/3); `medium` solves both in every run, for about 21% more generated tokens.
- `high` costs 66% more reasoning than `medium` and is not better.
- 18 runs per level are few: 17 against 15 or 16 is an indication, not a proof. Times are not reported, because other evals ran on the second slot.
- The longest answers of real turns (15,000 reasoning tokens over 53 containers) are not reproduced by these cases: the results here are at most about 5,000 characters in the harder ones.

The numbers support the starting table: `medium` for the act answer.

## 7. Decisions of the maintainer (17/12/2026)

1. **Scale:** five levels, approved. Models without levels get larger budgets, so that the budget does not truncate the reasoning (3.1).
2. **Manual choice:** neither an override of every phase nor a replacement of the difficulty: a second, stronger shift added to it (3.4).
3. **Forced modes:** the router runs anyway, for the difficulty.
4. **Native final answer:** one extra call, re-asking the answer at its level when that is higher than the selection level. It may also serve later changes. The cost depends on the prompt cache (section 9).
5. **Turn adjustments:** yes.
6. **Service calls:** off by default, enabled per role where needed.
7. **Order of work:** observability and the prompt-cache check first, then the measurements, then the new table and the UI.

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

## 9. Prompt cache: what the Qwen4 template does

Checked on 17/12/2026 on the template embedded in the model file of Qwen4-35B-A3B-GSQ (read from the file, without loading the model), and on the metrics of Qwen4 GSQ since 10/12.

**The level is the first line of the prompt.** The template renders `<|im_start|>system` followed by `Reasoning effort is set to <level>.` before the tools and the system prompt. Any change of level between two calls changes the first tokens, so llama.cpp can reuse nothing of the previous prompt and processes all of it again.

**What that costs.**

- Processing of new prompt tokens: about 980 tokens/s on this model.
- An act prompt is 25,000-55,000 tokens. Measured: 28,991 tokens without cache took 34.7 s, 31,809 tokens with 31,560 cached took 0.7 s.
- One change of level inside a loop therefore costs 25-55 s.

**The first step of a turn already misses the cache.** For `answer` calls the median share of cached prompt is 0, and only 35% of them reuse more than half. Inside a turn the cache survives the service calls in between: in a live turn of 17/12 the answer after a tool step reused 7,323 of its 20,621 prompt tokens, with a reviewer call between the two. The loss is therefore between turns. Possible causes: a new thread, content that changes every turn near the start of the prompt (time, memory context, prefetched results), and a host cache too small for long prompts (`--cache-ram 1024`). To investigate.

**Consequences for the design.**

1. A level chosen at the start of a turn costs nothing extra, because the first step is not cached anyway. The difficulty and the user's choice act there.
2. Inside the loop the selection level stays fixed. The correction after a failure (+1) is applied once and stays until the end of the turn: one reprocessing, not two.
3. The final re-ask at a higher level (decision 4) costs one reprocessing. It is paid only when the answer level differs from the selection level. The synthesis correction for large results joins that same call.
4. The native step's text is already streamed when it turns out to be final. Before the re-ask it is withdrawn (as for the text before tool calls, ISS-64), or not streamed when a re-ask is certain. To settle when building it.

**Options that change the model server.** These are changes to the model server, so the maintainer decides.

- If the investigation points to the server: a larger host cache or a second slot. If it points to the prompt: move what changes every turn after the stable part. Either would save up to about 30 s on the first step of long turns, independently of this design.
- A template variant that writes the level at the end of the prompt (in the generation prompt) instead of the first line. The cache would survive any change of level, but the model was trained with the line at the start, so the variant would need the eval suites before use.

## 10. As built (17/12/2026)

- **Levels** (`app/llm/reasoning.py`): the scale `off/low/medium/high/max` with `shift()`; `max` maps to `xhigh` on Qwen4 and Qwen3.8; budgets for models without levels 8,192 / 16,384 / 32,768 / 32,768. The user's token budget (`budget_override`) is gone.
- **Per phase** (`app/agent/turn_reasoning.py`, `TurnReasoning`): base of the mode (`mode_policy.ThinkingPolicy`, now the starting levels of 3.2: act answer `medium` and select `low`, plan answer and select `medium`) + difficulty + choice, clamped to `low`..`max`; `off` turns every phase off. Corrections: answer +1 with at least 4 tool results or about 6,000 tokens of results; select +1 after a failed step (invalid arguments, a tool outside the catalog, a tool error or block, tool calls written as text), kept until the end of the turn.
- **Router**: `difficulty` (`easy|normal|hard`) in the same JSON, salvaged from a truncated reply; it runs also with a forced mode and web search off (the old shortcut is gone). A task created by a turn reuses its difficulty.
- **Turn inputs** travel in the turn metadata (`meta["reasoning"]`), so a loop resumed after an approval keeps them, and the synthesis after an approval uses the answer level.
- **Final re-ask**: after at least one tool result, when the answer level is above the selection level, the native step does not stream its text; if the step turns out to be the answer, the answer is asked again through the synthesis call at its level. If that call fails, the step's text is the answer. Since 23/12/2026 that text is interrupted after 600 characters (`DRAFT_LIMIT`), because it will be discarded: only on the local engine, never once a tool call has started, and not when the text looks like a call written as text. The limit is above the notes a model writes before calling a tool (at most 255 characters in 47 real ones); a longer note followed by a call would lose that call. If the final call fails after an interruption the turn ends with the error, not with half an answer. Without tool results (a direct answer) there is no re-ask.
- **Service calls**: off; `REASONING_SERVICE_LEVELS` gives a level per role (`route`, `prefetch`, `summarize`, `consolidate`, `title`, `rewrite_exit`, `auto_review`, `rollback`, `plan`), for example `auto_review=low`. A reasoning router gets the larger output cap.
- **UI**: selector Auto · Spento · Basso · Alto · Massimo; the request carries `reasoning_effort` only when it is not `auto`.
- **Image description** (`inspect_image`, only when the model of the turn cannot look at the image itself: since 2027-01-01 it gets the image in its context and no separate call is made): `medium`, moved by the difficulty and the choice, `off` with "Spento"; it reads them from the turn's session, so also in a task and after an approval. Outside a turn (an automation step) it stays `medium`.
- **Chip** (3.4, 3.5): built.
- **Not yet**: the measurements of section 6.

