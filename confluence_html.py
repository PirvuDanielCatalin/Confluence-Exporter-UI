"""Convert archived Confluence storage-format markup into safe HTML.

The archive keeps the original Confluence storage format: XHTML with `ac:`
and `ri:` namespaced elements. Browsers cannot render that directly, and
several constructs carry their visible text in attributes instead of in a
text node. This module normalises those constructs and then sanitises the
result so it can be embedded in a sandboxed iframe.
"""

import html
import re
from urllib.parse import quote

ALLOWED_TAGS = {
    "p", "div", "span", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6",
    "strong", "b", "em", "i", "u", "s", "sub", "sup", "pre", "code",
    "blockquote", "ul", "ol", "li", "table", "thead", "tbody", "tfoot",
    "tr", "td", "th", "caption", "colgroup", "col", "a", "dl", "dt", "dd",
    "img", "mark", "section", "article", "header", "time",
}

# Elements whose content is code or configuration, never visible text.
IGNORED_TAGS = {"script", "style", "iframe", "object", "embed", "svg", "form", "template"}

VOID_TAGS = {"br", "hr", "col", "img"}

AC_LINK_RE = re.compile(r"<ac:link\b[^>]*>(.*?)</ac:link>", re.S)
AC_IMAGE_RE = re.compile(r"<ac:image\b([^>]*)/>|<ac:image\b([^>]*)>(.*?)</ac:image>", re.S)
AC_ATTR_RE = re.compile(r'(ac:[a-zA-Z-]+)\s*=\s*"([^"]*)"')
RI_PAGE_RE = re.compile(r'<ri:page\b[^>]*?ri:content-title="([^"]*)"[^>]*?/?>', re.S)
RI_USER_RE = re.compile(r'<ri:user\b[^>]*?ri:userkey="([^"]*)"[^>]*?/?>', re.S)
RI_URL_RE = re.compile(r'<ri:url\b[^>]*?ri:value="([^"]*)"[^>]*?/?>', re.S)
RI_ATTACHMENT_RE = re.compile(
    r'<ri:attachment\b[^>]*?ri:filename="([^"]*)"[^>]*?/?>', re.S
)
LINK_BODY_RE = re.compile(r"<ac:(plain-text-link-body|link-body)\b[^>]*>(.*?)</ac:\1>", re.S)
CDATA_RE = re.compile(r"^<!\[CDATA\[(.*)\]\]>$", re.S)
TAG_RE = re.compile(r"<[^>]+>")
PAGE_ID_IN_URL_RE = re.compile(r"/pages/(\d+)")
SAFE_HREF_RE = re.compile(r"^(?:https?://|mailto:|/|#)", re.I)
SAFE_IMG_SRC_RE = re.compile(r"^(?:https?://|/)", re.I)
SAFE_STYLE_RE = re.compile(r"^[A-Za-z0-9 :;%,.#\-]+$")
SAFE_CLASS_RE = re.compile(r"^[A-Za-z0-9 _\-]+$")
INLINE_MARKER_RE = re.compile(
    r'<ac:inline-comment-marker\b[^>]*?ac:ref="([^"]*)"[^>]*>'
    r"(.*?)</ac:inline-comment-marker>",
    re.S,
)

