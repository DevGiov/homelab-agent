from typing import Dict, List

from pydantic import BaseModel

from app.llm.reasoning import Level


class MemoryPolicy(BaseModel):
    """Quanta memoria entra nel prompt della modalità."""
    context_tokens: int  # riassunto e messaggi recenti del thread
    facts_k: int  # fatti di altri thread richiamati per somiglianza (0 = nessuno)
    verify_facts: bool = False  # i fatti vanno verificati prima di agire
    episodes_k: int = 0  # esecuzioni passate simili alla richiesta (tool usati ed esito)
    templates_k: int = 0  # piani modello approvati pertinenti alla richiesta


class ThinkingPolicy(BaseModel):
    """Livello di partenza del ragionamento di ogni fase: la difficoltà del turno, la scelta dell'utente e le correzioni
    lo spostano (app.agent.turn_reasoning); il profilo del modello lo traduce in parametri (app.llm.reasoning).
    Le chiamate di servizio (routing, memoria, titoli, piano strutturato) non ragionano."""
    answer: Level = "off"  # risposta diretta o sintesi dei risultati dei tool
    select: Level = "off"  # scelta del tool a ogni passo dell'agent loop
    plan: Level = "off"  # stesura del piano


class ModePolicy(BaseModel):
    mode: str
    max_tool_calls: int
    allowed_registries: List[str]
    allow_react_loop: bool
    thinking: ThinkingPolicy
    memory: MemoryPolicy

DEFAULT_MODE_POLICIES: Dict[str, ModePolicy] = {
    "chat": ModePolicy(
        mode="chat",
        max_tool_calls=0,
        allowed_registries=[],
        allow_react_loop=False,
        # `low` anche in chat: senza ragionamento Qwen4 Compact sbaglia anche conti semplici (REASONING_RESEARCH.md, 8)
        thinking=ThinkingPolicy(answer="low"),
        memory=MemoryPolicy(context_tokens=1500, facts_k=0)
    ),
    "ask": ModePolicy(
        mode="ask",
        max_tool_calls=5,
        allowed_registries=["web", "code", "memory", "vision", "automations", "calendar", "projects_read", "tasks_read",
                            "things_read", "notes", "trips", "watches", "ui"],
        allow_react_loop=True,
        thinking=ThinkingPolicy(answer="low", select="low"),
        memory=MemoryPolicy(context_tokens=6000, facts_k=5)
    ),
    "act": ModePolicy(
        mode="act",
        max_tool_calls=10,
        allowed_registries=["mcp", "web", "code", "memory", "vision", "email", "automations", "calendar", "executors", "projects", "tasks",
                            "things", "notes", "trips", "watches", "ui"],
        allow_react_loop=True,
        # La sintesi di molti risultati parte più in alto della scelta dei tool, che gira a ogni passo
        thinking=ThinkingPolicy(answer="medium", select="low"),
        memory=MemoryPolicy(context_tokens=6000, facts_k=5, verify_facts=True, episodes_k=3, templates_k=2)
    ),
    "plan": ModePolicy(
        mode="plan",
        max_tool_calls=15,
        allowed_registries=["mcp", "web", "code", "memory", "vision", "email", "automations", "calendar", "executors", "projects", "tasks",
                            "things", "notes", "trips", "watches", "ui"],
        allow_react_loop=True,
        thinking=ThinkingPolicy(answer="medium", select="medium", plan="high"),
        memory=MemoryPolicy(context_tokens=6000, facts_k=5, verify_facts=True, episodes_k=5, templates_k=3)
    ),
}

def get_mode_policy(mode: str) -> ModePolicy:
    """Restituisce la policy associata a una determinata modalità (default chat)."""
    clean_mode = (mode or "chat").lower().strip()
    return DEFAULT_MODE_POLICIES.get(clean_mode, DEFAULT_MODE_POLICIES["chat"])
