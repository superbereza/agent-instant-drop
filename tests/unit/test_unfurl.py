"""Unit tests for drop.unfurl — crawler UA matching + the unique-UA tally."""

import json
import threading

import pytest

from drop import unfurl

CHROME = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


@pytest.mark.parametrize("ua", [
    "TelegramBot (like TwitterBot)",
    "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
    "Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)",
    "Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)",
    "WhatsApp/2.23.20.0",
])
def test_is_crawler_matches_known_bots(ua):
    assert unfurl.is_crawler(ua) is True


@pytest.mark.parametrize("ua", [CHROME, "", None, "curl/8.0"])
def test_is_crawler_rejects_humans_and_empty(ua):
    assert unfurl.is_crawler(ua) is False


def test_record_ua_counts_and_flags(drop_home):
    unfurl.record_ua("TelegramBot", True)
    unfurl.record_ua("TelegramBot", True)
    unfurl.record_ua(CHROME, False)
    t = unfurl.load_tally()
    assert t["TelegramBot"]["count"] == 2
    assert t["TelegramBot"]["crawler"] is True
    assert t[CHROME]["count"] == 1 and t[CHROME]["crawler"] is False
    assert t["TelegramBot"]["first_seen"] <= t["TelegramBot"]["last_seen"]
    assert unfurl.tally_path() == drop_home / "unfurl_ua.json"


def test_record_ua_missing_ua_bucketed(drop_home):
    unfurl.record_ua(None, False)
    unfurl.record_ua("", False)
    assert unfurl.load_tally()["(none)"]["count"] == 2


def test_record_ua_truncates_long_ua(drop_home):
    unfurl.record_ua("x" * 600, False)
    (key,) = unfurl.load_tally().keys()
    assert len(key) == unfurl.MAX_UA_LEN == 512


def test_record_ua_cap_stops_new_keys(drop_home, monkeypatch):
    monkeypatch.setattr(unfurl, "MAX_KEYS", 2)
    unfurl.record_ua("a", False)
    unfurl.record_ua("b", False)
    unfurl.record_ua("c", False)      # over the cap: not added
    unfurl.record_ua("a", False)      # existing key: still counted
    t = unfurl.load_tally()
    assert set(t) == {"a", "b"}
    assert t["a"]["count"] == 2


def test_record_ua_concurrent_threads_exact_count(drop_home):
    def work(i):
        for _ in range(50):
            unfurl.record_ua(f"bot-{i % 4}", True)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(16)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    unfurl.flush()
    data = json.loads(unfurl.tally_path().read_text())   # parses: not corrupt
    assert sum(v["count"] for v in data.values()) == 800
    assert not list(drop_home.glob("*.tmp"))              # no temp leftovers


def test_corrupt_tally_treated_as_empty(drop_home):
    unfurl.tally_path().write_text("{not json")
    assert unfurl.load_tally() == {}
    unfurl.record_ua("TelegramBot", True)
    assert unfurl.load_tally()["TelegramBot"]["count"] == 1


def test_reset_tally(drop_home):
    unfurl.record_ua("TelegramBot", True)
    unfurl.reset_tally()
    assert unfurl.load_tally() == {}
    unfurl.reset_tally()               # idempotent with no file


# ---- final-review fixes ----

def test_pinterest_inapp_browser_is_not_a_crawler():
    human = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Mobile/15E148 [Pinterest/iOS]")
    assert unfurl.is_crawler(human) is False
    assert unfurl.is_crawler("Pinterest/0.2 (+https://www.pinterest.com/bot.html)") is True
    assert unfurl.is_crawler("Mozilla/5.0 (compatible; Pinterestbot/1.0)") is True


def test_record_ua_debounces_disk_writes(drop_home, monkeypatch):
    writes = []
    real = unfurl._write_atomic
    monkeypatch.setattr(unfurl, "_write_atomic", lambda p, d: (writes.append(1), real(p, d)))
    monkeypatch.setattr(unfurl, "FLUSH_INTERVAL", 3600)
    unfurl.flush()                      # start a fresh debounce window
    writes.clear()
    for _ in range(100):
        unfurl.record_ua("TelegramBot", True)
    assert len(writes) == 0             # nothing on the request path within the window
    assert unfurl.load_tally()["TelegramBot"]["count"] == 100   # in-process view merged
    unfurl.flush()
    assert len(writes) == 1
    import json
    assert json.loads(unfurl.tally_path().read_text())["TelegramBot"]["count"] == 100


