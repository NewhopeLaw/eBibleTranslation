#!/usr/bin/env python3
"""The order and grouping the language menus show.

TARGETS (books.py) is in the order the languages were taken on, and that order
is not only for show: jobs take languages in it, finished.py counts in it, and
build_apk.py compares the languages build_site.py says it carried against
finished.codes() as lists, so a TARGETS put in menu order would stop every APK
build. A reader looking for Cantonese, though, looks for it beside Mandarin,
not after Thai. So the menus are laid out here, from TARGETS, and the pages ask
for their languages in this order; nothing else moves.
"""
from __future__ import annotations

from books import TARGETS

# Languages found under one heading. The heading is written in the language
# itself and in English, as each row is, because a reader looking for it does
# not know what it is called in the language on the screen.
GROUPS = {"Chinese": {"native": "中文", "codes": ("zh", "yue", "nan", "hak")}}

# The menus run roughly from the most speakers to the fewest, so the languages
# most readers want are at the top rather than wherever they happened to be
# taken on. Uyghur is the exception: it is set straight after the Chinese
# group, because its readers are in China and look for it there. A language
# not named here goes at the end, in TARGETS' order, until it is placed.
MENU = ["en",                          # ~1.5 billion, first and second language
        "zh", "yue", "nan", "hak",     # Chinese, ~1.2 billion together
        "ug",                          # beside the Chinese, not by number
        "es",                          # ~560 million
        "id",                          # ~250 million
        "ja", "ja-easy",               # ~125 million; Easy Japanese is for the same readers
        "vi",                          # ~86 million
        "ko",                          # ~81 million
        "tl",                          # ~80 million with second-language speakers
        "th",                          # ~60 million
        "my",                          # ~43 million
        "ms",                          # ~33 million in Malaysia
        "km",                          # ~17 million
        "lo",                          # ~7 million in Laos
        "shn",                         # ~3 million
        "ksw"]                         # ~2 million

# A row's English name where the heading over it already says the rest: under
# "Chinese", zh is the Mandarin. TARGETS keeps "Chinese", which the prompts
# and the job lines use.
MENU_NAME = {"zh": "Mandarin"}


def group_of(code: str) -> str | None:
    return next((g for g, v in GROUPS.items() if code in v["codes"]), None)


def order(codes) -> list:
    """`codes` in menu order: MENU's, then anything MENU does not name in
    TARGETS' order. Any subset works: a build that carries only some
    languages still gets them in their places."""
    pos = {c: i for i, c in enumerate(TARGETS)}
    rank = {c: i for i, c in enumerate(MENU)}
    return sorted(codes, key=lambda c: (rank.get(c, len(MENU)), pos.get(c, len(pos))))


def extra(code: str) -> dict:
    """What a page's TARGETS entry needs to draw the menus: the heading a row
    goes under, and the name it has there, when either differs."""
    out = {}
    if group_of(code):
        out["group"] = group_of(code)
    if code in MENU_NAME:
        out["menu"] = MENU_NAME[code]
    return out


def headings() -> dict:
    """{heading: its name in its own language}, for the page."""
    return {g: v["native"] for g, v in GROUPS.items()}


if __name__ == "__main__":
    print(" ".join(order(TARGETS)))
