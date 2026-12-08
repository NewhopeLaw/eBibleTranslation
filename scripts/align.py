#!/usr/bin/env python3
"""Does verse 12 say in every language what verse 12 says in English?

    python scripts/align.py                      # every finished language
    python scripts/align.py --langs es,zh        # these
    python scripts/align.py --langs zh Dan 6     # one chapter, printed verse by verse

Every language here carries the source's verse numbers, so switching the
reader from one language to another lands on the same number. What it can
land on is the wrong words. A run that sets a chapter one verse off - the
model following the numbering of a Bible it remembers, or splitting one
verse in two and joining the next pair - leaves every number present and
every count right, and verify.py, which counts, sees nothing. Hebrews 12
was a verse off in English, and so in every language NLLB writes from it;
Daniel 6 is where Chinese Bibles number 5:31 as 6:1, and the Chinese run
followed them.

This reads meaning rather than counting. Each verse is set beside the
English verse of its own number and the two either side, through a
sentence model that places the same thought in any language near itself
(multilingual-e5-small, the one build_vectors.py learns from). A verse
nearer a neighbour's English than its own is out of place. One such verse
alone can be a short verse that reads like the next; two or more in a row
leaning the same way is a shift, and those are what the report leads with.

English is the measure, so it has to be right first, and --english
checks it the other way round: against the translations made from the
Hebrew and Greek themselves rather than from our English (REFS). One of
them leaning away from English could be its own fault; most of them
leaning the same way at the same verse means English is the one out of
place. That is how English Joshua 2, Exodus 8, Daniel 3 and Zechariah 10
were found a verse off on 2026-12-06, after a check of verse lengths had
passed them.

The report goes to logs/align_<lang>.md.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from books import BOOKS                                                # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MODEL = "intfloat/multilingual-e5-small"
LEAN = 0.02      # nearer a neighbour's English than its own by at least this
RUN = 2          # this many in a row leaning one way is a shift
# made from the Hebrew and Greek, not from our English, and not from each
# other (Cantonese, Taiwanese and Hakka follow the Chinese, so only it counts)
REFS = ["es", "ja", "th", "tl", "zh"]
AGREE = 3        # this many of REFS leaning the same way convict English


def chapters(lang):
    for meta in sorted(BOOKS.values(), key=lambda m: m["num"]):
        stem = meta["name"].replace(" ", "_")
        for p in sorted((ROOT / "output" / lang / "json").glob(f"{stem}_*.json")):
            if p.stem.rsplit("_", 1)[0] == stem:
                yield meta, int(p.stem.rsplit("_", 1)[1]), p


class Embed:
    def __init__(self):
        import torch
        from transformers import AutoModel, AutoTokenizer
        self.torch = torch
        self.dev = "cuda" if torch.cuda.is_available() else "cpu"
        self.tok = AutoTokenizer.from_pretrained(MODEL)
        self.model = AutoModel.from_pretrained(MODEL).to(self.dev).eval()
        if self.dev == "cuda":
            self.model = self.model.half()

    def __call__(self, texts):
        torch = self.torch
        out = []
        for i in range(0, len(texts), 64):
            b = self.tok(["query: " + (t or " ") for t in texts[i:i + 64]], padding=True, truncation=True,
                         max_length=256, return_tensors="pt").to(self.dev)
            with torch.no_grad():
                h = self.model(**b).last_hidden_state
            m = b["attention_mask"].unsqueeze(-1).to(h.dtype)
            v = (h * m).sum(1) / m.sum(1)
            out.append(torch.nn.functional.normalize(v.float(), dim=-1).cpu())
        return torch.cat(out) if out else torch.zeros(0, 384)


def lean(embed, mine, english):
    """For each verse number: (own, behind, ahead) similarity to the English
    of its own number, the one before and the one after."""
    nums = [n for n in sorted(english, key=int) if n in mine]
    a, e = embed([mine[n] for n in nums]), embed([english[n] for n in nums])
    s = a @ e.T
    rows = []
    for i, n in enumerate(nums):
        own = float(s[i, i])
        behind = float(s[i, i - 1]) if i else -1.0
        ahead = float(s[i, i + 1]) if i + 1 < len(nums) else -1.0
        rows.append((n, own, behind, ahead))
    return rows


def faults(rows):
    """Runs of verses leaning the same way, and single ones."""
    marks = []
    for n, own, behind, ahead in rows:
        way = "ahead" if ahead > own + LEAN and ahead >= behind else "behind" if behind > own + LEAN else ""
        marks.append((n, way))
    runs, single, i = [], [], 0
    while i < len(marks):
        n, way = marks[i]
        if not way:
            i += 1
            continue
        j = i
        while j + 1 < len(marks) and marks[j + 1][1] == way:
            j += 1
        (runs if j - i + 1 >= RUN else single).append((marks[i][0], marks[j][0], way))
        i = j + 1
    return runs, single


def english(embed):
    """English measured by REFS: a verse is out of place where AGREE of
    them find their own verse of that number nearer English's neighbour."""
    lines, shifted = [], 0
    for meta, ch, p in chapters("en"):
        en = json.loads(p.read_text(encoding="utf-8"))["verses"]
        votes = {}
        for lang in REFS:
            rp = ROOT / "output" / lang / "json" / p.name
            if not rp.exists():
                continue
            ref = json.loads(rp.read_text(encoding="utf-8"))["verses"]
            for n, own, behind, ahead in lean(embed, ref, en):
                # ref verse n reads like English n+1: English is a verse behind there
                way = "behind" if ahead > own + LEAN and ahead >= behind else "ahead" if behind > own + LEAN else ""
                if way:
                    votes.setdefault(n, []).append(way)
        marks = []
        for n in sorted(en, key=int):
            ways = votes.get(n, [])
            top = max(set(ways), key=ways.count) if ways else ""
            marks.append((n, top if ways.count(top) >= AGREE else ""))
        runs, i = [], 0
        while i < len(marks):
            if not marks[i][1]:
                i += 1
                continue
            j = i
            while j + 1 < len(marks) and marks[j + 1][1] == marks[i][1]:
                j += 1
            runs.append((marks[i][0], marks[j][0], marks[i][1], j - i + 1))
            i = j + 1
        if any(r[3] >= RUN for r in runs):
            shifted += 1
        for s, e, way, k in runs:
            kind = "SHIFT" if k >= RUN else "one verse"
            lines.append(f"- {meta['name']} {ch}:{s}" + (f"-{e}" if e != s else "")
                         + f": {kind} — English reads a verse {way} of {AGREE}+ of {', '.join(REFS)}")
    head = [f"# English measured by the translations from the Hebrew and Greek ({', '.join(REFS)})", "",
            f"Chapters with a run of {RUN}+ verses English has out of place: {shifted}", ""]
    lines.sort(key=lambda x: "SHIFT" not in x)
    (ROOT / "logs" / "align_en.md").write_text("\n".join(head + lines) + "\n", encoding="utf-8")
    print(f"[en] {shifted} chapters with a shift, {len(lines)} places in all -> logs/align_en.md")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("book", nargs="?", help="OSIS code, with a chapter, to print one chapter verse by verse")
    ap.add_argument("chapter", nargs="?", type=int)
    ap.add_argument("--langs", default="", help="comma-separated; default every finished language but English")
    ap.add_argument("--english", action="store_true", help="measure English by the translations from the source")
    a = ap.parse_args()
    if a.english:
        return english(Embed())
    if a.langs:
        langs = [c.strip() for c in a.langs.split(",") if c.strip()]
    else:
        import finished
        langs = [c for c in finished.codes() if c != "en"]
    embed = Embed()

    if a.book:
        meta = BOOKS[a.book]
        stem = f"{meta['name'].replace(' ', '_')}_{a.chapter:02d}"
        en = json.loads((ROOT / "output/en/json" / f"{stem}.json").read_text(encoding="utf-8"))["verses"]
        for lang in langs:
            mine = json.loads((ROOT / "output" / lang / "json" / f"{stem}.json").read_text(encoding="utf-8"))["verses"]
            print(f"[{lang}] {meta['name']} {a.chapter}   own / behind / ahead")
            for n, own, behind, ahead in lean(embed, mine, en):
                flag = " <" if behind > own + LEAN else " >" if ahead > own + LEAN else ""
                print(f"  {n:>3}  {own:.3f}  {behind:.3f}  {ahead:.3f}{flag}  {mine[n][:60]}")
        return

    for lang in langs:
        found = []
        for meta, ch, p in chapters(lang):
            ep = ROOT / "output/en/json" / p.name
            if not ep.exists():
                continue
            mine = json.loads(p.read_text(encoding="utf-8"))["verses"]
            en = json.loads(ep.read_text(encoding="utf-8"))["verses"]
            runs, single = faults(lean(embed, mine, en))
            if runs or single:
                found.append((meta["name"], ch, runs, single))
        shifted = [f for f in found if f[2]]
        lines = [f"# Alignment against English — {lang}", "",
                 f"Chapters with a run of {RUN}+ verses a verse off: {len(shifted)}",
                 f"Chapters with a single verse nearer a neighbour: {len(found) - len(shifted)}", ""]
        for name, ch, runs, single in found:
            for s, e, way in runs:
                lines.append(f"- {name} {ch}:{s}-{e}: SHIFT — reads like the English one verse {way}")
        lines.append("")
        for name, ch, runs, single in found:
            for s, e, way in single:
                lines.append(f"- {name} {ch}:{s}: one verse nearer the English {way}")
        (ROOT / "logs" / f"align_{lang}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"[{lang}] {len(shifted)} chapters with a shift, {len(found) - len(shifted)} with a single verse "
              f"-> logs/align_{lang}.md", flush=True)


if __name__ == "__main__":
    main()
