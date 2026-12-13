#!/usr/bin/env python3
"""Put a public-domain Bible in place of this project's translation, set to our verse numbers.

    python scripts/public_bibles.py --lang th          # one language
    python scripts/public_bibles.py --lang all --dry   # say what would be written, write nothing

Why
---
On 2026-12-08 our Thai, Japanese, Chinese, Burmese and Vietnamese were
set beside the public-domain Bible of each language and both measured,
by meaning, against an English neither was made from (the Berean Standard
Bible). The published Bibles were as near or nearer, and read side by side
they did not make the slips ours did - Saul spelt as Paul in Japanese, Psalm
77's clouds turned to talking waves in Thai, Burmese that is our English put
through NLLB. A Bible its readers already know, checked by generations of
them, is worth more than one a model wrote last month. (Korean followed on
2026-12-10, from CrossWire rather than eBible; see EDITIONS for why.) So, as
Mason's Bible
did for Karen (scripts/mason_karen.py), each of these is now the text under
its language's own code, and "published" in TARGETS keeps every model off it.

Our own translation is not thrown away: it moved to <code>-mt (th-mt, ...),
as far as it had got, and the reader offers it beside the published one.

Numbering
---------
These Bibles number verses as the King James does; ours follows the Hebrew
and the Greek. scripts/versify.py's map says which King James verse each of
ours is. Where one of ours is two of theirs (Acts 19:40-41) they are joined;
where two of ours share one of theirs (Numbers 25:19 / 26:1), or a Psalm
title Hebrew counts as two verses (51, 52, 54, 60), the text is cut at the
punctuation that best divides it in the proportion our English does. Some
editions also print two verses as one (the Union Version's "29-30"); those
are cut the same way. A Psalm title is taken from the edition's heading.

A verse the edition does not have - the Vietnamese prints no Psalm titles -
is taken from our own translation where there is one, and the chapter's
notes say so. A chapter that would still have an empty verse is not written,
so the reader never gets a hollow chapter from here (scripts/finished.py
counts them).

The editions are fetched from eBible.org into sources/references/ (gitignored),
where scripts/get_references.py keeps its downloads too.
"""
import argparse
import io
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import get_references as G                              # noqa: E402
import translate as T                                   # noqa: E402
import versify                                          # noqa: E402
from books import BOOKS, slug                           # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REFS = ROOT / "sources" / "references"

# our code: (eBible id, or "sword:<module>" for a CrossWire module, and what
# the reader and the engine line call it)
EDITIONS = {
    "zh": ("cmn-cu89s", "the Chinese Union Version (1919), 新标点和合本"),
    "ja": ("jpnm", "the Japanese Freedom Bible (フリーダム・バイブル), public domain"),
    "th": ("thafb", "the Thai Freedom Bible (พระคัมภีร์แห่งเสรีภาพ), public domain"),
    "my": ("myajvb", "Judson's Burmese Bible (1840)"),
    "vi": ("vie1934", "the Vietnamese Bible of 1923/1934 (Kinh Thánh)"),
    # Not eBible's public-domain Korean ("kor"), which was tried on 2026-12-08
    # and is damaged as packaged: whole runs sit one verse late (its
    # Deuteronomy 4:18 and 4:19 are the same verse), others are folded into
    # their neighbour behind a bracketed English reference, "[ (Psalms 15:6)",
    # and many chapters lose their last verse. CrossWire's module of the same
    # Revised Version, taken from Wikisource, has none of that.
    "ko": ("sword:korrv", "the Korean Revised Version (1952/1961), 개역성경"),
}
# Where the edition's last verse of a chapter may hold our last two. Revelation
# 12:18 is only cut where the edition marks it inline (the Vietnamese,
# "(12-18)"); the others print it as the start of 13:1, "I stood", and ours
# keeps its own.
SPLIT = [("3 John", 1, 15), ("Revelation", 12, 18)]
# Where Korean syntax runs two verses into one sentence, the Revised Version
# prints them joined under the first number, and leaves the second empty.
JOINED = {"ko": [("Psalms", 72, 20), ("Isaiah", 30, 2), ("Isaiah", 48, 2), ("Jeremiah", 21, 2),
                 ("Ezekiel", 24, 5), ("Acts", 15, 26), ("Romans", 9, 2)]}