DOCUMENT_TEMPLATE = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
body{font-family:Arial,sans-serif;line-height:1.6;padding:20px;color:#222}
table{border-collapse:collapse;width:100%}
td,th{border:1px solid #ccc;padding:8px}
pre{white-space:pre-wrap;background:#f6f6f6;padding:12px}
blockquote{border-left:3px solid #bbb;padding-left:12px}
.mention{color:#0b5cad;font-weight:600}
.comments-block{margin-top:32px;border-top:1px solid #ddd;padding-top:16px}
.comments-block h2{font-size:20px;margin:0 0 12px}
.comment{background:#fafafa;border:1px solid #e4e4e4;border-radius:6px;padding:12px 14px;margin:0 0 12px}
.comment-head{font-size:13px;color:#555;margin-bottom:6px}
.comment-head strong{color:#222}
.comment-tag{display:inline-block;margin-left:8px;padding:1px 7px;border-radius:10px;background:#eef2f7;color:#456;font-size:11px;text-transform:uppercase;letter-spacing:.03em}
.comment-quote{font-size:13px;color:#666;border-left:3px solid #d8d8d8;padding-left:10px;margin:6px 0}
.comment-body{margin-top:6px}
.comment-body p:first-child{margin-top:0}
.comment-body p:last-child{margin-bottom:0}
mark.ic{background:rgba(255,214,0,.38);color:inherit;padding:0;border-radius:2px;cursor:help}
</style>
</head>
<body>
__BODY__
<script>
(function () {
  function viewerBase() {
    try {
      return window.parent.location.origin + window.parent.location.pathname;
    } catch (error) {
      return location.origin + location.pathname;
    }
  }
  document.addEventListener('click', function (event) {
    var link = event.target.closest('a[data-archive-page]');
    if (!link) { return; }
    event.preventDefault();
    window.open(
      viewerBase() + '?page=' + encodeURIComponent(link.getAttribute('data-archive-page')),
      '_blank'
    );
  });
})();
</script>
</body>
</html>
"""


def _plain_text(value):
    """Decode a Confluence attribute value or CDATA payload into plain text."""
    value = (value or "").strip()
    cdata = CDATA_RE.match(value)
    if cdata:
        value = cdata.group(1)
    value = TAG_RE.sub("", value)
    return html.unescape(value).strip()


def _page_target(title, page_index, base_url):
    page_id = page_index.get(title.casefold())
    if page_id:
        href = f"{base_url}/pages/viewpage.action?pageId={page_id}" if base_url else ""
        return href, page_id
    href = f"{base_url}/search?text={quote(title)}" if base_url else ""
    return href, None


def _attachment_href(filename, owner_title, current_page_id, page_index,
                     base_url, attachment_url):
    """Resolve a filename to its archived object, else to the Confluence copy."""
    if attachment_url is not None:
        href = attachment_url(filename, owner_title, current_page_id)
        if href:
            return href
    if not base_url:
        return None
    owner_id = page_index.get((owner_title or "").casefold()) or current_page_id
    if owner_id:
        return f"{base_url}/download/attachments/{owner_id}/{quote(filename)}"
    return None


def _css_length(value):
    """Normalise a Confluence size attribute into a bare pixel count."""
    value = (value or "").strip().lower()
    if value.endswith("px"):
        value = value[:-2].strip()
    return value if value.isdigit() and int(value) > 0 else ""


def normalize_links(raw, page_index, page_ids, base_url, current_page_id=None,
                    attachment_url=None):
    """Turn Confluence ``<ac:link>`` elements into plain anchors.

    Internal page links are stored as a self-closing ``<ri:page>`` element
    whose label lives only in the ``ri:content-title`` attribute. There is no
    text node to render, so a tag-only sanitizer silently drops the visible
    text and leaves an empty spot in the sentence.

    Attachment links nest an ``<ri:page>`` inside ``<ri:attachment>`` to record
    the page that owns the file. That inner page is a fallback target, not the
    visible label, so attachments must be resolved before pages.
    """

    def replace(match):
        inner = match.group(1)
        if "<img" in inner:
            # Images were normalised first; keep them, they are not text links.
            return inner
        body = LINK_BODY_RE.search(inner)
        label = _plain_text(body.group(2)) if body else ""

        attachment = RI_ATTACHMENT_RE.search(inner)
        if attachment:
            filename = _plain_text(attachment.group(1))
            owner = RI_PAGE_RE.search(inner)
            owner_title = _plain_text(owner.group(1)) if owner else ""
            shown = label or filename
            href = _attachment_href(
                filename, owner_title, current_page_id,
                page_index, base_url, attachment_url,
            )
            if href:
                return (
                    f'<a href="{html.escape(href)}" target="_blank" '
                    f'rel="noopener noreferrer" data-archive-attachment="1">'
                    f"{html.escape(shown)}</a>"
                )
            return html.escape(shown)

        user = RI_USER_RE.search(inner)
        if user:
            shown = label or "user"
            return (
                '<span class="mention" title="Confluence user '
                f'{html.escape(user.group(1))}">@{html.escape(shown)}</span>'
            )

        page = RI_PAGE_RE.search(inner)
        if page:
            title = _plain_text(page.group(1))
            href, page_id = _page_target(title, page_index, base_url)
            if page_id and page_id in page_ids:
                href = href or "#"
                attrs = (
                    f' href="{html.escape(href)}" target="_blank" '
                    'rel="noopener noreferrer"'
                    f' data-archive-page="{html.escape(page_id)}"'
                )
            elif href:
                attrs = (
                    f' href="{html.escape(href)}" target="_blank" '
                    'rel="noopener noreferrer"'
                )
            else:
                return html.escape(label or title)
            return f"<a{attrs}>{html.escape(label or title)}</a>"

        return html.escape(label)

    return AC_LINK_RE.sub(replace, raw)


def normalize_images(raw, page_index, base_url, current_page_id=None,
                     attachment_url=None):
    """Turn Confluence ``<ac:image>`` elements into plain ``<img>`` tags.

    Confluence stores uploaded images as attachments and references them with
    ``<ri:attachment ri:filename="..."/>``. The inner ``<ri:page>``, when
    present, identifies the page that owns the file. Externally hosted images
    use ``<ri:url ri:value="..."/>`` instead.
    """

    def replace(match):
        attr_text = match.group(1) or match.group(2) or ""
        children = match.group(3) or ""
        attributes = dict(AC_ATTR_RE.findall(attr_text))

        attachment = RI_ATTACHMENT_RE.search(children)
        if attachment:
            filename = _plain_text(attachment.group(1))
            owner = RI_PAGE_RE.search(children)
            owner_title = _plain_text(owner.group(1)) if owner else ""
            src = _attachment_href(
                filename, owner_title, current_page_id,
                page_index, base_url, attachment_url,
            )
            alt = _plain_text(attributes.get("ac:alt", "")) or filename
        else:
            url = RI_URL_RE.search(children)
            if not url:
                return ""
            src = _plain_text(url.group(1))
            alt = (
                _plain_text(attributes.get("ac:alt", ""))
                or _plain_text(attributes.get("ac:title", ""))
                or "image"
            )

        if not src or not SAFE_IMG_SRC_RE.match(src):
            return ""

        width = _css_length(attributes.get("ac:width", ""))
        height = _css_length(attributes.get("ac:height", ""))
        styles = ["max-width:100%"]
        if attributes.get("ac:border", "").strip().lower() == "true":
            styles.append("border:1px solid #c9c9c9")
        align = attributes.get("ac:align", "").strip().lower()
        if align == "center":
            styles.append("display:block;margin-left:auto;margin-right:auto")
        elif align == "right":
            styles.append("display:block;margin-left:auto;margin-right:0")
        elif align == "left":
            styles.append("display:block;margin-left:0;margin-right:auto")

        parts = [f' src="{html.escape(src)}"', f' alt="{html.escape(alt)}"']
        if width:
            parts.append(f' width="{width}"')
        if height:
            parts.append(f' height="{height}"')
        parts.append(f' style="{html.escape(";".join(styles))}"')
        return "<img" + "".join(parts) + ">"

    return AC_IMAGE_RE.sub(replace, raw)


def normalize_inline_comments(raw, inline_comments):
    """Attach inline comments to the text fragments they were left on.

    Confluence splits a single anchored comment into many marker elements when
    the quoted text carries formatting. Each fragment becomes its own
    highlight; adjacent fragments share the same reference, so with no padding
    they read as one continuous region.
    """
    if not inline_comments:
        return INLINE_MARKER_RE.sub(lambda match: match.group(2), raw)

    def replace(match):
        reference = match.group(1)
        inner = match.group(2)
        comment = inline_comments.get(reference)
        if not comment:
            return inner
        author = comment.get("author") or "Unknown"
        text = _plain_text(comment.get("body", ""))
        tooltip = f"{author}: {text}".strip()
        return (
            f'<mark class="ic" data-comment-ref="{html.escape(reference)}" '
            f'title="{html.escape(tooltip)}">{inner}</mark>'
        )

    return INLINE_MARKER_RE.sub(replace, raw)


def _format_when(value):
    """Render an ISO-8601 timestamp as a compact ``YYYY-MM-DD HH:MM``."""
    value = (value or "").strip()
    if len(value) >= 16 and value[4] == "-" and value[10] in "T ":
        return f"{value[:10]} {value[11:16]}"
    return value


def render_comments(comments, page_index, page_ids, base_url,
                    current_page_id=None, attachment_url=None):
    """Build the comment section appended below the archived page body."""
    if not comments:
        return ""

    parts = ['<section class="comments-block"><h2>Comments</h2>']
    for comment in comments:
        body = normalize_images(
            comment.get("body", ""), page_index, base_url,
            current_page_id=current_page_id,
            attachment_url=attachment_url,
        )
        body = normalize_links(
            body, page_index, page_ids, base_url,
            current_page_id=current_page_id,
            attachment_url=attachment_url,
        )

        location = "inline" if comment.get("location") == "inline" else "footer"
        author = html.escape(comment.get("author") or "Unknown")
        when = html.escape(_format_when(comment.get("created")))

        parts.append('<article class="comment">')
        head = f'<div class="comment-head"><strong>{author}</strong> · {when}'
        if comment.get("resolved"):
            head += ' <span class="comment-tag">resolved</span>'
        else:
            head += f' <span class="comment-tag">{location}</span>'
        parts.append(head + "</div>")

        selection = (comment.get("selection") or "").strip()
        if location == "inline" and selection:
            parts.append(
                f'<div class="comment-quote">{html.escape(selection)}</div>'
            )

        parts.append(f'<div class="comment-body">{body}</div>')
        parts.append("</article>")

    parts.append("</section>")
    return "".join(parts)


class _Sanitizer:
    """Emit only allow-listed tags and attributes."""

    def __init__(self):
        from html.parser import HTMLParser

        sanitizer = self

        class _Parser(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)

            def handle_starttag(self, tag, attrs):
                sanitizer.start(tag, attrs)

            def handle_endtag(self, tag):
                sanitizer.end(tag)

            def handle_data(self, data):
                sanitizer.data(data)

            def unknown_decl(self, data):
                # CDATA sections carry code-macro bodies and would otherwise
                # be dropped without a trace.
                if data.startswith("CDATA["):
                    sanitizer.out.append(html.escape(data[6:]))

        self.parser = _Parser()
        self.out = []
        self.stack = []
        self.skip_depth = 0

    def start(self, tag, attrs):
        if self.skip_depth:
            self.skip_depth += 1
            return
        if tag in IGNORED_TAGS:
            self.skip_depth = 1
            return
        if tag == "ac:parameter":
            self.skip_depth = 1
            return
        if tag == "ac:plain-text-body":
            self.out.append("<pre>")
            return
        if tag == "img":
            values = dict(attrs)
            src = (values.get("src") or "").strip()
            if not src or not SAFE_IMG_SRC_RE.match(src):
                return
            attributes = f' src="{html.escape(src)}"'
            attributes += f' alt="{html.escape(values.get("alt") or "")}"'
            for name in ("width", "height"):
                value = (values.get(name) or "").strip()
                if value.isdigit() and int(value) > 0:
                    attributes += f' {name}="{value}"'
            style = (values.get("style") or "").strip()
            if style and SAFE_STYLE_RE.match(style):
                attributes += f' style="{html.escape(style)}"'
            attributes += ' loading="lazy"'
            self.out.append(f"<img{attributes}>")
            return
        if tag == "mark":
            values = dict(attrs)
            attributes = ""
            classes = (values.get("class") or "").strip()
            if classes == "ic":
                attributes += ' class="ic"'
            reference = (values.get("data-comment-ref") or "").strip()
            if reference:
                attributes += (
                    f' data-comment-ref="{html.escape(reference)}"'
                )
            title = (values.get("title") or "").strip()
            if title:
                attributes += f' title="{html.escape(title)}"'
            self.out.append(f"<mark{attributes}>")
            self.stack.append("mark")
            return
        if tag in ALLOWED_TAGS:
            attributes = ""
            values = dict(attrs)
            classes = (values.get("class") or "").strip()
            if classes and SAFE_CLASS_RE.match(classes):
                attributes += f' class="{html.escape(classes)}"'
            if tag == "a":
                href = (values.get("href") or "").strip()
                if href and SAFE_HREF_RE.match(href):
                    attributes += f' href="{html.escape(href)}"'
                    attributes += ' target="_blank" rel="noopener noreferrer"'
                is_attachment = values.get("data-archive-attachment") == "1"
                page_id = values.get("data-archive-page") or ""
                if not page_id and not is_attachment:
                    # Confluence page URLs carry /pages/<id>/; S3 object keys do
                    # too, so never infer an internal page from an attachment.
                    match = PAGE_ID_IN_URL_RE.search(href)
                    if match:
                        page_id = match.group(1)
                if page_id.isdigit():
                    attributes += f' data-archive-page="{page_id}"'
                if is_attachment:
                    attributes += ' data-archive-attachment="1"'
            self.out.append(f"<{tag}{attributes}>")
            if tag not in VOID_TAGS:
                self.stack.append(tag)

    def end(self, tag):
        if self.skip_depth:
            self.skip_depth -= 1
            return
        if tag == "ac:plain-text-body":
            self.out.append("</pre>")
            return
        if tag in self.stack:
            while self.stack:
                opened = self.stack.pop()
                self.out.append(f"</{opened}>")
                if opened == tag:
                    break

    def data(self, value):
        if not self.skip_depth:
            self.out.append(html.escape(value))

    def result(self):
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def sanitize(raw):
    sanitizer = _Sanitizer()
    sanitizer.parser.feed(raw)
    sanitizer.parser.close()
    return sanitizer.result()


def build_document(raw, page_index, page_ids, base_url, current_page_id=None,
                   attachment_url=None, comments=None):
    """Return a complete, self-contained HTML document for one page version."""
    comments = comments or []
    inline_comments = {
        comment.get("marker_ref"): comment
        for comment in comments
        if comment.get("location") == "inline" and comment.get("marker_ref")
    }

    images = normalize_images(
        raw, page_index, base_url,
        current_page_id=current_page_id,
        attachment_url=attachment_url,
    )
    links = normalize_links(
        images, page_index, page_ids, base_url,
        current_page_id=current_page_id,
        attachment_url=attachment_url,
    )
    body = normalize_inline_comments(links, inline_comments)
    body += render_comments(
        comments, page_index, page_ids, base_url,
        current_page_id=current_page_id,
        attachment_url=attachment_url,
    )
    return DOCUMENT_TEMPLATE.replace("__BODY__", sanitize(body))
