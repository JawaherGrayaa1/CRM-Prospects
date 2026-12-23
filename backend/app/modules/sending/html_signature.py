"""A signature uploaded as an HTML file, such as one exported from Thunderbird or Outlook.

The file is untrusted: only an allowlist of tags, attributes and styles survives, once, at
upload, and only the result is stored. Pictures inside the file are redrawn as PNG and
travel with each email, because Gmail and Outlook do not show data: images."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from urllib.parse import unquote_to_bytes

import nh3
from selectolax.lexbor import LexborHTMLParser

from app.modules.sending import logo as logos

MAX_UPLOAD_BYTES = 3_000_000
MAX_HTML_CHARS = 60_000
MAX_PLAIN_CHARS = 1_000
MAX_IMAGES = 8
MAX_IMAGES_BYTES = 1_000_000
MAX_IMAGE_SIZE = (1200, 600)  # pixels kept
MAX_IMAGE_WIDTH = 600  # shown, when the file does not say

_ATTRIBUTES = {
    "*": {"style", "dir", "align", "valign", "width", "height", "bgcolor"},
    "a": {"href", "title"},
    "img": {"src", "alt", "border"},
    "table": {"border", "cellpadding", "cellspacing", "role"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
    "font": {"color", "face", "size"},
}
_TAGS = set(
    "a b big br center div em font h1 h2 h3 h4 hr i img li ol p s small span strong sub sup "
    "table tbody td tfoot th thead tr u ul".split()
)
_SIDES = ("top", "right", "bottom", "left")
_STYLES = {
    "background-color", "border", "border-collapse", "border-color", "border-radius",
    "border-spacing", "border-style", "border-width", "color", "direction", "display", "font",
    "font-family", "font-size", "font-style", "font-weight", "height", "letter-spacing",
    "line-height", "margin", "max-height", "max-width", "min-width", "overflow-wrap", "padding",
    "text-align", "text-decoration", "text-transform", "vertical-align", "white-space", "width",
    "word-break",
    *(f"{p}-{s}" for p in ("margin", "padding", "border") for s in _SIDES),
}  # fmt: skip
# url() would load a remote file, a negative size could cover the legal footer, and a
# backslash can disguise either.
_BAD_STYLE = re.compile(r"url\s*\(|expression|\\|(?:^|[\s:(])-\s*[\d.]", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_EMPTY = re.compile(r"\s+|&nbsp;|<br>|<p[^<>]*>(?:\s|&nbsp;|<br>)*</p>")
_DIV = re.compile(r"<div[^<>]*>")
_DASHES = re.compile(r"--\s?<br>")
_BLOCKS = ("address", "br", "div", "h1", "h2", "h3", "h4", "hr", "li", "p", "table", "tr")


class SignatureError(ValueError):
    pass


@dataclass(frozen=True)
class HtmlSignature:
    html: str
    plain: str
    images: list[bytes] = field(default_factory=list)
    # Stable codes for what could not be kept as it was.
    warnings: list[str] = field(default_factory=list)

    def with_images(self, sources: list[str]) -> str:
        """The HTML with each picture's final address: cid: in an email, data: on screen."""
        return re.sub(r'src="cid:sig(\d+)"', lambda m: f'src="{sources[int(m[1])]}"', self.html)


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")  # what Outlook on Windows writes
    if "\x00" in text or not re.search(r"<[a-z!]", text, re.I):
        raise SignatureError("not_html")
    return text


def _data_image(src: str) -> tuple[bytes, int]:
    header, _, payload = src.partition(",")
    raw = unquote_to_bytes(payload)
    if ";base64" in header.lower():
        raw = base64.b64decode(re.sub(rb"\s", b"", raw))
    return logos.to_png(raw, MAX_IMAGE_SIZE)


