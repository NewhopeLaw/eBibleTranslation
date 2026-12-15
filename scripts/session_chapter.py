#!/usr/bin/env python3
"""What an agent in a Claude Code session needs to write a chapter: the source
out, and the chapter back in, checked.

    session_chapter.py units --lang shn --verses 80      the chapters not yet written, in parcels
    session_chapter.py rules --lang shn                  the style rules, key terms and pinned names
    session_chapter.py source Ruth 1 --lang shn          the chapter as translate.py would put it to a model
    session_chapter.py save Ruth 1 draft.txt --lang shn  check a draft and write it to output/
    session_chapter.py names-out --lang shn --size 250   the names in our English, in batches to be spelled
    session_chapter.py names-in --lang shn               gather the spelled batches into names.map.json
    session_chapter.py doubts DIR --lang shn --parcels 16   the verses the translation model doubted, in parcels
    session_chapter.py mend DIR/parcel_01.out --lang shn    check the verses written again and set them in place
    session_chapter.py names-survey DIR --lang shn --verses 250   the verses with a name in them, in parcels
    session_chapter.py names-tally DIR --lang shn           one spelling per name, from what the agents found
    session_chapter.py names-apply DIR --lang shn           that spelling set into every chapter

Shan (Tai Yai) is the language this was written for. Neither chat model that
runs here can write it (README, "Target languages"), and the four chapters
Claude wrote for the trial were written by hand in a session, so nothing could
be run again and nothing checked them. This is the part of translate.py that
does not need Ollama, turned to face an agent instead: the same source text
and verse list, the same rules file, glossary and names, and the same rule that
a chapter is only written when every verse of the source is in it.

A draft is the model's reply as translate.py expects it: one "[n] text" per
verse, poetry on continuation lines, an optional "---" and notes. `save`
refuses, and writes nothing, when a verse is missing, when one has no letter of
the language's own, when one holds another script's letters or Latin ones, or
when one loops. The agent mends the draft and saves again.

The engine line in each chapter says who wrote it, and scripts/build_site.py
carries that to the reader's footer.
"""
import argparse
import collections
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import translate as T                                  # noqa: E402
from books import BOOKS, TARGETS, slug                 # noqa: E402

ROOT = T.ROOT
LOG_PATH = ROOT / "logs" / "session.jsonl"
# The Septuagint column is for a model that may misread a hard Hebrew line and
# has room to spare; here it would double what every agent reads.
T.CONFIG["consult_lxx"] = False
# A language that shares a Unicode block with another is told from it by its
# letters (see trial_lang.py's Shan plan, which these are taken from).
OWN = {"shn": "ၵ-ႊ", "ja-easy": "ぁ-ゖ"}
FOREIGN = {"shn": "ကခစဆညနဖဟအ"}
LATIN = re.compile(r"[A-Za-z]{2,}")
BY_NAME = {slug(m["name"]).lower(): c for c, m in BOOKS.items()}


RUBY = re.compile(r"\{([^{}|]+)\|([^{}|]+)\}")
KANJI = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff々]")


def basic_kanji():
    """The kanji Easy Japanese may write bare: the list in its rules file,
    read from there so the rule and the check cannot part."""
    rules = (ROOT / "prompts" / "targets" / "ja-easy.txt").read_text(encoding="utf-8")
    listed = re.search(r"ごく基本の漢字（(.*?)）", rules).group(1).replace("一〜十", "一二三四五六七八九十")
    return set(KANJI.findall(listed))


def furigana_faults(text, basic):
    """What is wrong with a verse's furigana: a reading over no kanji, a
    reading not in kana, or a kanji outside the basic list left without one."""
    faults = []
    for base, reading in RUBY.findall(text):
        if not KANJI.search(base):
            faults.append(f"{{{base}|{reading}}} has no kanji")
        if not re.fullmatch(r"[ぁ-ゖァ-ヺー・]+", reading):
            faults.append(f"{{{base}|{reading}}} reading not in kana")
    bare = sorted(set(KANJI.findall(RUBY.sub("", text))) - basic)
    if bare:
        faults.append("no furigana on " + "".join(bare))
    if "{" in RUBY.sub("", text) or "}" in RUBY.sub("", text):
        faults.append("a brace left open")
    return faults


