"""Le istruzioni di un turno nella cache del server dei modelli, prima che arrivi una richiesta.

A freddo il modello locale rilegge circa 4000 token del router e 3000 della risposta: quasi 3 secondi, che in una chiamata sono
silenzio dopo la prima domanda. Le due richieste sono quelle vere, con un saluto al posto della domanda, così il loro inizio è
identico a quello del turno."""
import logging
from typing import Optional

from app.agent import llm_calls, mode_router
from app.agent.agent_loop import AgentLoop
from app.llm import roles
from app.security.flows import Tag

logger = logging.getLogger("graph")

GREETING = "Ciao."


def warm_call(model: Optional[str], style: str, tag: Tag, reasoning_effort: Optional[str] = None) -> None:
    """Router e prima risposta senza tool di una chiamata, con il provider del contesto e l'etichetta della conversazione
    (`tag`), che può mandarle al modello locale. Solo sul motore locale: altrove la cache non è nostra e ogni token si paga.
    Non solleva."""
    llm_calls.channel_style_var.set(style)
    try:
        if getattr(llm_calls.choose_provider(model, tag, role=roles.ANSWER).provider, "local_gpu", False) is not True:
            return
        mode_router.route_turn(GREETING, model=model, tag=tag, in_call=True)
        AgentLoop(GREETING, "ask", None, thread_id=None, web_prefetch_data=None, images=None, security_mode="auto", tool_groups=[],
                  tag=tag, meta={"reasoning": {"choice": reasoning_effort}}, **llm_calls.agent_loop_llm_fns(model, None)).warm()
    except Exception as e:  # la chiamata funziona anche a freddo
        logger.warning(f"Istruzioni della chiamata non preparate: {type(e).__name__}")
