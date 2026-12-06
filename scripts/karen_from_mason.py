#!/usr/bin/env python3
"""The Karen Bible as the reader's Karen: Mason's 1853 Sgaw Karen, verse for verse with our text.

    python scripts/karen_from_mason.py            # writes output/ksw/ from sources/ksw-mason/
    python scripts/karen_from_mason.py --check    # says what it would write and what it could not place
    python scripts/karen_from_mason.py --versemap path/to/VerseMap.xml

The Karen this project made for itself - a translation model taught from
Mason's Bible, putting our English into Karen - was checked and is not a
Bible: the name of Jesus is in none of its verses (Jacob stands in for him in
half of them), Paul is Peter, mother and brother and sin are all but absent,
and John 11:35 reads "And Jacob said, O God, let him die". A text like that
cannot be mended a verse at a time by anyone who cannot read it. The teacher
it learned from can be given to the reader instead: Francis Mason's
translation of 1853, in the public domain, digitised by the Myanmar Bible
Society and already here as the SWORD module KswSKMB (sources/ksw-mason/).

What this has to do is put Mason's verses where ours are. His Bible is
numbered as the KJV is; ours follows the Hebrew and the Greek we translate
from. Most chapters agree. Where they do not:

  the Old Testament   openscriptures' VerseMap.xml says which KJV verse each
                      verse of the Hebrew is (sources/morphhb/wlc/VerseMap.xml
                      on the PC, or --versemap). Its handful of "partial"
                      entries are verses whose edges differ, not their
                      numbers, and are placed by hand in PLACED below.
  the Psalm titles    are verse 1 of the Hebrew (verses 1 and 2 of Psalms 51,
                      52, 54 and 60) and no verse at all in Mason, whose
                      module keeps them as headings. The heading is put at
                      verse 1. Where the Hebrew numbers the title in with the
                      first line (Psalm 11), it is put before Mason's verse 1.
                      A title that is two Hebrew verses is one sentence in
                      Karen, in another order, and is not cut by someone who
                      cannot read it: it stands whole at verse 1, verse 2 is
                      left empty, and the chapter's note says so.
  the New Testament   differs in a dozen places, each placed by hand in PLACED:
                      verses our Greek does not have (Acts 8:37 and its like)
                      are left out and named in the chapter's note, and a
                      verse of ours that is the end of one of Mason's takes
                      that sentence from it.

Nothing of Mason's wording is changed. A verse is only ever placed, joined
to its neighbour, or cut at a full stop he wrote. The chapter files are
written as every other language's are, with the engine line saying whose
text it is; TARGETS in scripts/books.py marks Karen as "given", which keeps
scripts/mt_translate.py from writing over it.

This does not make the text checked. It is a real translation by someone who
knew the language, in the spelling of 1853, and what the digitisation got
wrong only a Karen reader can say (scripts/karen_proof.py looks for what a
machine can: verses out of step with ours, markup left behind, stray letters).
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from books import BOOKS, slug                                        # noqa: E402
from karen_corpus import MODULE_DIR, SWORD_NAMES, clean              # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output" / "ksw"
EN_JSON = ROOT / "output" / "en" / "json"
VERSEMAP = ROOT / "sources" / "morphhb" / "wlc" / "VerseMap.xml"
ENGINE = "Francis Mason's Sgaw Karen Bible of 1853 (SWORD module KswSKMB)"

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# OSIS book ids, as VerseMap.xml writes them, are BOOKS' own keys.
NAME = {code: m["name"] for code, m in BOOKS.items()}
ORDER = {m["name"]: m["num"] for m in BOOKS.values()}

# Where a verse of ours is not simply a verse of Mason's. Each entry is
# (book, chapter, verse) -> a list of pieces, joined with a space:
#   (chapter, verse)              that whole verse of Mason's
#   (chapter, verse, a, b)        sentences a..b of it, counted from 0, b
#                                 exclusive, None for "to the end"
PLACED = {
    # "And he arose and departed..." ends the KJV's chapter 20 and begins the Hebrew's 21.
    ("1 Samuel", 20, 42): [(20, 42, 0, -1)],
    ("1 Samuel", 21, 1): [(20, 42, -1, None)],
    # One verse of the KJV's list of David's men is two of the Hebrew's.
    ("1 Chronicles", 12, 4): [(12, 4, 0, 1)],
    ("1 Chronicles", 12, 5): [(12, 4, 1, None)],
    # KJV 22:43 is the Hebrew's 22:43 and 22:44; its first sentence is the
    # first of them. From 22:45 the map carries on a verse behind.
    ("1 Kings", 22, 43): [(22, 43, 0, 1)],
    ("1 Kings", 22, 44): [(22, 43, 1, None)],
    # The Hebrew's last verse of Psalm 13 is the KJV's last two.
    ("Psalms", 13, 6): [(13, 5), (13, 6)],
    # The Hebrew ends chapter 63 with the first line of the KJV's chapter 64.
    ("Isaiah", 63, 19): [(63, 19), (64, 1)],
    # Mason has no 23:13 and numbers this verse 14; ours is 13, with no 14.
    ("Matthew", 23, 13): [(23, 14)],
    ("Acts", 19, 40): [(19, 40), (19, 41)],
    ("2 Corinthians", 13, 12): [(13, 12), (13, 13)],
    ("2 Corinthians", 13, 13): [(13, 14)],
    # One verse in the KJV, two in our Greek: the greeting is the second.
    ("3 John", 1, 14): [(1, 14, 0, 1)],
    ("3 John", 1, 15): [(1, 14, 1, None)],
    # "And he stood on the sand of the sea" closes Mason's 12:17.
    ("Revelation", 12, 17): [(12, 17, 0, -1)],
    ("Revelation", 12, 18): [(12, 17, -1, None)],
}


# A verse of ours that is the opening words of one of Mason's sentences, with
# no full stop of his to cut at. It is left empty rather than cut by guess,
# and the chapter's note says where its words are.
EMPTY = {
    ("Numbers", 25, 19): "v. 19: the Hebrew ends this chapter with the first words of the next (\"And after the "
                         "plague\"). Mason has them in one sentence with what follows, at 26:1.",
}

# What the module carries that is not Mason's verse: a footnote left in its
# USFM dress (\f 22 : 24 ... \f*), and the number that called one. He wrote
# his numbers in Karen figures, so a Western digit inside a verse is the
# digitiser's.
FOOTNOTE = re.compile(r"\s*\\f\b.*?\\f\*")
CALLER = re.compile(r"[0-9]+")


def tidy(text):
    text = CALLER.sub("", FOOTNOTE.sub("", text))
    return re.sub(r"\s+", " ", text).strip()


def read_module():
    """-> ({(book, chapter): {verse: text}}, {psalm: title}) from the SWORD module."""
    from pysword.modules import SwordModules

    mods = SwordModules(str(MODULE_DIR))
    bible = mods.get_bible_from_module(next(iter(mods.parse_modules())))
    verses, titles = {}, {}
    for _testament, books in bible.get_structure().get_books().items():
        for book in books:
            ours = SWORD_NAMES.get(book.name)
            if ours is None:
                continue
            for ch in range(1, book.num_chapters + 1):
                for v in range(1, book.chapter_lengths[ch - 1] + 1):
                    try:
                        text = clean(bible.get(books=[book.name], chapters=[ch], verses=[v], clean=True))
                    except Exception:            # noqa: BLE001 - a verse the module leaves empty
                        text = ""
                    if text:
                        verses.setdefault((ours, ch), {})[v] = tidy(text)
                if ours == "Psalms":
                    raw = bible.get(books=[book.name], chapters=[ch], verses=[1], clean=False)
                    # Only the psalm's own title: Psalm 119's stanza letters are titles too.
                    m = re.search(r'<title\b(?=[^>]*type="psalm")[^>]*>(.*?)</title>', raw, re.S)
                    if m and clean(m.group(1)):
                        titles[ch] = clean(m.group(1))
    return verses, titles


def read_map(path):
    """-> {(book, chapter, verse): [(chapter, verse), ...]} for the whole-verse entries."""
    if not path.exists():
        raise SystemExit(f"{path} is not here. It is openscriptures/morphhb's wlc/VerseMap.xml: "
                         f"clone morphhb into sources/ (README) or pass --versemap.")
    out = {}
    for wlc, kjv, kind in re.findall(r'<verse wlc="([^"]+)" kjv="([^"]+)" type="(\w+)"', path.read_text(encoding="utf-8")):
        if kind != "full":
            continue                                   # edges, not numbers: see PLACED
        b, c, v = wlc.split(".")
        kb, kc, kv = kjv.split(".")
        if b not in NAME or kb != b:
            continue
        out.setdefault((NAME[b], int(c), int(v)), []).append((int(kc), int(kv)))
    return out


def sentences(text):
    """Mason's own sentences: he ends each with a full stop, and clean() put a space after it."""
    return [s for s in re.split(r"(?<=\.) ", text) if s]