def book_code(arg):
    if arg in BOOKS:
        return arg
    code = BY_NAME.get(arg.lower())
    if not code:
        raise SystemExit(f"unknown book {arg!r}")
    return code


def source(code):
    meta = BOOKS[code]
    return json.loads((T.NORM_DIR / f"{meta['num']:02d}_{slug(meta['name'])}.json").read_text(encoding="utf-8"))


def paths(lang, meta, ch):
    name = slug(meta["name"])
    return (T.out_dir(lang) / name / f"{name}_{int(ch):02d}.md", T.json_dir(lang) / f"{name}_{int(ch):02d}.json")


def units(lang, size):
    """The chapters still to write, in canonical order, a book at a time, in
    parcels of about `size` verses: one agent's sitting. A chapter longer than
    that is a parcel of its own."""
    out = []
    for code in sorted(BOOKS, key=lambda c: BOOKS[c]["num"]):
        chapters = source(code)["chapters"]
        cur, n = [], 0
        for ch in sorted(chapters, key=int):
            if paths(lang, BOOKS[code], ch)[0].exists():
                continue
            if cur and n + len(chapters[ch]) > size:
                out.append({"book": code, "chapters": cur, "verses": n})
                cur, n = [], 0
            cur.append(int(ch))
            n += len(chapters[ch])
        if cur:
            out.append({"book": code, "chapters": cur, "verses": n})
    return out


def save(lang, code, ch, draft, engine):
    meta = BOOKS[code]
    verses = source(code)["chapters"][str(int(ch))]
    expected = [v["v"] for v in verses]
    raw = Path(draft).read_text(encoding="utf-8-sig")
    parsed, notes, missing, extra = T.parse_output(raw, expected)
    own = re.compile(f"[{OWN[lang]}]") if lang in OWN else None
    foreign = re.compile(f"[{FOREIGN[lang]}]") if lang in FOREIGN else None
    wrong = []
    if missing:
        wrong.append(f"missing verses {missing}")
    empty = [n for n, t in parsed.items() if not t.strip()]
    if empty:
        wrong.append(f"empty verses {empty}")
    if own:
        bare = [n for n, t in parsed.items() if t.strip() and not own.search(t)]
        if bare:
            wrong.append(f"no {TARGETS[lang]['name']} letters in verses {bare}")
    if foreign:
        other = {n: "".join(sorted(set(foreign.findall(t)))) for n, t in parsed.items() if foreign.search(t)}
        if other:
            wrong.append(f"letters of another language in verses {other}")
    latin = [n for n, t in parsed.items() if LATIN.search(t)]
    if latin and not TARGETS[lang].get("latin"):
        wrong.append(f"Latin letters in verses {latin}")
    loops = [n for n, t in parsed.items() if T.find_loop(t)]
    if loops:
        wrong.append(f"verses that loop {loops}")
    if lang == "ja-easy":
        basic = basic_kanji()
        ruby = {n: f for n, t in parsed.items() if (f := furigana_faults(t, basic))}
        if ruby:
            wrong.append("furigana: " + "; ".join(f"v{n}: {', '.join(f)}" for n, f in sorted(ruby.items())))
    if wrong:
        print(f"NOT SAVED {meta['name']} {ch}: " + "; ".join(wrong))
        return 1
    md_path, json_path = paths(lang, meta, ch)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(T.render_md(meta, ch, parsed, notes), encoding="utf-8")
    json_path.write_text(json.dumps(
        {"book": meta["name"], "chapter": int(ch), "lang": lang,
         "verses": {str(k): v for k, v in sorted(parsed.items())},
         "notes": notes, "raw": raw, "engine": engine}, ensure_ascii=False, indent=1), encoding="utf-8")
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "book": meta["name"], "chapter": int(ch),
                            "lang": lang, "model": engine, "verses": len(parsed), "dropped": extra}) + "\n")
    print(f"saved {meta['name']} {ch}: {len(parsed)}/{len(expected)} verses"
          + (f" (dropped numbers the source has not: {extra})" if extra else ""))
    return 0


