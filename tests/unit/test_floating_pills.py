"""The injected page bar is two floating oval pills, not a full-width plank:
top-left `← drop`, top-right a bubble holding download + share."""

from drop import server


def test_bar_renders_two_floating_pills():
    bar = server._bar("abc123def456ghij", with_share=True)
    assert "ds-float" in bar                       # wrapper marker
    assert "ds-pill-l" in bar and "ds-pill-r" in bar
    assert "← drop" in bar
    assert 'class="ds-bar"' not in bar             # the old plank is gone


def test_bar_left_pill_only_when_no_share():
    bar = server._bar("abc123def456ghij", with_share=False)
    assert "ds-pill-l" in bar
    assert "ds-pill-r" not in bar


def test_share_asset_styles_pills_and_detects_them():
    s = server._SHARE_ASSET
    # The old plank selector is gone from both CSS and the delete-navigation JS.
    assert ".ds-bar" not in s
    assert ".ds-pill" in s                          # pill CSS present
    assert 'closest(".ds-float")' in s              # delete→home detection updated
