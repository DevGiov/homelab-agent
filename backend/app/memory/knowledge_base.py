"""Knowledge base documenti: chunking + embedding + ricerca (Fase 2.3).

Supporta file .md, .txt, .pdf e foto. I documenti vengono chunkati, indicizzati nel vector store (kind='kb') e resi
ricercabili semanticamente. Le pagine scansionate e le foto le legge dopo il modello (app.memory.scans).
"""
import hashlib
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.memory import scans, vector_store

logger = logging.getLogger("knowledge_base")


CHUNK_SIZE = 800       # caratteri per chunk
CHUNK_OVERLAP = 150    # sovrapposizione tra chunk


def _kb_dir() -> Path:
    return Path(settings.knowledge_base_dir)


def _chunk_text(text: str) -> List[str]:
    """Chunking per paragrafi con overlap."""
    # Normalizza spazi ma preserva i paragrafi
    paragraphs = re.split(r"\n\s*\n", text)
    chunks: List[str] = []
    current = ""

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        # Se aggiungere il paragrafo supera la dimensione, chiudi il chunk corrente
        while len(current) + len(para) + 2 > CHUNK_SIZE:
            if current:
                chunks.append(current.strip())
                # Overlap: prendi la coda del chunk corrente
                current = current[-CHUNK_OVERLAP:] if len(current) > CHUNK_OVERLAP else ""
            else:
                # Paragrafo singolo più grande del chunk: taglia duro
                chunks.append(para[:CHUNK_SIZE].strip())
                para = para[CHUNK_SIZE - CHUNK_OVERLAP:]
                if not para.strip():
                    break
                continue
        current += ("\n\n" + para if current else para)

    if current.strip():
        chunks.append(current.strip())
    # Mantieni anche i chunk corti se sono l'unico contenuto del documento
    if not chunks and text.strip():
        return [text.strip()]
    return [c for c in chunks if len(c) > 30] or ([text.strip()] if text.strip() else [])


def original_path(filename: str) -> Path:
    return _kb_dir() / Path(filename).name


def _free_name(name: str, content: bytes) -> str:
    """Il nome con cui salvare un PDF o una foto: se è già di un altro file prende un numero («scan (2).pdf»). I telefoni
    danno lo stesso nome a foto diverse, e il secondo documento cancellerebbe il primo."""
    path, n = original_path(name), 1
    while path.exists() and path.read_bytes() != content:
        n += 1
        path = original_path(f"{Path(name).stem} ({n}){Path(name).suffix}")
    return path.name


def _index(filename: str, text: str, *, source: str, sensitivity: str, page: Optional[int] = None, read: bool = False) -> Tuple[int, int]:
    """(pezzi indicizzati, pezzi). `page`: la pagina del PDF; `read`: il testo l'ha letto il modello da un'immagine."""
    chunks = _chunk_text(text)
    extra = {**({"page": page} if page else {}), **({"read_from_image": True} if read else {})}
    rows = [vector_store.add_memory(chunk, kind="kb", metadata={
        "doc_id": _doc_id(filename), "filename": filename, "chunk_index": i, "source": source, "sensitivity": sensitivity, **extra,
    }) for i, chunk in enumerate(chunks)]
    return sum(row is not None for row in rows), len(chunks)


def _doc_id(filename: str) -> str:
    return hashlib.md5(filename.encode()).hexdigest()[:10]


def index_read_page(filename: str, page: int, text: str) -> bool:
    """Una pagina letta da un'immagine; False se nel frattempo il documento è stato eliminato."""
    state = scans.progress().get(filename)
    if state is None:
        return False
    is_pdf = Path(filename).suffix.lower() == ".pdf"
    _index(filename, text, source=state["source"], sensitivity=state["sensitivity"], page=page if is_pdf else None, read=True)
    return True