# The words a verse of ours begins with, where an edition's text gives a clean
# place to cut: the Korean ends Revelation 12:17 with the dragon standing on
# the sand, and the doxology closing Psalm 72 stands apart from its prayer. Where
# the joined words have been reordered there is no such place, and the cut is
# made by length, as elsewhere.
AT = {("ko", "Revelation", 12, 18): "바다 모래 위에 섰더라", ("ko", "Psalms", 72, 20): "이새의 아들",
      ("ko", "Isaiah", 30, 2): "그들이 바로의", ("ko", "3 John", 1, 15): "평강이 네게",
      ("ko", "Romans", 9, 2): "내게 큰 근심이", ("ko", "Psalms", 54, 2): "십 인이",
      ("ko", "1 Kings", 22, 44): "산당은", ("ko", "1 Samuel", 21, 1): "다윗은 일어나",
      ("ko", "Isaiah", 48, 2): "거룩한 성", ("ko", "Jeremiah", 21, 2): "바벨론 왕 느부갓네살이",
      ("ko", "Ezekiel", 24, 5): "그 뼈를 위하여"}
# The Revised Version is sparing with punctuation, so a Korean verse may be cut
# at any space; a comma, where there is one, is the better place.
SOFT = {"ko": ","}
CJK = "\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef"
# Where a verse may be cut, per script: after these marks.
CUT_AT = {"zh": "，。；：！？、」）", "ja": "、。；：！？」）", "th": " ", "my": "၊။", "vi": ",.;:!? ", "ko": ",.;:!? "}


def sword(module):
    """{book: {"c:v" | "c:title": text}} from a CrossWire module in
    sources/references/<module>/, a Psalm's title taken from its markup as
    scripts/mason_karen.py takes Mason's."""
    from pysword.modules import SwordModules
    from karen_corpus import SWORD_NAMES
    home = REFS / module
    if not (home / "mods.d").exists():
        home.mkdir(parents=True, exist_ok=True)
        blob = G.fetch(f"https://www.crosswire.org/ftpmirror/pub/sword/packages/rawzip/{module}.zip")
        zipfile.ZipFile(io.BytesIO(blob)).extractall(home)
    mods = SwordModules(str(home))
    bible = mods.get_bible_from_module(next(iter(mods.parse_modules())))
    out = {}
    for books in bible.get_structure().get_books().values():
        for book in books:
            ours = SWORD_NAMES.get(book.name, book.name)
            if ours not in {m["name"] for m in BOOKS.values()}:
                continue
            seq = out.setdefault(ours, {})
            for ch in range(1, book.num_chapters + 1):
                for v in range(1, book.chapter_lengths[ch - 1] + 1):
                    try:
                        raw = bible.get(books=[book.name], chapters=[ch], verses=[v], clean=False) or ""
                    except Exception:                    # noqa: BLE001 - a verse the module leaves empty
                        raw = ""
                    raw = re.sub(r"<note.*?</note>", "", raw, flags=re.S)
                    t = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S)
                    if t and ours == "Psalms" and v == 1:
                        seq[f"{ch}:title"] = re.sub(r"<[^>]+>", "", t.group(1)).strip()
                    raw = re.sub(r"<title.*?</title>", "", raw, flags=re.S)
                    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", raw)).strip()
                    if text:
                        seq[f"{ch}:{v}"] = text
    if module == "korrv":
        # The module is laid out on the NRSV's verses, not the King James's,
        # and the two part in a few places the map in versify.py does not
        # expect. 3 John's last verse is one in the King James, and 2
        # Corinthians 13 runs to 14 there: its holy kiss, which the Korean
        # puts at the end of verse 11, is verse 12.
        j = out["3 John"]
        j["1:14"] = j["1:14"] + " " + j.pop("1:15")
        k = out["2 Corinthians"]
        i = k["13:11"].index("거룩하게 입맞춤으로")
        k["13:14"], k["13:13"] = k.pop("13:13"), k["13:12"]
        k["13:11"], k["13:12"] = k["13:11"][:i].strip(), k["13:11"][i:].strip()
    return out


