"""Le immagini principali di una pagina, che `http_get` elenca senza scaricarle."""
from app.registry.search_content import MAX_PAGE_IMAGES, page_images

BASE = "https://sito.example/guide/torre"


def urls(html):
    return [i["url"] for i in page_images(html, BASE)]


def test_the_preview_comes_first_and_addresses_are_complete():
    html = ('<meta property="og:image" content="/img/top.jpg"><body><img src="a.png" alt="La  torre\nda sud">'
            '<img src="//cdn.example/b.webp"></body>')
    assert page_images(html, BASE) == [
        {"url": "https://sito.example/img/top.jpg", "alt": "anteprima della pagina"},
        {"url": "https://sito.example/guide/a.png", "alt": "La torre da sud"}, {"url": "https://cdn.example/b.webp"}]


def test_icons_menus_and_placeholders_are_left_out():
    html = ('<nav><img src="/menu.png"></nav><img src="/flag.png" width="20" height="15"><img src="/logo.svg">'
            '<img src="data:image/gif;base64,AAAA"><img src="javascript:x()"><img src=""><img><img src="http://[rotto">'
            '<img src="/foto.jpg" width="800px" height="600"><footer><img src="/f.png"></footer>')
    assert urls(html) == ["https://sito.example/foto.jpg"]


def test_the_largest_version_and_the_lazy_one():
    html = ('<img src="s.jpg" srcset="s.jpg 480w, l.jpg 1200w, m.jpg 800w"><img src="data:image/gif;base64,AA" data-src="lazy.jpg">'
            '<img src="x1.jpg" srcset="x2.jpg 2x">')
    assert urls(html) == [f"https://sito.example/guide/{n}" for n in ("l.jpg", "lazy.jpg", "x2.jpg")]


def test_few_and_never_twice():
    assert urls('<img src="a.jpg"><img src="a.jpg">') == ["https://sito.example/guide/a.jpg"]
    assert len(urls("".join(f'<img src="{n}.jpg">' for n in range(30)))) == MAX_PAGE_IMAGES


def test_http_get_gives_them_before_the_text_and_only_if_there_are():
    from tests.test_http_get_pages import _get

    page = _get("<html><body><p>Una torre.</p><img src='/t.jpg' alt='Torre'></body></html>")
    assert list(page) == ["status", "url", "images", "content"]
    assert page["images"] == [{"url": "https://docs.example.org/t.jpg", "alt": "Torre"}]
    assert "images" not in _get("<html><body><p>Solo testo.</p></body></html>")