def ingest_document(
    filename: str,
    content_bytes: Optional[bytes] = None,
    text_content: Optional[str] = None,
    *,
    source: str = "upload",
    sensitivity: str = "internal",
) -> Dict[str, Any]:
    """Ingesta un documento nella KB. Ritorna {doc_id, filename, chunks_total, chunks_indexed, pages_to_read}: le pagine che
    sono immagini (`pages_to_read`) si leggono dopo, e si possono cercare man mano.

    `sensitivity`: etichetta del documento (public, internal, private), salvata con ogni pezzo e restituita dalla
    ricerca: `knowledge_search` porta nel turno la più alta tra quelle dei documenti trovati."""
    from app.security.flows import USER_LEVELS
    if sensitivity not in USER_LEVELS:
        raise ValueError(f"Sensibilità non valida: {sensitivity!r} ({', '.join(USER_LEVELS)})")
    _kb_dir().mkdir(parents=True, exist_ok=True)
    name = Path(filename).name
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf" or suffix in scans.IMAGE_SUFFIXES:
        return _ingest_file(name, content_bytes or b"", source, sensitivity)
    if suffix not in (".md", ".txt"):
        raise ValueError(f"Formato non supportato: '{suffix}'. Usa .md, .txt, .pdf o una foto")
    text = text_content if text_content is not None else (content_bytes or b"").decode("utf-8", errors="replace")
    if not text.strip():
        raise ValueError("Documento vuoto")
    (_kb_dir() / (name if suffix == ".md" else f"{name}.md")).write_text(text, encoding="utf-8")
    indexed, total = _index(name, text, source=source, sensitivity=sensitivity)
    logger.info(f"Ingesta '{name}': {indexed}/{total} chunk indicizzati")
    return {"doc_id": _doc_id(name), "filename": name, "chunks_total": total, "chunks_indexed": indexed, "pages_to_read": 0}


def _ingest_file(name: str, content: bytes, source: str, sensitivity: str) -> Dict[str, Any]:
    """Un PDF o una foto. L'originale resta nella cartella: le pagine da leggere si disegnano da lì."""
    if not content:
        raise ValueError("Documento vuoto")
    name = _free_name(name, content)
    path = original_path(name)
    known = path.exists()
    path.write_bytes(content)
    try:
        if path.suffix.lower() == ".pdf":
            pages = scans.pdf_pages(path)
        else:
            _check_image(content)
            pages = [scans.Page(1, "", True)]
        to_read = [p.number for p in pages if p.to_read]
        if not to_read and not any(p.text for p in pages):
            raise ValueError("Documento vuoto")
        if len(to_read) > scans.MAX_PAGES:
            raise ValueError(f"Il documento ha {len(to_read)} pagine scansionate e se ne leggono al massimo {scans.MAX_PAGES}: dividilo")
    except ValueError:
        if not known:
            path.unlink(missing_ok=True)
        raise
    if known:
        _remove_chunks(name)  # lo stesso file caricato di nuovo: si rifà da capo
        scans.forget(name)
    indexed = total = 0
    for page in pages:
        if page.text and not page.to_read:
            done, count = _index(name, page.text, source=source, sensitivity=sensitivity, page=page.number)
            indexed, total = indexed + done, total + count
    if to_read:
        scans.enqueue(name, to_read, source=source, sensitivity=sensitivity)
    logger.info(f"Ingesta '{name}': {indexed}/{total} chunk indicizzati, {len(to_read)} pagine da leggere")
    return {"doc_id": _doc_id(name), "filename": name, "chunks_total": total, "chunks_indexed": indexed, "pages_to_read": len(to_read)}


def _check_image(content: bytes) -> None:
    from app.core import image_utils
    try:
        image_utils.optimize_image_bytes(content, max_dimension=64, force_jpeg=True)
    except Exception:
        raise ValueError("Il file non è un'immagine leggibile") from None


def search_knowledge(query: str, k: int = 5) -> List[Dict[str, Any]]:
    """Ricerca semantica nella KB."""
    hits = vector_store.search_memory(query, k=k, kind="kb")

    def passage(hit: Dict[str, Any], meta: Dict[str, Any]) -> Dict[str, Any]:
        return {"content": hit["content"], "score": hit["score"], "chunk_index": meta.get("chunk_index"),
                **{key: meta[key] for key in ("page", "read_from_image") if meta.get(key)}}
    # Aggrega per documento mantenendo l'ordine di rilevanza
    results = []
    seen_docs: Dict[str, int] = {}
    for h in hits:
        meta = h.get("metadata", {})
        fname = meta.get("filename", "?")
        if fname in seen_docs:
            results[seen_docs[fname]]["chunks"].append(passage(h, meta))
        else:
            seen_docs[fname] = len(results)
            results.append({
                "filename": fname,
                "doc_id": meta.get("doc_id"),
                # Documenti caricati prima delle etichette: `internal`, il default del caricamento
                "sensitivity": meta.get("sensitivity") or "internal",
                "chunks": [passage(h, meta)],
            })
    return results