# Words of the Union Version whose rare character eBible's file lost, leaving
# a space where it stood; read against the printed text.
UNION_WORDS = [("怨 ", "怨讟"), ("谤 ", "谤讟"), ("戴 与", "戴鵀与"), ("枪 刺", "枪鐏刺"),
               ("茵 ", "茵陈")]


def union_gaps(text):
    """eBible's Union Version has lost a handful of characters, each now a
    space: 仑 from every name that ends in it or holds it (Hebron is 希伯,
    which is Eber's name too; Sharon is 沙, Aijalon 亚雅, Beth-horon 伯·和),
    and a few rare ones from ordinary words (繸子 the tassel, 茵陈 wormwood,
    谤讟 slander). Inside a name, marked \\pn, a space after a character is
    never right, and is always 仑; a name that is short of its own, Eber,
    has no space. The words are mended by what stands round the gap."""
    text = re.sub(r"(\\pn )([^\\]*)(?=\\pn\*)",
                  lambda m: m.group(1) + re.sub(f"(?<=[{CJK}]) (?=[{CJK}·]|$)", "仑", m.group(2)), text)
    for gap, word in UNION_WORDS:
        text = text.replace(gap, word)
    return re.sub(f"(?<=[{CJK}]) 子", "繸子", text)


def edition(eid):
    """{book: {"c:v" | "c:title": text}} from the eBible USFM, titles kept."""
    if eid.startswith("sword:"):
        return sword(eid[6:])
    z = REFS / f"{eid}_usfm.zip"
    if not z.exists():
        REFS.mkdir(parents=True, exist_ok=True)
        z.write_bytes(G.fetch(G.DOWNLOAD.format(id=eid)))
    out = {}
    with zipfile.ZipFile(io.BytesIO(z.read_bytes())) as zf:
        for name in zf.namelist():
            if not name.lower().endswith(".usfm"):
                continue
            text = zf.read(name).decode("utf-8", "replace")
            if eid == "cmn-cu89s":
                text = union_gaps(text)
            m = re.search(r"\\id\s+(\w+)", text)
            book = G.USFM.get(m.group(1).upper()) if m else None
            if not book:
                continue
            text = G.ATTRS.sub("", G.FOOTNOTE.sub("", text))
            seq, ch, key, buf = out.setdefault(book, {}), None, None, []

            def flush():
                if ch is not None and key:
                    t = re.sub(r"\s+", " ", G.MARKUP.sub(" ", " ".join(buf))).strip()
                    if t:
                        seq[f"{ch}:{key}"] = t
            for line in text.splitlines():
                line = line.strip()
                mc = re.match(r"\\c\s+(\d+)", line)
                md = re.match(r"\\d\s+(.*)", line)
                mv = re.match(r"\\v\s+(\d+(?:-\d+)?)\s*(.*)", line)
                if mc:
                    flush(); ch, key, buf = int(mc.group(1)), None, []
                elif md and book == "Psalms":
                    flush(); key, buf = "title", [md.group(1)]
                elif mv:
                    flush(); key, buf = mv.group(1), [mv.group(2)]
                elif key and line and not re.match(r"\\(id|h|toc|mt|s|ms|r)\d*\b", line):
                    buf.append(line)
            flush()
    return out


def tidy(lang, t):
    t = t.replace("\u200b", "").replace("\u3000", " ")
    t = re.sub(r"\\\+?\w+\*?", " ", t)      # a nested name mark, \\+pn, that MARKUP does not know
    if lang == "zh":
        # The stump of Isaiah 6:13 and 44:19 (a rare character the modern
        # printings write 墩) is a letter of another alphabet in eBible's file.
        # (The characters it lost outright are put back in union_gaps.)
        t = t.replace("\u2d8d", "墩")
    if lang in ("zh", "ja"):
        # The Union Version spaces a proper name off (it was underlined in
        # print) and sets a space before 神; neither belongs in the text.
        t = re.sub(f"(?<=[{CJK}]) +(?=[{CJK}])", "", t)
        t = re.sub(f" +(?=[{CJK}])|(?<=[{CJK}]) +", "", t)
    if lang == "my":
        # Judson as eBible has it spaces a word off its particle where its
        # Strong's tags were; Burmese writes them together.
        t = re.sub(r" +([၊။])", r"\1", t)
    if lang == "vi":
        # The 1934 Bible notes the Hebrew number where the two differ, at the
        # head of a verse, "(022-44)", or inside one, "20-43"; ours is the
        # Hebrew number already. (A note that marks our next verse inside this
        # one is read before this, by SPLIT.)
        t = re.sub(r"^\(?\d{1,3}[-:]\d{1,3}\)?\s+", "", t)
    return t.strip()


