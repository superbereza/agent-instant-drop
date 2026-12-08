"""Unit tests for the magic subdomain-name generator."""

import random

from drop import magic


def test_generate_name_format():
    for _ in range(50):
        n = magic.generate_name(set())
        assert n.endswith("-drop")
        # DNS-safe label
        assert __import__("re").match(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$", n)


def test_generate_name_from_wordlist():
    n = magic.generate_name(set())
    adj = n[:-len("-drop")]
    assert adj in magic.ADJECTIVES


def test_generate_name_avoids_taken():
    # Leave exactly one adjective free; the generator must return it.
    free = magic.ADJECTIVES[0]
    taken = {f"{a}-drop" for a in magic.ADJECTIVES[1:]}
    assert magic.generate_name(taken) == f"{free}-drop"


def test_generate_name_seeded_deterministic():
    random.seed(1234)
    a = magic.generate_name(set())
    random.seed(1234)
    b = magic.generate_name(set())
    assert a == b
