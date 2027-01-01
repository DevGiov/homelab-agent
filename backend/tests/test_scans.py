"""Le scansioni nella knowledge base: quali pagine si leggono come immagini, e il lavoratore che le legge. PDFium, il database
e l'indice sono quelli veri; finto è il modello."""
import base64
import io
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.api.main import api
from app.llm import providers
from app.memory import knowledge_base as kb
from app.memory import scans
from app.security.flows import Label
from tests.test_tool_images import Model

TEXT = "Il contratto di fornitura decorre dal primo marzo e si rinnova ogni anno salvo disdetta scritta."


def picture(words="BOLLETTA", size=(1240, 1754), fmt="JPEG"):
    image = Image.new("RGB", size, "white")
    ImageDraw.Draw(image).text((100, 100), words, fill="black", font_size=60)
    out = io.BytesIO()
    image.save(out, format=fmt)
    return out.getvalue()


def pdf(*pages):
    """Un PDF scritto a mano: ogni pagina è (testo, immagine, quota della pagina che l'immagine copre)."""
    objects, kids = [], []

    def add(body):
        objects.append(body)
        return len(objects) + 2

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for text, image, share in pages:
        stream, resources = b"", b"/Font << /F1 %d 0 R >>" % font
        if image:
            jpeg = picture()
            x = add(b"<< /Type /XObject /Subtype /Image /Width 1240 /Height 1754 /ColorSpace /DeviceRGB /BitsPerComponent 8 "
                    b"/Filter /DCTDecode /Length %d >>\nstream\n%s\nendstream" % (len(jpeg), jpeg))
            resources += b" /XObject << /Im %d 0 R >>" % x
            stream += b"q 595 0 0 %d 0 0 cm /Im Do Q " % int(842 * share)
        for n, line in enumerate(text.split("\n") if text else []):
            stream += b"BT /F1 9 Tf 30 %d Td (%s) Tj ET " % (800 - 12 * n, line.encode("latin-1"))
        content = add(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        kids.append(add(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << %s >> /Contents %d 0 R >>"
                        % (resources, content)))
    every = [b"<< /Type /Catalog /Pages 2 0 R >>",
             b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(kids), b" ".join(b"%d 0 R" % k for k in kids)), *objects]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(every, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    table = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(every) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(every) + 1, table)


WRITTEN, SCANNED, BLANK = ("\n".join([TEXT] * 4), False, 0), ("", True, 1), ("", False, 0)


@pytest.fixture
def name():
    """Il nome di un documento che alla fine del test non c'è più."""
    scans.init_db()
    stem = f"test-{uuid.uuid4().hex[:8]}"
    yield lambda suffix: stem + suffix
    for doc in kb.list_documents():
        if doc["filename"].startswith(stem):
            kb.delete_document(doc["filename"])


@pytest.fixture
def asleep(monkeypatch):
    """Il lavoratore non parte: le pagine si leggono a mano con `read`."""
    monkeypatch.setattr(scans, "wake", lambda: None)
    monkeypatch.setattr(scans, "_stopping", False)  # un altro test può aver spento il servizio
    monkeypatch.setattr("app.channels.call.active", lambda: False)


def use(monkeypatch, steps, sees=True, reason=None, **model):
    local = Model(providers.fallback_provider_name(), Label.PRIVATE, steps, sees=sees, **model)
    local.base_url = "http://127.0.0.1:8080"
    providers.register_provider(local)
    monkeypatch.setattr(providers, "loaded_model", lambda: "caricato")
    monkeypatch.setattr("app.llm.model_availability.unavailable_reason", lambda model: reason)
    return local


def read(filename):
    """Un giro del lavoratore su questo documento."""
    with scans._connect() as conn:
        page, attempts = conn.execute("SELECT page, attempts FROM kb_pages WHERE filename = ? AND state = 'pending' ORDER BY page",
                                      (filename,)).fetchone()
    return scans._read_next(filename, page, attempts)


def listed(filename):
    return next((d for d in kb.list_documents() if d["filename"] == filename), None)


# --- quali pagine si leggono ------------------------------------------------------------------------------------------

def test_only_the_pages_without_a_text_of_their_own_are_read(tmp_path):
    path = tmp_path / "misto.pdf"
    path.write_bytes(pdf(WRITTEN, SCANNED, BLANK, ("Scansionato con AppProva, versione gratuita", True, 1),
                         ("Figura 1: lo schema del quadro elettrico", True, 0.3), (WRITTEN[0], True, 1)))
    pages = scans.pdf_pages(path)
    assert [p.to_read for p in pages] == [False, True, False, True, False, False]
    assert "primo marzo" in pages[0].text and pages[2].text == ""