def unmark(t):
    """What is left of the Vietnamese number notes once the verses are cut."""
    return re.sub(r"\s*\(?\b\d{1,3}-\d{1,3}\)?(?=\s|$)", "", t).strip()


def units(ed, book, kc, kv):
    """The edition's text for King James (kc, kv), and how many verses it covers."""
    t = ed.get(f"{kc}:{kv}")
    if t:
        return t, 1
    for k, x in ed.items():                     # inside a printed range, "29-30"
        c, _, r = k.partition(":")
        if c == str(kc) and "-" in r:
            a, b = map(int, r.split("-"))
            if a <= kv <= b:
                return x, (a, b)
    return None, 0


def cut(lang, text, weights):
    """Cut text into len(weights) pieces, each at a mark, sized as the weights are."""
    marks = CUT_AT[lang]
    spots = [i + 1 for i, c in enumerate(text) if c in marks and 0 < i < len(text) - 1]
    pieces, start, total, run = [], 0, sum(weights), 0
    for w in weights[:-1]:
        run += w
        aim = len(text) * run / total
        # The end of a sentence or a quotation is the likelier verse end, so a
        # mark after one counts as nearer than it is.
        def far(s):
            before = text[s - 2:s].strip()[-1:]
            return abs(s - aim) - (len(text) * 0.15 if before in ENDS + CLOSE else
                                   len(text) * 0.1 if before and before in SOFT.get(lang, "") else 0)
        best = min((s for s in spots if s > start), default=None, key=far)
        if best is None:
            return None
        while best < len(text) and text[best] in CLOSE:      # a closing quote stays with its words
            best += 1
        pieces.append(text[start:best].strip()); start = best
    pieces.append(text[start:].strip())
    pieces = [pieces[0]] + [p.lstrip("，、；：,;: ") for p in pieces[1:]]
    return pieces if all(pieces) else None


CLOSE = "」』”’）)\"'"
ENDS = "。！？.!?။"
ALL = versify.source_verses()
_EN = {}


def en_verse(book, c, v):
    if (book, c) not in _EN:
        _EN[(book, c)] = json.loads((ROOT / "output" / "en" / "json" / f"{slug(book)}_{c:02d}.json")
                                    .read_text(encoding="utf-8"))["verses"]
    return _EN[(book, c)].get(str(v), "x")


