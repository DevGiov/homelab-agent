import copy
import logging
import os
import re
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from app.registry.search_security import is_safe_url, public_session

logger = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# ----------------------------------------------------------------------
# HTML extraction helpers
# ----------------------------------------------------------------------
def _extract_meta(soup: BeautifulSoup) -> dict:
    """Pull meta description and keywords if present."""
    description = ""
    keywords = ""
    desc_tag = soup.find("meta", attrs={"name": re.compile("description", re.I)})
    if desc_tag and desc_tag.get("content"):
        description = desc_tag["content"].strip()
    kw_tag = soup.find("meta", attrs={"name": re.compile("keywords", re.I)})
    if kw_tag and kw_tag.get("content"):
        keywords = kw_tag["content"].strip()
    return {"description": description, "keywords": keywords}

def _extract_lists(soup: BeautifulSoup) -> List[List[str]]:
    """Return a list of lists, each inner list representing a <ul>/<ol>."""
    all_lists = []
    for lst in soup.find_all(["ul", "ol"]):
        items = [li.get_text(separator=" ", strip=True) for li in lst.find_all("li")]
        if items:
            all_lists.append(items)
    return all_lists

def _extract_tables(soup: BeautifulSoup) -> List[List[List[str]]]:
    """Return a list of tables, each table is a list of rows, each row a list of cell texts."""
    tables_data = []
    for table in soup.find_all("table"):
        rows = []
        for tr in table.find_all("tr"):
            cells = [td.get_text(separator=" ", strip=True) for td in tr.find_all(["td", "th"])]
            if cells:
                rows.append(cells)
        if rows:
            tables_data.append(rows)
    return tables_data

def _extract_code_blocks(soup: BeautifulSoup) -> List[str]:
    """Collect text from <pre> and <code> blocks."""
    blocks = []
    for tag in soup.find_all(["pre", "code"]):
        txt = tag.get_text(separator=" ", strip=True)
        if txt:
            blocks.append(txt)
    return blocks

_BLOCKS = ["p", "div", "section", "article", "main", "header", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "table",
           "tr", "pre", "blockquote", "dt", "dd", "figcaption", "br"]

def _page_parts(html: str) -> Tuple[str, List[str]]:
    """Titolo e righe di testo di una pagina HTML: senza script, stili e menu."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    # Tutto il documento, non solo `body`: con un tag chiuso male il testo finisce fuori
    for noise in soup.find_all(["script", "style", "noscript", "template", "nav", "footer", "aside", "svg", "title"]):
        noise.extract()
    for block in soup.find_all(_BLOCKS):
        block.insert_before("\n")
        block.insert_after("\n")
    for cell in soup.find_all(["td", "th"]):
        cell.append(" | ")
    lines = (re.sub(r"\s+", " ", line).strip(" |") for line in soup.get_text().splitlines())
    return title, [line for line in lines if line]


def readable_page(html: str) -> str:
    """Il testo di una pagina HTML, un blocco per riga, con il titolo in cima. Gli script di una pagina pubblica sono la
    gran parte dei caratteri, e le chiavi pubbliche che contengono sembrano segreti."""
    title, lines = _page_parts(html)
    return "\n".join(line for line in (title, *lines) if line)


MAX_PAGE_IMAGES = 8
_MIN_IMAGE_SIDE = 120  # sotto sono icone, bandierine, pixel di tracciamento
_ALT_CHARS = 120
_IMAGE_URL_CHARS = 500
_NOT_PHOTO = re.compile(r"\.svg(?:$|[?#])", re.IGNORECASE)


def _side(value: Any) -> Optional[int]:
    match = re.match(r"\s*(\d+)", str(value or ""))
    return int(match.group(1)) if match else None


def _largest(srcset: str) -> str:
    """L'indirizzo più grande di un `srcset` («a.jpg 480w, b.jpg 960w»)."""
    found = re.findall(r"(\S+)\s+([\d.]+)[wx]\s*(?:,|$)", srcset or "")
    return max(found, key=lambda pair: float(pair[1]))[0].lstrip(",") if found else ""


