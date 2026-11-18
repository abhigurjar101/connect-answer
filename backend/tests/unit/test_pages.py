"""Reading a customer-supplied web address: only the public internet, only text pages, and
every redirect checked too."""

import httpx
import pytest

from connect.integrations.ports import PageError
from connect.integrations.web.pages import SafePageReader, html_to_text

PUBLIC = "93.184.216.34"
HTML = (
    "<html><head><title>Acme  Supplies</title><style>p{}</style></head><body>"
    "<h1>We sell supplies</h1><script>steal()</script><p>Next-day delivery.</p>"
    "<ul><li>Gloves</li><li>Masks</li></ul></body></html>"
)


def _reader(
    routes: dict[str, httpx.Response], addresses: dict[str, list[str]] | None = None
) -> tuple[SafePageReader, list[str]]:
    asked: list[str] = []
    book = addresses or {}

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return routes[str(request.url)]

    def resolver(host: str) -> list[str]:
        return book.get(host, [PUBLIC])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return SafePageReader(client=client, resolver=resolver), asked


def _page(body: str = HTML, kind: str = "text/html; charset=utf-8") -> httpx.Response:
    return httpx.Response(200, content=body.encode(), headers={"content-type": kind})


def test_a_page_becomes_its_title_and_visible_text() -> None:
    reader, _ = _reader({"https://acme.test/": _page()})
    page = reader.read("https://acme.test/")
    assert page.title == "Acme Supplies"
    assert page.text.splitlines() == [
        "We sell supplies",
        "Next-day delivery.",
        "Gloves",
        "Masks",
    ]
    assert "steal" not in page.text and "p{}" not in page.text


def test_html_to_text_handles_plain_fragments() -> None:
    assert html_to_text("<p>One</p><p>Two  words</p>")[1] == "One\nTwo words"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.1",
        "169.254.169.254",
        "172.16.0.1",
        "::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "100.64.0.1",
        "0.0.0.0",
    ],
)
def test_addresses_that_lead_inside_are_refused(address: str) -> None:
    reader, asked = _reader({}, {"inside.test": [address]})
    with pytest.raises(PageError, match="public"):
        reader.read("https://inside.test/")
    assert asked == []


def test_one_private_answer_among_public_ones_is_enough_to_refuse() -> None:
    reader, asked = _reader({}, {"mixed.test": [PUBLIC, "10.0.0.1"]})
    with pytest.raises(PageError):
        reader.read("https://mixed.test/")
    assert asked == []


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://acme.test/",
        "javascript:alert(1)",
        "https://user:pass@acme.test/",
        "https://acme.test:22/",
        "https://acme.test:8080/",
        "acme.test",
        "",
    ],
)
def test_only_plain_web_addresses_on_normal_ports_are_read(url: str) -> None:
    reader, asked = _reader({})
    with pytest.raises(PageError):
        reader.read(url)
    assert asked == []


def test_a_redirect_to_a_private_address_is_refused() -> None:
    reader, asked = _reader(
        {
            "https://acme.test/": httpx.Response(
                302, headers={"location": "http://metadata.test/latest"}
            )
        },
        {"metadata.test": ["169.254.169.254"]},
    )
    with pytest.raises(PageError, match="public"):
        reader.read("https://acme.test/")
    assert asked == ["https://acme.test/"]


def test_a_public_redirect_is_followed() -> None:
    reader, _ = _reader(
        {
            "https://acme.test/": httpx.Response(301, headers={"location": "/home"}),
            "https://acme.test/home": _page("<p>Home page text.</p>"),
        }
    )
    assert reader.read("https://acme.test/").text == "Home page text."


def test_a_redirect_loop_stops() -> None:
    reader, _ = _reader(
        {"https://acme.test/": httpx.Response(302, headers={"location": "https://acme.test/"})}
    )
    with pytest.raises(PageError, match="around too many times"):
        reader.read("https://acme.test/")


def test_only_text_pages_are_read() -> None:
    reader, _ = _reader({"https://acme.test/x.pdf": _page("%PDF-1.4", "application/pdf")})
    with pytest.raises(PageError, match="not a web page"):
        reader.read("https://acme.test/x.pdf")


def test_an_error_page_and_an_empty_page_are_explained() -> None:
    reader, _ = _reader(
        {
            "https://acme.test/gone": httpx.Response(404),
            "https://acme.test/empty": _page("<html><body><script>x()</script></body></html>"),
        }
    )
    with pytest.raises(PageError, match="404"):
        reader.read("https://acme.test/gone")
    with pytest.raises(PageError, match="no readable text"):
        reader.read("https://acme.test/empty")


def test_a_huge_page_is_cut_not_read_whole() -> None:
    reader, _ = _reader({"https://acme.test/big": _page("<p>" + "word " * 2_000_000 + "</p>")})
    assert len(reader.read("https://acme.test/big").text) <= 30_000


def test_a_page_that_cannot_be_reached_is_explained() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    reader = SafePageReader(
        client=httpx.Client(transport=httpx.MockTransport(refuse)), resolver=lambda host: [PUBLIC]
    )
    with pytest.raises(PageError, match="could not open"):
        reader.read("https://acme.test/")


def test_a_compressed_page_is_read() -> None:
    # Real sites send pages compressed. Reading one must not decompress it twice.
    import gzip

    body = gzip.compress(HTML.encode())
    reader, _ = _reader(
        {
            "https://acme.test/zipped": httpx.Response(
                200,
                content=body,
                headers={"content-type": "text/html; charset=utf-8", "content-encoding": "gzip"},
            )
        }
    )
    page = reader.read("https://acme.test/zipped")
    assert page.title == "Acme Supplies"
    assert "Next-day delivery." in page.text
