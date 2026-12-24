"""«Migliora la richiesta»: riscrive il testo nel campo del messaggio prima dell'invio (app.agent.brief).

Non salva nulla e non avvia turni: restituisce il testo riscritto, che l'utente legge e manda lui, oppure una domanda se
manca un dato senza cui il lavoro non può cominciare."""
import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agent import brief
from app.agent.nodes.retrieve_memory import recent_turns_node
from app.api import agent_runner
from app.api.deps import verify_api_key
from app.llm import providers
from app.memory import chat_modes
from app.security import flows

logger = logging.getLogger("api")

router = APIRouter(tags=["chat"], dependencies=[Depends(verify_api_key)])

MAX_TEXT_CHARS = 20_000


class BriefRequest(BaseModel):
    text: str = Field(max_length=MAX_TEXT_CHARS)
    thread_id: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    incognito: bool = False
    # Pulita, per una conversazione ancora senza messaggi. La riscrittura legge solo i messaggi della conversazione
    # stessa, con ogni modalità: niente memoria, profilo o altre conversazioni
    clean: bool = False
    sensitivity: Optional[Literal["public", "internal", "private"]] = None


class BriefResponse(BaseModel):
    prompt: str
    question: Optional[str] = None


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


@router.post("/v1/brief", response_model=BriefResponse)
def improve_request(req: BriefRequest) -> BriefResponse:
    if not req.text.strip():
        raise _error(422, "empty_text", "Non c'è un testo da riscrivere.")
    # Lo stesso tag che avrebbe il messaggio inviato, ma senza salvare il livello scelto (per questo `incognito=True`):
    # il livello diventa della conversazione solo quando il messaggio parte
    token = chat_modes.incognito_var.set(req.incognito)  # in incognito né log né metriche tengono il testo
    try:
        tag = agent_runner._input_tag(req.thread_id or "", req.text, None, req.sensitivity, incognito=True)
        recent = recent_turns_node({"thread_id": req.thread_id, "incognito": req.incognito, "tag": tag.to_dict()})
        with providers.use_provider(providers.require_provider(req.provider)):
            result = brief.improve(req.text, conversation=recent["routing_context"], tag=flows.join(recent["routing_tag"]),
                                   model=req.model)
    except providers.ProviderUnavailableError as e:
        raise _error(409, "provider_disabled", str(e)) from e
    except providers.LLMUnavailableError as e:
        logger.warning(f"Riscrittura della richiesta non riuscita: {e}")
        raise _error(502, "model_unavailable", "Il modello non ha risposto: il testo resta com'era.") from e
    finally:
        chat_modes.incognito_var.reset(token)
    if result is None:
        raise _error(502, "no_rewrite", "Il modello non ha prodotto una riscrittura valida: il testo resta com'era.")
    return BriefResponse(prompt=result.prompt, question=result.question)
