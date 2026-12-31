"""
Image optimization and conversion utilities for multimodal vision models.
Handles HEIC/HEIF decoding, EXIF orientation normalization, resolution downscaling,
and JPEG transcoding to ensure compatibility with llama.cpp mmproj and web browsers.
"""

import base64
import io
import logging
from typing import Optional, Tuple

logger = logging.getLogger("image_utils")

# Register pillow_heif if available
_HEIF_ENABLED = False
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    _HEIF_ENABLED = True
    logger.info("pillow_heif successfully registered for HEIC/HEIF decoding.")
except Exception as e:
    logger.warning(f"pillow_heif not available or registration failed: {e}")

try:
    from PIL import Image, ImageOps
except ImportError:
    Image = None
    ImageOps = None
    logger.error("PIL (Pillow) is not installed in the current environment.")


def is_heic_or_heif(filename: str = "", content_type: str = "", raw_bytes: bytes = b"") -> bool:
    """Rileva se un file o buffer è in formato HEIC / HEIF."""
    if filename:
        ext = filename.lower().split(".")[-1]
        if ext in ("heic", "heif", "heifs", "hif"):
            return True
    if content_type:
        ct = content_type.lower()
        if "heic" in ct or "heif" in ct:
            return True
    if raw_bytes and len(raw_bytes) >= 12:
        # Check ISO BMFF ftyp box
        # Bytes 4-8 are 'ftyp'
        if raw_bytes[4:8] == b"ftyp":
            major_brand = raw_bytes[8:12].lower()
            if major_brand in (b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1"):
                return True
            # Compatible brands in the rest of ftyp box
            box_size = int.from_bytes(raw_bytes[0:4], "big")
            compatible_brands = raw_bytes[16:min(box_size, 64)].lower()
            if b"heic" in compatible_brands or b"mif1" in compatible_brands:
                return True
    return False


def is_supported_image(filename: str = "", content_type: str = "", raw_bytes: bytes = b"") -> bool:
    """Verifica se il file è un'immagine supportata (incluso HEIC/HEIF)."""
    if content_type and content_type.startswith("image/"):
        return True
    if filename:
        ext = filename.lower().split(".")[-1]
        if ext in ("jpg", "jpeg", "png", "webp", "gif", "bmp", "heic", "heif", "heifs", "hif", "tiff", "tif"):
            return True
    if is_heic_or_heif(filename, content_type, raw_bytes):
        return True
    return False


def optimize_image_bytes(
    raw_bytes: bytes,
    max_dimension: int = 1920,
    quality: int = 85,
    force_jpeg: bool = False,
) -> Tuple[bytes, str, int, int]:
    """
    Decodifica i byte dell'immagine (incluso HEIC/HEIF), applica la rotazione EXIF nativa,
    ridimensiona proporzionalmente se supera max_dimension e salva come JPEG ottimizzato.

    Ritorna: (bytes_ottimizzati, mime_type, width, height)
    """
    if not Image:
        return raw_bytes, "application/octet-stream", 0, 0

    bio = io.BytesIO(raw_bytes)
    img = Image.open(bio)

    # 1. Normalizza orientamento EXIF (molto comune nelle foto iPhone scattate in verticale)
    if ImageOps:
        try:
            img = ImageOps.exif_transpose(img)
        except Exception as e:
            logger.debug(f"exif_transpose failed: {e}")

    orig_w, orig_h = img.size

    # 2. Downscale proporzionale se supera la dimensione massima
    if orig_w > max_dimension or orig_h > max_dimension:
        img.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)

    final_w, final_h = img.size

    # 3. Determina formato di output
    # NOTA: llama.cpp mmproj usa stb_image.h che NON supporta WebP né HEIC.
    # Per garantire compatibilità totale e massima efficienza token/payload,
    # convertiamo in JPEG ad alta qualità (quality=85).
    is_source_heif = getattr(img, "format", "") in ("HEIF", "HEIC") or is_heic_or_heif(raw_bytes=raw_bytes)
    is_source_webp = getattr(img, "format", "") == "WEBP"

    if force_jpeg or is_source_heif or is_source_webp or img.format in ("JPEG", "MPO", "WEBP") or img.format is None:
        # Gestione trasparenza per JPEG (compositing su sfondo bianco pulito)
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            alpha_mask = img.split()[-1] if len(img.split()) > 3 else None
            bg.paste(img, mask=alpha_mask)
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        out_buf = io.BytesIO()
        img.save(out_buf, format="JPEG", quality=quality, optimize=True)
        return out_buf.getvalue(), "image/jpeg", final_w, final_h
    elif img.format == "PNG" and not force_jpeg:
        out_buf = io.BytesIO()
        img.save(out_buf, format="PNG", optimize=True)
        return out_buf.getvalue(), "image/png", final_w, final_h
    else:
        # Fallback universale a JPEG
        if img.mode != "RGB":
            img = img.convert("RGB")
        out_buf = io.BytesIO()
        img.save(out_buf, format="JPEG", quality=quality, optimize=True)
        return out_buf.getvalue(), "image/jpeg", final_w, final_h


