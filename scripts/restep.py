#!/usr/bin/env python3
"""Put verses back under their own numbers where a translation slipped out of step with its source.

    python scripts/restep.py            # mends output/en/ in place
    python scripts/restep.py --check    # says what it would do

The model translates a chapter at a time and numbers its own verses. Asked for
the twenty-nine verses of Daniel 6 it returned twenty-nine - but ran two of
the source's verses together under one number, carried on one behind, and to
come out even made up a last verse ("And Darius the Mede received the kingdom
in the third year of Cyrus's reign", which is in no text) and then explained
it in a note. The count was right, so nothing caught it, and from verse 8 on
every verse of the English sat beside the wrong verse of the Aramaic, in the
parallel view, in search and in every reference a reader followed.

Seven chapters of the English were found this way, by setting each verse
beside the same verse of the King James Version (moved onto the Hebrew's
numbering) and looking for runs where ours read as the KJV's next verse or
its last: Leviticus 20, 1 Kings 22, Jeremiah 9, Daniel 3, 5 and 6, and
Zechariah 10. In Jeremiah 9 the model had simply numbered as the KJV does,
a verse ahead of the Hebrew.

What is done about each is written out below, because it is not a rule: the
verses that were only misnumbered are moved back as they stand, and the ones
that were run together, cut in two, left out or made up are translated again
from the source - by hand, a verse at a time, which is why they are here as
text and not as a job for the model that slipped.

This mends what was found. It is not a check of the English: a single verse
left out or made up, with nothing after it out of step, does not show as a
run, and the other languages have not been looked at this way at all.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from books import BOOKS, slug                                        # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
SUP = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")

# (book, chapter): {"move": [(first, last, by)], "write": {verse: text}}
# "move" takes the text now at verses first..last and puts it `by` verses
# along; "write" is a verse translated again from the source. Whatever is
# neither moved to nor written is left as it is.
EN = {
    ("Leviticus", 20): {
        # 6 was cut in two, so 7-9 stood a verse late and 10 (adultery) was never there.
        "move": [(8, 10, -1)],
        "write": {
            6: "The person who turns to mediums and to spiritists, to prostitute himself by following them, "
               "I will set my face against that person and cut him off from among his people.",
            10: "If a man commits adultery with another man’s wife, with the wife of his neighbor, "
                "both the adulterer and the adulteress must be put to death.",
        },
    },
    ("1 Kings", 22): {
        # 21 and 22 were run together; from there on each verse stood a verse
        # early, 47 and 48 were not what the Hebrew says, and 54 was made up.
        "move": [(22, 45, 1), (48, 53, 1)],
        "write": {
            21: "Then a spirit came forward and stood before the LORD and said, 'I will entice him.' "
                "The LORD said to him, 'By what means?'",
            22: "He said, 'I will go out and be a lying spirit in the mouth of all his prophets.' "
                "The LORD said, 'You will entice him, and you will also succeed. Go out and do so.'",
            47: "The rest of the male shrine prostitutes who remained from the days of his father Asa, "
                "he removed from the land.",
            48: "There was no king in Edom; a deputy served as king.",
        },
    },
    ("Jeremiah", 9): {
        # Numbered as the KJV numbers it: verse 1 was the Hebrew's 8:23 over again, and every verse a verse late.
        "move": [(2, 25, -1)],
        "write": {
            25: "Egypt, Judah, Edom, the Ammonites, Moab, and all who clip the hair at their temples, who live in the "
                "wilderness. For all the nations are uncircumcised, and all the house of Israel is uncircumcised in heart.",
        },
    },
    ("Daniel", 3): {
        # 19 and 20 run together, 24 cut in two, and 32-33 not what the Aramaic says.
        "move": [(20, 22, 1)],
        "write": {
            19: "Then Nebuchadnezzar was filled with fury, and the expression of his face changed toward Shadrach, "
                "Meshach, and Abednego. He gave orders to heat the furnace seven times hotter than it was usually heated.",
            20: "And he commanded some of the strongest men in his army to bind Shadrach, Meshach, and Abednego "
                "and throw them into the furnace of blazing fire.",
            24: "Then King Nebuchadnezzar was astonished and rose in haste. He said to his counselors, "
                "\"Did we not throw three men, bound, into the fire?\" They answered the king, \"Certainly, O king.\"",
            31: "King Nebuchadnezzar, to all the peoples, nations, and languages that live in all the earth: "
                "May your peace be multiplied!",
            32: "It has seemed good to me to declare the signs and wonders that the Most High God has done for me.",
            33: "How great are His signs, and how mighty His wonders! His kingdom is an everlasting kingdom, "
                "and His dominion is from generation to generation.",
        },
    },
    ("Daniel", 5): {
        # 15 and 16 run together, so 16-28 stood a verse early, and 30 was cut in two to make up the count.
        "move": [(16, 28, 1)],
        "write": {
            15: "Now the wise men and the enchanters have been brought before me to read this writing and make its "
                "interpretation known to me, but they could not explain the meaning of the matter.",
            16: "But I have heard about you, that you can give interpretations and untie knots. Now if you can read "
                "the writing and make its interpretation known to me, you will be clothed in purple, with a chain of "
                "gold around your neck, and you will rule as third in the kingdom.\"",
            30: "That very night Belshazzar, the Chaldean king, was killed.",
        },
    },
    ("Daniel", 6): {
        # 7 and 8 run together, so 8-28 stood a verse early; 29 was made up, and 1 gave Darius a date for an age.
        "move": [(8, 28, 1)],
        "write": {
            1: "Darius the Mede received the kingdom, being about sixty-two years old.",
            7: "Then these administrators and satraps came thronging to the king and said to him, "
               "“King Darius, live forever!",
            8: "All the administrators of the kingdom, the prefects and the satraps, the counselors and the governors, "
               "have agreed that the king should establish a statute and enforce a decree: that whoever makes a request "
               "of any god or man for thirty days, except of you, O king, shall be thrown into the lions’ den.",
            9: "Therefore, O king, issue the decree and sign the writing so that it cannot be altered, "
               "for the law of the Medes and Persians cannot be revoked.”",
        },
    },
    ("Zechariah", 10): {
        # 8 was never there, 9 and 10 stood a verse early, and 11 was given twice.
        "move": [(8, 8, 1)],
        "write": {
            8: "I will whistle for them and gather them, for I have redeemed them, "
               "and they will be as many as they once were.",
            10: "I will bring them back from the land of Egypt and gather them from Assyria. I will bring them to "
                "the land of Gilead and Lebanon, until there is no room left for them.",
        },
    },
}
REPAIRS = {"en": EN}


def render_md(name, ch, verses, notes):
    """As translate.py writes a chapter: prose flows, poetry keeps its lines."""
    out, para = [f"# {name} {ch}", ""], []

    def flush():
        if para:
            out.extend([" ".join(para), ""])
            para.clear()

    for n in sorted(verses):
        for i, chunk in enumerate(verses[n].split("\n\n")):
            if i:
                flush()
            chunk = chunk.strip("\n")
            if "\n" in chunk:
                flush()
                first, *rest = chunk.split("\n")
                out.append(f"{str(n).translate(SUP)} {first}  ")
                out.extend(f"{line.strip()}  " for line in rest)
                out.append("")
            elif chunk:
                para.append(f"{str(n).translate(SUP)} {chunk}")
    flush()
    if notes:
        out += ["---", "", notes if notes.lower().startswith("notes") else "Notes\n" + notes, ""]
    return "\n".join(out)


def mend(verses, notes, plan):
    """-> (verses, notes) with the plan carried out. A note follows its verse; a note on a verse rewritten here is dropped."""
    old, new, went = dict(verses), dict(verses), {}
    for first, last, by in plan.get("move", []):
        for v in range(first, last + 1):
            new[v + by] = old[v]
            went[v] = v + by
    gone = set(plan.get("write", {}))
    for v, text in plan.get("write", {}).items():
        new[v] = text
    # A verse that was moved away and had nothing moved or written into it is the made-up one: the source has no such verse.
    kept = []
    for line in (notes or "").splitlines():
        m = re.match(r"(\s*[-*]\s*v+\.\s*)(\d+)(.*)", line)
        if not m:
            kept.append(line)
            continue
        v = int(m.group(2))
        if v in went:
            kept.append(f"{m.group(1)}{went[v]}{m.group(3)}")
        elif v not in gone and not any(f <= v <= l for f, l, _ in plan.get("move", [])):
            kept.append(line)
    notes = "\n".join(kept).strip()
    if notes.lower() in ("notes", "notes:"):
        notes = ""
    return new, notes


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="say what would change, write nothing")
    a = ap.parse_args()
    for lang, table in REPAIRS.items():
        for (book, ch), plan in table.items():
            name = slug(book)
            jf = ROOT / "output" / lang / "json" / f"{name}_{ch:02d}.json"
            d = json.loads(jf.read_text(encoding="utf-8"))
            if d.get("restepped"):
                print(f"{lang} {book} {ch}: already mended")
                continue
            verses = {int(n): t for n, t in d["verses"].items()}
            new, notes = mend(verses, d.get("notes", ""), plan)
            new = {n: t for n, t in new.items() if n in verses}          # the source's own verse numbers, no more
            changed = sorted(n for n in new if new[n] != verses[n])
            print(f"{lang} {book} {ch}: {len(changed)} of {len(new)} verses change "
                  f"({len(plan.get('write', {}))} translated again, the rest moved back)")
            if a.check:
                continue
            d["verses"] = {str(n): new[n] for n in sorted(new)}
            d["notes"] = notes
            # Said in the file, so the page's footer and anyone reading the data know these verses are not the model's alone.
            d["restepped"] = {"by": "scripts/restep.py", "rewritten": sorted(plan.get("write", {}))}
            jf.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            (ROOT / "output" / lang / name / f"{name}_{ch:02d}.md").write_text(
                render_md(book, ch, new, notes), encoding="utf-8")


if __name__ == "__main__":
    main()
