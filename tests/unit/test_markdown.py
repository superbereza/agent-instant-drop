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


_MERMAID = "# Flow\n\n```mermaid\nflowchart TD\n  A[Start] --> B{Ok?}\n```\n"


def test_mermaid_fence_becomes_mermaid_pre_and_loads_script():
    html = server._markdown_page(_MERMAID, "t")
    # the fenced block is rehomed onto the class mermaid.js auto-renders
    assert '<pre class="mermaid">' in html
    assert 'class="language-mermaid"' not in html
    # the diagram source survives (entity-escaped; the browser decodes it)
    assert "flowchart TD" in html
    assert "B{Ok?}" in html
    # the renderer is pulled in only here
    assert "mermaid.esm.min.mjs" in html
    assert "mermaid.run(" in html


def test_markdown_without_mermaid_does_not_load_the_script():
    html = server._markdown_page("# plain\n\n```python\nx = 1\n```\n", "t")
    assert "mermaid" not in html
    # an ordinary code fence stays a code block, untouched
    assert 'class="language-python"' in html
