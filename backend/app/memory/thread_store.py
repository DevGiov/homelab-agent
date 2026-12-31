import json
import logging
import re
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from app.core.config import settings
from app.core.sqlite_utils import ensure_columns
from app.llm import roles
from app.mcp import images as tool_images
from app.trips import horizon
from app.ui import blocks

logger = logging.getLogger("thread_store")

def new_thread_id() -> str:
    """L'id di una conversazione nuova. Il solo millisecondo non basta: due aperte nello stesso istante, da due schede o da
    due utenti, sarebbero la stessa conversazione."""
    return f"thread_{int(time.time() * 1000)}_{uuid.uuid4().hex[:12]}"


def _new_message_id(prefix: str, now_time: float) -> str:
    # Il solo millisecondo non basta: `INSERT OR REPLACE` sostituirebbe un messaggio salvato nello stesso istante
    return f"{prefix}_{int(now_time * 1000)}_{uuid.uuid4().hex[:6]}"


def _get_conn():
    return sqlite3.connect(settings.checkpoint_db_path)

def init_db():
    """Inizializza le tabelle dei thread: metadati, messaggi, riassunto della parte vecchia della conversazione e
    punto fino a cui i messaggi sono stati consolidati nella memoria a lungo termine."""
    conn = _get_conn()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS thread_metadata (
                thread_id TEXT PRIMARY KEY,
                title TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS thread_messages (
                thread_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                content TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                mode TEXT,
                tool_used TEXT,
                reasoning TEXT,
                plan_steps_json TEXT,
                plan_structure_json TEXT,
                execution_trace_json TEXT,
                rollback_trace_json TEXT,
                is_error INTEGER DEFAULT 0,
                reasoning_content TEXT,
                versions_json TEXT,
                version_index INTEGER DEFAULT 0,
                images_json TEXT,
                metrics_json TEXT,
                web_prefetch_json TEXT,
                model TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (thread_id, message_id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS thread_summaries (
                thread_id TEXT PRIMARY KEY,
                summary TEXT NOT NULL,
                covered INTEGER NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Ogni ripiegamento dei messaggi vecchi nel riassunto (automatico o a mano), per la nota nella chat (W23). Non è un
        # messaggio: `get_history` e `get_thread_messages` non lo vedono, quindi non arriva mai al modello
        conn.execute("""
            CREATE TABLE IF NOT EXISTS thread_compactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                trigger TEXT NOT NULL,
                folded INTEGER NOT NULL,
                covered INTEGER NOT NULL,
                after_message_id TEXT,
                summary TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_thread_compactions_thread ON thread_compactions (thread_id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS thread_consolidation (
                thread_id TEXT PRIMARY KEY,
                covered INTEGER NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Sensibilità (app.security.flows): di ogni messaggio, del riassunto (la più alta tra i messaggi che copre) e
        # il livello minimo scelto dall'utente per la conversazione. NULL = public, come i messaggi nuovi
        ensure_columns(conn, "thread_messages", {"sensitivity": "TEXT", "sensitivity_json": "TEXT"})
        ensure_columns(conn, "thread_summaries", {"sensitivity": "TEXT"})
        ensure_columns(conn, "thread_metadata", {"sensitivity": "TEXT"})
        # Chat isolata e pulita (app.memory.chat_modes): NULL = no
        ensure_columns(conn, "thread_metadata", {"isolated": "INTEGER", "clean": "INTEGER"})
        # Provider e modello: quelli scelti per la conversazione (l'ultima richiesta) e quelli di ogni risposta.
        # NULL = una conversazione di prima dei provider per richiesta: vale il provider predefinito
        ensure_columns(conn, "thread_metadata", {"provider": "TEXT", "model": "TEXT"})
        ensure_columns(conn, "thread_messages", {"provider": "TEXT"})
        # Chiamate del turno andate al modello locale (label o tetto di spesa): JSON, NULL se nessuna
        ensure_columns(conn, "thread_messages", {"fallbacks_json": "TEXT"})
        # La scelta di un pulsante di `show_ui` (app.ui.choices): il messaggio non è parola dell'utente
        ensure_columns(conn, "thread_messages", {"choice_json": "TEXT"})
        # Task in background (app.tasks): il task da cui nasce una risposta, e quello creato dal turno che delega
        # ({"task_id", "status", "request"} al momento della creazione: lo stato vero si legge dal task)
        ensure_columns(conn, "thread_messages", {"task_id": "TEXT", "task_json": "TEXT"})
        conn.commit()
    finally:
        conn.close()


def get_thread_title(thread_id: str) -> Optional[str]:
    """Recupera il titolo salvato per un thread."""
    if not thread_id:
        return None
    try:
        conn = _get_conn()
        cursor = conn.cursor()
        cursor.execute("SELECT title FROM thread_metadata WHERE thread_id = ?", (thread_id,))
        row = cursor.fetchone()
        conn.close()
        return row[0] if row and row[0] else None
    except Exception as e:
        logger.warning(f"Errore lettura titolo per thread '{thread_id}': {e}")
        return None


def set_thread_title(thread_id: str, title: str):
    """Imposta o aggiorna il titolo di un thread."""
    if not thread_id or not title:
        return
    try:
        conn = _get_conn()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO thread_metadata (thread_id, title, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(thread_id) DO UPDATE SET title = excluded.title, updated_at = CURRENT_TIMESTAMP
        """, (thread_id, title.strip()))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Errore aggiornamento titolo per thread '{thread_id}': {e}")


def get_thread_sensitivity(thread_id: str) -> Optional[str]:
    """Livello minimo della conversazione scelto dall'utente (public, internal, private), None se non l'ha scelto."""
    if not thread_id:
        return None
    conn = _get_conn()
    try:
        row = conn.execute("SELECT sensitivity FROM thread_metadata WHERE thread_id = ?", (thread_id,)).fetchone()
    finally:
        conn.close()
    return row[0] if row and row[0] else None


def _modes_rows(query: str, args: Tuple = ()) -> list:
    """Senza lo schema delle conversazioni non ce n'è nessuna, quindi nessuna modalità; ogni altro errore si propaga: chi
    chiede se una chat è isolata non deve sentirsi dire di no perché la lettura è fallita."""
    conn = _get_conn()
    try:
        return conn.execute(query, args).fetchall()
    except sqlite3.OperationalError as e:
        if "no such table" not in str(e):
            raise
        return []
    finally:
        conn.close()


def get_thread_modes(thread_id: str) -> Tuple[bool, bool]:
    """(isolata, pulita) della conversazione."""
    rows = _modes_rows("SELECT isolated, clean FROM thread_metadata WHERE thread_id = ?", (thread_id,))
    return (bool(rows[0][0]), bool(rows[0][1])) if rows else (False, False)


def set_thread_modes(thread_id: str, *, isolated: Optional[bool] = None, clean: Optional[bool] = None) -> None:
    """Salva le modalità indicate; None lascia quella che c'è."""
    if not thread_id:
        return
    conn = _get_conn()
    try:
        conn.execute("""
            INSERT INTO thread_metadata (thread_id, isolated, clean, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(thread_id) DO UPDATE SET isolated = COALESCE(excluded.isolated, isolated),
                clean = COALESCE(excluded.clean, clean), updated_at = CURRENT_TIMESTAMP
        """, (thread_id, isolated, clean))
        conn.commit()
    finally:
        conn.close()


def conversation_exists(thread_id: str) -> bool:
    """Ha messaggi o un titolo (una conversazione appena nata dal riepilogo non ha ancora messaggi)."""
    conn = _get_conn()
    try:
        return conn.execute("SELECT 1 FROM thread_messages WHERE thread_id = ? UNION ALL "
                            "SELECT 1 FROM thread_metadata WHERE thread_id = ? AND title IS NOT NULL LIMIT 1",
                            (thread_id, thread_id)).fetchone() is not None
    finally:
        conn.close()


def isolated_thread_ids() -> Set[str]:
    return {row[0] for row in _modes_rows("SELECT thread_id FROM thread_metadata WHERE isolated = 1")}


def set_thread_sensitivity(thread_id: str, level: str) -> None:
    conn = _get_conn()
    try:
        conn.execute("""
            INSERT INTO thread_metadata (thread_id, sensitivity, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(thread_id) DO UPDATE SET sensitivity = excluded.sensitivity, updated_at = CURRENT_TIMESTAMP
        """, (thread_id, level))
        conn.commit()
    finally:
        conn.close()


def set_thread_model(thread_id: str, provider: Optional[str], model: Optional[str]) -> None:
    """La scelta di provider e modello della conversazione, quella dell'ultima richiesta."""
    if not thread_id:
        return
    conn = _get_conn()
    try:
        conn.execute("""
            INSERT INTO thread_metadata (thread_id, provider, model, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(thread_id) DO UPDATE SET provider = excluded.provider, model = excluded.model,
            updated_at = CURRENT_TIMESTAMP
        """, (thread_id, provider, model))
        conn.commit()
    finally:
        conn.close()


def saved_thread_model(thread_id: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """(provider, modello) salvati con la conversazione, (None, None) se non ce ne sono."""
    if not thread_id:
        return None, None
    conn = _get_conn()
    try:
        row = conn.execute("SELECT provider, model FROM thread_metadata WHERE thread_id = ?", (thread_id,)).fetchone()
    finally:
        conn.close()
    provider, model = (row or (None, None))
    return provider or None, model or None


def get_thread_model(thread_id: str) -> Tuple[str, Optional[str]]:
    """(provider, modello) della conversazione. Senza un provider salvato vale il predefinito; modello None = il
    predefinito del provider."""
    from app.llm.providers import default_provider_name
    provider, model = saved_thread_model(thread_id)
    return provider or default_provider_name(), model


def thread_label(thread_id: str) -> Optional[str]:
    """L'etichetta più alta tra i messaggi del thread e il suo livello minimo (per le chiamate che li riassumono)."""
    conn = _get_conn()
    try:
        rows = conn.execute("SELECT sensitivity FROM thread_messages WHERE thread_id = ? AND sensitivity IS NOT NULL",
                            (thread_id,)).fetchall()
    finally:
        conn.close()
    from app.security.flows import Label
    labels = [Label.parse(r[0], Label.PUBLIC) for r in rows]
    floor = get_thread_sensitivity(thread_id)
    if floor:
        labels.append(Label.parse(floor, Label.PUBLIC))
    return max(labels).key if labels else None


# Gli esempi servono ai modelli piccoli: senza, rispondono al messaggio o cambiano lingua
TITLE_PROMPT = """You name conversations. Reply with the title only: 3-5 words, in the same language as the message, \
no quotes, no final punctuation. Never answer or carry out the message.

Message: perché il router si riavvia ogni notte?
Title: Riavvii notturni del router

Message: scrivi uno script che comprime i log
Title: Script per comprimere i log

Message: How do I repot a cactus?
Title: Repotting a cactus

Message: buongiorno!
Title: Saluti"""


def clean_title(raw: str) -> str:
    """La prima riga del modello senza l'etichetta «Title:» ripetuta dal prompt, Markdown, virgolette ai bordi e punto
    finale. Un apostrofo dentro una parola resta."""
    def trim(text: str) -> str:
        return re.sub(r"""^[\s"'«#]+|[\s"'».]+$""", "", text)

    line = trim(re.sub(r"[`*]", "", next((x for x in raw.splitlines() if x.strip()), "")))
    return trim(re.sub(r"^(?:title|titolo)\s*:", "", line, flags=re.I))


def generate_and_save_title(thread_id: str, user_prompt: str, model: Optional[str] = None, tag: Any = None,
                            provider: Optional[str] = None) -> str:
    """Genera via LLM un titolo conciso in italiano (3-5 parole) e lo salva in SQLite.

    `tag`: sensibilità del testo da cui nasce il titolo; senza, quella del thread. `provider`: quello del turno, passato
    esplicito perché il titolo si genera in un thread a parte (senza, quello del turno corrente o il predefinito).

    Senza testo (un messaggio di sole immagini) non chiede niente al modello: resta il titolo che c'è già."""
    if not thread_id:
        return "Nuova Conversazione"
    if not user_prompt or not user_prompt.strip():
        return get_thread_title(thread_id) or "Nuova Conversazione"
    try:
        from app.llm import providers
        chosen = providers.get_provider(provider)
        prompt_msgs = [
            {
                "role": "system",
                "content": TITLE_PROMPT
            },
            {
                "role": "user",
                "content": f"Message: {user_prompt[:300]}\nTitle:"
            }
        ]
        from app.security import flows
        title_tag = flows.join(tag) if tag else flows.tag_of(thread_label(thread_id) or "public", "titolo")
        from app.agent.llm_calls import choose_provider
        choice = choose_provider(model, title_tag, chosen, role=roles.TITLE)
        res = choice.provider.chat(prompt_msgs, tag=title_tag, role=roles.TITLE, model=choice.model, max_tokens=25,
                                   temperature=0.3, **({"fallback": choice.fallback} if choice.fallback else {}))
        raw_title = res.get("content", "").strip()
        title = clean_title(raw_title)[:50] or user_prompt[:30].strip()
        set_thread_title(thread_id, title)
        return title
    except Exception as e:
        logger.warning(f"Impossibile generare titolo con LLM per '{thread_id}': {e}")
        fallback = user_prompt[:35].strip()
        set_thread_title(thread_id, fallback)
        return fallback


def save_user_message(
    thread_id: str,
    user_input: str,
    user_msg_id: Optional[str] = None,
    timestamp_str: Optional[str] = None,
    versions: Optional[List[Dict[str, Any]]] = None,
    version_index: int = 0,
    images: Optional[List[str]] = None,
    sensitivity: Optional[str] = None,
    task_id: Optional[str] = None,
    tag: Optional[Any] = None,
    choice: Optional[Dict[str, Any]] = None,
) -> str:
    """Salva o aggiorna il messaggio dell'utente in SQLite con supporto a versioni multiple e immagini.

    `sensitivity`: etichetta del messaggio (livello della conversazione e rilevatori). `task_id`: il task a cui il
    messaggio è rivolto (una nota, T2_CONTRACT punto 1). `tag`: l'etichetta con i suoi motivi (`flows.Tag`), da cui si sa
    perché il messaggio è riservato (un'immagine mandata da un canale, un IBAN, il livello della conversazione). Resta
    segnato non attendibile solo un messaggio inoltrato, scritto da altri (`get_history` -> `untrusted`): il revisore
    della modalità auto non lo tratta come un messaggio dell'utente. `choice` (`Choice.saved`): il testo è quello di un
    pulsante scelto (`get_history` -> `chosen`, e `untrusted` se il blocco lo era)."""
    if not thread_id:
        return ""
    if not user_input and not images:
        return ""
    conn = _get_conn()
    cursor = conn.cursor()
    now_time = time.time()
    time_str = timestamp_str or time.strftime("%H:%M", time.localtime(now_time))
    msg_id = user_msg_id or _new_message_id("user", now_time)
    versions_json = json.dumps(versions, ensure_ascii=False) if versions else None
    images_json = json.dumps(images, ensure_ascii=False) if images else None
    detail_json = None
    if tag is not None and tag.reasons:
        from app.security.flows import is_forwarded
        detail_json = json.dumps({"label": sensitivity or "public", "untrusted": is_forwarded(tag),
                                  "reasons": list(tag.reasons)}, ensure_ascii=False)
    try:
        cursor.execute("""
            INSERT OR REPLACE INTO thread_messages
            (thread_id, message_id, sender, content, timestamp, versions_json, version_index, images_json, sensitivity,
             task_id, sensitivity_json, choice_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (thread_id, msg_id, "user", user_input or "", time_str, versions_json, version_index, images_json, sensitivity,
              task_id, detail_json, json.dumps(choice) if choice else None))
        conn.commit()
        return msg_id
    except Exception as e:
        logger.error(f"Errore salvataggio messaggio utente thread '{thread_id}': {e}")
        return ""
    finally:
        conn.close()


def save_assistant_message(
    thread_id: str,
    response_data: Dict[str, Any],
    ast_msg_id: Optional[str] = None,
    timestamp_str: Optional[str] = None,
    versions: Optional[List[Dict[str, Any]]] = None,
    version_index: int = 0
) -> str:
    """Salva o aggiorna la risposta dell'assistente in SQLite con tutti i campi strutturati e versioni."""
    if not thread_id:
        return ""
    conn = _get_conn()
    cursor = conn.cursor()
    now_time = time.time()
    time_str = timestamp_str or time.strftime("%H:%M", time.localtime(now_time))
    msg_id = ast_msg_id or _new_message_id("msg", now_time)
    try:
        resp_text = response_data.get("response", "")
        mode = response_data.get("mode")
        tool_used = response_data.get("tool_used")
        reasoning_content = response_data.get("reasoning_content")

        plan_steps = response_data.get("plan_steps")
        plan_steps_json = json.dumps(plan_steps, ensure_ascii=False) if plan_steps else None

        plan_structure = response_data.get("plan_structure")
        plan_structure_json = json.dumps(plan_structure, ensure_ascii=False) if plan_structure else None

        execution_trace = response_data.get("execution_trace")
        execution_trace_json = json.dumps(execution_trace, ensure_ascii=False) if execution_trace else None

        rollback_trace = response_data.get("rollback_trace")
        rollback_trace_json = json.dumps(rollback_trace, ensure_ascii=False) if rollback_trace else None

        reasoning = None
        if execution_trace and isinstance(execution_trace, list):
            for tr in execution_trace:
                if isinstance(tr, dict) and tr.get("reasoning"):
                    reasoning = tr.get("reasoning")
                    break

        is_error = 1 if response_data.get("error") else 0
        versions_json = json.dumps(versions, ensure_ascii=False) if versions else response_data.get("versions_json")
        v_idx = version_index if versions is not None else response_data.get("version_index", 0)

        metrics = response_data.get("metrics")
        metrics_json = json.dumps(metrics, ensure_ascii=False) if metrics else None

        web_prefetch = response_data.get("web_prefetch")
        web_prefetch_json = json.dumps(web_prefetch, ensure_ascii=False) if web_prefetch else None
        model = response_data.get("model")
        provider = response_data.get("provider")
        # Etichetta del turno che ha scritto la risposta (ChatResponse.sensitivity)
        sens = response_data.get("sensitivity")
        sensitivity = sens.get("label") if isinstance(sens, dict) else sens
        # Il tag intero (motivi e non attendibilità), per l'indicatore della conversazione nella UI
        sensitivity_json = json.dumps(sens, ensure_ascii=False) if isinstance(sens, dict) else None
        fallbacks = response_data.get("fallbacks")
        fallbacks_json = json.dumps(fallbacks, ensure_ascii=False) if fallbacks else None
        created_task = response_data.get("task")
        task_json = json.dumps(created_task, ensure_ascii=False) if created_task else None
        task_id = response_data.get("task_id")

        cursor.execute("""
            INSERT OR REPLACE INTO thread_messages
            (thread_id, message_id, sender, content, timestamp, mode, tool_used, reasoning,
             plan_steps_json, plan_structure_json, execution_trace_json, rollback_trace_json,
             is_error, reasoning_content, versions_json, version_index, metrics_json, web_prefetch_json, model, sensitivity,
             sensitivity_json, provider, fallbacks_json, task_id, task_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            thread_id,
            msg_id,
            "assistant",
            resp_text,
            time_str,
            mode,
            tool_used,
            reasoning,
            plan_steps_json,
            plan_structure_json,
            execution_trace_json,
            rollback_trace_json,
            is_error,
            reasoning_content,
            versions_json,
            v_idx,
            metrics_json,
            web_prefetch_json,
            model,
            sensitivity,
            sensitivity_json,
            provider,
            fallbacks_json,
            task_id,
            task_json,
        ))
        conn.commit()
        _link_saved_artifacts(thread_id, msg_id, execution_trace)
        return msg_id
    except Exception as e:
        logger.error(f"Errore salvataggio risposta assistente thread '{thread_id}': {e}")
        return ""
    finally:
        conn.close()


def _link_saved_artifacts(thread_id: str, message_id: str, execution_trace: Any) -> None:
    """Gli artefatti che la risposta ha salvato (W24) ricevono l'id del messaggio. Non blocca mai il salvataggio."""
    if not execution_trace:
        return
    try:
        from app.automations.db import artifacts as artifacts_db
        artifacts_db.link_artifacts_to_message(thread_id, message_id, execution_trace, db_path=settings.automations_db_path)
    except Exception as e:
        logger.warning(f"Artefatti della risposta '{message_id}' non collegati al messaggio: {e}")


def update_message_version(thread_id: str, message_id: str, version_index: int):
    """Aggiorna l'indice della versione attiva per un messaggio."""
    if not thread_id or not message_id:
        return
    try:
        conn = _get_conn()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE thread_messages SET version_index = ?
            WHERE thread_id = ? AND message_id = ?
        """, (version_index, thread_id, message_id))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Errore update version_index msg '{message_id}': {e}")


def update_message_versions_data(thread_id: str, message_id: str, versions: List[Dict[str, Any]], version_index: int):
    """Aggiorna lo storico completo delle versioni e l'indice attivo per un messaggio."""
    if not thread_id or not message_id:
        return
    try:
        conn = _get_conn()
        cursor = conn.cursor()
        versions_json = json.dumps(versions, ensure_ascii=False)
        cursor.execute("""
            UPDATE thread_messages SET versions_json = ?, version_index = ?
            WHERE thread_id = ? AND message_id = ?
        """, (versions_json, version_index, thread_id, message_id))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Errore update versions_data msg '{message_id}': {e}")


def save_turn(thread_id: str, user_input: str, response_data: Dict[str, Any], images: Optional[List[str]] = None):
    """
    Salva atomicamente in SQLite sia il messaggio utente che la risposta assistente.
    """
    if not thread_id:
        return
    now_time = time.time()
    time_str = time.strftime("%H:%M", time.localtime(now_time))
    save_user_message(thread_id, user_input, timestamp_str=time_str, images=images)
    save_assistant_message(thread_id, response_data, timestamp_str=time_str)


def get_thread_messages(thread_id: str) -> List[Dict[str, Any]]:
    """
    Recupera la cronologia messaggi tipata e strutturata per un thread.
    """
    if not thread_id:
        return []

    conn = _get_conn()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            SELECT message_id, sender, content, timestamp, mode, tool_used, reasoning,
                   plan_steps_json, plan_structure_json, execution_trace_json, rollback_trace_json,
                   is_error, reasoning_content, versions_json, version_index, images_json, metrics_json,
                   web_prefetch_json, model, sensitivity, sensitivity_json, provider, fallbacks_json, task_id, task_json,
                   choice_json
            FROM thread_messages
            WHERE thread_id = ?
            ORDER BY rowid ASC
        """, (thread_id,))
        rows = cursor.fetchall()
        conn.close()

        from app.llm.providers import default_provider_name
        default_provider = default_provider_name()
        messages = []
        for row in rows:
            (m_id, sender, content, ts, mode, tool_used, reasoning,
             ps_json, pst_json, et_json, rt_json, is_err, reasoning_content,
             vers_json, v_idx, img_json, met_json, wp_json, model_val, sens_label, sens_json, provider_val, fb_json,
             task_id_val, task_json_val, choice_json) = row

            versions_parsed = None
            if vers_json:
                try:
                    versions_parsed = json.loads(vers_json)
                except Exception:
                    versions_parsed = None

            images_parsed = None
            if img_json:
                try:
                    images_parsed = json.loads(img_json)
                except Exception:
                    images_parsed = None

            metrics_parsed = None
            if met_json:
                try:
                    metrics_parsed = json.loads(met_json)
                except Exception:
                    metrics_parsed = None

            web_prefetch_parsed = None
            if wp_json:
                try:
                    web_prefetch_parsed = json.loads(wp_json)
                except Exception:
                    web_prefetch_parsed = None

            fallbacks_parsed = None
            if fb_json:
                try:
                    fallbacks_parsed = json.loads(fb_json)
                except Exception:
                    fallbacks_parsed = None

            msg_obj = {
                "id": m_id,
                "sender": sender,
                "content": content,
                "timestamp": ts,
                "mode": mode,
                "tool_used": tool_used,
                "reasoning": reasoning,
                "plan_steps": json.loads(ps_json) if ps_json else None,
                "plan_structure": json.loads(pst_json) if pst_json else None,
                "execution_trace": json.loads(et_json) if et_json else None,
                "rollback_trace": json.loads(rt_json) if rt_json else None,
                "isError": bool(is_err),
                "reasoning_content": reasoning_content,
                "versions": versions_parsed,
                "versionIndex": v_idx if v_idx is not None else 0,
                "images": images_parsed,
                "metrics": metrics_parsed,
                "web_prefetch": web_prefetch_parsed,
                "model": model_val,
                # Una risposta di prima dei provider per richiesta: il predefinito
                "provider": (provider_val or default_provider) if sender == "assistant" else None,
                "sensitivity": _sensitivity_of(sens_label, sens_json),
                "fallbacks": fallbacks_parsed,
                "task_id": task_id_val,
                "task": json.loads(task_json_val) if task_json_val else None,
            }
            shown = blocks.public(blocks.stored_blocks(msg_obj["execution_trace"]))
            if shown:
                msg_obj["ui_blocks"] = shown
            choice = _choice_of(choice_json)
            if choice:
                msg_obj["chosen"] = True
                msg_obj["ui_choice"] = {"block_id": choice.get("block_id"), "option_id": choice.get("option_id")}
            messages.append(msg_obj)

        return messages
    except Exception as e:
        logger.error(f"Errore lettura messaggi thread '{thread_id}': {e}")
        return []


def _sensitivity_of(label: Optional[str], detail_json: Optional[str]) -> Dict[str, Any]:
    """Etichetta di un messaggio per la UI: il tag intero se salvato, altrimenti solo l'etichetta (public se manca)."""
    if detail_json:
        try:
            detail = json.loads(detail_json)
            if isinstance(detail, dict) and detail.get("label"):
                return detail
        except ValueError:
            pass
    return {"label": label or "public", "untrusted": False, "reasons": []}


def _active_content(content: str, versions_json: Optional[str], version_index: Optional[int]) -> str:
    """Il testo della versione mostrata nella UI (una rigenerazione o una modifica aggiunge versioni)."""
    if versions_json:
        try:
            versions = json.loads(versions_json)
            if 0 <= (version_index or 0) < len(versions):
                return versions[version_index or 0].get("content") or content
        except (ValueError, AttributeError, TypeError):
            pass
    return content


def request_step(trace: Any) -> Optional[Dict[str, Any]]:
    """Il passo di una traccia che chiede un'approvazione: l'ultimo, perché lì il turno si è fermato."""
    if isinstance(trace, str):
        try:
            trace = json.loads(trace)
        except ValueError:
            return None
    last = trace[-1] if isinstance(trace, list) and trace else None
    return last if isinstance(last, dict) and last.get("approval_required") and last.get("request_id") else None


def last_request_message(thread_id: str, request_id: str) -> Optional[str]:
    """L'id dell'ultimo messaggio della conversazione, se è quello che chiede l'approvazione `request_id`."""
    conn = _get_conn()
    try:
        row = conn.execute("SELECT message_id, sender, execution_trace_json, task_id FROM thread_messages WHERE thread_id = ?"
                           " ORDER BY rowid DESC LIMIT 1", (thread_id,)).fetchone()
    finally:
        conn.close()
    if not row or row[1] != "assistant" or row[3]:
        return None
    step = request_step(row[2])
    return row[0] if step and step["request_id"] == request_id else None


def _request_note(trace_json: Optional[str]) -> Optional[str]:
    """Come l'agente rilegge una sua richiesta di approvazione: la domanda, senza id e motivi tecnici."""
    step = request_step(trace_json) if trace_json and '"approval_required"' in trace_json else None
    if step is None:
        return None
    from app.security.approval_question import question
    return f"[Ho chiesto conferma all'utente: {step.get('question') or question(step.get('tool_name') or '', step.get('args'), step.get('command_preview'))}]"


def get_history(thread_id: str) -> List[Dict[str, Any]]:
    """La conversazione come la vede l'agente: ruolo, testo della versione attiva, modalità, tool e data di
    creazione (UTC). Esclude i messaggi vuoti e gli errori."""
    if not thread_id:
        return []
    conn = _get_conn()
    try:
        rows = conn.execute("""
            SELECT sender, content, versions_json, version_index, mode, tool_used, created_at, sensitivity, sensitivity_json,
                   execution_trace_json, choice_json
            FROM thread_messages
            WHERE thread_id = ? AND COALESCE(is_error, 0) = 0
            ORDER BY rowid ASC
        """, (thread_id,)).fetchall()
    finally:
        conn.close()
    history = []
    for (sender, content, versions_json, version_index, mode, tool_used, created_at, sensitivity, sensitivity_json,
         trace_json, choice_json) in rows:
        text = _request_note(trace_json)
        if text is None:
            text = _active_content(content, versions_json, version_index).strip()
            shown = blocks.stored_blocks(_steps_of(trace_json, blocks.BLOCK_KEY))
            if shown:
                text = blocks.with_screen_note(text, shown)
        # Anche una risposta che si è fermata a chiedere una conferma può aver calcolato un viaggio
        trips = horizon.trips_in(_steps_of(trace_json, "__trip_"))
        if text and trips:
            text = horizon.with_trip_note(text, trips)
        if text:
            text = tool_images.with_images_note(text, tool_images.arrived(_steps_of(trace_json, f'"{tool_images.TRACE_KEY}": ')))
            # `untrusted`: la risposta è stata scritta dopo aver letto contenuto non attendibile (pagine web, email)
            choice = _choice_of(choice_json)
            untrusted = bool(_sensitivity_of(sensitivity, sensitivity_json).get("untrusted") or (choice or {}).get("untrusted"))
            history.append({"role": sender, "content": text, "mode": mode, "tool_used": tool_used, "created_at": created_at,
                            "sensitivity": sensitivity, "untrusted": untrusted,
                            "tag": _saved_tag(sensitivity, sensitivity_json, versions_json),
                            **({"chosen": True} if choice else {})})
    return history


def _steps_of(trace_json: Optional[str], mark: str) -> Any:
    """La traccia salvata, letta solo se può avere i passi cercati, che contengono `mark`."""
    if not trace_json or mark not in trace_json:
        return None
    try:
        return json.loads(trace_json)
    except ValueError:
        return None


def _choice_of(choice_json: Optional[str]) -> Optional[Dict[str, Any]]:
    """La scelta salvata con un messaggio; se non si legge il messaggio resta una scelta, non attendibile."""
    if not choice_json:
        return None
    try:
        choice = json.loads(choice_json)
    except ValueError:
        choice = None
    return choice if isinstance(choice, dict) else {"untrusted": True}


def choice_rows(thread_id: str) -> List[Dict[str, Any]]:
    """Tutti i messaggi della conversazione, errori compresi, con ciò che serve a `app.ui.choices.resolve`. I blocchi vengono
    dalla traccia scritta dal server, non dalle versioni che manda il client."""
    if not thread_id:
        return []
    conn = _get_conn()
    try:
        rows = conn.execute("SELECT sender, execution_trace_json, sensitivity, sensitivity_json, choice_json FROM thread_messages"
                            " WHERE thread_id = ? ORDER BY rowid ASC", (thread_id,)).fetchall()
    finally:
        conn.close()
    return [{"role": sender, "ui_blocks": blocks.stored_blocks(_steps_of(trace_json, blocks.BLOCK_KEY)), "sensitivity": sensitivity,
             "untrusted": bool(_sensitivity_of(sensitivity, sensitivity_json).get("untrusted")
                               or (_choice_of(choice_json) or {}).get("untrusted")),
             "awaiting": request_step(trace_json) is not None}
            for sender, trace_json, sensitivity, sensitivity_json, choice_json in rows]


def last_user_message_id(thread_id: str, content: Optional[str] = None) -> Optional[str]:
    """L'id dell'ultimo messaggio dell'utente nella conversazione; con `content`, l'ultimo con quel testo."""
    if not thread_id:
        return None
    sql, params = "SELECT message_id FROM thread_messages WHERE thread_id = ? AND sender = 'user'", [thread_id]
    if content is not None:
        sql += " AND content = ?"
        params.append(content)
    conn = _get_conn()
    try:
        row = conn.execute(f"{sql} ORDER BY rowid DESC LIMIT 1", params).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def last_images(thread_id: Optional[str], messages: int) -> Optional[Tuple[List[str], Optional[str]]]:
    """Le immagini dell'ultimo messaggio dell'utente che ne ha, tra gli ultimi `messages` della conversazione, con
    l'etichetta di quel messaggio. None se non ce ne sono."""
    if not thread_id:
        return None
    conn = _get_conn()
    try:
        rows = conn.execute("SELECT sender, images_json, sensitivity FROM thread_messages WHERE thread_id = ?"
                            " ORDER BY rowid DESC LIMIT ?", (thread_id, messages)).fetchall()
    finally:
        conn.close()
    for sender, images_json, sensitivity in rows:
        if sender == "user" and images_json:
            try:
                images = json.loads(images_json)
            except ValueError:
                return None
            return (images, sensitivity) if images else None
    return None


def title_is_provisional(thread_id: str) -> bool:
    """Il titolo è ancora l'inizio tagliato del primo messaggio e nessuna risposta è arrivata in fondo: il primo turno è
    stato interrotto prima di chiederne uno al modello."""
    from app.agent.nodes.respond import INTERRUPTED_NOTE
    title = get_thread_title(thread_id)
    messages = get_history(thread_id)
    first = next((m["content"] for m in messages if m["role"] == "user"), "")
    return bool(title) and title == first.strip()[:35].strip() and all(
        m["content"].endswith(INTERRUPTED_NOTE) for m in messages if m["role"] == "assistant")


def recent_steps(thread_id: Optional[str], messages: int = 40) -> List[Dict[str, Any]]:
    """I passi delle ultime `messages` risposte dell'assistente del thread (dalla traccia di esecuzione), dal più vecchio."""
    if not thread_id:
        return []
    conn = _get_conn()
    try:
        rows = conn.execute("""
            SELECT execution_trace_json FROM thread_messages
            WHERE thread_id = ? AND sender = 'assistant'
            ORDER BY rowid DESC LIMIT ?
        """, (thread_id, messages)).fetchall()
    finally:
        conn.close()
    steps: List[Dict[str, Any]] = []
    for (trace_json,) in reversed(rows):
        try:
            trace = json.loads(trace_json) if trace_json else None
        except ValueError:
            continue
        steps += [entry for entry in trace if isinstance(entry, dict)] if isinstance(trace, list) else []
    return steps


def recent_tool_names(thread_id: str, messages: int = 6) -> List[str]:
    """I tool chiamati nelle ultime `messages` risposte dell'assistente del thread, dal più vecchio, senza doppioni. Il turno
    successivo li tiene tra i tool inviati al modello (W14)."""
    names = [step.get("tool_name") for step in recent_steps(thread_id, messages)]
    return list(dict.fromkeys(name for name in names if isinstance(name, str) and name))


def _saved_tag(label: Optional[str], detail_json: Optional[str], versions_json: Optional[str]) -> Optional[Dict[str, Any]]:
    """Il tag intero salvato con il messaggio (con la parte senza memoria e i riferimenti ai ricordi richiamati, design
    9.8), per `flows.message_tag`. None se non c'è, se non è dell'etichetta salvata, o se il messaggio ha più versioni:
    il tag descrive solo l'ultima risposta salvata, e la versione mostrata può essere un'altra. Senza, vale l'etichetta
    intera."""
    if not label or not detail_json:
        return None
    if versions_json:
        try:
            versions = json.loads(versions_json)
        except ValueError:
            return None
        if not isinstance(versions, list) or len(versions) > 1:
            return None
    try:
        detail = json.loads(detail_json)
    except ValueError:
        return None
    if not isinstance(detail, dict) or detail.get("label") != label:
        return None
    return detail


def get_summary(thread_id: str) -> Tuple[str, int]:
    """Riassunto dei primi `covered` messaggi della cronologia; ("", 0) se il thread non ne ha."""
    conn = _get_conn()
    try:
        row = conn.execute("SELECT summary, covered FROM thread_summaries WHERE thread_id = ?", (thread_id,)).fetchone()
    finally:
        conn.close()
    return (row[0], row[1]) if row else ("", 0)


def get_summary_sensitivity(thread_id: str) -> Optional[str]:
    conn = _get_conn()
    try:
        row = conn.execute("SELECT sensitivity FROM thread_summaries WHERE thread_id = ?", (thread_id,)).fetchone()
    finally:
        conn.close()
    return row[0] if row and row[0] else None


def save_summary(thread_id: str, summary: str, covered: int, sensitivity: Optional[str] = None) -> None:
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO thread_summaries (thread_id, summary, covered, updated_at, sensitivity) "
            "VALUES (?, ?, ?, CURRENT_TIMESTAMP, ?)",
            (thread_id, summary, covered, sensitivity),
        )
        conn.commit()
    finally:
        conn.close()


def get_summary_updated_at(thread_id: str) -> Optional[str]:
    """Quando il riassunto è stato salvato l'ultima volta (UTC, `YYYY-MM-DD HH:MM:SS`), None se non c'è."""
    conn = _get_conn()
    try:
        row = conn.execute("SELECT updated_at FROM thread_summaries WHERE thread_id = ?", (thread_id,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def clear_summary(thread_id: str) -> bool:
    """Toglie il riassunto: i messaggi che copriva tornano nella finestra. False se non c'era."""
    conn = _get_conn()
    try:
        deleted = conn.execute("DELETE FROM thread_summaries WHERE thread_id = ?", (thread_id,)).rowcount
        conn.commit()
    finally:
        conn.close()
    return bool(deleted)


def last_message_id(thread_id: str) -> Optional[str]:
    """L'id dell'ultimo messaggio salvato del thread (di qualunque tipo): dove si ancora una nota di ripiegamento."""
    conn = _get_conn()
    try:
        row = conn.execute("SELECT message_id FROM thread_messages WHERE thread_id = ? ORDER BY rowid DESC LIMIT 1",
                           (thread_id,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def add_compaction(thread_id: str, trigger: str, folded: int, covered: int, summary: str) -> Dict[str, Any]:
    """Registra un ripiegamento (`trigger`: auto | manual) con il riassunto che ne è uscito, ancorato all'ultimo
    messaggio salvato adesso. Restituisce la nota."""
    created_at = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"
    anchor = last_message_id(thread_id)
    conn = _get_conn()
    try:
        cursor = conn.execute(
            "INSERT INTO thread_compactions (thread_id, created_at, trigger, folded, covered, after_message_id, summary) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", (thread_id, created_at, trigger, folded, covered, anchor, summary))
        conn.commit()
        note_id = cursor.lastrowid
    finally:
        conn.close()
    return {"id": note_id, "at": created_at, "trigger": trigger, "folded": folded, "covered": covered,
            "after_message_id": anchor, "summary": summary}


def get_compactions(thread_id: str) -> List[Dict[str, Any]]:
    """Le note di ripiegamento del thread, dalla più vecchia."""
    conn = _get_conn()
    try:
        rows = conn.execute("SELECT id, created_at, trigger, folded, covered, after_message_id, summary "
                            "FROM thread_compactions WHERE thread_id = ? ORDER BY id ASC", (thread_id,)).fetchall()
    finally:
        conn.close()
    return [{"id": r[0], "at": r[1], "trigger": r[2], "folded": r[3], "covered": r[4], "after_message_id": r[5],
             "summary": r[6]} for r in rows]


def get_consolidated(thread_id: str) -> int:
    """Quanti messaggi della cronologia sono già stati consolidati nella memoria a lungo termine."""
    conn = _get_conn()
    try:
        row = conn.execute("SELECT covered FROM thread_consolidation WHERE thread_id = ?", (thread_id,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else 0


def save_consolidated(thread_id: str, covered: int) -> None:
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO thread_consolidation (thread_id, covered, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
            (thread_id, covered),
        )
        conn.commit()
    finally:
        conn.close()


def threads_by_first_message() -> List[str]:
    """Tutti i thread con messaggi, dal più vecchio (ordine in cui consolidarli: i fatti nuovi superano i vecchi)."""
    conn = _get_conn()
    try:
        rows = conn.execute("SELECT thread_id FROM thread_messages GROUP BY thread_id ORDER BY MIN(created_at), MIN(rowid)").fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows]


def get_last_message(thread_id: str) -> Optional[str]:
    """Recupera l'anteprima del testo dell'ultimo messaggio non vuoto di un thread."""
    if not thread_id:
        return None

    try:
        conn = _get_conn()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT content FROM thread_messages
            WHERE thread_id = ? AND content IS NOT NULL AND TRIM(content) != ''
            ORDER BY rowid DESC LIMIT 1
        """, (thread_id,))
        row = cursor.fetchone()
        conn.close()
        return row[0] if row else None
    except Exception:
        return None


def last_message_time(thread_id: str) -> Optional[float]:
    """Quando è stato salvato l'ultimo messaggio della conversazione (secondi dall'epoca), None se non ne ha."""
    conn = _get_conn()
    try:
        # `created_at` è CURRENT_TIMESTAMP, in UTC
        row = conn.execute("SELECT MAX(CAST(strftime('%s', created_at) AS INTEGER)) FROM thread_messages WHERE thread_id = ?",
                           (thread_id,)).fetchone()
    finally:
        conn.close()
    return row[0]


def delete_thread_messages(thread_id: str):
    """Elimina i messaggi, il riassunto e lo stato di consolidamento di un thread (i fatti già estratti restano)."""
    if not thread_id:
        return
    try:
        conn = _get_conn()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM thread_messages WHERE thread_id = ?", (thread_id,))
        cursor.execute("DELETE FROM thread_summaries WHERE thread_id = ?", (thread_id,))
        cursor.execute("DELETE FROM thread_compactions WHERE thread_id = ?", (thread_id,))
        cursor.execute("DELETE FROM thread_consolidation WHERE thread_id = ?", (thread_id,))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Errore eliminazione messaggi thread '{thread_id}': {e}")


def clear_all_thread_messages():
    """Elimina i messaggi e i riassunti di tutti i thread."""
    try:
        conn = _get_conn()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM thread_messages")
        cursor.execute("DELETE FROM thread_summaries")
        cursor.execute("DELETE FROM thread_compactions")
        cursor.execute("DELETE FROM thread_consolidation")
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Errore azzeramento tabella thread_messages: {e}")
