import unittest

from confluence_html import (
    _css_length,
    _plain_text,
    build_document,
    normalize_images,
    normalize_inline_comments,
    normalize_links,
    sanitize,
)


class PlainTextTests(unittest.TestCase):
    def test_plain_text_decodes_cdata(self):
        # CDATA is extracted, then tags are stripped by TAG_RE.
        self.assertEqual(_plain_text("<![CDATA[hello <b>world</b>]]>"), "hello world")

    def test_plain_text_strips_tags_and_escapes(self):
        self.assertEqual(_plain_text("<b>foo</b> &amp; bar"), "foo & bar")

    def test_plain_text_empty(self):
        self.assertEqual(_plain_text(""), "")


class CssLengthTests(unittest.TestCase):
    def test_css_length_px(self):
        self.assertEqual(_css_length("200px"), "200")

    def test_css_length_plain_digits(self):
        self.assertEqual(_css_length("200"), "200")

    def test_css_length_invalid(self):
        self.assertEqual(_css_length("auto"), "")
        self.assertEqual(_css_length(""), "")


class NormalizeLinksTests(unittest.TestCase):
    def test_ri_page_link_becomes_anchor(self):
        raw = (
            '<ac:link><ri:page ri:content-title="Target Page" /></ac:link>'
        )
        page_index = {"target page": "42"}
        page_ids = {"42"}
        out = normalize_links(raw, page_index, page_ids, base_url="https://c")
        self.assertIn('data-archive-page="42"', out)
        self.assertIn("Target Page", out)

    def test_ri_page_link_unknown_page_escapes(self):
        raw = '<ac:link><ri:page ri:content-title="Missing" /></ac:link>'
        out = normalize_links(raw, {}, set(), base_url="https://c")
        self.assertIn("Missing", out)
        self.assertIn("search?text=Missing", out)

    def test_attachment_link(self):
        raw = (
            '<ac:link>'
            '<ri:attachment ri:filename="image.png">'
            '<ri:page ri:content-title="Owner Page" />'
            '</ri:attachment>'
            '</ac:link>'
        )
        page_index = {"owner page": "9"}
        page_ids = set()

        def attachment_url(filename, owner_title, current_page_id):
            return f"http://api/attach/{filename}"

        out = normalize_links(
            raw,
            page_index,
            page_ids,
            base_url="https://c",
            current_page_id="1",
            attachment_url=attachment_url,
        )
        self.assertIn("http://api/attach/image.png", out)
        self.assertIn('data-archive-attachment="1"', out)

    def test_user_mention(self):
        raw = '<ac:link><ri:user ri:userkey="U1" /></ac:link>'
        out = normalize_links(raw, {}, set(), base_url="https://c")
        self.assertIn("@user", out)
        self.assertIn('title="Confluence user U1"', out)
        self.assertIn('class="mention"', out)


class NormalizeImagesTests(unittest.TestCase):
    def test_attachment_image(self):
        raw = (
            '<ac:image ac:alt="My Alt">'
            '<ri:attachment ri:filename="photo.jpg" />'
            '</ac:image>'
        )
        page_index = {}
        out = normalize_images(
            raw,
            page_index,
            base_url="https://c",
            attachment_url=lambda *a: "http://api/photo.jpg",
        )
        self.assertIn('src="http://api/photo.jpg"', out)
        self.assertIn('alt="My Alt"', out)

    def test_url_image(self):
        raw = '<ac:image><ri:url ri:value="http://external/img.png" /></ac:image>'
        out = normalize_images(raw, {}, base_url="https://c")
        self.assertIn('src="http://external/img.png"', out)

    def test_unsafe_src_dropped(self):
        raw = '<ac:image><ri:url ri:value="javascript:alert(1)" /></ac:image>'
        out = normalize_images(raw, {}, base_url="https://c")
        self.assertEqual(out, "")


class InlineCommentTests(unittest.TestCase):
    def test_inline_comment_marked(self):
        raw = (
            '<ac:inline-comment-marker ac:ref="ref1">'
            'highlighted text'
            '</ac:inline-comment-marker>'
        )
        # body is already the plain string (as archive_viewer extracts it).
        comments = {
            "ref1": {
                "author": "Alice",
                "body": "A comment",
                "location": "inline",
            }
        }
        out = normalize_inline_comments(raw, comments)
        self.assertIn('class="ic"', out)
        self.assertIn("Alice: A comment", out)

    def test_no_comments_strips_markers(self):
        raw = (
            '<ac:inline-comment-marker ac:ref="ref1">'
            'highlighted text'
            '</ac:inline-comment-marker>'
        )
        out = normalize_inline_comments(raw, {})
        self.assertEqual(out, "highlighted text")


class SanitizeTests(unittest.TestCase):
    def test_sanitize_keeps_allowed_tags(self):
        out = sanitize("<p>Hello <strong>world</strong></p>")
        self.assertEqual(out, "<p>Hello <strong>world</strong></p>")

    def test_sanitize_removes_script(self):
        out = sanitize("<p>hi</p><script>bad()</script>")
        self.assertNotIn("<script", out)
        self.assertNotIn("bad()", out)

    def test_sanitize_removes_style(self):
        out = sanitize("<p>hi</p><style>body{}</style>")
        self.assertNotIn("<style", out)

    def test_sanitize_escapes_unsafe_href(self):
        out = sanitize('<a href="javascript:evil()">click</a>')
        self.assertNotIn("javascript", out)
        self.assertIn("click", out)


class BuildDocumentTests(unittest.TestCase):
    def test_build_document_wraps_body(self):
        doc = build_document("<p>Hello</p>", {}, set(), base_url="https://c")
        self.assertIn("<!DOCTYPE html>", doc)
        self.assertIn("<p>Hello</p>", doc)
        self.assertIn("<body>", doc)
        self.assertIn("</body>", doc)

    def test_build_document_includes_comments(self):
        # body is already the plain string (as archive_viewer extracts it).
        comments = [
            {
                "author": "Bob",
                "created": "2025-01-01T10:00:00Z",
                "location": "footer",
                "body": "<p>Nice</p>",
                "resolved": False,
            }
        ]
        doc = build_document(
            "<p>Hello</p>", {}, set(), base_url="https://c", comments=comments
        )
        self.assertIn("Comments", doc)
        self.assertIn("Bob", doc)
        self.assertIn("Nice", doc)


if __name__ == "__main__":
    unittest.main()