def list_documents() -> List[Dict[str, Any]]:
    """Elenca i documenti presenti nella KB, anche quelli ancora da leggere. `reading` ({total, pending, failed, waiting}) se
    delle pagine non sono ancora lette, o non si è riusciti."""
    import json as _json
    import sqlite3
    try:
        conn = sqlite3.connect(settings.checkpoint_db_path)
        rows = conn.execute(
            "SELECT metadata_json, COUNT(*) FROM vec_memory WHERE kind='kb' GROUP BY metadata_json"
        ).fetchall()
        conn.close()
        docs: Dict[str, Dict[str, Any]] = {}
        for meta_json, count in rows:
            try:
                meta = _json.loads(meta_json)
            except Exception:
                continue
            fname = meta.get("filename")
            if fname and fname not in docs:
                docs[fname] = {
                    "filename": fname,
                    "doc_id": meta.get("doc_id"),
                    "source": meta.get("source"),
                    "chunks": count,
                    "sensitivity": meta.get("sensitivity") or "internal",
                }
            elif fname:
                docs[fname]["chunks"] += count
        for fname, state in scans.progress().items():
            doc = docs.setdefault(fname, {"filename": fname, "doc_id": _doc_id(fname), "source": state["source"], "chunks": 0,
                                          "sensitivity": state["sensitivity"]})
            if state["pending"] or state["failed"]:
                doc["reading"] = {key: state[key] for key in ("total", "pending", "failed", "waiting")}
        return list(docs.values())
    except Exception as e:
        logger.warning(f"list_documents fallito: {e}")
        return []


def set_document_sensitivity(filename: str, sensitivity: str) -> int:
    """Nuova etichetta per tutti i pezzi di un documento e per le pagine da leggere; quanti ne ha cambiati (0 se il
    documento non c'è)."""
    from app.security.flows import USER_LEVELS
    if sensitivity not in USER_LEVELS:
        raise ValueError(f"Sensibilità non valida: {sensitivity!r} ({', '.join(USER_LEVELS)})")
    import sqlite3
    pages = scans.set_sensitivity(Path(filename).name, sensitivity)  # prima: una pagina letta adesso ha già quella nuova
    conn = sqlite3.connect(settings.checkpoint_db_path)
    try:
        cur = conn.execute(
            "UPDATE vec_memory SET metadata_json = json_set(metadata_json, '$.sensitivity', ?) "
            "WHERE kind = 'kb' AND json_extract(metadata_json, '$.filename') = ?",
            (sensitivity, Path(filename).name),
        )
        conn.commit()
        return cur.rowcount + pages
    finally:
        conn.close()


def delete_document(filename: str) -> int:
    """Elimina un documento dalla KB: pezzi, pagine da leggere e file. Quanti pezzi e pagine (0 se non c'è)."""
    pages = scans.forget(Path(filename).name)
    deleted = _remove_chunks(filename)
    # Rimuovi anche il file salvato
    for ext in ("", ".md", ".txt"):
        p = original_path(f"{filename}{ext}")
        if p.exists():
            p.unlink()
    logger.info(f"Eliminati {deleted} chunk di '{filename}'")
    return deleted + pages


def _remove_chunks(filename: str) -> int:
    import json as _json
    import sqlite3
    try:
        conn = sqlite3.connect(settings.checkpoint_db_path)
        # Necessario per DELETE sulla virtual table vec_memory_idx
        conn.enable_load_extension(True)
        import sqlite_vec
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        rows = conn.execute("SELECT id, metadata_json FROM vec_memory WHERE kind='kb'").fetchall()
        deleted = 0
        for rid, meta_json in rows:
            try:
                meta = _json.loads(meta_json or "{}")
            except Exception:
                continue
            if meta.get("filename") == filename:
                conn.execute("DELETE FROM vec_memory_idx WHERE rowid = ?", (rid,))
                conn.execute("DELETE FROM vec_memory WHERE id = ?", (rid,))
                deleted += 1
        conn.commit()
        conn.close()
        return deleted
    except Exception as e:
        logger.warning(f"eliminazione dei pezzi di un documento fallita: {e}")
        return 0
