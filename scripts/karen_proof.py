#!/usr/bin/env python3
"""Proofread the reader's Karen as far as a machine can: is every verse where it should be, and clean?

    python scripts/karen_proof.py             # prints a summary, writes logs/proof_ksw.md
    python scripts/karen_proof.py --lang my   # the same checks on another Myanmar-script text

The Karen is Mason's Bible of 1853, placed against our numbering by
scripts/karen_from_mason.py. Nobody working on this project reads Karen, so
this cannot say whether a verse is well put. What it can say:

  in step     Whether each verse of Karen sits beside the verse of ours it
              translates. Names are the witness: targets/ksw/names.en.json
              gives the Karen spelling of several hundred, and a verse of ours
              that names Moses should have Moses in the Karen beside it. A
              chapter is scored as it stands and again with the Karen moved a
              verse up and a verse down; one that scores better moved is out
              of step, which is what a wrong entry in the verse map looks
              like. A verse far longer or shorter than ours, against the
              chapter's own habit, is listed too.
  clean       Markup the module left behind, letters that are not Karen's
              (Latin, digits, the rare Myanmar letter that is another
              language's or a slip of the digitiser's), doubled or missing
              spaces, a verse with no full stop at its end, a verse given
              twice running.
  whole       No verse of ours without its Karen, bar the four title verses
              karen_from_mason.py leaves empty on purpose.

What it lists is for a Karen reader to rule on. Only spacing is ever mended
by a script; a letter that looks wrong may be how Mason spelled it.
"""
import argparse
import json
import re
import statistics
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from books import BOOKS                                              # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ORDER = {m["name"]: m["num"] for m in BOOKS.values()}
RARE = 12            # a letter seen this few times in a whole Bible is worth a look


