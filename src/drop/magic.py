"""Magic subdomain-name generator for `drop tunnel claim`.

Produces memorable ``<adjective>-drop`` labels (e.g. ``fabulous-drop``) for a
machine's stable external domain ``<label>.<zone>``.
"""

import random

# Lowercase, DNS-safe adjectives. Keep them a-z only (no spaces/accents) so
# "<adj>-drop" is always a valid DNS label.
ADJECTIVES = [
    "fabulous", "amazing", "magical", "radiant", "dazzling", "wondrous",
    "splendid", "majestic", "glorious", "mystical", "enchanted", "stellar",
    "cosmic", "luminous", "sparkling", "whimsical", "celestial", "ethereal",
    "sublime", "vivid", "brilliant", "shimmering", "legendary", "mythic",
    "arcane", "prismatic", "astral", "lustrous", "gilded", "serene",
    "jubilant", "halcyon", "verdant", "golden", "crimson", "azure",
    "velvet", "lunar", "solar", "nebular",
]

SUFFIX = "-drop"


def generate_name(taken) -> str:
    """Return a random ``<adjective>-drop`` label not present in ``taken``.

    ``taken`` is a set of full labels (e.g. ``{"amazing-drop"}``) already in use.
    Raises RuntimeError if every adjective is taken (caller should pass --name).
    """
    pool = [a for a in ADJECTIVES if f"{a}{SUFFIX}" not in taken]
    if not pool:
        raise RuntimeError("no free magic names left — pass --name <label>")
    return random.choice(pool) + SUFFIX