def english_names():
    """The proper names in our English: a capitalised word that is never met
    in lower case, and is met at least once away from the start of a sentence."""
    cap, low = collections.Counter(), collections.Counter()
    for f in sorted((ROOT / "output" / "en" / "json").glob("*.json")):
        for t in json.loads(f.read_text(encoding="utf-8"))["verses"].values():
            for m in re.finditer(r"(?<![.!?:;\"“‘'(\n] )(?<!^)\b[A-Z][a-z]+(?:-[A-Z]?[a-z]+)*", t):
                cap[m.group()] += 1
            low.update(re.findall(r"\b[a-z]+\b", t))
    return sorted(n for n in cap if not low[n.lower()])


def names_out(lang, size):
    parts = ROOT / "targets" / lang / "names.parts"
    parts.mkdir(parents=True, exist_ok=True)
    names = english_names()
    n = 0
    for i in range(0, len(names), size):
        n += 1
        (parts / f"in_{n:02d}.txt").write_text("\n".join(names[i:i + size]) + "\n", encoding="utf-8")
    print(json.dumps({"names": len(names), "batches": n}))


def names_in(lang, engine):
    parts = ROOT / "targets" / lang / "names.parts"
    own = re.compile(f"[{OWN[lang]}]") if lang in OWN else None
    table, lacking = {}, []
    for f in sorted(parts.glob("in_*.txt")):
        want = f.read_text(encoding="utf-8").split()
        out = parts / f.name.replace("in_", "out_").replace(".txt", ".json")
        got = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
        for name in want:
            v = str(got.get(name, "")).strip()
            # Latin letters mean the name was left in English, except in a
            # language that is written in them.
            if v and (not own or own.search(v)) and (TARGETS[lang].get("latin") or not LATIN.search(v)):
                table[name] = v
            else:
                lacking.append(name)
    (ROOT / "targets" / lang / "names.map.json").write_text(json.dumps(
        {"_comment": f"English name -> {TARGETS[lang]['name']} spelling, so every chapter agrees. Not taken from a "
                     f"published Bible: spelled by {engine} from the sound of the Hebrew and Greek, and unread by a "
                     "speaker. A name a reader knows otherwise is to be corrected here and in the chapters.",
         "names": dict(sorted(table.items()))}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(table)} names written" + (f", {len(lacking)} lacking: {lacking[:40]}" if lacking else ""))
    return 1 if lacking else 0


def doubted(lang):
    """{(book code, chapter): [verses]} the translation model named as doubtful
    the last time it wrote each chapter (logs/mt.jsonl, "doubt": no way of
    writing the verse read back near its English)."""
    by_name = {m["name"]: c for c, m in BOOKS.items()}
    last = {}
    for line in (ROOT / "logs" / "mt.jsonl").read_text(encoding="utf-8").splitlines():
        d = json.loads(line)
        if d.get("lang") == lang and "verses" in d and d.get("book") in by_name:
            last[(by_name[d["book"]], int(d["chapter"]))] = [int(n) for n in d.get("doubt") or []]
    return {k: v for k, v in last.items() if v}


def doubts(lang, folder, parcels, also):
    """The doubted verses, cut into `parcels` files of about the same size for
    as many agents. A chapter is in one parcel only, so no two agents write
    the same file. Each verse comes with its source, our English as an aid,
    what stands there now, and the verses either side as they stand, so the
    verse written again keeps their voice and their spelling of a name."""
    want = doubted(lang)
    for item in also:
        code, ch, n = item.split(".")
        want.setdefault((book_code(code), int(ch)), []).append(int(n))
    keys = sorted(want, key=lambda k: (BOOKS[k[0]]["num"], k[1]))
    total = sum(len(want[k]) for k in keys)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out, cur, n = [], [], 0
    for k in keys:
        cur.append(k)
        n += len(want[k])
        if n >= total / parcels and len(out) < parcels - 1:
            out.append(cur)
            cur, n = [], 0
    if cur:
        out.append(cur)
    sizes = []
    for i, part in enumerate(out, 1):
        lines = []
        for code, ch in part:
            meta = BOOKS[code]
            src = {v["v"]: v["text"] for v in source(code)["chapters"][str(ch)]}
            have = json.loads(paths(lang, meta, ch)[1].read_text(encoding="utf-8"))["verses"]
            eng = json.loads(paths("en", meta, ch)[1].read_text(encoding="utf-8"))["verses"]
            names = T.chapter_names(meta, ch, lang)
            lines += [f"## {code} {ch}", f"({meta['name']} {ch}; write again verses {sorted(set(want[(code, ch)]))})"]
            if names:
                lines.append("names, if the verses around do not already spell them: "
                             + "; ".join(f"{a} = {b}" for a, b in names.items()))
            for v in sorted(set(want[(code, ch)])):
                lines += ["", f"verse {v}", f"  source: {src.get(v, '')}", f"  our English: {eng.get(str(v), '')}",
                          f"  stands now (doubted): {have.get(str(v), '')}"]
                for w in (v - 1, v + 1):
                    if str(w) in have and w not in want[(code, ch)]:
                        lines.append(f"  verse {w} as it stands: {have[str(w)]}")
            lines.append("")
        (folder / f"parcel_{i:02d}.txt").write_text("\n".join(lines), encoding="utf-8")
        sizes.append(sum(len(set(want[k])) for k in part))
    print(json.dumps({"verses": total, "chapters": len(keys), "parcels": sizes}))


def mend(lang, answers, engine):
    """Set the verses an agent wrote again into their chapters. The answer
    file is the parcel's shape: a "## <book code> <chapter>" line, then
    "[n] text" for each verse written again. Each verse is checked as `save`
    checks a chapter; one that fails is left as it was and named, and the rest
    of its chapter is still mended. Nothing else in a chapter is touched; the
    chapter keeps its engine line and gains "mended", verse by verse, saying
    who wrote those."""
    own = re.compile(f"[{OWN[lang]}]") if lang in OWN else None
    foreign = re.compile(f"[{FOREIGN[lang]}]") if lang in FOREIGN else None
    want = doubted(lang)
    blocks, cur = [], None
    for line in Path(answers).read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"^##\s+(\S+)\s+(\d+)\s*$", line.strip())
        if m:
            cur = [book_code(m[1]), int(m[2]), []]
            blocks.append(cur)
        elif cur is not None:
            cur[2].append(line)
    done = refused = 0
    for code, ch, lines in blocks:
        meta = BOOKS[code]
        md_path, json_path = paths(lang, meta, ch)
        data = json.loads(json_path.read_text(encoding="utf-8"))
        expected = [v["v"] for v in source(code)["chapters"][str(ch)]]
        parsed, _, _, extra = T.parse_output("\n".join(lines), expected)
        good, bad = [], {}
        for n, t in parsed.items():
            t = t.strip("\n")
            why = ("empty" if not t.strip() else "no letters of the language" if own and not own.search(t)
                   else "letters of another language" if foreign and foreign.search(t)
                   else "Latin letters" if LATIN.search(t) and not TARGETS[lang].get("latin")
                   else "loops" if T.find_loop(t) else "")
            if why:
                bad[n] = why
            else:
                data["verses"][str(n)] = t
                data.setdefault("mended", {})[str(n)] = engine
                good.append(n)
        if good:
            json_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            md_path.write_text(T.render_md(meta, ch, {int(k): v for k, v in data["verses"].items()},
                                           data.get("notes", "")), encoding="utf-8")
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "book": meta["name"], "chapter": ch,
                                    "lang": lang, "model": engine, "mended": sorted(good)}) + "\n")
        left = sorted(set(want.get((code, ch), [])) - set(data.get("mended", {}) and map(int, data["mended"])))
        done += len(good)
        refused += len(bad)
        print(f"{meta['name']} {ch}: mended {sorted(good)}"
              + (f"; REFUSED {bad}" if bad else "") + (f"; not a verse of this chapter {extra}" if extra else "")
              + (f"; STILL TO WRITE {left}" if left else ""))
    print(f"{done} verses mended, {refused} refused")
    return 1 if refused else 0


