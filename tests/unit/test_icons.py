"""All drop glyphs are drawn SVG line icons (like the existing share/download
icons), not emoji — consistent rendering across platforms/fonts."""

from drop import server


def test_icon_svgs_defined():
    for name in ("_TRASH_SVG", "_KEY_SVG", "_LOCK_SVG", "_GLOBE_SVG", "_DOTS_SVG"):
        svg = getattr(server, name, None)
        assert isinstance(svg, str) and "<svg" in svg, name
        # single-quoted attrs so the markup is safe inside JS double-quoted strings
        assert '"' not in svg, f"{name} must use single-quoted attributes"


def test_login_form_uses_drawn_key_not_emoji():
    form = server._login_form()
    assert "🔑" not in form
    assert "<svg" in form


def test_share_asset_chips_use_drawn_icons_not_emoji():
    s = server._SHARE_ASSET
    for emoji in ("🔒", "🔑", "🌐"):
        assert emoji not in s, emoji
    assert "<svg" in s
