#!/usr/bin/env python3
"""Which languages are finished, asked in one place.

    python scripts/finished.py          # every language, how far it has got, and what holds it back

Three things show a phone's languages: the APK itself (build_site.py
--complete-only decides what it carries), the dashboard's language menu beside
Make Android APK, and the dashboard's mobile preview. Each used to work it out
for itself, and they did not agree. The menu counted files, so Japanese - 1189
files, one of them with verses missing - could be ticked and was called one of
"all 11 languages", while the APK built from that tick carried ten; the preview
asked nobody and offered every language with a chapter to its name, Vietnamese
at 718 among them, on a "phone" that would never carry it.

So the rule lives here, and all three ask it: a chapter counts when every verse
of the source is in it (see CLAUDE.md, "Finished means verified"), and a
language is finished when every chapter counts. build_apk.py then checks the
page it staged against this list and stops if they differ, so a later change to
one side cannot quietly part them again.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).parent))
from books import BOOKS, TARGETS, slug   # noqa: E402

OUT_ROOT = ROOT / "output"
NORM_DIR = ROOT / "sources" / "normalized"

_lock = threading.Lock()
_source: dict = {"stamp": None, "want": {}}
_files: dict = {}          # path -> (mtime, size, (book slug, chapter), whole?)


def whole(want, verses) -> bool:
    """Is a chapter all there? `want` is the source's verse numbers, `verses`
    what the translation has. A run that failed - the model answered in the
    wrong language, or echoed the prompt back - still leaves a file behind, so
    the file existing says nothing. A chapter the source does not have cannot
    be short of anything."""
    return not (want and set(want) - set(verses))


def source() -> dict:
    """{(book slug, chapter): the verse numbers the source has}, as strings."""
    files = sorted(NORM_DIR.glob("*.json"))
    stamp = tuple((f.name, f.stat().st_mtime) for f in files)
    if _source["stamp"] != stamp:
        by_slug = {slug(m["name"]): m for m in BOOKS.values()}
        want = {}
        for f in files:
            key = f.stem.split("_", 1)[-1]
            if key not in by_slug:
                continue
            for ch, verses in json.loads(f.read_text(encoding="utf-8"))["chapters"].items():
                want[(key, str(ch))] = {str(v["v"]) for v in verses}
        _source.update(stamp=stamp, want=want)
    return _source["want"]


def count(codes=None) -> dict:
    """{code: {"have": chapters that count, "whole": chapters there are,
    "files": chapter files there, "hollow": ["1 Samuel 13", ...]}} for every
    target, in TARGETS' order.

    A file is read again only when it has changed, so the dashboard can ask
    every minute while a job is writing a chapter a minute."""
    with _lock:
        want = source()
        out = {}
        for code in (codes or TARGETS):
            have, files, hollow = set(), 0, []
            folder = OUT_ROOT / code / "json"
            if folder.is_dir():
                with os.scandir(folder) as it:
                    entries = sorted((e for e in it if e.name.endswith(".json")), key=lambda e: e.name)
                for e in entries:
                    st = e.stat()
                    got = _files.get(e.path)
                    if not got or got[:2] != (st.st_mtime, st.st_size):
                        try:
                            d = json.loads(Path(e.path).read_text(encoding="utf-8"))
                            ref = (slug(d["book"]), str(d["chapter"]))
                            ok = whole(want.get(ref), d["verses"])
                            name = f"{d['book']} {d['chapter']}"
                        except (ValueError, KeyError, OSError):      # half written, or not a chapter at all
                            ref, ok, name = None, False, e.name
                        got = _files[e.path] = (st.st_mtime, st.st_size, ref, ok, name)
                    files += 1
                    if got[3] and got[2] in want:
                        have.add(got[2])
                    elif not got[3]:
                        hollow.append(got[4])
            out[code] = {"have": len(have), "whole": len(want), "files": files, "hollow": hollow}
        return out


def codes(counts=None) -> list:
    """The languages a phone carries: the finished ones, in TARGETS' order."""
    counts = counts or count()
    return [c for c, n in counts.items() if n["whole"] and n["have"] >= n["whole"]]


if __name__ == "__main__":
    got = count()
    done = codes(got)
    print("finished, and so on the phone: " + (", ".join(done) or "none"))
    for c, n in got.items():
        if c not in done and n["files"]:
            print(f"  {c}: {n['have']}/{n['whole']}"
                  + (f" - verses missing in {', '.join(n['hollow'][:6])}{' ...' if len(n['hollow']) > 6 else ''}"
                     if n["hollow"] else ""))
    never = [c for c, n in got.items() if not n["files"]]
    if never:
        print("  not started: " + ", ".join(never))