# One spelling per name. A translation model spells a name as it comes: Haman
# three ways in Esther 5, Zadok three ways in 1 Chronicles 24. The names sheet
# (names.map.json) could settle it, but for Shan that sheet is a session's
# guess, and what the model writes most often for a name it has met many times
# - Israel, Judah, Jerusalem - is nearer what it read in Shan than the guess
# is. So agents say, verse by verse, how each name is spelled as the chapters
# stand; a name met at least NAME_SEEN times whose commonest spelling has
# NAME_SHARE of them keeps that spelling, and any other takes the sheet's.
NAME_SEEN, NAME_SHARE = 5, 0.6
NAME_TOKEN = re.compile(r"[A-Z][a-z]+(?:-[A-Z]?[a-z]+)*")


def by_model(lang, meta, ch):
    """Whether the translation model wrote this chapter (not an agent)."""
    d = json.loads(paths(lang, meta, ch)[1].read_text(encoding="utf-8"))
    return "Claude" not in d.get("engine", "")


def names_survey(lang, folder, size):
    names = set(english_names())
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    parcels, cur, n = [], [], 0
    for code in sorted(BOOKS, key=lambda c: BOOKS[c]["num"]):
        meta = BOOKS[code]
        for ch in sorted(source(code)["chapters"], key=int):
            if not paths(lang, meta, ch)[1].exists() or not by_model(lang, meta, ch):
                continue
            have = json.loads(paths(lang, meta, ch)[1].read_text(encoding="utf-8"))["verses"]
            eng = json.loads(paths("en", meta, ch)[1].read_text(encoding="utf-8"))["verses"]
            lines = []
            for v in sorted(have, key=int):
                found = sorted(set(NAME_TOKEN.findall(eng.get(v, ""))) & names)
                if found:
                    lines += [f"{v}\t{', '.join(found)}", f"  en: {eng[v]}", f"  {lang}: {have[v]}"]
            if not lines:
                continue
            cur += [f"## {code} {int(ch)}"] + lines + [""]
            n += len(lines) // 3
            if n >= size:
                parcels.append(cur)
                cur, n = [], 0
    if cur:
        parcels.append(cur)
    for i, part in enumerate(parcels, 1):
        (folder / f"names_{i:03d}.txt").write_text("\n".join(part), encoding="utf-8")
    print(json.dumps({"parcels": len(parcels)}))


