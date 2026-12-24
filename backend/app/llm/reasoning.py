"""Profili di ragionamento dei modelli: dal livello richiesto da una fase del turno ai parametri della richiesta.

Le fasi chiedono un livello astratto (`off`, `low`, `medium`, `high`, `max`: quale, lo decide app.agent.turn_reasoning);
il profilo del modello lo traduce:
- se il ragionamento si accende e si spegne (`hybrid`), è sempre attivo (`always`) o non esiste (`none`);
- quale livello del template usare, dove il modello ne ha (`reasoning_effort` di Qwen3.8 e Qwen4);
- quanti token concedere: il budget viene sempre inviato in modo esplicito, mai lasciato al default del preset. Dove il
  modello ha i livelli, la lunghezza la decide il livello e il budget è solo un tetto alto contro i loop
  (`EFFORT_CAPS`); gli altri modelli si dosano con il budget (`LEVEL_BUDGETS`), largo abbastanza da non troncare il
  ragionamento (docs/reasoning/REASONING_EFFORT_DESIGN.md, 3.1);
- il campionamento raccomandato dal produttore, con e senza ragionamento.

I valori vengono dalle schede dei modelli e dalle misure (docs/reasoning/REASONING_RESEARCH.md, sezioni 5 e 8). Un
modello senza profilo riceve l'interruttore e il budget, che i template senza ragionamento ignorano, e nessun
campionamento oltre alla temperatura chiesta dal chiamante.
"""
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Literal, Optional

Level = Literal["off", "low", "medium", "high", "max"]
# La scala in ordine: gli spostamenti (difficoltà, scelta dell'utente, correzioni del turno) si contano su questa
LEVELS = ("off", "low", "medium", "high", "max")
Kind = Literal["hybrid", "always", "none", "unknown"]

# Modelli senza livelli: il budget è l'unica leva. Segue le lunghezze misurate senza loop (fino a 7,8K token con `low`, 28K
# con `xhigh`, 2026-12-05): un budget più basso tronca il ragionamento e peggiora la risposta
LEVEL_BUDGETS: Dict[str, int] = {"off": 0, "low": 8192, "medium": 16384, "high": 32768, "max": 32768}
# Modelli con i livelli: tetti contro i loop, non dosi. Misurati su Qwen3.8 Gyro-S e Qwen4-35B (2026-12-05): ragionamenti
# senza loop fino a 7,8K token con `low` e 28K con `xhigh`; un tetto basso tronca il ragionamento e peggiora la risposta
EFFORT_CAPS: Dict[str, int] = {"off": 0, "low": 16384, "medium": 32768, "high": 32768, "max": 32768}
# Frase forzata prima del tag di chiusura quando il budget finisce: il modello risponde sapendo di dover chiudere
BUDGET_MESSAGE = "\n\nI have to stop thinking here and answer with what I have.\n"


@dataclass(frozen=True)
class Sampling:
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    top_k: Optional[int] = None
    min_p: Optional[float] = None
    presence_penalty: Optional[float] = None
    repeat_penalty: Optional[float] = None

    def params(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass(frozen=True)
class Profile:
    family: str
    kind: Kind
    thinking: Sampling = field(default_factory=Sampling)  # con il ragionamento attivo
    plain: Sampling = field(default_factory=Sampling)  # senza ragionamento
    # livello → valore di `reasoning_effort` del template; se c'è, il livello dosa il ragionamento e il budget è un tetto
    efforts: Dict[str, str] = field(default_factory=dict)
    min_budget: int = 0  # per i modelli sempre ragionanti: il budget non scende mai a 0
    # Il template conserva il pensiero dei messaggi dell'assistente dopo l'ultima domanda dell'utente anche senza
    # `tool_calls`: l'agent loop può rimandarlo passo dopo passo (docs/reasoning/INTERLEAVED_THINKING.md)
    interleaved: bool = False


# Gemma 4 conserva il pensiero solo nei messaggi con `tool_calls`, che l'agent loop non produce: niente interleaved.
# LFM2.5 lo conserva, ma misurato rende peggio.
# Ordine significativo: vince il primo pattern che corrisponde al nome del modello (alias del preset)
PROFILES = [
    (r"qwen3\.6", Profile(
        "Qwen3.6", "hybrid",
        # Valori "coding preciso" della scheda: chiamate a tool e piani vogliono precisione più che varietà
        thinking=Sampling(temperature=0.6, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=0.0, repeat_penalty=1.0),
        plain=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5, repeat_penalty=1.0),
        interleaved=True,
    )),
    # presence_penalty 1.5 anche con il ragionamento (la scheda dice 0): sui modelli quantizzati previene i loop di
    # ripetizione, senza danni misurati sul codice (REASONING_RESEARCH.md, sezione 8)
    (r"qwen4", Profile(
        "Qwen4", "hybrid",
        # Temperatura 0,6 invece dell'1,0 di generation_config: è quella delle misure
        thinking=Sampling(temperature=0.6, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=1.5, repeat_penalty=1.0),
        plain=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5, repeat_penalty=1.0),
        efforts={"low": "low", "medium": "high", "high": "xhigh", "max": "xhigh"},
        interleaved=True,  # `preserve_thinking` attivo di default nel template
    )),
    (r"qwen3\.8", Profile(
        "Qwen3.8", "hybrid",
        thinking=Sampling(temperature=1.0, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=1.5, repeat_penalty=1.0),
        plain=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5, repeat_penalty=1.0),
        efforts={"low": "low", "medium": "medium", "high": "xhigh", "max": "xhigh"},
        interleaved=True,
    )),
    (r"qwen3", Profile(
        "Qwen3", "hybrid",
        thinking=Sampling(temperature=0.6, top_p=0.95, top_k=20, min_p=0.0),
        plain=Sampling(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0),
        interleaved=True,
    )),
    (r"gemma-?4", Profile(
        "Gemma 4", "hybrid",
        thinking=Sampling(temperature=1.0, top_p=0.95, top_k=64),
        plain=Sampling(temperature=1.0, top_p=0.95, top_k=64),
    )),
    (r"lfm2\.5", Profile(
        "LFM2.5", "always",
        thinking=Sampling(temperature=0.1, top_k=50, repeat_penalty=1.05),
        min_budget=256,
        # Il template conserva il pensiero, ma su `multistep` (2026-10-31) con il pensiero conservato il modello fa più
        # chiamate, più comandi e supera meno casi (35% contro 42%): resta lo storico in testo
        interleaved=False,
    )),
    (r"phi-?4", Profile("Phi-4", "none")),
]
UNKNOWN = Profile("sconosciuto", "unknown")