def test_a_page_is_drawn_whole_and_within_the_limit(tmp_path):
    path = tmp_path / "scan.pdf"
    path.write_bytes(pdf(SCANNED))
    image = Image.open(io.BytesIO(base64.b64decode(scans.page_image(path, 1).split(",", 1)[1])))
    assert max(image.size) == scans.PAGE_SIDE and abs(image.width / image.height - 595 / 842) < 0.01
    assert image.convert("L").getextrema()[0] < 60  # la scritta c'è


@pytest.mark.parametrize("content, why", [(b"non un pdf", "rovinato"), (b"", "vuoto"), (pdf(BLANK), "vuoto")])
def test_a_document_with_nothing_to_read_says_why_and_leaves_no_file(name, asleep, content, why):
    with pytest.raises(ValueError, match=why):
        kb.ingest_document(name(".pdf"), content_bytes=content)
    assert not kb.original_path(name(".pdf")).exists() and listed(name(".pdf")) is None


def test_too_many_scanned_pages_are_refused_before_starting(name, asleep, monkeypatch):
    monkeypatch.setattr(scans, "MAX_PAGES", 1)
    with pytest.raises(ValueError, match="dividilo"):
        kb.ingest_document(name(".pdf"), content_bytes=pdf(SCANNED, SCANNED))


# --- leggere ----------------------------------------------------------------------------------------------------------