def names_found(lang, folder, settle=120):
    """[[code, ch, verse, English name, spelling found, spelling now]], kept in
    DIR/found.json so the work can be taken in as it arrives: an agent's file
    is read once it has lain still for `settle` seconds, each line is checked
    (the spelling must be in the verse as it stands), and a line already taken
    in is not taken twice. "Spelling now" starts as the spelling found and is
    moved by names-apply, so a tally still counts what the model wrote after
    the text has been respelled, and a later tally that changes its mind can
    find what an earlier one set."""
    state_path = Path(folder) / "found.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {"files": {}, "found": []}
    known = {tuple(r[:5]) for r in state["found"]}
    lost = 0
    for f in sorted(Path(folder).glob("names_*.out")):
        mtime = f.stat().st_mtime
        if state["files"].get(f.name) == mtime or time.time() - mtime < settle:
            continue
        code = ch = have = None
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            m = re.match(r"^##\s+(\S+)\s+(\d+)\s*$", line.strip())
            if m:
                code, ch = book_code(m[1]), int(m[2])
                have = json.loads(paths(lang, BOOKS[code], ch)[1].read_text(encoding="utf-8"))["verses"]
                continue
            parts = [x.strip() for x in line.split("\t")]
            if have is None or len(parts) != 3 or not parts[2] or parts[2] == "-":
                continue
            key = (code, ch, parts[0], parts[1], parts[2])
            if key in known:
                continue
            if parts[2] in have.get(parts[0], ""):
                state["found"].append(list(key) + [parts[2]])
                known.add(key)
            else:
                lost += 1
        state["files"][f.name] = mtime
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return state, lost


