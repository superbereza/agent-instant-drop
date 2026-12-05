"""Tests for drop.server._markdown_page — render markdown into a themed shell."""

from drop import server


def test_markdown_page_renders_heading_and_code_and_table():
    html = server._markdown_page(
        "# Hi\n\n```\ncode\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n", "t")
    assert "<h1>Hi</h1>" in html
    assert "<pre>" in html and "code" in html
    assert "<table>" in html and "<td>1</td>" in html


def test_markdown_page_is_themed_document():
    html = server._markdown_page("# x", "t")
    assert html.lstrip().startswith("<!doctype html>")
    assert "color-scheme" in html and "Canvas" in html
    assert "<title>t</title>" in html


def test_markdown_page_escapes_inline_html_title():
    html = server._markdown_page("# x", "<script>")
    assert "<title>&lt;script&gt;</title>" in html
