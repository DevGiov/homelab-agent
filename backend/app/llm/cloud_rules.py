"""Regole di campionamento dei modelli cloud.

I profili di `app.llm.reasoning` sono dei modelli locali (llama.cpp): un nome cloud che li combacia (un `qwen.*` su
Bedrock) non ne eredita il campionamento. A un cloud parte solo `temperature`, e mai `top_p` insieme né
`presence_penalty`: alcuni modelli rifiutano la richiesta (HTTP 400). Questa tabella dice cosa fa ogni modello con la
temperatura; ciò che non è in tabella lo impara il provider dal primo rifiuto (`CloudOpenAIProvider._chat`).
"""
import re
from dataclasses import dataclass
from typing import Any, Collection, Dict, Optional

# Il campionamento di un endpoint OpenAI: top_k, min_p e repeat_penalty sono estensioni di llama.cpp. A un cloud parte
# solo `temperature`; gli altri nomi servono a riconoscere il parametro nominato da un 400
SAMPLING_PARAMS = ("temperature", "top_p", "presence_penalty")


@dataclass(frozen=True)
class CloudRules:
    fixed_temperature: Optional[float] = None  # il modello accetta solo questa temperatura
    no_sampling: bool = False  # il modello rifiuta ogni parametro di campionamento


# Il primo pattern che combacia con l'id del modello (senza distinguere le maiuscole) vince
RULES = [
    (r"amazon\.ergo", CloudRules(fixed_temperature=1.0)),
]
NO_RULES = CloudRules()


def rules_for(model: Optional[str]) -> CloudRules:
    name = str(model or "")
    return next((rules for pattern, rules in RULES if re.search(pattern, name, re.IGNORECASE)), NO_RULES)


def sampling_for(model: Optional[str], requested: Dict[str, Any], rejected: Collection[str] = ()) -> Dict[str, Any]:
    """Il campionamento di una richiesta a un cloud. `requested`: quello del chiamante (solo `temperature` conta);
    `rejected`: i parametri che il modello ha già rifiutato."""
    rules = rules_for(model)
    if rules.no_sampling:
        return {}
    temperature = rules.fixed_temperature if rules.fixed_temperature is not None else requested.get("temperature")
    sampling = {"temperature": temperature} if temperature is not None else {}
    return {k: v for k, v in sampling.items() if k not in rejected}
