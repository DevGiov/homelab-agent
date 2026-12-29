"""Registry di `show_ui` (docs/mobile/M1_SHOW_UI_CONTRACT.md): il modello descrive un'interfaccia, il server la controlla e
la salva con la risposta, il client la disegna. Sola lettura: nessuna conferma, niente fuori dalla conversazione, niente
scritto da qui su disco."""
from typing import Any, Dict, List

from app.core.config import settings
from app.memory import chat_modes
from app.registry.base import BaseToolRegistry
from app.ui import blocks, surfaces

DEFINITION: Dict[str, Any] = {
    "name": surfaces.SHOW_UI,
    "description": "Draw a small interface on the user's screen: data to look at, a short comparison or a few options to tap.",
    "parameters": {"type": "object", "properties": {
        "title": {"type": "string"},
        "components": {
            "type": "array",
            "items": {"type": "object", "properties": {"type": {"type": "string"}}, "required": ["type"],
                      "additionalProperties": True},
            "description": "Objects by `type` (? = optional): number{value,label,unit?,note?,tone?} | text{text,heading?} | "
                           "progress{label,value,max,unit?,tone?} | list{items:[{label,value?,note?}],heading?} | "
                           "chart{kind:line|bar,label,points:[{x,y}],unit?} | image{artifact_id,alt} | "
                           "choice{options:[{id,label}],question?} (one, last) | "
                           "grid{items:[number|text|progress|list|chart]}. tone: neutral|good|warning|bad. Plain text only.",
        },
        "spoken": {"type": "string", "description": "The same content in one or two spoken sentences."},
    }, "required": ["components", "spoken"]},
}


def _missing_images(block: Dict[str, Any]) -> List[str]:
    """Le immagini del blocco che non sono un artefatto immagine di questa conversazione."""
    from app.automations.db import artifacts as artifacts_db

    conversation = chat_modes.current_conversation()
    missing = []
    for artifact_id in blocks.image_ids(block):
        art = artifacts_db.get_artifact(artifact_id, db_path=settings.automations_db_path, include_content=False)
        if (not art or not conversation or art.get("thread_id") != conversation
                or not str(art.get("mime_type") or "").startswith("image/")):
            missing.append(artifact_id)
    return missing


class UiRegistry(BaseToolRegistry):
    @property
    def name(self) -> str:
        return "ui"

    def get_tools(self) -> List[Dict[str, Any]]:
        # Sempre nell'elenco: se il turno non ha uno schermo lo tolgono `surfaces.refusal` e l'esecuzione, così i gruppi che
        # il router vede non cambiano da un turno all'altro
        return [DEFINITION]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        from app.agent.stream_session import current_session_var  # stream_session arriva qui passando dall'audit log

        surface = surfaces.current()
        if tool_name != surfaces.SHOW_UI or surface is None:
            return {"error": surfaces.NO_SCREEN}
        try:
            block = blocks.build(args, surface)
        except blocks.BlockError as e:
            return {"error": str(e)}
        missing = _missing_images(block)
        if missing:
            return {"error": f"Non sono immagini di questa conversazione: {', '.join(missing)}. Togli il componente `image`."}
        session = current_session_var.get()
        if session is not None:
            session.put({"type": "ui_block", "block": dict(block)})
        return {"status": "shown", "message": blocks.SHOWN, blocks.BLOCK_KEY: block}