def _take_images(tree: LexborHTMLParser, warnings: set[str]) -> list[bytes]:
    images: list[bytes] = []
    for img in tree.css("img"):
        src = (img.attributes.get("src") or "").strip()
        if not src:  # some editors leave an empty <img>
            img.decompose()
        elif src.lower().startswith("data:"):
            try:
                if len(images) >= MAX_IMAGES:
                    raise logos.LogoError("too_many")
                png, width = _data_image(src)
            except (logos.LogoError, binascii.Error):
                warnings.add("image_unreadable")
                img.decompose()
                continue
            img.attrs["src"] = f"cid:sig{len(images)}"
            if not img.attributes.get("width") and "width" not in (
                img.attributes.get("style") or ""
            ):
                img.attrs["width"] = str(min(width, MAX_IMAGE_WIDTH))
            images.append(png)
        elif src.lower().startswith("https://"):
            warnings.add("image_remote")  # works, but many mail apps hide it at first
        else:  # a file next to the HTML on the client's computer, http, cid...
            warnings.add("image_missing")
            img.decompose()
    if sum(map(len, images)) > MAX_IMAGES_BYTES:
        raise SignatureError("images_too_heavy")
    return images


def _fix_links(tree: LexborHTMLParser) -> None:
    """Templates often keep a dummy "mailto:emailhere" behind the real address."""
    for a in tree.css("a"):
        href = (a.attributes.get("href") or "").strip()
        if href.lower().startswith("mailto:") and "@" not in href:
            if shown := _EMAIL.search(a.text()):
                a.attrs["href"] = f"mailto:{shown[0]}"


def _attribute(tag: str, name: str, value: str) -> str | None:
    if name == "style":
        return None if _BAD_STYLE.search(value) else value
    if name == "src":
        return value if re.match(r"cid:sig\d+$|https://", value, re.I) else None
    if name == "href":
        return value if re.match(r"(?:https?|mailto|tel):", value, re.I) else None
    if name in ("width", "height"):
        return value if re.fullmatch(r"\d{1,4}(?:px|%)?", value.strip()) else None
    return value


def _trim_start(html: str) -> str:
    """Mail apps start a saved signature with empty lines and "-- ", which we add ourselves.
    Only whole, balanced pieces go, so the cleaned HTML stays well formed."""

    def skip(pos: int) -> int:
        while m := _EMPTY.match(html, pos):
            pos = m.end()
        return pos

    pos = skip(0)
    wrapper = _DIV.match(html, pos)
    if wrapper:
        pos = skip(wrapper.end())
    if dashes := _DASHES.match(html, pos):
        pos = skip(dashes.end())
    return (wrapper[0] if wrapper else "") + html[pos:].strip()


def _plain(html: str) -> str:
    text = re.sub(rf"<(?=/?(?:{'|'.join(_BLOCKS)})\b)", "\n<", html)
    text = LexborHTMLParser(text).body.text().replace("\xa0", " ")
    lines = [" ".join(ln.split()) for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def process(data: bytes) -> HtmlSignature:
    if len(data) > MAX_UPLOAD_BYTES:
        raise SignatureError("too_large")
    tree = LexborHTMLParser(_decode(data))
    warnings: set[str] = set()
    for node in tree.css("script, style, title, noscript, template"):
        node.decompose()
    images = _take_images(tree, warnings)
    _fix_links(tree)
    html = nh3.clean(
        tree.body.html if tree.body else "",
        tags=_TAGS,
        clean_content_tags={"script", "style", "title"},
        attributes=_ATTRIBUTES,
        attribute_filter=_attribute,
        url_schemes={"http", "https", "mailto", "tel", "cid"},
        filter_style_properties=_STYLES,
        link_rel=None,
    )
    html = _trim_start(html)
    plain = _plain(html)
    if not plain and "<img" not in html:
        raise SignatureError("empty")
    if len(html) > MAX_HTML_CHARS or len(plain) > MAX_PLAIN_CHARS:
        raise SignatureError("too_long")
    return HtmlSignature(html, plain, images, sorted(warnings))
