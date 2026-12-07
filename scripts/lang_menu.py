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

# A language set beside another rather than where it was added: Easy Japanese
# is for the same readers as the Japanese, and was otherwise eleven rows away.
BESIDE = {"ja-easy": "ja"}

# A row's English name where the heading over it already says the rest: under
# "Chinese", zh is the Mandarin. TARGETS keeps "Chinese", which the prompts
# and the job lines use.
MENU_NAME = {"zh": "Mandarin"}


def group_of(code: str) -> str | None:
    return next((g for g, v in GROUPS.items() if code in v["codes"]), None)


def order(codes) -> list:
    """`codes` in menu order. A group stands where its first member stands in
    TARGETS, with its members together in TARGETS' order; a language BESIDE
    another comes straight after it. Any subset works: a build that carries
    only some of a group, or not the language another is set beside, still
    gets the rest in their places."""
    pos = {c: i for i, c in enumerate(TARGETS)}

    def anchor(c):
        g = group_of(c)
        if g:
            return min(pos[m] for m in GROUPS[g]["codes"] if m in pos)
        return pos.get(BESIDE.get(c), pos[c])
    return sorted(codes, key=lambda c: (anchor(c), pos[c]))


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