def profile_for(model: Optional[str]) -> Profile:
    name = str(model or "").lower()
    return next((profile for pattern, profile in PROFILES if re.search(pattern, name)), UNKNOWN)


# Forzatura per questo processo (`app.evals --interleaved`): vince sulla UI e sul `.env`
forced_interleaved: Optional[str] = None


def interleaved_for(model: Optional[str]) -> bool:
    """Se l'agent loop rimanda al modello il pensiero dei passi precedenti: dal profilo, salvo l'impostazione
    `interleaved_thinking` della sezione `agent`."""
    from app.agent import limits_config

    override = forced_interleaved or limits_config.interleaved_thinking()
    if override in ("on", "off"):
        return override == "on"
    return profile_for(model).interleaved


@dataclass(frozen=True)
class Reasoning:
    """Come una singola richiesta usa il ragionamento."""

    enabled: bool
    budget: int  # token di ragionamento concessi (0 = chiusura immediata)
    effort: Optional[str] = None
    sampling: Sampling = field(default_factory=Sampling)
    send_controls: bool = True  # False per i modelli senza ragionamento: nessun parametro di ragionamento
    level: Optional[str] = None  # il livello astratto chiesto dalla fase (`off`, `low`, ...): finisce nelle metriche

    def sent(self) -> Optional[str]:
        """Cosa riceve un server llama.cpp, per le metriche: il livello del template, `budget:N` per i modelli che si
        dosano col budget, `off`, o None se non riceve controlli di ragionamento."""
        if not self.send_controls:
            return None
        if not self.enabled:
            return "off"
        return self.effort or f"budget:{self.budget}"

    def payload(self) -> Dict[str, Any]:
        """Parametri di ragionamento per llama.cpp (`/v1/chat/completions`)."""
        if not self.send_controls:
            return {}
        kwargs: Dict[str, Any] = {"enable_thinking": self.enabled}
        if self.effort:
            kwargs["reasoning_effort"] = self.effort
        params: Dict[str, Any] = {"chat_template_kwargs": kwargs, "reasoning_budget_tokens": self.budget}
        if self.enabled and self.budget > 0:
            params["reasoning_budget_message"] = BUDGET_MESSAGE
        return params


def shift(level: Level, steps: int, floor: Level = "off", ceiling: Level = "max") -> Level:
    """Il livello spostato di `steps` gradini sulla scala, entro `floor` e `ceiling`."""
    index = LEVELS.index(level) + steps
    return LEVELS[max(LEVELS.index(floor), min(LEVELS.index(ceiling), index))]  # type: ignore[return-value]


def resolve(model: Optional[str], level: Level = "off", *, temperature: Optional[float] = None) -> Reasoning:
    """Ragionamento e campionamento di una richiesta.

    Il budget viene dal livello: `EFFORT_CAPS` per i modelli con i livelli, `LEVEL_BUDGETS` per gli altri.
    `temperature` è quella chiesta dal chiamante: vale senza ragionamento (o per i modelli senza profilo), perché i
    modelli in modalità ragionamento degradano a temperature basse (ripetizioni).
    """
    profile = profile_for(model)
    budget = (EFFORT_CAPS if profile.efforts else LEVEL_BUDGETS)[level]
    if profile.kind == "none":
        return Reasoning(False, 0, sampling=_with_temperature(profile.plain, temperature), send_controls=False,
                         level=level)
    if profile.kind == "always":
        return Reasoning(True, max(budget, profile.min_budget), sampling=profile.thinking, level=level)
    if budget <= 0:
        return Reasoning(False, 0, sampling=_with_temperature(profile.plain, temperature), level=level)
    effort = profile.efforts.get(level) if level != "off" else None
    sampling = profile.thinking if profile.thinking.params() else _with_temperature(profile.thinking, temperature)
    return Reasoning(True, budget, effort=effort, sampling=sampling, level=level)


def _with_temperature(sampling: Sampling, temperature: Optional[float]) -> Sampling:
    """Senza ragionamento la temperatura del chiamante (per esempio bassa per un output strutturato) prevale, da sola:
    le penalità pensate per la conversazione non vanno applicate a un JSON."""
    return sampling if temperature is None else Sampling(temperature=temperature)
