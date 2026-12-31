"""Le istruzioni d'uso di un gruppo di tool, nel prompt di sistema solo quando quel gruppo è tra i tool inviati.

Prima stavano nel prompt comune: ogni risposta, su qualunque argomento, leggeva la specifica delle automazioni e la considerava
parte del tema. Un gruppo nuovo che ha bisogno di istruzioni aggiunge qui la sua voce; di solito bastano le descrizioni dei tool.

Le guide stanno in fondo al prompt di sistema: la parte prima resta uguale in ogni turno e il server la riusa.
"""
from typing import Any, Collection, Dict, Iterable, Optional

from app.agent import tool_groups

AUTOMATIONS_GUIDE = """AUTOMATIONS ('Automazioni' in the UI) are built into this assistant: durable step workflows, cron schedules, approval \
gates and sandboxed code. To be told when something appears or changes («avvisami se...») use `watch_create`, not an automation. \
They are not third-party software (Home Assistant, ActiveCampaign): do not search the web about them.
- `list_automation_templates` shows the ready templates, `list_automations` the existing automations.
- Create with `create_automation_from_template` or `create_custom_automation`.
- To modify or fix an existing one use `update_automation` (`automation_id` and `updates`), in place. Do NOT create a duplicate `_v2` \
id unless the user explicitly asked for a separate workflow.
- To propose one in the chat instead, write a code block starting with ```automation_proposal on its own line, with the JSON object \
from the next line (never `{` on the same line), with the same `id` when it changes an existing one: the user sees a card with \
Dry-Run and Activate/Update buttons.
- Specification of a custom automation:
  * `id`: unique, snake_case (e.g. 'auto_github_trending'). `name`: descriptive. `description`: purpose and schedule.
  * `triggers`: for anything scheduled or recurring you MUST include a cron trigger: `[{"id": "trg_cron_1", "type": "cron", \
"cron_expression": "0 12 * * *", "timezone": "Europe/Rome", "enabled": true}]` (minute hour day month day-of-week: '0 8 * * 1-5' is \
weekdays at 08:00, '0 * * * *' hourly). If the user gives a frequency or an hour, never omit it or set the type to manual.
  * `workflow.initial_step_id`: exactly the `step_id` of the first step. `workflow.steps`: each with
    - `step_id` (e.g. 'step_1_search'), `name`
    - `type`: 'deterministic_action' (a tool), 'agentic_task' (model reasoning) or 'approval_gate'
    - `action_or_tool`: exact tool name (e.g. 'web_search', 'save_artifact', 'http_get')
    - `parameters`: the tool's arguments (e.g. `{"query": "trending repositories"}`); never omit `query` for `web_search`
    - `prompt_template`: for agentic tasks, e.g. 'Analyze these results: {{steps.step_1_search.output.text}}'
  * `model` (optional): for the agentic steps. Omit it for the default, 'loaded' for the model loaded when the step runs, an exact \
name only if the user asks for one.
  * `permission_policy`: an object with `allowed_tools` (the tools used in the steps) and `security_mode` ('auto' | 'normal' | 'safest' \
| 'dangerous'; omit it for 'auto'). Never a raw string.
  * `budget` (optional, never null or a string): `max_duration_seconds` (default 300), `max_tokens` (50000), `max_llm_calls` (10), \
`max_tool_calls` (25), `max_retries_per_step` (2).
"""

UI_GUIDE = """SCREEN (`show_ui`): use it for data the user will look at (consumption, weather, state), a short comparison, or a \
choice among a few options. Not for discursive answers, code or decoration. For a chart the user asks for, write a ```chart block \
instead. Call it once, after you have the data; then do not repeat in text what the screen shows.
"""

# Gruppo (app.agent.tool_groups) -> istruzioni
GUIDES: Dict[str, str] = {"automations": AUTOMATIONS_GUIDE, "ui": UI_GUIDE}


def for_tools(manager: Any, allowed_registries: Iterable[str], names: Optional[Collection[str]] = None) -> str:
    """Le guide dei gruppi che hanno almeno un tool tra `names` (None = tutti quelli consentiti), in ordine stabile."""
    mapping = tool_groups.tool_to_group(manager, allowed_registries)
    present = {group for name, group in mapping.items() if names is None or name in names}
    return "".join(GUIDES[group] for group in sorted(present & GUIDES.keys()))
