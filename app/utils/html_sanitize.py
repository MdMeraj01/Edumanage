"""Safe rich text for the website.

The CMS editor produces HTML. Anything an editor (or a pasted web page) can put in is cleaned here, on save, with an
allow-list: only simple formatting tags survive, every attribute is dropped unless it is on a short list, links and images
may only point to http(s), mail / phone links or this site, and scripts, styles, frames and event handlers never survive.
"""
import re
from html import escape
from html.parser import HTMLParser

MAX_LENGTH = 60000

ALLOWED = {"p", "br", "strong", "em", "u", "s", "ul", "ol", "li", "h2", "h3", "h4", "blockquote", "hr", "a", "img",
           "table", "thead", "tbody", "tr", "th", "td"}
VOID = {"br", "hr", "img"}
RENAME = {"b": "strong", "i": "em", "strike": "s", "del": "s", "div": "p", "h1": "h2", "h5": "h4", "h6": "h4",
          "section": "p", "article": "p"}
DROP_WITH_CONTENT = {"script", "style", "iframe", "frame", "frameset", "object", "embed", "noscript", "template", "svg",
                     "math", "form", "textarea", "select", "option", "title", "head", "audio", "video", "canvas", "applet"}
ATTRS = {"a": {"href", "title"}, "img": {"src", "alt", "width", "height"}, "th": {"colspan", "rowspan"},
         "td": {"colspan", "rowspan"}}
LINK_SCHEMES = {"http", "https", "mailto", "tel"}
IMAGE_SCHEMES = {"http", "https"}
SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):")
SIZE_RE = re.compile(r"^\d{1,4}$")


def safe_url(value, schemes, allow_fragment=False):
    """The cleaned URL, or None when it is not allowed. Defeats tricks like 'java\\tscript:' and entity-encoded schemes."""
    cleaned = re.sub(r"[\x00-\x20\x7f-\x9f\u200b-\u200f\u2028\u2029\ufeff]", "", value or "")
    if not cleaned or len(cleaned) > 1000:
        return None
    m = SCHEME_RE.match(cleaned.lower())
    if m:
        return cleaned if m.group(1) in schemes else None
    if cleaned.startswith("//"):
        return None                                           # protocol-relative = some other site
    if cleaned.startswith("/") or (allow_fragment and cleaned.startswith("#")):
        return cleaned
    return None


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.stack = []
        self.skip = []                                         # names of tags whose content is being thrown away

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.skip:
            if tag == self.skip[-1] and tag not in VOID:
                self.skip.append(tag)
            return
        if tag in DROP_WITH_CONTENT:
            self.skip.append(tag)
            return
        tag = RENAME.get(tag, tag)
        if tag not in ALLOWED:
            return                                             # unknown tag: drop the tag, keep its text
        attrs = {k.lower(): (v or "") for k, v in attrs}
        kept = {}
        for name in ATTRS.get(tag, ()):
            if name not in attrs:
                continue
            value = attrs[name]
            if name == "href":
                value = safe_url(value, LINK_SCHEMES, allow_fragment=True)
            elif name == "src":
                value = safe_url(value, IMAGE_SCHEMES) or (safe_url(value, set()) if value.strip().startswith("/") else None)
            elif name in ("width", "height", "colspan", "rowspan"):
                value = value if SIZE_RE.match(value.strip()) else None
            else:
                value = value[:200]
            if value:
                kept[name] = value
        if tag == "img":
            if "src" not in kept:
                return
            kept["alt"] = kept.get("alt", "")
            kept["loading"] = "lazy"
        if tag == "a" and "href" in kept and kept["href"].lower().startswith(("http:", "https:")):
            kept["target"], kept["rel"] = "_blank", "noopener noreferrer nofollow"
        text = "".join(f' {k}="{escape(v, quote=True)}"' for k, v in kept.items())
        self.out.append(f"<{tag}{text}>")
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        tag = RENAME.get(tag.lower(), tag.lower())
        if tag in ALLOWED and tag not in VOID and not self.skip and self.stack and self.stack[-1] == tag:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
            return
        tag = RENAME.get(tag, tag)
        if tag in VOID or tag not in ALLOWED or tag not in self.stack:
            return
        while self.stack:                                      # close anything left open inside it
            open_tag = self.stack.pop()
            self.out.append(f"</{open_tag}>")
            if open_tag == tag:
                break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(escape(data, quote=False))

    def handle_comment(self, data):
        pass

    def handle_decl(self, decl):
        pass

    def handle_pi(self, data):
        pass

    def unknown_decl(self, data):
        pass


def clean_html(html):
    """Return safe HTML for the given text. Never raises."""
    html = (html or "")[:MAX_LENGTH]
    c = _Cleaner()
    try:
        c.feed(html)
        c.close()
    except Exception:
        return escape(html, quote=False)
    while c.stack:
        c.out.append(f"</{c.stack.pop()}>")
    return "".join(c.out).strip()


def text_of(html, limit=None):
    """Plain text of some HTML (for meta descriptions and summaries)."""
    text = re.sub(r"<[^>]+>", " ", clean_html(html))
    text = re.sub(r"\s+", " ", re.sub(r"&(amp|lt|gt|quot|#39);", lambda m: {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "#39": "'"}[m.group(1)], text)).strip()
    return text if not limit or len(text) <= limit else text[: limit - 1].rstrip() + "…"
