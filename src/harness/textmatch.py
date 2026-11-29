"""Whole-phrase matching shared by the persona loader and the leak check.

Kept in its own module so personas.py and leak.py can both use it without
importing each other.
"""

import re


def _normalize(text: str) -> str:
    # Lowercase, unify curly apostrophes, collapse whitespace: "Q3" == "q3", "can’t" == "can't".
    return " ".join(text.lower().replace("’", "'").split())


def contains_phrase(text: str, phrase: str) -> bool:
    """True if `phrase` appears in `text` as whole words, ignoring case.

    Whole words means "Q3" matches "until Q3." but "freeze" doesn't match "freezer".
    """
    pattern = r"(?<!\w)" + re.escape(_normalize(phrase)) + r"(?!\w)"
    return re.search(pattern, _normalize(text)) is not None
