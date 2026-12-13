#!/usr/bin/env python3
"""Set Mason's 1853 Karen Bible to our verse numbers and write it as output/ksw.

    python scripts/mason_karen.py            # every chapter
    python scripts/mason_karen.py --dry      # say what would be written, write nothing

The Karen this project had was MADLAD-400 taught on Mason's Bible and then
asked for our English. Twenty Claude reviewers read it against Mason on
2026-12-06: two verses in three were wrong - Solomon called Saul through
1 Kings, the Philistines "Pharaoh's people", negatives dropped - and the
corrections they offered were, nineteen times in twenty, Mason's own verse.
So Mason's text is the Karen now, and the reader says whose it is.

Mason numbers verses as the King James does; our numbering is the source's,
Hebrew in the Old Testament. Most verses carry the same number. RULES below
are the places they part - the standard Hebrew/English differences, every one
of which an alignment of the two Karen texts by shared letters also found -
and the Psalm titles, which Mason keeps as a heading before verse 1 and Hebrew
counts as verse 1 (or 1 and 2). A few verses one side divides and the other
does not are joined (MERGE) or cut at a clause (CUT, by hand, because cutting
Karen by length put a beast's horns in the wrong verse of Revelation).

Our English had numbering slips of its own (its Exodus 8:1-4 repeated 7:26-29
until 2026-12-06), and the Karen follows the source, not such slips. These
rules are also the check scripts/versify.py's King James map is held to. A chapter with a verse left
empty is not written: the reader must never get a hollow chapter from here.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import translate as T                                   # noqa: E402
import versify                                          # noqa: E402
from books import BOOKS, slug                           # noqa: E402
from karen_corpus import MODULE_DIR, SWORD_NAMES, clean  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ENGINE = "Mason's Karen Bible, 1853 (SWORD module KswSKMB), set to our verse numbers"

# (book, our chapter, first verse, last verse, Mason chapter, Mason first verse)
RULES = [
    ("Genesis", 32, 1, 1, 31, 55), ("Genesis", 32, 2, 33, 32, 1),
    ("Exodus", 7, 26, 29, 8, 1), ("Exodus", 8, 1, 28, 8, 5),
    ("Exodus", 21, 37, 37, 22, 1), ("Exodus", 22, 1, 30, 22, 2),
    ("Leviticus", 5, 20, 26, 6, 1), ("Leviticus", 6, 1, 23, 6, 8),
    ("Numbers", 17, 1, 15, 16, 36), ("Numbers", 17, 16, 28, 17, 1),
    ("Numbers", 30, 1, 1, 29, 40), ("Numbers", 30, 2, 17, 30, 1),
    ("Deuteronomy", 13, 1, 1, 12, 32), ("Deuteronomy", 13, 2, 19, 13, 1),
    ("Deuteronomy", 23, 1, 1, 22, 30), ("Deuteronomy", 23, 2, 26, 23, 1),
    ("Deuteronomy", 28, 69, 69, 29, 1), ("Deuteronomy", 29, 1, 28, 29, 2),
    ("1 Samuel", 21, 2, 16, 21, 1),
    ("1 Samuel", 24, 1, 1, 23, 29), ("1 Samuel", 24, 2, 23, 24, 1),
    ("2 Samuel", 19, 1, 1, 18, 33), ("2 Samuel", 19, 2, 44, 19, 1),
    ("1 Kings", 5, 1, 14, 4, 21), ("1 Kings", 5, 15, 32, 5, 1),
    ("1 Kings", 22, 45, 54, 22, 44),
    ("2 Kings", 12, 1, 1, 11, 21), ("2 Kings", 12, 2, 22, 12, 1),
    ("1 Chronicles", 5, 27, 41, 6, 1), ("1 Chronicles", 6, 1, 66, 6, 16),
    ("1 Chronicles", 12, 6, 41, 12, 5),
    ("2 Chronicles", 1, 18, 18, 2, 1), ("2 Chronicles", 2, 1, 17, 2, 2),
    ("2 Chronicles", 13, 23, 23, 14, 1), ("2 Chronicles", 14, 1, 14, 14, 2),
    ("Nehemiah", 3, 33, 38, 4, 1), ("Nehemiah", 4, 1, 17, 4, 7),
    ("Nehemiah", 7, 68, 72, 7, 69),
    ("Nehemiah", 10, 1, 1, 9, 38), ("Nehemiah", 10, 2, 40, 10, 1),
    ("Job", 40, 25, 32, 41, 1), ("Job", 41, 1, 26, 41, 9),
    ("Ecclesiastes", 4, 17, 17, 5, 1), ("Ecclesiastes", 5, 1, 19, 5, 2),
    ("Song of Songs", 7, 1, 1, 6, 13), ("Song of Songs", 7, 2, 14, 7, 1),
    ("Isaiah", 8, 23, 23, 9, 1), ("Isaiah", 9, 1, 20, 9, 2),
    ("Isaiah", 64, 1, 11, 64, 2),
    ("Jeremiah", 8, 23, 23, 9, 1), ("Jeremiah", 9, 1, 25, 9, 2),
    ("Ezekiel", 21, 1, 5, 20, 45), ("Ezekiel", 21, 6, 37, 21, 1),
    ("Daniel", 3, 31, 33, 4, 1), ("Daniel", 4, 1, 34, 4, 4),
    ("Daniel", 6, 1, 1, 5, 31), ("Daniel", 6, 2, 29, 6, 1),
    ("Hosea", 2, 1, 2, 1, 10), ("Hosea", 2, 3, 25, 2, 1),
    ("Hosea", 12, 1, 1, 11, 12), ("Hosea", 12, 2, 15, 12, 1),
    ("Hosea", 14, 1, 1, 13, 16), ("Hosea", 14, 2, 10, 14, 1),
    ("Joel", 3, 1, 5, 2, 28), ("Joel", 4, 1, 21, 3, 1),
    ("Jonah", 2, 1, 1, 1, 17), ("Jonah", 2, 2, 11, 2, 1),
    ("Micah", 4, 14, 14, 5, 1), ("Micah", 5, 1, 14, 5, 2),
    ("Nahum", 2, 1, 1, 1, 15), ("Nahum", 2, 2, 14, 2, 1),
    ("Zechariah", 2, 1, 4, 1, 18), ("Zechariah", 2, 5, 17, 2, 1),
    ("Malachi", 3, 19, 24, 4, 1),
    ("2 Corinthians", 13, 13, 13, 13, 14),
    # The module numbers the two woes of Matthew 23 the other way round and
    # leaves 23:13 empty; the woe of the shut kingdom, our 23:13, is its 23:14.
    ("Matthew", 23, 13, 13, 23, 14),
]
# Our verse takes these Mason verses together: Mason has a verse our text puts inside its neighbour.
MERGE = {
    ("Nehemiah", 7, 67): [(7, 67), (7, 68)],
    ("Isaiah", 63, 19): [(63, 19), (64, 1)],
    ("Acts", 19, 40): [(19, 40), (19, 41)],
    ("2 Corinthians", 13, 12): [(13, 12), (13, 13)],
}
# Two of ours share one of Mason's, cut where its text turns: (book, Mason verse, our first,
# our second, the words our second verse begins with, or None to cut at the last sentence).
CUT = [
    ("Numbers", (26, 1), (25, 19), (26, 1), "ဒီးပှၤလုၢ်တၢ်အဒိၣ်"),
    ("1 Samuel", (20, 42), (20, 42), (21, 1), "ဒီးစီၤဒၤဝံးဂဲၤဆၢထၢၣ်"),
    ("1 Kings", (22, 43), (22, 43), (22, 44), "ဘၣ်ဆၣ်"),
    ("1 Chronicles", (12, 4), (12, 4), (12, 5), "ဒီးစီၤယံးရမံယၤ"),
    ("3 John", (1, 14), (1, 14), (1, 15), "မ်တၢ်မုာ်တၢ်ခုၣ်"),
    # Mason ends 12:17 with the dragon standing on the sand, which is our 12:18;
    # his 13:1, the beast, stays whole as ours.
    ("Revelation", (12, 17), (12, 17), (12, 18), None),
]


def read_mason():
    """{book: {"c:v" | "c:title": text}}, the Psalm titles taken from their markup."""
    from pysword.modules import SwordModules
    mods = SwordModules(str(MODULE_DIR))
    found = mods.parse_modules()
    bible = mods.get_bible_from_module(next(iter(found)))
    out = {}
    for books in bible.get_structure().get_books().values():
        for book in books:
            ours = SWORD_NAMES.get(book.name)
            if not ours:
                continue
            seq = out.setdefault(ours, {})
            for ch in range(1, book.num_chapters + 1):
                for v in range(1, book.chapter_lengths[ch - 1] + 1):
                    try:
                        raw = bible.get(books=[book.name], chapters=[ch], verses=[v], clean=False) or ""
                    except Exception:                    # noqa: BLE001 - a verse the module leaves empty
                        raw = ""
                    raw = re.sub(r"<note.*?</note>", "", raw, flags=re.S)
                    if ours == "Psalms":
                        # A Psalm's title is set apart, to go where Hebrew numbers it;
                        # Psalm 119's letter headings are not in the source and go.
                        t = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S)
                        if t and v == 1 and len(clean(t.group(1))) > 2:     # not 119's first letter
                            seq[f"{ch}:title"] = clean(t.group(1))
                        raw = re.sub(r"<title.*?</title>", "", raw, flags=re.S)
                    # Elsewhere a heading is part of the verse, as in Hebrew:
                    # Jeremiah 48:1 opens "Concerning Moab", Habakkuk 3:19 closes
                    # with the note to the leader.
                    text = clean(raw)
                    if text:
                        seq[f"{ch}:{v}"] = text
    return out


def cut(text, at):
    if at is None:
        i = text.rstrip(".").rfind(". ") + 2
    else:
        i = text.index(at)
    return text[:i].strip(), text[i:].strip()


def psalm(mt, ch, ours):
    """Our Psalm verses from Mason's: the title where Hebrew numbers it, the rest shifted after it."""
    title = mt.get(f"{ch}:title")
    mc = max((int(k.split(":")[1]) for k in mt if k.startswith(f"{ch}:") and not k.endswith("title")), default=0)
    oc = len(ours)
    t = oc - mc if title and oc - mc in (1, 2) else 0
    if title and ch == 13:
        t = 1          # Hebrew numbers its title apart, and its 13:6 holds English 5 and 6
    new = {}
    if t == 2:
        # Mason runs the title's clauses in his own order; Hebrew puts the
        # heading (leader, psalm of David) in verse 1 and the occasion in 2.
        parts = title.rstrip(".").split(", ")
        heading = {51: [1], 52: [0, 1], 54: [0, 3], 60: [0, 1]}[ch]
        new["1"] = ", ".join(parts[i] for i in heading) + "."
        new["2"] = ", ".join(p for i, p in enumerate(parts) if i not in heading) + "."
    elif t == 1:
        new["1"] = title
    for k in ours:
        v = int(k)
        if v <= t:
            continue
        mv = v - t
        parts = [mt.get(f"{ch}:{mv}")]
        if t and v == oc:
            parts += [mt.get(f"{ch}:{x}") for x in range(mv + 1, mc + 1)]
        if title and not t and v == 1:
            parts.insert(0, title)        # a short title Hebrew keeps inside verse 1 ("Of David.")
        parts = [p for p in parts if p]
        if parts:
            new[k] = " ".join(parts)
    return new


