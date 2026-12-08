#!/usr/bin/env python3
"""Where each of our verses sits in the King James numbering.

    python scripts/versify.py           # write sources/versification/kjv.json
    python scripts/versify.py --check   # and compare it with Mason's numbering rules

Everything this project stores is numbered as its source is: the Hebrew
(Leningrad) in the Old Testament, the Greek (SBLGNT) in the New. That is the
numbering translate.py asks for, finished.py counts, the recordings are cut
to and the study layers and search are keyed by, and it stays. But a reader
holding a printed Bible looks for Joel 2:28, Malachi 4 and Psalm 51:1, and
in Hebrew those are Joel 3:1, Malachi 3:19-24 and Psalm 51:3. So the reader
shows the King James numbers - the ones the NIV and nearly every printed
Bible share - and this map is how it finds them.

The map is read off STEPBible's Translators Amalgamated texts. Every Hebrew
word in TAHOT carries its English reference with the Hebrew one beside it
when they differ (Mal.4.1(3.19)), a Psalm title as verse 0 (Psa.51.0(51.1)),
so each of our verses goes where most of its words go. Where a verse's words
spill into an English verse nothing else covers (Hebrew Psalm 13:6 is KJV
5-6, Nehemiah 7:67 holds 67-68), the label says so; where two of ours share
one English verse (Numbers 25:19 is the start of KJV 26:1) they are 1a and
1b. In the New Testament the Greek and the King James part only where the
critical text joins verses: Acts 19:40 holds KJV 40-41, 2 Corinthians 13:12
holds 12-13. Verses the critical text leaves out (Matthew 17:21 and the
rest) are numbers skipped, as in the NIV. Where the NIV keeps the critical
order against the King James - Philippians 1:16-17, 3 John 15, Revelation
12:18 - we keep it too.

The output lists only the English chapters that are not simply our chapter
of the same number: {book: {kc: [[c, v, label], ...]}}, the verses of ours
that make up King James chapter kc, in order. A chapter of ours the King
James does not have (Joel 4) is an empty list. A label "title" is a Psalm
title, shown above verse 1 rather than numbered.
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from books import BOOKS                                                # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TA = ROOT / "sources" / "STEPBible-Data" / "Translators Amalgamated OT+NT"
OUT = ROOT / "sources" / "versification" / "kjv.json"
FILES = ["TAHOT Gen-Deu", "TAHOT Jos-Est", "TAHOT Job-Sng", "TAHOT Isa-Mal", "TAGNT Mat-Jhn", "TAGNT Act-Rev"]
REF = re.compile(r"^([1-3]?[A-Za-z]+)\.(\d+)\.(\d+)(?:\((\d+)\.(\d+)\))?(?:\[(\d+)\.(\d+)\])?#\d+=(\S*)")
# The Greek and the King James part here; TAGNT marks only some of them, and
# also marks word-order shifts across a verse end that are not renumberings.
NT = {
    ("Acts", 19, 40): (19, 40, "40–41"),
    ("2 Corinthians", 13, 12): (13, 12, "12–13"),
    ("2 Corinthians", 13, 13): (13, 14, "14"),
}


def source_verses():
    """{book: [(c, v), ...]} in order, from sources/normalized."""
    out = {}
    for meta in sorted(BOOKS.values(), key=lambda m: m["num"]):
        p = next((ROOT / "sources" / "normalized").glob(f"{meta['num']:02d}_*.json"))
        chs = json.loads(p.read_text(encoding="utf-8"))["chapters"]
        out[meta["name"]] = [(int(c), int(x["v"])) for c in sorted(chs, key=int) for x in chs[c]]
    return out


def tahot():
    """{book: {(c, v): Counter((kc, kv) -> words)}} for the Old Testament."""
    names = [m["name"] for m in sorted(BOOKS.values(), key=lambda m: m["num"]) if m["testament"] == "OT"]
    order, words = [], defaultdict(lambda: defaultdict(Counter))
    for f in FILES[:4]:
        path = next(TA.glob(f + " *.txt"))
        for line in path.read_text(encoding="utf-8").splitlines():
            r = REF.match(line)
            if not r:
                continue
            code, ec, ev, hc, hv, _, _, typ = r.groups()
            if not typ or typ[0] not in "LQ":          # as build_morph.py: the Leningrad text only
                continue
            if code not in order:
                order.append(code)
            words[code][(int(hc or ec), int(hv or ev))][(int(ec), int(ev))] += 1
    return {names[i]: words[code] for i, code in enumerate(order)}


def build():
    src = source_verses()
    heb = tahot()
    out = {}
    for book, verses in src.items():
        prim = {}
        if book in heb:
            for cv in verses:
                cnt = heb[book].get(cv)
                if not cnt:
                    prim[cv] = (cv, [])
                    continue
                # where most of its words go; its own number wins a tie, a title only if nothing else
                best = max(cnt, key=lambda e: (cnt[e], e == cv, e[1] != 0))
                # Outside the Psalms a verse that keeps any of its own number keeps
                # it: 1 Kings 18:34 starts with a clause the KJV ends 33 with, and
                # is still 34 in every English Bible.
                if book != "Psalms" and cv in cnt:
                    best = cv
                if any(e[1] == 0 for e in cnt) and any(e[1] == 1 for e in cnt) and best[1] == 0 and cnt[best] < 3:
                    best = next(e for e in cnt if e[1] == 1)
                prim[cv] = (best, [e for e in cnt if e != best])
            taken = Counter(p for p, _ in prim.values())
            covered = set(taken)
            labels = {}
            for cv, (p, rest) in prim.items():
                extra = sorted(e for e in rest if e not in covered and e[1] != 0 and e[0] == p[0])
                if p[1] == 0:
                    labels[cv] = "title"
                elif extra:
                    lo, hi = min([p] + extra), max([p] + extra)
                    labels[cv] = f"{lo[1]}–{hi[1]}"
                else:
                    labels[cv] = str(p[1])
            for p, n in taken.items():                  # two of ours in one English verse
                if n > 1 and p[1] != 0:
                    for i, cv in enumerate(sorted(c for c in prim if prim[c][0] == p)):
                        labels[cv] = f"{p[1]}{'abcdef'[i]}"
            place = {cv: (prim[cv][0], labels[cv]) for cv in verses}
        else:
            place = {cv: (NT.get((book, *cv), (*cv, str(cv[1])))[:2], NT.get((book, *cv), (0, 0, str(cv[1])))[2])
                     for cv in verses}
        if all(p == cv and lab == str(cv[1]) for cv, (p, lab) in place.items()):
            continue
        chapters = defaultdict(list)
        for i, cv in enumerate(verses):
            (kc, kv), lab = place[cv]
            chapters[kc].append((kv, i, [cv[0], cv[1], lab]))
        own = defaultdict(list)
        for c, v in verses:
            own[c].append([c, v, str(v)])
        # only the English chapters that are not simply our chapter of that number
        diff = {}
        for kc in sorted(set(chapters) | set(own)):
            units = [u for _, _, u in sorted(chapters.get(kc, []), key=lambda t: (t[0], t[1]))]
            if units != own.get(kc):
                diff[str(kc)] = units
        out[book] = diff
    return out


def check(vmap):
    """Set the map beside mason_karen.py's rules, which were read against
    Mason's King James-numbered Karen verse by verse."""
    import mason_karen as M
    bad = 0
    for book, verses in source_verses().items():
        if book == "Psalms" or BOOKS[next(k for k, m in BOOKS.items() if m["name"] == book)]["testament"] == "NT":
            continue
        for c, v in verses:
            mc, mv = c, v
            for b, rc, v1, v2, kc, kv in M.RULES:
                if b == book and rc == c and v1 <= v <= v2:
                    mc, mv = kc, kv + (v - v1)
            kc, kv, lab = to_kjv(book, c, v)
            if (kc, kv) != (mc, mv) and not any(b == book and (c, v) in (f, s) for b, _, f, s, _ in M.CUT):
                bad += 1
                print(f"  {book} {c}:{v}: map says {kc}:{lab}, Mason's rules {mc}:{mv}")
    print(f"{bad} verses where the map and Mason's rules disagree")
    for book, chs in vmap.items():
        moved = sum(1 for kc, us in chs.items() for c, v, lab in us if (c, v) != (int(kc), _num(lab)))
        print(f"  {book}: {moved} verses under another number, English chapters redrawn: {', '.join(chs)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    vmap = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(vmap, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(vmap)} books differ from the King James numbering -> {OUT.relative_to(ROOT)}")
    if a.check:
        check(vmap)


_MAP = None


def _num(label):
    return int(re.match(r"\d+", label).group()) if label[0].isdigit() else 0


def _load():
    global _MAP
    if _MAP is None:
        chs = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else build()
        _MAP = {b: {f"{c}:{v}": (int(kc), _num(lab), lab) for kc, us in e.items() for c, v, lab in us}
                for b, e in chs.items()}
        _MAP["_chapters"] = chs
    return _MAP


def to_kjv(book, c, v):
    """Our (c, v) -> (King James chapter, verse, label)."""
    return _load().get(book, {}).get(f"{c}:{v}", (c, v, str(v)))


def from_kjv(book, kc, kv):
    """A King James reference -> our (c, v). A verse inside a range or a split
    finds the verse of ours that holds it."""
    for c, v, lab in _load()["_chapters"].get(book, {}).get(str(kc), []):
        nums = [int(n) for n in re.findall(r"\d+", lab)] or [0]
        if nums[0] <= kv <= nums[-1]:
            return c, v
    return kc, kv


if __name__ == "__main__":
    main()