def page_images(html: str, base_url: str) -> List[Dict[str, str]]:
    """Le immagini principali di una pagina, nell'ordine: quella di anteprima, poi quelle nel testo. Solo indirizzo e
    descrizione: nessuna si scarica qui."""
    return _images_of(BeautifulSoup(html, "html.parser"), base_url)


def _images_of(soup: BeautifulSoup, base_url: str) -> List[Dict[str, str]]:
    """Come `page_images`, da una pagina già letta: toglie dei pezzi a `soup`, quindi per ultima."""
    preview = soup.find("meta", attrs={"property": "og:image"})
    found = [(str(preview.get("content") or ""), "anteprima della pagina")] if preview else []
    for noise in soup.find_all(["nav", "footer", "aside", "noscript", "template"]):
        noise.extract()
    for img in soup.find_all("img"):
        sides = [s for s in (_side(img.get("width")), _side(img.get("height"))) if s is not None]
        if sides and min(sides) < _MIN_IMAGE_SIDE:
            continue
        source = _largest(img.get("srcset") or img.get("data-srcset") or "") or img.get("data-src") or img.get("src") or ""
        found.append((str(source), " ".join(str(img.get("alt") or "").split())))
    images: Dict[str, Dict[str, str]] = {}
    for source, alt in found:
        try:
            url = urljoin(base_url, source.strip()).replace(" ", "%20")
        except ValueError:
            continue
        if source.strip() and url.startswith(("http://", "https://")) and len(url) <= _IMAGE_URL_CHARS \
                and not re.search(r"\s", url) and not _NOT_PHOTO.search(url):
            images.setdefault(url, {"url": url, **({"alt": alt[:_ALT_CHARS]} if alt else {})})
    return list(images.values())[:MAX_PAGE_IMAGES]


# Sotto questi caratteri, titolo escluso, una pagina con degli script è disegnata da quelli ("Loading...")
_SCRIPTED_PAGE_CHARS = 80


def has_readable_text(html: str) -> bool:
    """False se la pagina non ha testo oltre al titolo, o quasi nessuno e degli script che dovrebbero disegnarlo."""
    size = sum(len(line) for line in _page_parts(html)[1])
    return size >= _SCRIPTED_PAGE_CHARS or (size > 0 and "<script" not in html.lower())


_CHALLENGE_STATUS = (403, 429, 503)
_CHALLENGE_TITLE = re.compile(r"<title[^>]*>\s*(just a moment|attention required|checking your browser|ddos-guard)",
                              re.IGNORECASE)


def is_antibot_page(status: int, headers: Mapping[str, str], html: str) -> bool:
    """La pagina di un controllo anti-bot (Cloudflare e simili) al posto di quella chiesta: un formato noto."""
    if status not in _CHALLENGE_STATUS:
        return False
    mitigated = next((v for k, v in headers.items() if k.lower() == "cf-mitigated"), "")
    return mitigated.lower() == "challenge" or bool(_CHALLENGE_TITLE.search(html))



def _empty_result(url: str, error: str = "") -> dict:
    return {
        "url": url,
        "title": "",
        "content": "",
        "lists": [],
        "tables": [],
        "code_blocks": [],
        "images": [],
        "meta_description": "",
        "meta_keywords": "",
        "success": False,
        "error": error,
    }



_MAX_PAGE_BYTES = 2_000_000
_MAX_REDIRECTS = 5