def test_reset_is_not_undone_by_a_later_flush(drop_home, monkeypatch):
    monkeypatch.setattr(unfurl, "FLUSH_INTERVAL", 3600)
    unfurl.record_ua("old-agent", False)
    unfurl.flush()
    unfurl.tally_path().unlink()        # `drop unfurl --reset` from another process
    unfurl.record_ua("new-agent", False)
    unfurl.flush()
    assert set(unfurl.load_tally()) == {"new-agent"}


def test_crawler_keys_have_reserved_budget_past_cap(drop_home, monkeypatch):
    monkeypatch.setattr(unfurl, "MAX_KEYS", 2)
    unfurl.record_ua("junk-1", False)
    unfurl.record_ua("junk-2", False)
    unfurl.record_ua("junk-3", False)           # dropped: cap reached
    unfurl.record_ua("NewBot TelegramBot", True)  # crawler: still accepted
    assert set(unfurl.load_tally()) == {"junk-1", "junk-2", "NewBot TelegramBot"}


def test_load_tally_drops_malformed_entries(drop_home):
    unfurl.tally_path().write_text('{"ok": {"count": 1, "crawler": false}, "bad": 5}')
    assert set(unfurl.load_tally()) == {"ok"}


# --- Follow-ups from the v2.22.0 review (shipped as v2.22.1) ---

@pytest.mark.parametrize("ua", [
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
    "Mozilla/5.0 (compatible; Applebot/0.1; +http://www.apple.com/go/applebot)",
])
def test_is_crawler_rejects_search_indexers(ua):
    # Search indexers must get the real page (indexable content), NOT the tiny
    # og stub — the og card is for chat/social link-preview crawlers only.
    assert unfurl.is_crawler(ua) is False


def test_load_tally_coerces_corrupt_count(drop_home):
    # A hand-edited/corrupted tally (non-numeric count) must not crash the
    # `drop unfurl` consumer: load_tally coerces count to int at the source.
    path = unfurl.tally_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "Weirdbot": {"count": "x", "crawler": True,
                     "first_seen": "t", "last_seen": "t"},
        "Goodbot": {"count": 3, "crawler": True,
                    "first_seen": "t", "last_seen": "t"},
    }), encoding="utf-8")
    data = unfurl.load_tally()
    assert isinstance(data["Weirdbot"]["count"], int)
    assert data["Weirdbot"]["count"] == 0       # unparseable → 0
    assert data["Goodbot"]["count"] == 3         # good value preserved
    # The CLI sort key / print path must not raise on this tally.
    sorted(data.items(), key=lambda kv: (-int(kv[1].get("count", 0)), kv[0]))


def test_flush_does_not_hold_lock_during_disk_write(drop_home, monkeypatch):
    # The disk write (read + serialize + os.replace of the whole file) must NOT
    # happen while holding _lock, or every concurrent request to a public page
    # blocks behind it. Spy: if _lock is free during the write, I/O is off-lock.
    import time
    monkeypatch.setattr(unfurl, "_last_flush", time.monotonic())  # no auto-flush
    unfurl.record_ua("TelegramBot", True)  # leaves a pending count for flush()
    seen = {}
    orig = unfurl._write_atomic

    def spy(path, data):
        got = unfurl._lock.acquire(blocking=False)
        seen["lock_free"] = got
        if got:
            unfurl._lock.release()
        return orig(path, data)

    monkeypatch.setattr(unfurl, "_write_atomic", spy)
    unfurl.flush()
    assert seen.get("lock_free") is True


# --- Security hardening #16: UA sanitization (terminal-injection safe) ---

def test_sanitize_ua_strips_control_and_ansi():
    hostile = "Mozilla/5.0\x1b[31mRED\x1b[0m\x00\x07\twith controls"
    clean = unfurl.sanitize_ua(hostile)
    assert "\x1b" not in clean and "\x00" not in clean and "\x07" not in clean
    assert "\t" not in clean
    assert clean == "Mozilla/5.0[31mRED[0mwith controls"


def test_sanitize_ua_keeps_printable_and_spaces():
    ua = "Mozilla/5.0 (X11; Linux) Gecko/20100101"
    assert unfurl.sanitize_ua(ua) == ua


def test_record_ua_stores_sanitized_key(drop_home):
    unfurl.record_ua("evil\x1b[2JUA", True)
    stored = set(unfurl.load_tally().keys())
    assert all("\x1b" not in k for k in stored)
    assert "evil[2JUA" in stored