def optimize_upload(raw_bytes: bytes, filename: str = "", content_type: str = "") -> Tuple[bytes, str, int, int]:
    """Un'immagine dell'utente, da `POST /v1/upload` o da un canale: al più 2048 px, con HEIC/HEIF in JPEG.

    Ritorna come `optimize_image_bytes`, e solleva se il file non si legge."""
    return optimize_image_bytes(raw_bytes, max_dimension=2048, quality=85,
                                force_jpeg=is_heic_or_heif(filename=filename, content_type=content_type, raw_bytes=raw_bytes))


def to_data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('utf-8')}"


def normalize_image_data_url(data_url: str, max_dimension: int = 1920) -> str:
    """Ridimensiona ogni data URL prima dell'invio al modello.

    WebP e HEIC diventano JPEG, perché stb_image non li legge. Ogni altra immagine
    passa dallo stesso passaggio: il lato più lungo non supera `max_dimension` e
    l'orientamento EXIF è applicato. Un file più piccolo non libera il buffer
    dell'encoder sulla GPU, che resta grande anche per un'immagine piccola.
    """
    if not data_url or not isinstance(data_url, str):
        return data_url

    if not data_url.startswith("data:"):
        return data_url

    try:
        parts = data_url.split(",", 1)
        if len(parts) != 2:
            return data_url
        _header, b64_payload = parts

        raw_bytes = base64.b64decode(b64_payload)
        opt_bytes, mime, w, h = optimize_image_bytes(
            raw_bytes,
            max_dimension=max_dimension,
            quality=85,
            force_jpeg=False,
        )
        logger.info(f"Normalizzata immagine {w}x{h} ({len(raw_bytes)} bytes -> {len(opt_bytes)} bytes) a {mime}")
        return to_data_url(opt_bytes, mime)
    except Exception as e:
        logger.warning(f"Errore durante normalizzazione data URL immagine: {e}")
        return data_url


# --- immagini di altri (il risultato di un tool) e quanto pesano nel prompt ---------------------------------

# Solo questi formati: gli altri decoder non si espongono a un file che viene da fuori
OUTSIDE_FORMATS = ("JPEG", "PNG", "WEBP", "GIF")
MAX_OUTSIDE_PIXELS = 40_000_000
MIN_OUTSIDE_SIDE = 16
# Token di un'immagine: un riquadro di 28x28 pixel l'uno, come nei modelli Qwen-VL (gli altri stanno lì vicino)
PIXELS_PER_TOKEN = 28 * 28
UNKNOWN_IMAGE_TOKENS = 1300
# Il testo base64 da cui si leggono le misure: l'intestazione è all'inizio
_HEADER_CHARS = 64 * 1024


def image_tokens(width: int, height: int) -> int:
    return -(-width * height // PIXELS_PER_TOKEN)


def data_url_tokens(url: str) -> int:
    """Quanto pesa nel prompt un'immagine in data URL, dalle misure nell'intestazione; una stima fissa se non si leggono."""
    try:
        with Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1][:_HEADER_CHARS]))) as img:
            return image_tokens(*img.size)
    except Exception:
        return UNKNOWN_IMAGE_TOKENS


def outside_image(data: str, max_dimension: int = 1920) -> Optional[Tuple[str, int]]:
    """Un'immagine in base64 arrivata da fuori come data URL JPEG riscritto da noi (senza metadati), con i suoi token; None
    se non è un'immagine ammessa. Le misure si controllano prima di decodificare i pixel."""
    try:
        raw = base64.b64decode(data, validate=True)
        with Image.open(io.BytesIO(raw), formats=OUTSIDE_FORMATS) as img:
            if img.width * img.height > MAX_OUTSIDE_PIXELS:
                raise ValueError(f"{img.width}x{img.height} pixel")
        jpeg, mime, width, height = optimize_image_bytes(raw, max_dimension=max_dimension, quality=85, force_jpeg=True)
        if min(width, height) < MIN_OUTSIDE_SIDE:
            raise ValueError(f"{width}x{height} pixel")
    except Exception as e:
        logger.warning(f"Immagine di un tool scartata: {type(e).__name__}")
        return None
    return to_data_url(jpeg, mime), image_tokens(width, height)
