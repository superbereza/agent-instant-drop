"""Dashboard card/row controls: a drawn trash (delete, with confirm) directly on
the card, and a three-dots overflow that opens the Share menu (which now carries
Download). The old direct download/share icons are gone from the card."""

import pytest

from drop import storage, server


@pytest.fixture
def client(drop_home):
    server.app.config["TESTING"] = True
    return server.app.test_client()


def _static(tmp_path, pid, **kw):
    s = tmp_path / f"{pid}.html"
    s.write_text("<h1>x</h1>")
    storage.add_page(storage.Page(page_id=pid, source=s, type="static", **kw))


def test_preview_card_has_trash_and_dots(client, drop_home, tmp_path):
    (drop_home / "gallery.on").touch()
    _static(tmp_path, "stat")
    body = client.get("/?view=preview").get_data(as_text=True)
    assert "<iframe" in body                         # really the preview grid
    assert 'data-trash="stat"' in body               # trash on the card
    assert 'data-menu="card"' in body                # dots open the menu in card mode
    assert "ds-dots" in body
    # download/share are no longer direct server-rendered icons on the card
    assert 'class="ds-download" href="/_download/stat"' not in body


def test_list_row_has_trash_and_dots(client, drop_home, tmp_path):
    _static(tmp_path, "stat")
    body = client.get("/?view=list").get_data(as_text=True)
    assert 'data-trash="stat"' in body
    assert 'data-menu="card"' in body
    assert 'class="ds-download" href="/_download/stat"' not in body


def test_share_info_reports_downloadable(client, drop_home, tmp_path):
    _static(tmp_path, "stat")
    info = client.get("/_share/stat").get_json()
    assert info["downloadable"] is True


def test_share_asset_supports_card_mode_and_trash(client, drop_home, tmp_path):
    s = server._SHARE_ASSET
    assert "data-trash" in s                          # card-trash click handler
    assert "data-menu" in s                           # menu mode read from trigger
    assert "downloadable" in s                         # Download row gated on it
