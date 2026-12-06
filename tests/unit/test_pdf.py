"""Tests for drop.server._pdf_page — themed wrapper that embeds a PDF."""

from drop import server


def test_pdf_page_is_themed_document_with_iframe():
    html = server._pdf_page("report")
    assert html.lstrip().startswith("<!doctype html>")
    assert "color-scheme" in html and "Canvas" in html
    assert "<title>report</title>" in html
    assert "<iframe" in html
    assert "?raw=1" in html          # the embed points back at the raw bytes


def test_pdf_page_escapes_inline_html_title():
    html = server._pdf_page("<script>")
    assert "<title>&lt;script&gt;</title>" in html
