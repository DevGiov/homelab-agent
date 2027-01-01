"""Knowledge base: documenti indicizzati e ricerca."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import verify_api_key

router = APIRouter(tags=["kb"])


# --- Knowledge Base (Fase 2.3) ---

@router.get("/v1/kb/documents", dependencies=[Depends(verify_api_key)])
async def kb_list_documents():
    """Elenca i documenti indicizzati nella knowledge base."""
    from app.memory.knowledge_base import list_documents
    return {"documents": list_documents()}

@router.post("/v1/kb/documents", dependencies=[Depends(verify_api_key)])
async def kb_upload_document(request: Request):
    """Upload e indicizzazione di un documento (.md, .txt, .pdf, foto) nella KB. Le pagine scansionate e le foto
    (`pages_to_read`) le legge dopo il modello locale; `GET` dice a che punto è.

    Accetta multipart/form-data con campo 'file' oppure JSON {"filename", "content"}. Campo facoltativo
    `sensitivity` (public, internal, private; default internal): l'etichetta del documento.
    """
    from app.memory import knowledge_base
    content_type = request.headers.get("content-type", "")

    try:
        if "multipart/form-data" in content_type:
            form = await request.form()
            upload = form.get("file")
            if upload is None:
                raise HTTPException(status_code=400, detail="Campo 'file' mancante nel form")
            filename = upload.filename
            content_bytes = await upload.read()
            stats = knowledge_base.ingest_document(filename, content_bytes=content_bytes,
                                                   sensitivity=str(form.get("sensitivity") or "internal"))
        else:
            body = await request.json()
            filename = body.get("filename")
            content = body.get("content")
            if not filename or content is None:
                raise HTTPException(status_code=400, detail="Servono 'filename' e 'content'")
            stats = knowledge_base.ingest_document(filename, text_content=content,
                                                   sensitivity=str(body.get("sensitivity") or "internal"))
        return {"status": "ingested", **stats}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ingesta fallita: {e}") from e

@router.delete("/v1/kb/documents/{filename}", dependencies=[Depends(verify_api_key)])
async def kb_delete_document(filename: str):
    """Elimina un documento dalla knowledge base."""
    from app.memory.knowledge_base import delete_document
    deleted = delete_document(filename)
    if deleted == 0:
        raise HTTPException(status_code=404, detail=f"Documento '{filename}' non trovato in KB")
    return {"status": "deleted", "filename": filename, "chunks_deleted": deleted}

@router.post("/v1/kb/documents/{filename}/read", dependencies=[Depends(verify_api_key)])
async def kb_read_again(filename: str):
    """Riprova le pagine che il modello non è riuscito a leggere."""
    from app.memory import scans
    pages = scans.retry(Path(filename).name)
    if not pages:
        raise HTTPException(status_code=404, detail=f"Nessuna pagina da rileggere in '{filename}'")
    return {"filename": filename, "pages_to_read": pages}

@router.get("/v1/kb/search", dependencies=[Depends(verify_api_key)])
async def kb_search(query: str, k: int = 5):
    """Ricerca semantica nella knowledge base."""
    from app.memory.knowledge_base import search_knowledge
    return {"results": search_knowledge(query, k=max(1, min(k, 20)))}


@router.put("/v1/kb/documents/{filename}/sensitivity", dependencies=[Depends(verify_api_key)])
async def kb_set_document_sensitivity(filename: str, request: Request):
    """Etichetta del documento (public, internal, private): `knowledge_search` porta nel turno la più alta trovata.
    Abbassarla resta nell'audit, come per le conversazioni."""
    from app.memory import knowledge_base
    from app.security import audit_log
    body = await request.json()
    level = str(body.get("sensitivity") or "")
    name = Path(filename).name
    previous = next((d["sensitivity"] for d in knowledge_base.list_documents() if d["filename"] == name), None)
    try:
        changed = knowledge_base.set_document_sensitivity(filename, level)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if not changed:
        raise HTTPException(status_code=404, detail=f"Documento '{filename}' non trovato.")
    if previous:
        audit_log.log_label_lowered("kb", previous, level, subject=f"documento {name}")
    return {"filename": filename, "sensitivity": body.get("sensitivity"), "chunks": changed}