def chapter(lang, ed, english, book, ch, ours):
    """{verse: text} for our chapter, and the verses cut or taken from elsewhere."""
    new, how = {}, {}
    groups = {}                                  # one edition verse shared by several of ours
    for v in ours:
        kc, kv, lab = versify.to_kjv(book, ch, v)
        if lab == "title":
            groups.setdefault((kc, "title"), []).append(v)
            continue
        nums = [int(n) for n in re.findall(r"\d+", lab)] or [kv]
        if re.search(r"\d[–-]\d", lab):          # one of ours, two of theirs
            parts = [units(ed, book, kc, n)[0] for n in range(nums[0], nums[-1] + 1)]
            if all(parts):
                new[v] = " ".join(parts) if lang not in ("zh", "ja") else "".join(parts)
            continue
        text, span = units(ed, book, kc, nums[0])
        if text is None:
            continue
        if lab[-1] in "ab":
            # Two of ours share this one of theirs, and the other may be in the
            # next or last chapter (Numbers 25:19 is the start of their 26:1).
            other = [(c, x) for c, x in ALL[book] if (c, x) != (ch, v)
                     and versify.to_kjv(book, c, x)[:2] == (kc, kv)]
            pair = sorted([(ch, v)] + other[:1])
            pieces = cut(lang, text, [len(en_verse(book, c, x)) for c, x in pair]) if len(pair) == 2 else None
            at = AT.get((lang, book) + pair[-1]) if len(pair) == 2 else None
            if at and text.find(at) > 0:
                pieces = [text[:text.index(at)].strip(), text[text.index(at):].strip()]
            if pieces:
                new[v] = pieces[pair.index((ch, v))]; how[v] = "cut"
            continue
        key = (kc, nums[0]) if span == 1 else (kc, span)
        groups.setdefault(key, []).append(v)
        groups.setdefault(("_text", key), text)
    for key, vs in list(groups.items()):
        if key[0] == "_text":
            continue
        text = ed.get(f"{key[0]}:title") if key[1] == "title" else groups[("_text", key)]
        if not text:
            continue
        if isinstance(key[1], tuple):            # a printed range: cut it among its verses
            a, b = key[1]
            here = [v for v in vs]
            every = [v for v in ours if versify.to_kjv(book, ch, v)[0] == key[0]
                     and a <= versify.to_kjv(book, ch, v)[1] <= b]
            if len(every) == 1:
                new[every[0]] = text
                continue
            pieces = cut(lang, text, [len(english.get(v, "x")) for v in every])
            if pieces:
                for v, p in zip(every, pieces):
                    new[v] = p; how[v] = "cut"
            continue
        if len(vs) == 1:
            new[vs[0]] = text
        else:
            pieces = cut(lang, text, [len(english.get(v, "x")) for v in vs])
            if pieces:
                for v, p in zip(vs, pieces):
                    new[v] = p; how[v] = "cut"
    # A short title Hebrew keeps inside verse 1 ("Of David.") goes in front of it.
    if book == "Psalms" and ed.get(f"{ch}:title") and 1 in ours and versify.to_kjv(book, ch, 1)[2] != "title" and 1 in new:
        new[1] = ed[f"{ch}:title"] + " " + new[1]
    return new, how



def romans_end(ed):
    """The end of Romans, set to the verses it has here. The Freedom Bibles
    print the doxology after 14:23, as some manuscripts do; the Chinese and
    the Vietnamese give Erastus' greeting a verse of its own, 24, and have no
    24 of the older kind, the grace, which then comes from hand.json."""
    if ed.get("14:24") and not ed.get("16:25"):
        for i in range(3):
            ed[f"16:{25 + i}"] = ed[f"14:{24 + i}"]
    if ERASTUS.search(ed.get("16:24") or ""):
        ed["16:23"] = ed["16:23"] + " " * ed["16:23"][-1:].isascii() + ed.pop("16:24")