def chapters(lang):
    out = {}
    for f in (ROOT / "output" / lang / "json").glob("*.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        out[(d["book"], int(d["chapter"]))] = {int(n): t for n, t in d["verses"].items()}
    return out


def name_table(lang):
    f = ROOT / "targets" / lang / "names.en.json"
    if not f.exists():
        return []
    names = json.loads(f.read_text(encoding="utf-8")).get("names", {})
    # Short spellings are found inside other words, and God and Lord are in half the verses.
    return [(re.compile(r"\b" + re.escape(en) + r"\b"), ks) for en, ks in names.items()
            if len(ks) >= 5 and en not in ("LORD", "GOD", "God", "Lord")]


def agreement(en, ks, names, shift):
    """Of the names our verses have, how many the Karen `shift` verses along has too."""
    want = got = 0
    for v, text in en.items():
        other = ks.get(v + shift)
        if other is None:
            continue
        for pat, spelling in names:
            if pat.search(text):
                want += 1
                got += spelling in other
    return got, want


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--lang", default="ksw")
    a = ap.parse_args()
    en, ks = chapters("en"), chapters(a.lang)
    names = name_table(a.lang)
    keys = sorted(en, key=lambda k: (ORDER[k[0]], k[1]))
    ref = lambda k, v: f"{k[0]} {k[1]}:{v}"                         # noqa: E731
    out = [f"# Proof of output/{a.lang}", ""]

    # ---- whole
    missing = [ref(k, v) for k in keys for v in en[k] if v not in ks.get(k, {})]
    empty = [ref(k, v) for k in keys for v, t in ks.get(k, {}).items() if not t.strip()]
    extra = [ref(k, v) for k in keys for v in ks.get(k, {}) if v not in en[k]]
    out += ["## Whole", "", f"- verses of ours with no Karen: {len(missing)} {missing[:20]}",
            f"- verses left empty: {len(empty)} {empty}", f"- Karen verses with no verse of ours: {len(extra)} {extra[:20]}", ""]

    # ---- in step
    step, tot_got, tot_want = [], 0, 0
    for k in keys:
        here = agreement(en[k], ks.get(k, {}), names, 0)
        tot_got += here[0]
        tot_want += here[1]
        if here[1] < 6:
            continue                                   # too few names in the chapter to judge by
        for shift in (-1, 1):
            moved = agreement(en[k], ks.get(k, {}), names, shift)
            if moved[1] and moved[0] / moved[1] > here[0] / here[1] + 0.15:
                step.append(f"{k[0]} {k[1]}: names agree {here[0]}/{here[1]} as placed, "
                            f"{moved[0]}/{moved[1]} with the Karen moved {shift:+d}")
    ratios = {}
    for k in keys:
        pairs = [(len(ks[k][v]), len(en[k][v])) for v in en[k] if ks.get(k, {}).get(v) and en[k][v].strip()]
        if len(pairs) < 4:
            continue
        med = statistics.median(a_ / b_ for a_, b_ in pairs)
        for v in en[k]:
            t, e = ks.get(k, {}).get(v, ""), en[k][v].strip()
            if t and len(e) >= 25:
                r = len(t) / len(e) / med
                if r > 2.6 or r < 0.34:
                    ratios[ref(k, v)] = r
    out += ["## In step", "", f"- names of ours found in the Karen beside them: {tot_got}/{tot_want} "
            f"({100 * tot_got / max(tot_want, 1):.0f}%)",
            f"- chapters that agree better with the Karen moved a verse: {len(step)}"] + [f"  - {s}" for s in step]
    out += [f"- verses much longer or shorter than ours, against their chapter's habit: {len(ratios)}"]
    out += [f"  - {r}: {x:.2f}x" for r, x in sorted(ratios.items(), key=lambda kv: -abs(kv[1] - 1))[:60]] + [""]

    # ---- clean
    letters = Counter(ch for c in ks.values() for t in c.values() for ch in t)
    rare = {ch for ch, n in letters.items() if n <= RARE and not ch.isspace()}
    faults = {"markup": [], "latin or digits": [], "rare letters": [], "spacing": [], "no full stop": [], "said twice": []}
    for k in keys:
        prev = None
        for v, t in sorted(ks.get(k, {}).items()):
            if not t:
                continue
            if re.search(r"[<>{}\\]|&\w+;", t):
                faults["markup"].append(f"{ref(k, v)}: {t[:80]}")
            if re.search(r"[A-Za-z0-9]", t):
                faults["latin or digits"].append(f"{ref(k, v)}: {''.join(sorted(set(re.findall(r'[A-Za-z0-9]', t))))}")
            odd = sorted(set(t) & rare)
            if odd:
                faults["rare letters"].append(f"{ref(k, v)}: " + " ".join(f"{c} (U+{ord(c):04X} {unicodedata.name(c, '?')}, "
                                              f"{letters[c]} in all)" for c in odd))
            if t != t.strip() or "  " in t or re.search(r"\s[,.;:?!]", t):
                faults["spacing"].append(ref(k, v))
            if not re.search(r"[.?!:;,\])”’\"—-]$", t):
                faults["no full stop"].append(f"{ref(k, v)}: …{t[-30:]}")
            if prev is not None and t == prev and len(t) > 20:
                faults["said twice"].append(ref(k, v))
            prev = t
    out += ["## Clean", ""]
    for what, found in faults.items():
        out += [f"- {what}: {len(found)}"] + [f"  - {x}" for x in found[:80]] + (["  - …"] if len(found) > 80 else [])
    out += ["", "## Letters", "", "Every character in the text and how often, rarest first:", ""]
    out += [f"- {repr(ch)} U+{ord(ch):04X} {unicodedata.name(ch, '?')}: {n}" for ch, n in sorted(letters.items(), key=lambda x: x[1])]

    log = ROOT / "logs" / f"proof_{a.lang}.md"
    log.parent.mkdir(exist_ok=True)
    log.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(l for l in out if l.startswith(("#", "- "))))
    print(f"\nfull list: {log}")


if __name__ == "__main__":
    main()