def ours():
    """{(book, chapter): [verse numbers]} - the numbering every language here is held to."""
    out = {}
    for f in EN_JSON.glob("*.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        out[(d["book"], int(d["chapter"]))] = sorted(int(n) for n in d["verses"])
    return out


def place(mason, titles, vmap, numbering):
    """-> ({(book, chapter): ({verse: text}, [notes])}, [what could not be placed])."""
    out, trouble, used = {}, [], set()
    psalm_offset = {}
    for (book, ch), nums in numbering.items():
        if book != "Psalms":
            continue
        psalm_offset[ch] = len(nums) - len(mason.get((book, ch), {}))
        # Psalm 13 has a title verse and still as many verses as the KJV's,
        # because the Hebrew's last verse is the KJV's last two. The count
        # does not show the title there; the map does.
        if psalm_offset[ch] == 0:
            first = min((v for v in nums if (ch, 1) in vmap.get((book, ch, v), [])), default=1)
            psalm_offset[ch] = first - 1
    for (book, ch), nums in sorted(numbering.items(), key=lambda k: (ORDER[k[0][0]], k[0][1])):
        verses, notes = {}, []
        for v in nums:
            key = (book, ch, v)
            if key in EMPTY:
                verses[v] = ""
                notes.append(EMPTY[key])
                continue
            if key in PLACED:
                parts = []
                for piece in PLACED[key]:
                    whole = mason.get((book, piece[0]), {}).get(piece[1], "")
                    used.add((book, piece[0], piece[1]))
                    if len(piece) == 4:
                        whole = " ".join(sentences(whole)[piece[2]:piece[3]])
                    parts.append(whole)
                text = " ".join(p for p in parts if p)
            elif book == "Psalms" and v <= psalm_offset.get(ch, 0):
                # The title is this verse, or these two.
                text = titles.get(ch, "") if v == 1 else ""
                if v == 2:
                    notes.append("v. 2: the Hebrew numbers this psalm's title as verses 1 and 2. "
                                 "Mason gives it as one sentence, which stands whole at verse 1.")
            elif key in vmap:
                refs = list(dict.fromkeys(vmap[key]))
                text = " ".join(mason.get((book, c), {}).get(n, "") for c, n in refs).strip()
                used.update((book, c, n) for c, n in refs)
            else:
                text = mason.get((book, ch), {}).get(v, "")
                used.add(key)
                if book == "Psalms" and v == 1 and psalm_offset.get(ch, 0) == 0 and titles.get(ch):
                    text = titles[ch] + " " + text     # the Hebrew counts the title into its first verse
            if not text and not (book == "Psalms" and v == 2 and psalm_offset.get(ch, 0) == 2):
                trouble.append(f"{book} {ch}:{v} has no Karen")
            verses[v] = text
        out[(book, ch)] = (verses, notes)
    # What Mason has and our text has no verse for: said in the chapter's note,
    # because a Karen reader who knows the verse will look for it.
    for (book, ch), chapter in mason.items():
        gone = sorted(v for v in chapter if (book, ch, v) not in used)
        if not gone:
            continue
        home = out.get((book, ch))
        if home is None:
            trouble.append(f"{book} {ch}: {len(gone)} verses of Mason's with no chapter of ours to go to")
            continue
        home[1].append("Not in the text this reader translates from, and so left out here: "
                       + ", ".join(f"v. {v} of Mason's numbering" for v in gone) + ".")
    return out, trouble


def render_md(name, ch, verses, notes):
    sup = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
    body = " ".join(f"{str(n).translate(sup)} {t}".rstrip() for n, t in sorted(verses.items()))
    return f"# {name} {ch}\n\n{body}\n" + (f"\n{notes}\n" if notes else "")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="place every verse and report, but write nothing")
    ap.add_argument("--versemap", type=Path, default=VERSEMAP, help="openscriptures/morphhb's wlc/VerseMap.xml")
    a = ap.parse_args()
    mason, titles = read_module()
    placed, trouble = place(mason, titles, read_map(a.versemap), ours())
    total = sum(len(v) for v, _ in placed.values())
    empty = sum(1 for v, _ in placed.values() for t in v.values() if not t)
    noted = sum(1 for _, n in placed.values() if n)
    print(f"{total} verses in {len(placed)} chapters placed from {sum(len(c) for c in mason.values())} of Mason's; "
          f"{len(titles)} psalm titles; {empty} left empty; {noted} chapters carry a note")
    for line in trouble:
        print("  could not place:", line)
    if a.check:
        return
    if trouble:
        raise SystemExit("nothing written: every verse of ours must have its Karen first")
    (OUT / "json").mkdir(parents=True, exist_ok=True)
    for (book, ch), (verses, notes) in placed.items():
        name = slug(book)
        note = ("On the verse numbers\n" + "\n".join(f"- {n}" for n in notes)) if notes else ""
        (OUT / name).mkdir(parents=True, exist_ok=True)
        (OUT / name / f"{name}_{ch:02d}.md").write_text(render_md(book, ch, verses, note), encoding="utf-8")
        (OUT / "json" / f"{name}_{ch:02d}.json").write_text(json.dumps(
            {"book": book, "chapter": ch, "lang": "ksw",
             "verses": {str(k): v for k, v in sorted(verses.items())},
             "notes": note, "raw": "", "engine": ENGINE},
            ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"written to {OUT}")


if __name__ == "__main__":
    main()