def names_canon(lang, found):
    sheet = json.loads((ROOT / "targets" / lang / "names.map.json").read_text(encoding="utf-8"))["names"]
    seen = collections.defaultdict(collections.Counter)
    for _, _, _, name, spelling, _ in found:
        seen[name][spelling] += 1
    canon, how = {}, collections.Counter()
    for name in sorted(set(seen) | set(sheet)):
        total = sum(seen[name].values())
        top, n = seen[name].most_common(1)[0] if total else ("", 0)
        if total >= NAME_SEEN and n / total >= NAME_SHARE:
            canon[name], kind = top, "the model's commonest"
        elif name in sheet:
            canon[name], kind = sheet[name], "the sheet's"
        elif total:
            canon[name], kind = top, "the model's commonest, for want of a sheet entry"
        else:
            continue
        how[kind] += 1
    return canon, seen, how


def names_tally(lang, folder):
    state, lost = names_found(lang, folder)
    found = state["found"]
    canon, seen, how = names_canon(lang, found)
    (Path(folder) / "canon.json").write_text(json.dumps(
        {"canon": canon, "seen": {k: dict(v.most_common()) for k, v in seen.items()}}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    change = sum(1 for r in found if canon.get(r[3]) and canon[r[3]] != r[5])
    print(json.dumps({"files taken in": len(state["files"]), "occurrences": len(found),
                      "not in their verse (dropped)": lost, "names": len(canon),
                      "spelling from": dict(how), "occurrences to respell": change}, ensure_ascii=False))


def names_apply(lang, folder, engine):
    """Set the one spelling into every chapter, as far as the agents' work has
    come in; run again as more arrives. In a chapter the model wrote, each
    spelling an agent found is replaced in its own verse and nowhere else. In
    a chapter an agent wrote, which follows the sheet, the sheet's spelling is
    replaced by the new one wherever it stands. Then the sheet itself is
    rewritten, so the two agree from here on."""
    state, _ = names_found(lang, folder)
    found = state["found"]
    canon, _, _ = names_canon(lang, found)
    sheet_path = ROOT / "targets" / lang / "names.map.json"
    sheet = json.loads(sheet_path.read_text(encoding="utf-8"))
    by_chapter = collections.defaultdict(list)
    for r in found:
        if canon.get(r[3]) and canon[r[3]] != r[5]:
            by_chapter[(r[0], r[1])].append(r)
    moved = {old: canon[name] for name, old in sheet["names"].items() if canon.get(name) and canon[name] != old}
    verses = chapters = 0
    for code in sorted(BOOKS, key=lambda c: BOOKS[c]["num"]):
        meta = BOOKS[code]
        for ch in sorted(source(code)["chapters"], key=int):
            md_path, json_path = paths(lang, meta, ch)
            if not json_path.exists() or not (moved or (code, int(ch)) in by_chapter):
                continue
            data = json.loads(json_path.read_text(encoding="utf-8"))
            before = dict(data["verses"])
            if "Claude" in data.get("engine", ""):
                for v, t in data["verses"].items():
                    for old in sorted(moved, key=len, reverse=True):
                        if old in t:
                            t = t.replace(old, moved[old])
                    data["verses"][v] = t
            else:
                for r in sorted(by_chapter.get((code, int(ch)), []), key=lambda r: -len(r[5])):
                    if r[5] in data["verses"].get(r[2], ""):
                        data["verses"][r[2]] = data["verses"][r[2]].replace(r[5], canon[r[3]])
                        r[5] = canon[r[3]]
            changed = [v for v in data["verses"] if data["verses"][v] != before[v]]
            if changed:
                data["names_set"] = engine
                json_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                md_path.write_text(T.render_md(meta, ch, {int(k): t for k, t in data["verses"].items()},
                                               data.get("notes", "")), encoding="utf-8")
                verses += len(changed)
                chapters += 1
    (Path(folder) / "found.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    sheet["names"] = dict(sorted({**sheet["names"], **canon}.items()))
    if "Revised" not in sheet.get("_comment", ""):
        sheet["_comment"] = (sheet.get("_comment", "") + " Revised " + time.strftime("%Y-%m-%d") + ": a name the "
                             "translation model spelled one way at least " + str(NAME_SEEN) + " times keeps the "
                             "model's spelling (scripts/session_chapter.py, names-tally).")
    sheet_path.write_text(json.dumps(sheet, ensure_ascii=False, indent=1), encoding="utf-8")
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "lang": lang, "model": engine,
                            "names_set": {"verses": verses, "chapters": chapters, "files": len(state["files"])}}) + "\n")
    print(f"{len(state['files'])} files in: {verses} verses respelled in {chapters} chapters; "
          f"sheet has {len(sheet['names'])} names")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=["units", "rules", "source", "save", "names-out", "names-in", "doubts", "mend", "names-survey", "names-tally", "names-apply"])
    ap.add_argument("book", nargs="?")
    ap.add_argument("chapter", nargs="?")
    ap.add_argument("draft", nargs="?")
    ap.add_argument("--lang", default="shn")
    ap.add_argument("--verses", type=int, default=80, help="units: verses to a parcel")
    ap.add_argument("--size", type=int, default=250, help="names-out: names to a batch")
    ap.add_argument("--parcels", type=int, default=16, help="doubts: how many files to cut the work into")
    ap.add_argument("--also", default="", help="doubts: more verses to write again, e.g. 1Chr.4.26,Ps.23.4")
    ap.add_argument("--engine", default="Claude, an agent in a Claude Code session, from the Hebrew and Greek")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.what == "units":
        print(json.dumps(units(a.lang, a.verses)))
    elif a.what == "rules":
        print(T.build_system_prompt(a.lang))
    elif a.what == "names-out":
        names_out(a.lang, a.size)
    elif a.what == "names-in":
        sys.exit(names_in(a.lang, a.engine))
    elif a.what == "doubts":
        doubts(a.lang, a.book, a.parcels, [x for x in a.also.split(",") if x])
    elif a.what == "mend":
        sys.exit(mend(a.lang, a.book, a.engine))
    elif a.what == "names-survey":
        names_survey(a.lang, a.book, a.verses)
    elif a.what == "names-tally":
        names_tally(a.lang, a.book)
    elif a.what == "names-apply":
        names_apply(a.lang, a.book, a.engine)
    else:
        code = book_code(a.book)
        if a.what == "source":
            verses = source(code)["chapters"][str(int(a.chapter))]
            print(T.build_user_prompt(BOOKS[code], a.chapter, verses, None, a.lang))
        else:
            sys.exit(save(a.lang, code, a.chapter, a.draft, a.engine))


if __name__ == "__main__":
    main()