def chapter(mt, book, ch, ours):
    if book == "Psalms":
        return psalm(mt, ch, ours)
    new = {}
    for k in ours:
        v = int(k)
        if (book, ch, v) in MERGE:
            parts = [mt.get(f"{c}:{x}") for c, x in MERGE[(book, ch, v)]]
            if all(parts):
                new[k] = " ".join(parts)
            continue
        mch, mv = ch, v
        for b, c, v1, v2, rc, rv in RULES:
            if b == book and c == ch and v1 <= v <= v2:
                mch, mv = rc, rv + (v - v1)
        if mt.get(f"{mch}:{mv}"):
            new[k] = mt[f"{mch}:{mv}"]
    for b, (mc_, mv_), first, second, at in CUT:
        if b != book:
            continue
        a, z = cut(mt[f"{mc_}:{mv_}"], at)
        if first[0] == ch and str(first[1]) in ours:
            new[str(first[1])] = a
        if second[0] == ch and str(second[1]) in ours:
            new[str(second[1])] = z
    return new


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    mason = read_mason()
    written, hollow, src = 0, [], versify.source_verses()
    for meta in BOOKS.values():
        book = meta["name"]
        ch = 1
        while True:
            jpath = ROOT / "output" / "ksw" / "json" / f"{slug(book)}_{ch:02d}.json"
            if not jpath.exists():
                break
            rec = json.loads(jpath.read_text(encoding="utf-8"))
            # The source's verses, not the ones already in the file: a verse the
            # source gains (Romans 16:25-27, 2026-12-12) would never be asked for.
            ours = [str(v) for c, v in src[book] if c == ch]
            new = chapter(mason[book], book, ch, ours)
            empty = [k for k in ours if not new.get(k)]
            if empty:
                hollow.append(f"{book} {ch}: no Mason text for verses {', '.join(empty)} - left as it was")
            elif not args.dry:
                rec.update({"verses": {k: new[k] for k in ours}, "engine": ENGINE, "notes": "", "raw": ""})
                rec.pop("mended", None)
                jpath.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
                mpath = ROOT / "output" / "ksw" / slug(book) / f"{slug(book)}_{ch:02d}.md"
                mpath.write_text(T.render_md(meta, ch, {int(k): x for k, x in rec["verses"].items()}, ""),
                                 encoding="utf-8")
            written += not empty
            ch += 1
    print(f"{'would write' if args.dry else 'wrote'} {written} chapters of Mason's Karen")
    print("\n".join(hollow) or "no chapter left hollow")


if __name__ == "__main__":
    main()