def test_a_scan_is_listed_at_once_and_found_when_it_is_read(name, asleep, monkeypatch):
    local = use(monkeypatch, [{"content": "Bolletta della luce, importo 84,20 euro, scadenza 15 febbraio"}])
    stats = kb.ingest_document(name(".pdf"), content_bytes=pdf(WRITTEN, SCANNED), sensitivity="private")
    assert stats["pages_to_read"] == 1 and stats["chunks_indexed"] >= 1  # il testo della prima pagina si cerca già
    assert listed(name(".pdf"))["reading"] == {"total": 1, "pending": 1, "failed": 0, "waiting": ""}

    assert read(name(".pdf")) == ""
    hit = next(d for d in kb.search_knowledge("quanto devo pagare di bolletta della luce", k=8) if d["filename"] == name(".pdf"))
    passage = next(c for c in hit["chunks"] if "84,20" in c["content"])
    assert passage["page"] == 2 and passage["read_from_image"] is True and hit["sensitivity"] == "private"
    written = [c for d in kb.search_knowledge("rinnovo del contratto di fornitura", k=8) for c in d["chunks"] if "primo marzo" in c["content"]]
    assert written[0]["page"] == 1 and "read_from_image" not in written[0]
    assert "reading" not in listed(name(".pdf"))
    request = local.requests[0]
    assert request[-1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg")


def test_a_photo_is_a_document_of_one_page(name, asleep, monkeypatch):
    use(monkeypatch, [{"content": "Scontrino del ferramenta: viti 3,50"}])
    assert kb.ingest_document(name(".png"), content_bytes=picture(fmt="PNG"))["pages_to_read"] == 1
    assert read(name(".png")) == ""
    hit = next(d for d in kb.search_knowledge("scontrino ferramenta viti") if d["filename"] == name(".png"))
    assert "page" not in hit["chunks"][0] and hit["chunks"][0]["read_from_image"]
    with pytest.raises(ValueError, match="immagine leggibile"):
        kb.ingest_document(name("-b.jpg"), content_bytes=b"testo")


def test_two_photos_with_the_same_name_are_two_documents_and_the_same_one_is_redone(name, asleep):
    first, second = picture("UNO"), picture("DUE")
    names = [kb.ingest_document(name(".jpg"), content_bytes=c)["filename"] for c in (first, second, second, first)]
    assert names == [name(".jpg"), name(" (2).jpg"), name(" (2).jpg"), name(".jpg")]
    assert kb.original_path(name(".jpg")).read_bytes() == first and listed(name(".jpg"))["reading"]["total"] == 1


def test_an_empty_page_is_done_without_a_passage(name, asleep, monkeypatch):
    use(monkeypatch, [{"content": scans.NO_TEXT}])
    kb.ingest_document(name(".pdf"), content_bytes=pdf(SCANNED))
    assert read(name(".pdf")) == ""
    doc = listed(name(".pdf"))
    assert doc["chunks"] == 0 and "reading" not in doc


def test_a_page_that_fails_is_tried_again_then_left_for_the_user(name, asleep, monkeypatch):
    use(monkeypatch, [{"error": "no", "content": ""}] * scans.MAX_ATTEMPTS + [{"content": "Ricevuta numero 7"}])
    kb.ingest_document(name(".pdf"), content_bytes=pdf(SCANNED))
    for _ in range(scans.MAX_ATTEMPTS):
        assert read(name(".pdf")) == "il modello non ha risposto"
    assert listed(name(".pdf"))["reading"]["failed"] == 1
    assert scans.retry(name(".pdf")) == 1 and scans.retry(name(".pdf")) == 0
    assert read(name(".pdf")) == "" and listed(name(".pdf"))["chunks"] == 1


@pytest.mark.parametrize("setup, why", [({"sees": False}, "non vede"), ({"reason": "memoria"}, "non si può usare")])
def test_without_a_model_that_can_read_it_waits_and_asks_nothing(name, asleep, monkeypatch, setup, why):
    local = use(monkeypatch, [], **setup)
    kb.ingest_document(name(".pdf"), content_bytes=pdf(SCANNED))
    assert why in read(name(".pdf")) and local.requests == []
    assert listed(name(".pdf"))["reading"]["pending"] == 1


def test_a_voice_call_comes_first(name, asleep, monkeypatch):
    local = use(monkeypatch, [])
    kb.ingest_document(name(".pdf"), content_bytes=pdf(SCANNED))
    monkeypatch.setattr("app.channels.call.active", lambda: True)
    assert "chiamata" in read(name(".pdf")) and local.requests == []


def test_a_document_never_goes_to_a_model_outside_the_house(name, asleep, monkeypatch):
    local = use(monkeypatch, [{"content": "x"}])
    local.base_url = "https://api.example.com"
    kb.ingest_document(name(".pdf"), content_bytes=pdf(SCANNED))
    assert read(name(".pdf")) == "il modello non ha risposto" and local.requests == []


def test_a_document_deleted_while_it_is_read_does_not_come_back(name, asleep, monkeypatch):
    def deleted_meanwhile(messages):
        assert kb.delete_document(name(".pdf")) == 1
        return {"content": "Testo di un documento eliminato"}

    use(monkeypatch, [deleted_meanwhile])
    kb.ingest_document(name(".pdf"), content_bytes=pdf(SCANNED))
    assert read(name(".pdf")) == "" and listed(name(".pdf")) is None
    assert not kb.original_path(name(".pdf")).exists()


def test_a_new_label_holds_for_the_pages_still_to_read(name, asleep, monkeypatch):
    use(monkeypatch, [{"content": "Referto della visita di controllo"}])
    kb.ingest_document(name(".pdf"), content_bytes=pdf(SCANNED))
    assert kb.set_document_sensitivity(name(".pdf"), "private") == 1
    read(name(".pdf"))
    assert listed(name(".pdf"))["sensitivity"] == "private"


@pytest.mark.parametrize("raw, text", [
    ("```markdown\nTotale | 12\n```", "Totale | 12"), ("  \n", ""), (scans.NO_TEXT, ""),
    ("a\n" + "b\n" * 40 + "c", "a\nb\nb\nb\nc"), ("a\n\n\n\n\nb", "a\n\n\n\n\nb"),
])
def test_what_the_model_adds_around_the_text_is_removed(raw, text):
    assert scans.cleaned(raw) == text


# --- il lavoratore e l'API --------------------------------------------------------------------------------------------

def test_the_worker_reads_everything_and_then_ends(name, monkeypatch):
    monkeypatch.setattr("app.channels.call.active", lambda: False)
    use(monkeypatch, [{"content": f"Pagina di prova numero {n}"} for n in range(3)])
    kb.ingest_document(name(".pdf"), content_bytes=pdf(SCANNED, SCANNED, SCANNED))
    ends = time.monotonic() + 15
    while "reading" in listed(name(".pdf")) and time.monotonic() < ends:
        time.sleep(0.05)
    assert listed(name(".pdf"))["chunks"] == 3
    while any(t.name == "kb-scans" for t in threading.enumerate()) and time.monotonic() < ends:
        time.sleep(0.05)
    assert scans._thread is None


def test_the_api_takes_a_scan_and_retries_what_failed(name, asleep):
    client = TestClient(api)
    res = client.post("/v1/kb/documents", files={"file": (name(".pdf"), pdf(SCANNED), "application/pdf")})
    assert res.status_code == 200 and res.json()["pages_to_read"] == 1
    assert client.post(f"/v1/kb/documents/{name('.pdf')}/read").status_code == 404
    scans._set(name(".pdf"), 1, scans.FAILED, 3)
    assert client.post(f"/v1/kb/documents/{name('.pdf')}/read").json()["pages_to_read"] == 1
    assert client.post("/v1/kb/documents", files={"file": ("rotto.pdf", b"no", "application/pdf")}).status_code == 400
    assert client.delete(f"/v1/kb/documents/{name('.pdf')}").status_code == 200
