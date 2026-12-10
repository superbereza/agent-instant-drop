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
