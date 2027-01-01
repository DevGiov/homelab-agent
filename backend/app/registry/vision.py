import base64
import logging
import os
import urllib.error
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.agent.stream_session import current_session_var
from app.agent.turn_reasoning import TurnReasoning
from app.core import image_utils
from app.core.config import settings
from app.llm import providers, roles
from app.llm.reasoning import resolve
from app.mcp import images as tool_images
from app.registry.base import BaseToolRegistry
from app.security import flows, network

logger = logging.getLogger("vision_registry")

MAX_IMAGE_BYTES = 20 * 1024 * 1024
UPLOADS_URL_PREFIX = "/v1/uploads/"


def _local_image_path(raw: str) -> Optional[Path]:
    """Il file indicato, solo se sta nella directory dei dati (upload, artefatti); None altrimenti.

    Accetta anche l'indirizzo con cui il frontend mostra un upload (`/v1/uploads/<nome>`)."""
    if raw.startswith(UPLOADS_URL_PREFIX):
        candidate = Path(settings.uploads_dir) / Path(raw[len(UPLOADS_URL_PREFIX):]).name
    else:
        candidate = Path(os.path.expanduser(raw))
        if not candidate.is_absolute():
            candidate = Path(settings.uploads_dir) / candidate
    root = Path(settings.data_dir).resolve()
    resolved = candidate.resolve()
    # L'audio delle chiamate può stare nella directory dei dati, ma non è per l'agente
    if resolved.is_relative_to(settings.call_audio_path.resolve()):
        return None
    return resolved if resolved.is_relative_to(root) else None


class VisionRegistry(BaseToolRegistry):
    """
    `inspect_image`: un'immagine locale o di una pagina web. Il modello del turno la riceve e la guarda da sé, come quelle
    di un tool MCP; per chi non può (un modello che non vede, un passo di automazione o di un piano) la descrive una
    chiamata a parte.
    """

    @property
    def name(self) -> str:
        return "vision"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": "inspect_image",
                "description": (
                    "Non serve per le immagini allegate alla conversazione, né per quelle arrivate con il risultato di un tool "
                    "(le foto di un annuncio): quelle le vedi già. "
                    "Apre un'immagine e te la mostra: una di quelle che `web_search` e `http_get` elencano per le pagine lette, un "
                    "altro indirizzo http/https, o un file locale. Usalo quando la risposta dipende da ciò che si vede (com'è fatto "
                    "un oggetto, un grafico, una mappa, il testo in una foto) e il testo trovato non lo dice."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "image_path_or_url": {
                            "type": "string",
                            "description": "Indirizzo http/https dell'immagine, copiato com'è, o percorso assoluto di un file locale."
                        },
                        "prompt": {
                            "type": "string",
                            "description": "Che cosa vuoi sapere dall'immagine (es. 'Qual è il valore sull'asse Y del picco?', 'Trascrivi il testo della ricevuta').",
                            "default": "Analizza dettagliatamente l'immagine fornita e descrivi ogni elemento rilevante, testo, dati o grafici presenti."
                        }
                    },
                    "required": ["image_path_or_url"]
                }
            }
        ]

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        if tool_name != "inspect_image":
            return {"error": f"Tool '{tool_name}' non supportato dal registry Vision"}

        image_path_or_url = str(args.get("image_path_or_url", "")).strip()
        prompt = args.get("prompt") or "Analizza dettagliatamente l'immagine fornita e descrivi ogni elemento rilevante, testo, dati o grafici presenti."

        if not image_path_or_url:
            return {"error": "Il parametro 'image_path_or_url' è obbligatorio."}

        if image_path_or_url.startswith(("http://", "https://")):
            try:
                # Può sollevare ApprovalRequired: la gestisce il ToolRegistryManager
                network.require_approval_unless_listed("inspect_image", image_path_or_url)
                res = network.fetch(image_path_or_url, timeout=15.0, max_bytes=MAX_IMAGE_BYTES)
            except network.NetworkBlocked as e:
                return {"error": str(e), "blocked": True}
            except (urllib.error.URLError, OSError, ValueError) as e:
                return {"error": f"Download dell'immagine da '{image_path_or_url}' non riuscito: {e}"}
            if res.status != 200:
                return {"error": f"Errore HTTP {res.status} durante il download dell'immagine da '{image_path_or_url}'"}
            raw_bytes, source_desc = res.body, res.final_url
        else:
            local_path = _local_image_path(image_path_or_url)
            if local_path is None:
                return {"error": f"Percorso non ammesso: '{image_path_or_url}'. Si possono ispezionare solo le immagini caricate "
                                 "e gli artefatti dell'agente."}
            if not local_path.is_file():
                return {"error": f"File immagine locale non trovato: '{image_path_or_url}'. Un'immagine allegata alla conversazione "
                                 "non ha un percorso: la vedi già, rispondi guardandola."}
            raw_bytes, source_desc = local_path.read_bytes(), str(local_path)

        if not raw_bytes:
            return {"error": "Il contenuto dell'immagine è vuoto."}

        try:
            # Ottimizza e transcodifica forzando JPEG per garantire compatibilità con llama.cpp / stb_image
            opt_bytes, _mime, w, h = image_utils.optimize_image_bytes(raw_bytes, max_dimension=1920, quality=85, force_jpeg=True)
        except Exception as e:
            return {"error": f"Il file non è un'immagine leggibile: {e}"}
        encoded = base64.b64encode(opt_bytes).decode("utf-8")

        # Il prompt lo ha scritto chi ha chiamato il tool: la chiamata ne porta il tag, unito a quello dell'immagine.
        # Il provider passa dalla scelta comune: con un provider cloud attivo valgono il ripiego e il tetto di spesa
        from app.agent.llm_calls import choose_provider
        tag = flows.join(flows.current_call_tag(), flows.result_tag("inspect_image", args))
        seen = {"success": True, "image_source": source_desc, "dimensions": f"{w}x{h}"}
        looker = tool_images.looker()
        if looker is not None:
            own = choose_provider(looker.model, tag)
            if providers.accepts_images(own.provider, own.provider.effective_model(own.model)):
                logger.info(f"Immagine di {source_desc} ({w}x{h}, {len(opt_bytes)} byte) al modello del turno")
                return tool_images.with_image({**seen, "note": "L'immagine è allegata dopo questo risultato: guardala e rispondi da lì."},
                                              encoded)
        choice = choose_provider(args.get("model"), tag, providers.get_provider())
        provider = choice.provider
        model = provider.effective_model(choice.model)
        messages = [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}},
        ]}]
        logger.info(f"Ispezione visiva di {source_desc} ({w}x{h}, {len(opt_bytes)} byte) con '{model}'")
        # Come le altre fasi, con difficoltà e scelta del turno; fuori da un turno `medium`.
        # Un provider senza profili di ragionamento (un cloud) riceve richieste che non ragionano, come in call_llm
        sess = current_session_var.get()
        level = (sess.reasoning_used.turn() if sess is not None else TurnReasoning()).vision()
        reasoning = resolve(model, level if getattr(provider, "reasoning_controls", True) else "off", temperature=0.2)
        # Come call_llm: il server conta nei max_tokens anche il ragionamento
        result = provider.chat(messages, tag=tag, role=roles.VISION, model=model, max_tokens=4096 + (reasoning.budget if reasoning.enabled else 0),
                               reasoning=reasoning, **({"fallback": choice.fallback} if choice.fallback else {}))
        if result.get("error"):
            return {"error": f"Errore dal modello multimodale: {result['error']}"}

        return {**seen, "analysis": (result.get("content") or "").strip()}