ERASTUS = re.compile("以拉都|Ê-rát")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--lang", required=True, help="a code in EDITIONS, or all")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    langs = list(EDITIONS) if a.lang == "all" else [a.lang]
    src = versify.source_verses()
    for lang in langs:
        eid, title = EDITIONS[lang]
        ed_all = edition(eid)
        mt = ROOT / "output" / f"{lang}-mt" / "json"
        if not mt.exists() and (ROOT / "output" / lang / "json").exists():
            if a.dry:
                mt = ROOT / "output" / lang / "json"
            else:
                # Our own translation is kept, under its own code, before anything is written.
                shutil.move(str(ROOT / "output" / lang), str(ROOT / "output" / f"{lang}-mt"))
        hp = ROOT / "targets" / lang / "hand.json"
        hand = json.loads(hp.read_text(encoding="utf-8")) if hp.exists() else {}
        written, hollow, borrowed, cuts = 0, [], 0, 0
        for meta in sorted(BOOKS.values(), key=lambda m: m["num"]):
            book = meta["name"]
            ed = {k: tidy(lang, t) for k, t in ed_all.get(book, {}).items()}
            if book == "Romans":
                romans_end(ed)
            chs = {}
            for c, v in src[book]:
                chs.setdefault(c, []).append(v)
            for ch, ours in chs.items():
                en = json.loads((ROOT / "output" / "en" / "json" / f"{slug(book)}_{ch:02d}.json")
                                .read_text(encoding="utf-8"))["verses"]
                english = {int(k): x for k, x in en.items()}
                new, how = chapter(lang, ed, english, book, ch, ours)
                mtp = mt / f"{slug(book)}_{ch:02d}.json"
                mine = json.loads(mtp.read_text(encoding="utf-8"))["verses"] if mtp.exists() else {}
                notes = []
                # Where a cut by length fell near a clean place, it is moved there.
                for (l, b, c, v), at in AT.items():
                    if (l, b, c) == (lang, book, ch) and how.get(v) == "cut" and new.get(v - 1):
                        whole = new[v - 1] + " " + new[v]
                        if at in whole and whole.index(at) > 0:
                            i = whole.index(at)
                            new[v - 1], new[v] = whole[:i].strip(), whole[i:].strip()
                for b, c, v in SPLIT + JOINED.get(lang, []):
                    # The edition's last verse holds our last two (3 John 14 and 15).
                    if (b, c) == (book, ch) and not new.get(v) and new.get(v - 1) and v - 1 not in how:
                        # The Vietnamese marks it inline, "1: 15" or "(12-18)".
                        m = re.search(rf"\s*\(?\b0*{c}[:-] ?{v}\)?\s+", new[v - 1])
                        if m:
                            new[v - 1], new[v] = new[v - 1][:m.start()].strip(), new[v - 1][m.end():].strip()
                            how[v - 1] = how[v] = "cut"
                            continue
                        at = AT.get((lang, b, c, v))
                        if at and at in new[v - 1]:
                            i = new[v - 1].index(at)
                            new[v - 1], new[v] = new[v - 1][:i].strip(), new[v - 1][i:].strip()
                            how[v - 1] = how[v] = "cut"
                            continue
                        if b == "Revelation" and (b, c, v) in SPLIT:
                            continue
                        pieces = cut(lang, new[v - 1], [len(english.get(v - 1, "x")), len(english.get(v, "x"))])
                        if pieces:
                            new[v - 1], new[v] = pieces; how[v - 1] = how[v] = "cut"
                gone = [v for v in ours if not new.get(v)]
                took = [v for v in gone if mine.get(str(v), "").strip()]
                for v in took:
                    new[v] = mine[str(v)]
                if took:
                    borrowed += len(took)
                    notes.append(f"- vv. {', '.join(map(str, took))}: not in {title}; this project's translation")
                # Neither the edition nor our translation has it: written by hand
                # (Claude), in targets/<code>/hand.json, and said so.
                set_ = [v for v in gone if v not in took and hand.get(f"{book} {ch}:{v}")]
                for v in set_:
                    new[v] = hand[f"{book} {ch}:{v}"]
                if set_:
                    notes.append(f"- vv. {', '.join(map(str, set_))}: not in {title}, nor yet translated here; "
                                 f"written by hand (Claude)")
                cut_here = sorted(v for v in how if how[v] == "cut")
                if cut_here:
                    cuts += len(cut_here)
                    notes.append(f"- vv. {', '.join(map(str, cut_here))}: one verse of {title}, divided "
                                 f"where our numbering divides it")
                if lang == "vi":
                    new = {k: unmark(t) for k, t in new.items()}
                empty = [v for v in ours if not new.get(v)]
                if empty:
                    hollow.append(f"{book} {ch}: {', '.join(map(str, empty))}")
                    continue
                written += 1
                if a.dry:
                    continue
                rec = {"book": book, "chapter": ch, "lang": lang, "verses": {str(v): new[v] for v in ours},
                       "notes": "\n".join(notes), "raw": "",
                       "engine": f"{title[0].upper() + title[1:]}, set to our verse numbers (eBible {eid})"}
                jp = ROOT / "output" / lang / "json" / f"{slug(book)}_{ch:02d}.json"
                jp.parent.mkdir(parents=True, exist_ok=True)
                jp.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
                mp = ROOT / "output" / lang / slug(book) / f"{slug(book)}_{ch:02d}.md"
                mp.parent.mkdir(parents=True, exist_ok=True)
                mp.write_text(T.render_md(meta, ch, {v: new[v] for v in ours}, rec["notes"]), encoding="utf-8")
        print(f"{lang}: {'would write' if a.dry else 'wrote'} {written} chapters of {title}; "
              f"{cuts} verses cut, {borrowed} taken from our own translation")
        for h in hollow[:30]:
            print("   left out, verse missing:", h)
        if len(hollow) > 30:
            print(f"   ... and {len(hollow) - 30} more chapters")


if __name__ == "__main__":
    main()