def fetch_webpage_content(url: str, timeout: int = 8, max_bytes: int = _MAX_PAGE_BYTES, max_redirects: int = _MAX_REDIRECTS) -> dict:
    """Fetch and extract meaningful content from a webpage safely with SSRF protection across all redirects."""
    current_url = url
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }

    res = None
    raw_bytes = bytearray()
    encoding = "utf-8"
    content_type = ""

    for hop in range(max_redirects + 1):
        if not is_safe_url(current_url):
            logger.warning(f"Fetch webpage bloccato da SSRF protection (hop {hop}): {current_url}")
            return _empty_result(current_url, "Blocked by SSRF policy")

        try:
            res = public_session().get(current_url, headers=headers, timeout=timeout, allow_redirects=False, stream=True)
            if res.status_code in (301, 302, 303, 307, 308):
                location = res.headers.get("Location")
                res.close()
                if not location:
                    return _empty_result(current_url, "Redirect missing Location header")
                current_url = urljoin(current_url, location)
                continue

            if res.status_code >= 400:
                status = res.status_code
                res.close()
                return _empty_result(current_url, f"HTTP {status}")

            for chunk in res.iter_content(chunk_size=16384):
                raw_bytes.extend(chunk)
                if len(raw_bytes) > max_bytes:
                    logger.info(f"Dimensione pagina eccede {max_bytes} bytes per {current_url}, contenuto troncato.")
                    break

            encoding = res.encoding or "utf-8"
            content_type = res.headers.get("Content-Type", "").lower()
            res.close()
            break
        except requests.Timeout:
            if res:
                res.close()
            return _empty_result(current_url, "Timeout")
        except Exception as e:
            if res:
                res.close()
            logger.warning(f"Errore connessione HTTP fetch per {current_url}: {e}")
            return _empty_result(current_url, "Connection error")
    else:
        return _empty_result(current_url, "Too many redirects")

    text_content = raw_bytes.decode(encoding, errors="replace")

    # Handle plain text / json
    is_html = "html" in content_type
    is_json = "json" in content_type
    url_path = current_url.lower().split("?", 1)[0].split("#", 1)[0]
    looks_like_text = url_path.endswith((".md", ".txt", ".json"))

    if not is_html and (content_type.startswith("text/") or is_json or looks_like_text):
        text_body = text_content.strip()
        return {
            "url": current_url,
            "title": os.path.basename(url_path) or current_url,
            "content": text_body,
            "lists": [],
            "tables": [],
            "code_blocks": [],
            "images": [],
            "meta_description": "",
            "meta_keywords": "",
            "success": bool(text_body),
            "error": "" if text_body else "Empty response body",
        }

    # HTML handling
    try:
        soup = BeautifulSoup(text_content, "html.parser")
    except Exception:
        return _empty_result(current_url, "ParseError: HTML parsing failed")

    title_tag = soup.find("title")
    title_text = title_tag.get_text(strip=True) if title_tag else ""
    meta_info = _extract_meta(soup)

    main_content = ""
    content_areas = soup.find_all(
        ["main", "article", "section", "div"],
        class_=re.compile("content|main|body|article|post|entry|text", re.I),
    )
    if content_areas:
        for area in content_areas[:3]:
            main_content += area.get_text(separator=" ", strip=True) + " "
    main_content = re.sub(r"\s+", " ", main_content).strip()

    if len(main_content) < 600:
        body = soup.find("body")
        if body:
            body_copy = copy.copy(body)
            for noise in body_copy.find_all(["script", "style", "noscript", "template", "nav", "header", "footer", "aside", "svg"]):
                noise.extract()
            body_text = re.sub(r"\s+", " ", body_copy.get_text(separator=" ", strip=True)).strip()
            if len(body_text) > len(main_content):
                main_content = body_text

    result = {
        "url": current_url,
        "title": title_text,
        "content": main_content,
        "lists": _extract_lists(soup),
        "tables": _extract_tables(soup),
        "code_blocks": _extract_code_blocks(soup),
        "meta_description": meta_info.get("description", ""),
        "meta_keywords": meta_info.get("keywords", ""),
        "success": True,
        "error": "",
    }
    result["images"] = _images_of(soup, current_url)
    return result

# ----------------------------------------------------------------------
# Content summarization helpers
# ----------------------------------------------------------------------
def extract_key_points(text: str) -> List[str]:
    points: List[str] = []
    bullet_pat = re.compile(r"^\s*[-*•]\s+(.*)")
    numbered_pat = re.compile(r"^\s*\d+[\.\)]\s+(.*)")
    for line in text.splitlines():
        m = bullet_pat.match(line) or numbered_pat.match(line)
        if m:
            points.append(m.group(1).strip())
    return points[:8]

def get_tldr(text: str, max_sentences: int = 3) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text)
    selected = [s.strip() for s in sentences if s][:max_sentences]
    return " ".join(selected)
