#!/usr/bin/env python3
"""Live translation dashboard.

    python scripts/live.py            # http://localhost:8766

Runs the same driver as translate.py (same prompts, outputs, resume, logs)
but streams every token from Ollama to a browser page as it is generated,
with progress, tokens/sec and a log of finished chapters. Start/stop runs
from the page in any target language; while idle the page is a browser for
every chapter's original text and whatever translations exist.
Pure standard library, no server beyond this one file.
"""
import hashlib
import json
import os
import queue
import re
import sys
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).parent))
import translate as T                                                  # noqa: E402
from books import BOOKS, DEFAULT_TARGET, LANGS, MIXED, TARGETS, slug, verse_lang   # noqa: E402
import lang_menu   # noqa: E402
import readaloud as RA                                                 # noqa: E402
import ask as ASK                                                      # noqa: E402

PORT = 8766
ROOT = T.ROOT
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)      # never flash a console at the user


class StopRun(Exception):
    pass


# ---------------------------------------------------------------- state / bus
LOCK = threading.Lock()
SUBS: list[queue.Queue] = []
STOP = threading.Event()
STATE = {
    "running": False, "model": T.CONFIG["model"], "status": "idle", "target": None,
    "current": None,        # {book, chapter, verses, lang, target, src, started, text, tokens}
    "recent": [],           # last finished chapters, newest first
    "last": None,           # the most recently finished chapter (same shape as current)
    "session": {"chapters": 0, "tokens": 0, "seconds": 0.0},   # since this server started
    "error": None,
    "watch": None,          # a job's chapter being written (watch_jobs), shaped as current is
}
NAME2META = {m["name"]: m for m in BOOKS.values()}
_norm_cache = {}
STARTED = time.time()          # so the work counter can say what this session cost


def publish(ev: dict):
    data = json.dumps(ev, ensure_ascii=False)
    with LOCK:
        dead = []
        for q in SUBS:
            try:
                q.put_nowait(data)
            except queue.Full:
                dead.append(q)
        for q in dead:
            SUBS.remove(q)


def norm_chapters(meta):
    key = slug(meta["name"])
    if key not in _norm_cache:
        f = ROOT / "sources" / "normalized" / f"{meta['num']:02d}_{key}.json"
        _norm_cache[key] = json.loads(f.read_text(encoding="utf-8"))["chapters"] if f.exists() else {}
    return _norm_cache[key]


def source_verses(book_name, ch):
    """[{v, text, lang}] of the original-language chapter (comparison view)."""
    meta = NAME2META.get(book_name)
    if not meta:
        return []
    return [{"v": v["v"], "text": v["text"], "lang": verse_lang(meta, v), **({"lxx": v["lxx"]} if v.get("lxx") else {})}
            for v in norm_chapters(meta).get(str(ch), [])]


def translated_chapters(meta, lang):
    name = slug(meta["name"])
    return sorted(int(f.stem.rsplit("_", 1)[1]) for f in T.json_dir(lang).glob(f"{name}_*.json"))


def chapter_counts(lang):
    """{code: (done, total)} for one target language."""
    return {code: (len(translated_chapters(meta, lang)), len(norm_chapters(meta)))
            for code, meta in BOOKS.items()}


_life = {"mtime": None, "data": None}


FROM_ZH_JOB = {"hak": "hakka-text", "nan": "taiwanese-text"}


def hakka_line(r):
    """A translate.jsonl line written by scripts/from_zh.py (the Hakka or the
    Taiwanese made from our Mandarin). Its chapter counts as a translation,
    but its model calls are a TTS processing job's (FROM_ZH_JOB) and are
    counted with the model work, not here."""
    return str(r.get("model") or "").startswith("zh+table")


def lifetime():
    """Totals over every chapter ever logged in logs/translate.jsonl (the
    Hakka job's chapters counted, its tokens left to work_tokens)."""
    p = T.LOG_PATH
    if not p.exists():
        return {"chapters": 0, "output_tokens": 0, "prompt_tokens": 0, "seconds": 0, "tps": None, "by_lang": {}}
    m = p.stat().st_mtime
    if _life["mtime"] != m:
        d = {"chapters": 0, "output_tokens": 0, "prompt_tokens": 0, "seconds": 0.0, "by_lang": {}}
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            lg = r.get("lang", "en")
            d["chapters"] += 1
            d["by_lang"][lg] = d["by_lang"].get(lg, 0) + 1
            if hakka_line(r):
                continue
            d["output_tokens"] += r.get("output_tokens") or 0
            d["prompt_tokens"] += r.get("prompt_tokens") or 0
            d["seconds"] += r.get("seconds") or 0
        d["tps"] = round(d["output_tokens"] / d["seconds"], 1) if d["seconds"] else None
        _life.update(mtime=m, data=d)
    return _life["data"]


def snapshot(lang=DEFAULT_TARGET):
    lang = lang if lang in TARGETS else DEFAULT_TARGET
    counts = chapter_counts(lang)
    books = [{"code": c, "name": BOOKS[c]["name"], "num": BOOKS[c]["num"],
              "testament": BOOKS[c]["testament"], "done": counts[c][0], "total": counts[c][1]}
             for c in sorted(BOOKS, key=lambda c: BOOKS[c]["num"])]
    with LOCK:
        s = dict(STATE)
        s["current"] = dict(STATE["current"]) if STATE["current"] else None
        s["watch"] = dict(STATE["watch"]) if STATE["watch"] else None
    s["lang"] = lang
    s["books"] = books
    s["bible_done"] = sum(b["done"] for b in books)
    s["bible_total"] = sum(b["total"] for b in books)
    s["targets"] = {c: {"name": t["name"], "native": t["native"],
                        "done": len(list(T.json_dir(c).glob("*.json")))} for c, t in TARGETS.items()}
    s["lifetime"] = lifetime()
    ss = s["session"]
    ss["tps"] = round(ss["tokens"] / ss["seconds"], 1) if ss["seconds"] else None
    return s


# ------------------------------------------------------------- driver hooks
def on_token(tok: str):
    if STOP.is_set():
        raise StopRun()
    with LOCK:
        cur = STATE["current"]
        if cur:
            cur["text"] += tok
            cur["tokens"] += 1
    publish({"type": "token", "t": tok})


def on_event(ev: dict):
    kind = ev["type"]
    if kind == "start":
        if STOP.is_set():
            raise StopRun()
        ev["src"] = source_verses(ev["book"], ev["chapter"])
        meta = NAME2META[ev["book"]]
        ev["chapters"] = sorted(norm_chapters(meta), key=int)          # for the chapter strip
        ev["translated"] = translated_chapters(meta, ev["target"])
        with LOCK:
            STATE["current"] = {"book": ev["book"], "chapter": ev["chapter"], "target": ev["target"],
                                "verses": ev["verses"], "lang": ev["lang"], "src": ev["src"],
                                "chapters": ev["chapters"], "translated": ev["translated"],
                                "started": time.time(), "text": "", "tokens": 0}
            STATE["status"] = f"translating {ev['book']} {ev['chapter']} → {TARGETS[ev['target']]['name']}"
    elif kind == "retry":
        with LOCK:
            cur = STATE["current"]
            if cur:
                cur["text"] += "\n\n--- retry: " + (
                    f"looped on {ev['loop']!r} " if ev.get("loop") else "") + (
                    f"missing {ev['missing']} " if ev["missing"] else "") + (
                    f"extra {ev['extra']}" if ev["extra"] else "") + "---\n\n"
    elif kind == "done":
        with LOCK:
            rec = {k: ev[k] for k in ("book", "chapter", "got", "expected", "seconds",
                                      "tokens", "attempts", "status", "target")}
            rec["tps"] = round(ev["tokens"] / ev["seconds"], 1) if ev.get("tokens") and ev["seconds"] else None
            STATE["recent"].insert(0, rec)
            del STATE["recent"][40:]
            ss = STATE["session"]
            ss["chapters"] += 1
            ss["tokens"] += ev.get("tokens") or 0
            ss["seconds"] += ev["seconds"]
            STATE["last"] = STATE["current"]     # keeps the comparison viewable after the run
            STATE["current"] = None
    publish(ev)


def worker(book, chapters, all_books, force, lang):
    """One run. A whole-Bible run keeps going until Stop: every chapter of
    every book (and, with lang == "all", the whole Bible in each target
    language in turn, English first), skipping what exists; a failure (Ollama
    down, bad output) is reported, waited out and retried rather than ending
    the run."""
    T.on_token, T.on_event = on_token, on_event
    langs = list(TARGETS) if lang == "all" else [lang]
    if lang == "all":
        # As translate.py's own --lang all does: a target with an "mt" code is
        # written by mt_translate.py from the English and has no chat-model
        # prompt (Sgaw Karen has none at all, and asking for its prompt killed
        # the whole run before a chapter was written), and a language still on
        # trial has no model chosen for it yet.
        langs = [lg for lg in langs if not TARGETS[lg].get("mt") and not TARGETS[lg].get("trial")]
    systems = {}
    final = "error"                              # what the dashboard shows if setup dies outright
    try:
        for lg in langs:
            systems[lg] = T.build_system_prompt(lg)
        books = sorted(BOOKS, key=lambda c: BOOKS[c]["num"])
        # language-major: finish the whole Bible in the first language before the next
        jobs = [(code, lg) for lg in langs for code in (books if all_books else [book])]
        i, failures, wait = 0, 0, 15
        while i < len(jobs):
            if STOP.is_set():
                raise StopRun()
            code, lg = jobs[i]
            try:
                T.run_book(code, None if all_books else (chapters or None), systems[lg], force, lg)
                i, failures, wait = i + 1, 0, 15
            except StopRun:
                raise
            except Exception as e:               # noqa: BLE001 — keep going, resume skips finished chapters
                failures += 1
                msg = f"{BOOKS[code]['name']} [{lg}]: {type(e).__name__}: {e} — retry {failures} in {wait}s"
                print("run error:", msg, file=sys.stderr)
                with LOCK:
                    STATE["status"] = "retrying"
                    STATE["current"] = None
                publish({"type": "warn", "message": msg})
                if STOP.wait(wait):
                    raise StopRun()
                wait = min(wait * 2, 300)
        final = "finished"
    except StopRun:
        final = "stopped"
    except (Exception, SystemExit) as e:         # noqa: BLE001 — only setup failures land here;
        final = "error"                          # build_system_prompt reports missing files by SystemExit
        with LOCK:
            STATE["error"] = f"{type(e).__name__}: {e}"
        print(f"run error: {e!r}", file=sys.stderr)
    finally:
        T.on_token = T.on_event = None
        with LOCK:
            STATE["running"] = False
            STATE["status"] = final
            STATE["current"] = None
        publish({"type": "run", "status": final, "error": STATE["error"]})


def start_run(req: dict) -> str | None:
    with LOCK:
        if STATE["running"]:
            return "already running"
        book = req.get("book") or ""
        lang = req.get("lang") or DEFAULT_TARGET
        all_books = book in ("", "ALL")
        if not all_books and book not in BOOKS:
            return f"unknown book {book!r}"
        if lang != "all" and lang not in TARGETS:
            return f"unknown target language {lang!r}"
        STOP.clear()
        STATE.update(running=True, status="starting", error=None, current=None, target=lang,
                     run={"book": "all books" if all_books else book, "chapters": req.get("chapters") or "",
                          "lang": "all languages" if lang == "all" else TARGETS[lang]["name"]})
    threading.Thread(target=worker, daemon=True,
                     args=(book, (req.get("chapters") or "").strip(), all_books,
                           bool(req.get("force")), lang)).start()
    publish({"type": "run", "status": "starting"})
    return None


# ------------------------------------------------------------- the model
# The model is named once, in config.json, and read from there by this
# dashboard's runs and by every study job when it starts. Changing it used to
# mean editing the file and restarting; the header now offers the models
# Ollama has on disk instead. What is written is the one line in config.json,
# so the choice outlives this server; T.CONFIG is changed in place, so the next
# chapter this dashboard translates uses it. A job already running keeps the
# model it started with - it read the file when it began.
def ollama_base():
    return T.CONFIG["api_url"].split("/api/")[0]


def local_models():
    """What Ollama has on disk, what it holds in memory, and what config.json names."""
    try:
        with urllib.request.urlopen(ollama_base() + "/api/tags", timeout=3) as r:
            tags = json.load(r).get("models", [])
        with urllib.request.urlopen(ollama_base() + "/api/ps", timeout=3) as r:
            loaded = {m["name"] for m in json.load(r).get("models", [])}
    except Exception as e:                                             # noqa: BLE001
        return {"ok": False, "error": f"Ollama is not answering ({e})", "model": T.CONFIG["model"], "models": []}
    models = [{"name": m["name"], "gb": round(m.get("size", 0) / 1e9, 1), "loaded": m["name"] in loaded}
              for m in sorted(tags, key=lambda m: m["name"])]
    return {"ok": True, "model": T.CONFIG["model"], "models": models}


def set_model(name):
    """Switch the chat model; the error string if it cannot be done now."""
    name = (name or "").strip()
    if not name:
        return "no model named"
    with LOCK:
        if STATE["running"]:
            return "a run is in progress - stop it before changing the model"
    have = local_models()
    if have["ok"] and name not in {m["name"] for m in have["models"]}:
        return f"Ollama has no model {name!r} - ollama pull it first"
    path = ROOT / "config.json"
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(r'("model"\s*:\s*")[^"]*(")', lambda m: m.group(1) + name + m.group(2), text, count=1)
    if n != 1:
        return "config.json has no \"model\" line to change"
    path.write_text(new, encoding="utf-8")            # only that line: the notes and the layout stay
    T.CONFIG["model"] = name
    with LOCK:
        STATE["model"] = name
    publish({"type": "model", "model": name})
    print(f"model: now {name}")
    return None


def chapter_payload(code, ch, lang):
    """Source + every existing translation of one chapter, for browsing."""
    meta = BOOKS.get(code)
    if not meta:
        return None
    src = source_verses(meta["name"], ch)
    if not src:
        return None
    langs = {s["lang"] for s in src}
    name = slug(meta["name"])
    translations = {}
    for t in TARGETS:
        jp = T.json_dir(t) / f"{name}_{int(ch):02d}.json"
        if jp.exists():
            d = json.loads(jp.read_text(encoding="utf-8"))
            translations[t] = {"verses": d["verses"], "notes": d.get("notes", ""), "engine": d.get("engine", "")}
    return {"code": code, "book": meta["name"], "chapter": int(ch),
            "chapters": sorted(norm_chapters(meta), key=int),
            "translated": translated_chapters(meta, lang if lang in TARGETS else DEFAULT_TARGET),
            "lang": next(iter(langs)) if len(langs) == 1 else "mixed",
            "src": src, "verses": len(src), "translations": translations}


# The study layers, smallest unit of language first: the written forms, then
# words, then the dictionary words behind them, then meaning, then the notes
# that hang off a verse. Each entry: key in the manifest or the work queue.
LAYERS = [
    ("translations", "translations by a taught model", [
        ("karen", "Sgaw Karen, from our English, by the model taught on the Karen Bible", "job:translate-ksw"),
        ("burmese", "Burmese, from our English, by NLLB-200", "job:translate-my"),
        ("shan", "Shan (Tai Yai), from our English, by NLLB-200; Genesis to 2 Samuel 13 were written by Claude "
                 "agents from the Hebrew", "job:translate-shn"),
    ]),
    # Not a study layer: the voices, and the Hakka text the Hakka voice reads.
    # Each is a long job of its own, started and stopped here (work.py keeps
    # them out of the overnight queue), and none has a view in the reader.
    ("tts", "TTS processing", [
        ("hakka-translation", "Hakka made from our Mandarin by word replacement, then mended by the model "
                              "(scripts/hakka_from_zh.py --all, New Testament first)", "job:hakka-text"),
        ("hakka-reading", "every Hakka chapter read aloud with the FormoSpeech Sixian voice, into audio/hak "
                          "(scripts/hakka_speech.py --all); a chapter changed since it was read is read again",
         "job:hakka-voice"),
        ("taiwanese-translation", "Taiwanese made from our Mandarin by word replacement, then mended by the model "
                                  "(scripts/taiwanese_from_zh.py --all, New Testament first)", "job:taiwanese-text"),
        ("taiwanese-reading", "every Taiwanese chapter read aloud with the SuíSiann voice (ga642381's Tacotron2), "
                              "into audio/nan (scripts/taiwanese_speech.py --all)", "job:taiwanese-voice"),
        ("karen-voice", "the Sgaw Karen voice being taught (NGAW KAREN TTS/train_mms.py): carries the newest run "
                        "on from its last checkpoint to the epochs it was set for", "job:karen-voice"),
        ("taiwanese-student", "the phone-sized Taiwanese voice, taught by the recordings (scripts/taiwanese_student.py): "
                              "carries the newest run on, at full speed, to the minutes it was set for",
         "job:taiwanese-student"),
        ("hakka-student", "the phone-sized Hakka voice, taught by the Sixian recordings (scripts/hakka_student.py): "
                          "carries the newest run on, at full speed, to the minutes it was set for",
         "job:hakka-student"),
    ]),
    ("forms", "letters and forms", [
        ("lexeme-inventory", "word forms analysed", "job:lexemes"),
    ]),
    ("words", "words", [
        ("morphology", "every word parsed and glossed", None),
        ("clause-data", "each word's part in its clause", None),
        ("search-index", "every word found in every verse", None),
        ("topics", "the words a verse does not use, so it can still be found", "job:topics"),
        ("entries", "the study layers, reachable from the search box", None),
    ]),
    ("lexemes", "lexemes", [
        ("concordance", "every occurrence of every lexeme", None),
        ("lexicon-brief", "the reference lexicon", None),
        ("lexicon", "our own lexicon, written from the text", "job:lexicon"),
    ]),
    ("meaning", "meaning", [
        ("fields", "lexemes sorted into fields of meaning", "job:domains"),
        ("lexicon-translated", "our lexicon in the target languages", "job:lexicon-translations"),
    ]),
    ("themes", "themes", [
        ("themes", "what the chapters are about", "job:themes"),
        ("theme-names", "each theme named in the language of the text", "job:theme-names"),
    ]),
    ("arguments", "arguments", [
        ("book-arguments", "what each book argues", "job:book-arguments"),
        ("trajectories", "how a theme develops across the canon", "job:trajectories"),
    ]),
    ("notes", "notes on a verse", [
        ("text-notes", "readings of the editions and the scribes", None),
        ("cross-references", "verses that speak to each other", None),
        ("parallels", "passages that share their wording", None),
        ("places", "where it happens", None),
        ("people", "who everyone is, and who they came from", "job:people"),
        ("chronology", "what the text counts", None),
    ]),
]


WORKERS: dict = {}                      # job name -> Popen, for the jobs this dashboard started


def work_jobs():
    """The queue's job table: {name: (what, done, total, command)}."""
    import importlib
    try:
        w = importlib.import_module("work")
        importlib.reload(w)
        return {name: (what, done, total, cmd) for name, what, done, total, cmd in w.jobs()}
    except Exception as e:                                  # noqa: BLE001
        print(f"work queue unavailable: {e}")
        return {}


# A job can also have been started from a terminal or by start_work.cmd. The
# dashboard finds those by looking at what the running python processes are, so
# the buttons can stop them too — the point of the buttons is to free the GPU.
SCRIPT_JOB = {"build_lexemes.py": "lexemes", "build_lexicon.py": "lexicon", "build_domains.py": "domains",
              "build_themes.py": "themes", "build_index.py": "search-index",
              "build_topics.py": "topics", "build_people.py": "people",
              "build_entries.py": "entries", "mt_translate.py": "translate-ksw",
              "hakka_from_zh.py": "hakka-text", "hakka_speech.py": "hakka-voice",
              "taiwanese_from_zh.py": "taiwanese-text", "taiwanese_speech.py": "taiwanese-voice"}
_scan = {"at": 0.0, "found": {}}


def foreign_jobs():
    """{job name: [pid, ...]} for our jobs running outside this dashboard.

    Read in-process with psutil so nothing is spawned: shelling out here would
    flash a console window at the user every time the bar refreshed.
    """
    if time.time() - _scan["at"] < 10:
        return _scan["found"]
    found = {}
    try:
        import psutil
    except ImportError:
        _scan.update(at=time.time(), found=found)
        return found
    mine = {proc.pid for proc in WORKERS.values() if proc.poll() is None}
    me = os.getpid()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            info = proc.info
            if info["pid"] in mine or info["pid"] == me:
                continue
            if not (info["name"] or "").lower().startswith("python"):
                continue
            cmd = " ".join(info["cmdline"] or ())
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        # A job started from a terminal inside the project is run as
        # "python scripts/build_topics.py", and its command line never mentions
        # the project at all. Matching on the text alone made those jobs
        # invisible here: the bar showed nothing and the stop button, whose
        # whole purpose is to free the GPU, had nothing to stop. Where the
        # process is running says it when the command line does not.
        if "eBibleTranslation" not in cmd:
            try:
                if not str(proc.cwd()).startswith(str(ROOT)):
                    continue
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
        job = None
        for script, name in SCRIPT_JOB.items():
            if script in cmd:
                job = name
                break
        if "build_theology.py" in cmd:
            job = "trajectories" if "--trajectories" in cmd else "book-arguments"
        elif "mt_translate.py" in cmd:
            # One script writes Karen, Burmese and Shan, and which it is writing
            # is in --lang: a Burmese run used to show as Karen's, under a stop
            # button that said Karen.
            m = re.search(r"--lang[\s=]+(\S+)", cmd)
            job = f"translate-{m.group(1)}" if m else None
        elif "translate_lexicon.py" in cmd:
            m = re.search(r"--lang\s+(\S+)", cmd)
            job = f"lexicon-{m.group(1)}" if m else None
        elif "work.py" in cmd and "--only" not in cmd and "--list" not in cmd:
            job = "queue"
        elif "train_mms.py" in cmd and "--train" in cmd:      # --say only reads a line aloud
            job = "karen-voice"
        elif "taiwanese_student.py" in cmd and " train" in cmd:   # say, check and export are not the job
            job = "taiwanese-student"
        elif "hakka_student.py" in cmd and " train" in cmd:
            job = "hakka-student"
        if job:
            found.setdefault(job, []).append(info["pid"])
    _scan.update(at=time.time(), found=found)
    return found


def worker_running(job):
    proc = WORKERS.get(job)
    if proc is not None and proc.poll() is None:
        return True
    return bool(foreign_jobs().get(job))


RUN_MARK = "--- started by the dashboard"   # a job's log, where each run begins (job_log_tail)


def work_start(job, table=None):
    """Run one job in its own process, so it can be stopped on its own, and keep
    it running (supervise) until it is done or stopped here."""
    if worker_running(job):
        return "already running"
    table = table or work_jobs()
    if job not in table:
        return f"unknown job {job!r}"
    if job not in WANTED:
        WANTED.add(job)
        MON[job] = {"restarts": [], "next": None}
        save_wanted()
    MON.setdefault(job, {"restarts": [], "next": None}).update(since=time.time(), gave_up=None, procs={})
    try:                                                    # a stop request left over must not stop this start
        import work as w
        f = getattr(w, "STOP_FILES", {}).get(job)
        if f:
            f.unlink(missing_ok=True)
    except Exception:                                       # noqa: BLE001
        pass
    cmd = table[job][3]
    log = ROOT / "logs" / f"job_{job}.log"
    log.parent.mkdir(exist_ok=True)
    fh = open(log, "a", encoding="utf-8", buffering=1)
    fh.write(f"{RUN_MARK} {time.strftime('%Y-%m-%d %H:%M')}\n")
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | NO_WINDOW
    WORKERS[job] = subprocess.Popen(cmd, cwd=str(ROOT), stdout=fh, stderr=fh, stdin=subprocess.DEVNULL,
                                    creationflags=flags)
    print(f"job {job}: started (pid {WORKERS[job].pid}) -> {log.name}")
    return None


STOPPING: dict = {}                     # job -> when it was asked to stop and save (work.STOP_FILES)


def end_job(name, pids):
    """Stop a job's processes. One that can be asked to stop (work.STOP_FILES) is
    asked, and given two minutes to save its place before it is made to: the
    Taiwanese student saves a checkpoint, where a kill loses what it learned
    since the last one, up to five minutes of a night's training."""
    try:
        import work as w
        ask = getattr(w, "STOP_FILES", {}).get(name)
    except Exception:                                       # noqa: BLE001
        ask = None
    def kill(ps):
        for pid in ps:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
    if not ask:
        kill(pids)
        return
    try:
        ask.parent.mkdir(parents=True, exist_ok=True)
        ask.write_text("stop", encoding="utf-8")
    except OSError:
        kill(pids)
        return
    STOPPING[name] = time.time()
    def wait():
        import psutil
        end = time.time() + 120
        while time.time() < end and any(psutil.pid_exists(p) for p in pids):
            time.sleep(2)
        left = [p for p in pids if psutil.pid_exists(p)]
        if left:
            print(f"job {name}: did not stop in two minutes; stopping it")
            kill(left)
        STOPPING.pop(name, None)
        ask.unlink(missing_ok=True)                         # a stop file left behind would stop the next start
        _scan["at"] = 0.0
    threading.Thread(target=wait, daemon=True).start()


def work_stop(job=None):
    """Stop one job, or every job — whether this dashboard started it or not.
    A job stopped here is no longer wanted, so it is not started again."""
    for name in [n for n in WANTED if not job or n == job]:
        WANTED.discard(name)
        MON.pop(name, None)
    save_wanted()
    stopped = []
    for name, proc in list(WORKERS.items()):
        if job and name != job:
            continue
        if proc.poll() is None:
            end_job(name, [proc.pid])
            stopped.append(name)
        WORKERS.pop(name, None)
    for name, pids in foreign_jobs().items():              # started from a terminal or start_work.cmd
        if (job and name != job) or name in stopped:
            continue
        end_job(name, pids)
        stopped.append(name)
    _scan["at"] = 0.0
    if stopped:
        print(f"jobs stopped: {', '.join(sorted(set(stopped)))}")
    return sorted(set(stopped))


SAMPLING: dict = {}                     # job -> Popen of a sample read while the job is not running


def work_sample(job):
    """Make sample, for a voice being taught (work.SAMPLERS): a running trainer is
    asked to read the sample verses at its next step, with the weights it has that
    minute; one that is not running has its newest checkpoint read by a process of
    its own, which is small enough to share the GPU with whatever else is on it."""
    import work as w
    if job not in getattr(w, "SAMPLERS", {}):
        return f"{job} makes no samples"
    ask, cmd = w.SAMPLERS[job]
    if job_pids(job):
        ask.parent.mkdir(parents=True, exist_ok=True)
        ask.write_text("sample", encoding="utf-8")
        return None
    s = SAMPLING.get(job)
    if s is not None and s.poll() is None:
        return "already making one"
    ask.unlink(missing_ok=True)                             # asked of a trainer that has since stopped
    log = open(ROOT / "logs" / f"job_{job}.log", "a", encoding="utf-8", buffering=1)
    SAMPLING[job] = subprocess.Popen(cmd(), cwd=str(ROOT), stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                                     creationflags=NO_WINDOW)
    return None


# Keeping the jobs going. A job started here is wanted until it is stopped here
# or finishes, and if its process ends before then the dashboard starts it
# again: every job resumes from what it has written. Genesis 24 stopped the
# Taiwanese voice at midnight on 2026-11-03 and nothing noticed until morning;
# a night's work is meant to run while nobody is watching. The wanted list is
# kept on disk, so a dashboard restarted in the night takes its jobs up again.
# A job that keeps failing is given up after MAX_RESTARTS in an hour, and says
# why, rather than being started for ever.
WANTED: set = set()
WANTED_FILE = ROOT / "logs" / "jobs_wanted.json"
HISTORY_FILE = ROOT / "logs" / "jobs_history.json"
MAX_RESTARTS = 5
MON: dict = {}          # job -> {"since", "restarts": [t, ...], "next", "exit", "why", "stopped", "gave_up", "procs"}
HISTORY: dict = {}      # job -> [[unix time, done], ...], a point a minute while it runs, for the chart
GPU = {"at": 0.0, "data": None}


def save_wanted():
    try:
        WANTED_FILE.write_text(json.dumps(sorted(WANTED)), encoding="utf-8")
    except OSError:
        pass


def job_log_tail(job):
    """(last line the job wrote, when its log was written, the line that says why it stopped)."""
    f = ROOT / "logs" / f"job_{job}.log"
    if not f.exists():
        return "", 0, ""
    with open(f, "rb") as fh:
        fh.seek(max(0, f.stat().st_size - 6000))
        lines = [x.strip() for x in fh.read().decode("utf-8", "replace").splitlines() if x.strip()]
    lines = [x for x in lines if "Warning" not in x and not x.startswith(("from ", "warnings.warn"))] or lines
    # Only this run's lines can say why it stopped: the Taiwanese voice was shown
    # stopping for a cuDNN error that an earlier run had hit and been mended of.
    # work_start marks where each run begins.
    mark = max((i for i, x in enumerate(lines) if x.startswith(RUN_MARK)), default=-1)
    run = lines[mark + 1:] or lines
    why = next((x for x in reversed(run) if re.search(r"Error|Exception|Traceback|Killed|forrtl: error", x)), run[-1] if run else "")
    if "window-CLOSE event" in why:      # the Fortran runtime under numpy, when the console the job ran in went away
        why = "ended when the console it ran in was closed (the dashboard closed, or Windows logged off): " + why
    return (lines[-1] if lines else ""), f.stat().st_mtime, why


def gpu_state():
    """The card's load, memory, heat and power, read every 10 s (nvidia-smi), or None."""
    if time.time() - GPU["at"] < 10:
        return GPU["data"]
    GPU["at"] = time.time()
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5,
                           creationflags=NO_WINDOW)
        u, m, mt, t, p = (float(x) for x in r.stdout.splitlines()[0].split(","))
        GPU["data"] = {"util": u, "mem": m, "mem_total": mt, "temp": t, "power": p}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        GPU["data"] = None
    return GPU["data"]


def job_pids(job):
    proc = WORKERS.get(job)
    if proc is not None and proc.poll() is None:
        return [proc.pid]
    return foreign_jobs().get(job, [])


def job_usage(job):
    """CPU (% of one core) and memory of the job's processes, its children included."""
    try:
        import psutil
    except ImportError:
        return None
    m = MON.setdefault(job, {"restarts": [], "next": None})
    keep, cpu, ram = {}, 0.0, 0
    for pid in job_pids(job):
        try:
            top = psutil.Process(pid)
            for p in [top] + top.children(recursive=True):
                if p.pid in keep:                               # the voices re-run themselves: parent and child both found
                    continue
                q = (m.get("procs") or {}).get(p.pid) or p      # the same object, so cpu_percent has a last reading
                keep[p.pid] = q
                cpu += q.cpu_percent(None)
                ram += q.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    m["procs"] = keep
    return {"cpu": round(cpu), "ram": ram} if keep else None


def record_history(table):
    """A point a minute for each job running, for the chart of how it is getting on."""
    now = time.time()
    for job, (_, done, total, _) in table.items():
        if not worker_running(job):
            continue
        pts = HISTORY.setdefault(job, [])
        if pts and pts[-1][1] == done and now - pts[-1][0] < 600:
            continue                                        # nothing new: a point every 10 min keeps the line going
        pts.append([round(now), done])
        if len(pts) > 600:
            HISTORY[job] = pts[:-1:2] + pts[-1:]


def rate_of(job, done, total):
    """(how many an hour over the last hour or so, hours left at that rate), or (None, None)."""
    pts = HISTORY.get(job) or []
    if len(pts) < 2:
        return None, None
    now = pts[-1][0]
    then = next((p for p in pts if now - p[0] <= 3 * 3600), pts[0])
    hours = (now - then[0]) / 3600
    if hours < 0.15 or done <= then[1]:
        return None, None
    rate = (done - then[1]) / hours
    return rate, max(0, total - done) / rate


AWAKE = {"on": False}


def keep_awake(on):
    """Keep Windows from sleeping while wanted jobs run, and let it sleep again
    when none do. Between 6 and 21 November the PC slept for fifteen days with
    the Taiwanese voice wanted and running, and recorded nothing. The screen may
    still go dark; only sleep is held off. The request belongs to the thread that
    makes it, so it is made from the supervisor's, which lives as long as the
    dashboard does."""
    if on == AWAKE["on"] or os.name != "nt":
        return
    import ctypes
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    AWAKE["on"] = on
    print("keeping the PC awake while jobs run" if on else "nothing wanted is running: the PC may sleep again")


def supervise():
    """Every 15 s: start again any wanted job whose process has ended, after a
    pause that grows with each restart (30 s, 1, 2, 4, 8 min); every minute,
    a point on each running job's chart. While any wanted job runs or is about
    to be started again, the PC is kept awake."""
    last_point = last_save = 0.0
    while not STOP.is_set():
        try:
            table = None
            # A translation run counts too: an all-languages run is days long,
            # and sleep would stop it as surely as it stopped the voice.
            keep_awake(bool(WANTED) or STATE["running"])
            for job in sorted(WANTED):
                m = MON.setdefault(job, {"restarts": [], "next": None})
                if worker_running(job):
                    m["next"] = None
                    continue
                table = table or work_jobs()
                if not table:
                    # work.py could not be read - another session part-way through an edit
                    # of it. Every job would look unknown and be let go, as the Taiwanese
                    # voice and student were at 02:40 on 22 November; wait for it instead.
                    break
                if job not in table:
                    WANTED.discard(job)
                    save_wanted()
                    continue
                _, done, total, _ = table[job]
                proc = WORKERS.get(job)
                rc = proc.returncode if proc is not None else m.get("exit")
                # The rebuild has no count of its own: it is done when it ends well.
                if (total and done >= total and job != "rebuild") or (job == "rebuild" and rc == 0):
                    WANTED.discard(job)
                    WORKERS.pop(job, None)
                    m.update(finished=time.time(), next=None)
                    save_wanted()
                    print(f"job {job}: finished ({done}/{total})")
                    continue
                now = time.time()
                if m.get("next") is None:                  # it has just been found stopped
                    WORKERS.pop(job, None)
                    m["exit"] = rc
                    m["why"] = job_log_tail(job)[2]
                    m["stopped"] = now
                    m["restarts"] = [t for t in m.get("restarts", []) if now - t < 3600]
                    if len(m["restarts"]) >= MAX_RESTARTS:
                        WANTED.discard(job)
                        m["gave_up"] = now
                        save_wanted()
                        print(f"job {job}: stopped {MAX_RESTARTS} times in an hour; not starting it again: {m['why']}")
                        continue
                    m["next"] = now + 30 * 2 ** len(m["restarts"])
                    print(f"job {job}: stopped (exit {m['exit']}): {m['why']} - starting again in "
                          f"{m['next'] - now:.0f}s")
                elif now >= m["next"]:
                    m["restarts"].append(now)
                    m["next"] = None
                    err = work_start(job, table)
                    print(f"job {job}: started again ({len(m['restarts'])} in the last hour)" + (f": {err}" if err else ""))
            if time.time() - last_point >= 60:
                last_point = time.time()
                record_history(table or work_jobs())
            if time.time() - last_save >= 300:
                last_save = time.time()
                HISTORY_FILE.write_text(json.dumps(HISTORY), encoding="utf-8")
        except Exception as e:                              # noqa: BLE001 - the watcher must outlive a bad minute
            print(f"supervise: {e}")
        STOP.wait(15)


def start_supervisor():
    for f, into in ((WANTED_FILE, WANTED), (HISTORY_FILE, HISTORY)):
        try:
            into.update(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    for job in WANTED:                                      # left running when the dashboard last stopped
        MON[job] = {"restarts": [], "next": None, "since": time.time()}
    if WANTED:
        print(f"jobs to keep running: {', '.join(sorted(WANTED))}")
    threading.Thread(target=supervise, daemon=True, name="supervise").start()
    threading.Thread(target=watch_jobs, daemon=True, name="watch-jobs").start()


# ------------------------------------------------- a job's chapter, live
# A translation job runs outside this server (scripts/mt_translate.py, for
# Burmese and Shan), so the panel at the top - which follows only a run
# started from the Run row - sat at "—" through a whole night of Burmese, and
# the job's card said only how many chapters were done. The job now writes
# the chapter it is on to logs/live/ at every batch, and this turns that file
# into the same kind of events a run of our own sends: the page shows the
# verses as they come, in the same views.
LIVE_DIR = ROOT / "logs" / "live"


def live_job():
    """The newest logs/live file of a job that is still running, read, or None.
    A file left behind by a job that has stopped is not taken for a live one."""
    best = None
    for f in LIVE_DIR.glob("mt_*.json") if LIVE_DIR.exists() else []:
        try:
            m = f.stat().st_mtime
            if best is None or m > best[0]:
                best = (m, f)
        except OSError:
            continue
    if not best:
        return None
    try:
        d = json.loads(best[1].read_text(encoding="utf-8"))
        import psutil
        if not psutil.pid_exists(int(d["pid"])) or d.get("lang") not in TARGETS or d.get("book") not in NAME2META:
            return None
        return d
    except (OSError, ValueError, KeyError, ImportError):
        return None


def watched_text(d):
    return "\n".join(f"[{n}] {t}" for n, t in sorted(((int(n), t) for n, t in d["verses"].items())))


def watch_jobs():
    """Every half second: has the live job's file changed, and to what."""
    seen = None                                   # (book, chapter, lang) on screen
    last = None                                   # the file's 'updated' last sent
    listed = set()                                # chapters put in the session's list
    while True:
        time.sleep(0.5)
        d = None if STATE["running"] else live_job()
        if not d:
            if seen:
                seen = last = None
                with LOCK:
                    STATE["watch"] = None
                publish({"type": "wend"})
            continue
        if d.get("updated") == last:
            continue
        last = d.get("updated")
        key = (d["book"], d["chapter"], d["lang"])
        meta = NAME2META[d["book"]]
        if key != seen:
            seen = key
            src = source_verses(d["book"], d["chapter"])
            langs = {s["lang"] for s in src}
            w = {"book": d["book"], "chapter": d["chapter"], "target": d["lang"], "verses": d["total"],
                 "lang": langs.pop() if len(langs) == 1 else "mixed", "src": src,
                 "chapters": sorted(norm_chapters(meta), key=int), "translated": translated_chapters(meta, d["lang"]),
                 "started": d["started"], "engine": d.get("engine", ""), "job": True}
            with LOCK:
                STATE["watch"] = {**w, "text": watched_text(d), "tokens": d["tokens"], "phase": d["phase"]}
            publish({"type": "wstart", **STATE["watch"]})
            if not d.get("finished"):
                continue
        text = watched_text(d)
        with LOCK:
            w = STATE["watch"]
            fresh = [int(n) for n in d["verses"] if f"[{n}] " not in (w["text"] if w else "")]
            if w:
                w.update(text=text, tokens=d["tokens"], phase=d["phase"])
        publish({"type": "wtext", "text": text, "tokens": d["tokens"], "phase": d["phase"], "fresh": fresh})
        done = [x for x in (d.get("last"), {**d, "got": len(d["verses"]), "expected": d["total"]} if d.get("finished") else None)
                if x and (x["book"], x["chapter"], d["lang"]) not in listed]
        for x in done:
            listed.add((x["book"], x["chapter"], d["lang"]))
            rec = {"book": x["book"], "chapter": x["chapter"], "got": x["got"], "expected": x["expected"],
                   "seconds": x.get("seconds") or 0, "tokens": x.get("tokens") or 0, "attempts": 1,
                   "status": "OK" if x.get("status") == "OK" else "WARN", "target": d["lang"]}
            rec["tps"] = round(rec["tokens"] / rec["seconds"], 1) if rec["seconds"] else None
            with LOCK:
                STATE["recent"].insert(0, rec)
                del STATE["recent"][40:]
            publish({"type": "wdone", "book": x["book"], "chapter": x["chapter"], "target": d["lang"]})


_wtok = {"mtime": None, "size": None, "data": None}


def work_tokens():
    """What the analysis has cost the model, counted apart from the
    translation: every call the study jobs logged in logs/work.jsonl, and the
    part of it that belongs to this session of the dashboard. The Hakka job
    (TTS processing) logs a line per chapter in translate.jsonl instead; its
    calls are read from there and counted here as hakka-text."""
    empty = {"calls": 0, "output_tokens": 0, "prompt_tokens": 0, "seconds": 0.0, "tps": None, "by_job": {},
             "session": {"calls": 0, "output_tokens": 0, "prompt_tokens": 0, "seconds": 0.0, "tps": None}}
    p, tp = T.WORK_LOG_PATH, T.LOG_PATH
    files = [f for f in (p, tp) if f.exists()]
    if not files:
        return empty
    key = tuple((f.stat().st_mtime, f.stat().st_size) for f in files)
    if _wtok["mtime"] != key:
        d = json.loads(json.dumps(empty))                   # a fresh copy of the shape above
        rows = []
        if p.exists():
            rows += p.read_text(encoding="utf-8", errors="replace").splitlines()
        hakka = []
        if tp.exists():
            for line in tp.read_text(encoding="utf-8", errors="replace").splitlines():
                if '"zh+table' not in line:               # cheap test before parsing 5,000 lines
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if hakka_line(r) and r.get("attempts"):   # a table-only chapter asked the model nothing
                    try:
                        t = time.mktime(time.strptime(r["ts"], "%Y-%m-%dT%H:%M:%S"))
                    except (KeyError, ValueError):
                        t = 0
                    hakka.append({**r, "job": FROM_ZH_JOB.get(r.get("lang"), "hakka-text"), "t": t,
                                  "calls": r["attempts"]})
        for line in rows + hakka:
            if isinstance(line, dict):
                r = line
            else:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
            out, pro, sec = r.get("output_tokens") or 0, r.get("prompt_tokens") or 0, r.get("seconds") or 0
            job = r.get("job") or "work"
            calls = r.get("calls") or 1
            for t in (d, d["session"]) if (r.get("t") or 0) >= STARTED else (d,):
                t["calls"] += calls
                t["output_tokens"] += out
                t["prompt_tokens"] += pro
                t["seconds"] += sec
            b = d["by_job"].setdefault(job, {"calls": 0, "output_tokens": 0})
            b["calls"] += calls
            b["output_tokens"] += out
        for t in (d, d["session"]):
            t["seconds"] = round(t["seconds"], 1)
            t["tps"] = round(t["output_tokens"] / t["seconds"], 1) if t["seconds"] else None
        _wtok.update(mtime=key, data=d)
    return _wtok["data"]


# ------------------------------------------------------------------ the Android reader APK
# scripts/build_apk.py does the work and keeps logs/apk_build.json current; the
# dashboard only starts it, reads that file, and opens the folder at the end.
APK = {"proc": None, "checked": 0.0, "toolchain": None}


def apk_toolchain(fresh=False):
    """What build_apk.py would find: a JDK 17, the Android SDK, Gradle. Cached a minute."""
    import importlib
    if fresh or APK["toolchain"] is None or time.time() - APK["checked"] > 60:
        try:
            b = importlib.import_module("build_apk")
            importlib.reload(b)
            APK["toolchain"] = b.check()
        except Exception as e:                                # noqa: BLE001
            APK["toolchain"] = {"ready": False, "missing": [f"build_apk.py: {e}"]}
        APK["checked"] = time.time()
    return APK["toolchain"]


def apk_running_elsewhere():
    """A build started from a terminal, not from here - it keeps the same state file."""
    if time.time() - APK.get("scanned", 0.0) < 5:
        return APK.get("foreign", False)
    found = False
    try:
        import psutil
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                if "build_apk.py" in " ".join(p.info["cmdline"] or ()) and p.pid != os.getpid():
                    found = True
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except ImportError:
        pass
    APK.update(scanned=time.time(), foreign=found)
    return found


def apk_languages():
    """Every target with how many chapters it has, against the whole: the
    choices the APK's language picker offers. Only a finished one can be
    ticked, and finished is what build_site.py --complete-only will call
    finished - the same count, from scripts/finished.py. This used to count
    files, and offered Japanese as finished on the strength of 1189 of them
    while the APK left it out for one chapter with verses missing: the menu
    said "all 11 languages" over an APK of ten."""
    if time.time() - APK.get("langs_at", 0.0) > 60:
        import finished
        got = finished.count()
        # In the menus' order, so the Chinese languages stand together as
        # they do in the reader; the APK carries them in TARGETS' order all
        # the same, since build_site.py does the carrying.
        APK["langs"] = [{"code": c, "name": TARGETS[c]["name"], "native": TARGETS[c]["native"], "whole": got[c]["whole"],
                         "have": got[c]["have"], "hollow": got[c]["hollow"][:6], "hollows": len(got[c]["hollow"]),
                         **lang_menu.extra(c)}
                        for c in lang_menu.order(TARGETS)]
        APK["langs_at"] = time.time()
    return APK["langs"]


def apk_status():
    f = ROOT / "logs" / "apk_build.json"
    try:
        st = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except ValueError:
        st = {}
    proc = APK["proc"]
    running = (proc is not None and proc.poll() is None) or apk_running_elsewhere()
    if st.get("state") == "running" and not running:
        # The file says running but nothing is: the build was killed or the
        # dashboard restarted under it. Say so rather than spin forever.
        st.update(state="failed", error=st.get("error") or "the build stopped before it finished - see logs/apk_build.log")
    return {**st, "running": running, "toolchain": apk_toolchain(), "languages": apk_languages()}


def apk_start(setup=False, full=False, langs=()):
    # Two Gradle builds in the same folder fight over its locks and its output,
    # so one at a time - including one started from a terminal.
    if APK["proc"] is not None and APK["proc"].poll() is None:
        return "an APK is already being built"
    APK["scanned"] = 0.0
    if apk_running_elsewhere():
        return "an APK is already being built, from a terminal"
    cmd = [sys.executable, str(ROOT / "scripts" / "build_apk.py")]
    if full:
        cmd.append("--full")
    # Ticked in the menu's order; named to the build in TARGETS', so an APK
    # carrying the same languages has the same file name either way.
    langs = [c for c in TARGETS if c in langs]
    if langs:
        cmd += ["--langs", ",".join(langs)]
    if setup:
        # Only ever passed after the user said yes to the licence in the dashboard.
        cmd += ["--setup", "--accept-android-sdk-license"]
    log = ROOT / "logs" / "apk_build.log"
    log.parent.mkdir(exist_ok=True)
    fh = open(log, "w", encoding="utf-8", buffering=1)
    APK["proc"] = subprocess.Popen(cmd, cwd=str(ROOT), stdout=fh, stderr=fh, stdin=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | NO_WINDOW)
    APK["checked"] = 0.0                     # a setup changes the answer
    print(f"apk: {'full' if full else 'reader'} build{' of ' + ','.join(langs) if langs else ''} started (pid {APK['proc'].pid})"
          f"{' with setup' if setup else ''} -> {log.name}")
    return None


def apk_stop():
    """Stop a build this dashboard started - Gradle and its Java with it."""
    proc = APK["proc"]
    if proc is None or proc.poll() is not None:
        return "no build of ours is running"
    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
    APK["proc"] = None
    APK["scanned"] = 0.0
    # The build cannot write its own ending once it is killed, and a state file
    # left saying "running" would be read as a crash. Say what really happened.
    f = ROOT / "logs" / "apk_build.json"
    try:
        st = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    st.update(state="stopped", step="", error="", finished=time.time())
    f.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    print("apk: build stopped")
    return None


def apk_open():
    apk = apk_status().get("apk")
    if apk and Path(apk).exists():
        subprocess.Popen(f'explorer /select,"{apk}"', creationflags=NO_WINDOW)
    else:
        (ROOT / "dist").mkdir(exist_ok=True)
        os.startfile(str(ROOT / "dist"))                      # noqa: S606 - our own folder
    return apk


def work_progress():
    """Every layer, in order from the smallest unit of language to the largest."""
    import importlib
    manifest = {}
    f = ROOT / "site" / "morph" / "manifest.json"
    if f.exists():
        try:
            manifest = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            manifest = {}
    table = work_jobs()
    try:
        w_mod = importlib.import_module("work")
    except Exception:                                       # noqa: BLE001
        w_mod = None
    jobs = {name: (v[1], v[2]) for name, v in table.items()}
    tr_done = sum(d for n, (d, t) in jobs.items() if n.startswith("lexicon-"))
    tr_total = sum(t for n, (d, t) in jobs.items() if n.startswith("lexicon-")) or 1
    jobs["lexicon-translations"] = (tr_done, tr_total)
    out = []
    for gkey, glabel, items in LAYERS:
        entries = []
        for key, what, job in items:
            m = manifest.get(key) or {}
            done = total = 0
            if job and job.startswith("job:"):
                done, total = jobs.get(job[4:], (0, 0))
            elif m:
                done = total = m.get("count", 0)
            jobname = job[4:] if job and job.startswith("job:") else None
            entries.append({"key": key, "what": what, "done": done, "total": total,
                            "unit": m.get("unit", ""), "count": m.get("count", 0),
                            "built": m.get("built"), "job": jobname,
                            "running": bool(jobname) and worker_running(jobname),
                            "mine": bool(jobname) and jobname in WORKERS and WORKERS[jobname].poll() is None,
                            "startable": bool(jobname) and jobname in table,
                            "held": bool(jobname) and (jobname.startswith("lexicon-") or jobname == "lexicon-translations"),
                            "view": gkey != "tts"})
            if jobname and jobname in table and total and done < total:
                entries[-1].update(watch(jobname, done, total, w_mod))
        out.append({"group": gkey, "label": glabel, "items": entries})
    running = [i["key"] for g in out for i in g["items"] if i["running"]]
    return {"groups": out, "now": time.time(), "anyrunning": bool(running), "running": running,
            "tokens": work_tokens(), "gpu": gpu_state(), "wanted": sorted(WANTED), "awake": AWAKE["on"]}


def watch(job, done, total, w_mod):
    """What the dashboard knows of an unfinished job beyond its count: whether
    it is kept running, its processes, its log, how fast it goes, and its chart."""
    m = MON.get(job) or {}
    line, written, _ = job_log_tail(job)
    rate, left = rate_of(job, done, total)
    since = m.get("since")
    pids = job_pids(job)
    if pids:
        try:
            import psutil
            since = psutil.Process(pids[0]).create_time()
        except Exception:                                   # noqa: BLE001
            pass
    scores = None
    if w_mod is not None and hasattr(w_mod, "scores"):
        try:
            scores = w_mod.scores(job)
        except Exception:                                   # noqa: BLE001
            scores = None
    if scores is not None and job in getattr(w_mod, "SAMPLERS", {}):
        s = SAMPLING.get(job)                               # a sample asked of the trainer, or being read apart
        scores["making"] = bool((pids and scores.get("asked")) or (s is not None and s.poll() is None))
        scores["can_sample"] = True
    now = time.time()
    return {"auto": job in WANTED, "pids": pids, "stopping": job in STOPPING, "since": since if pids else None,
            "usage": job_usage(job) if pids else None,
            "restarts": len([t for t in m.get("restarts", []) if now - t < 3600]),
            "restart_in": max(0, round(m["next"] - now)) if m.get("next") else None,
            "exit": m.get("exit"), "why": m.get("why") or "", "stopped": m.get("stopped"),
            "gave_up": m.get("gave_up"), "log": line, "log_at": written,
            "rate": round(rate, 2) if rate else None, "left_h": round(left, 2) if left is not None else None,
            "history": (HISTORY.get(job) or [])[-400:], "scores": scores}


REBUILD_LOCK = threading.Lock()


BUILDING = {"thread": None}


def rebuild_site() -> str:
    """Build the reader beside the one being served (site/.build/) and swap it
    in whole once it is written, so a request never reads half a page: the
    page is ~50 MB now it carries every language, and takes a minute."""
    with REBUILD_LOCK:
        tmp = ROOT / "site" / ".build"
        tmp.mkdir(exist_ok=True)
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_site.py"), "--out", str(tmp),
                            "--audio", str(ROOT / "site" / "audio")],    # served from site/, so counted there
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW)
        built = tmp / "index.html"
        if r.returncode == 0 and built.exists():
            for _ in range(20):                    # Windows refuses the swap while the old page is being read
                try:
                    os.replace(built, ROOT / "site" / "index.html")
                    break
                except PermissionError:
                    time.sleep(0.5)
    return (r.stdout + r.stderr).strip()


def reader_building() -> bool:
    t = BUILDING["thread"]
    return bool(t and t.is_alive())


def rebuild_in_background():
    """Start a rebuild of the reader unless one is running. The reader used to
    be rebuilt inside the request for it, and with the Hakka and Taiwanese
    jobs writing a chapter a minute it was nearly always out of date: the
    dashboard's frame waited a minute or more for 50 MB, gave up, and stayed
    blank (2026-09-28). Now the page is served as it stands and the new one
    follows; the frame reloads once when it is ready (showReader)."""
    if reader_building():
        return
    def run():
        print("reader: " + rebuild_site())
    BUILDING["thread"] = threading.Thread(target=run, daemon=True)
    BUILDING["thread"].start()


def reader_state():
    f = ROOT / "site" / "index.html"
    return {"stale": reader_stale(), "building": reader_building(),
            "built": f.stat().st_mtime if f.exists() else 0}


def reader_stale() -> bool:
    """site/index.html missing, or older than any translation, source or the builder."""
    out = ROOT / "site" / "index.html"
    if not out.exists():
        return True
    built = out.stat().st_mtime
    newest = (ROOT / "scripts" / "build_site.py").stat().st_mtime
    for f in list((ROOT / "output").glob("*/json/*.json")) + list((ROOT / "sources" / "normalized").glob("*.json")):
        newest = max(newest, f.stat().st_mtime)
    return newest > built


# --------------------------------------------------------------- alignment
# Word alignment for the Side by side view: the page sends the word lists of
# one verse (original + translation), the model answers with index pairs.
# Cached per verse under logs/align/<lang>/, keyed by a hash of the words, so
# each verse costs one short model call ever. Same model and num_ctx as the
# translation run so Ollama never reloads the model for it.
ALIGN_LOCK = threading.Lock()
ALIGN_SYSTEM = """You align the words of a Bible verse in its original language with the words of a translation of it.
You get two numbered word lists. Reply with JSON only, of the form {"pairs": [[s, t], ...]}, where s is a source word number and t is the number of a translation word that renders it (or part of it).
Link every word that has a counterpart. A source word may link to several translation words and a translation word to several source words. Leave out words with no counterpart: articles, particles, object markers, conjunctions rendered by punctuation, helper words the translation added. Use only numbers that appear in the lists."""


def align_path(lang, book, ch):
    return ROOT / "logs" / "align" / lang / f"{slug(book)}_{int(ch):02d}.json"


def _parse_pairs(content, ns, nt):
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            data = {}
    raw = data.get("pairs", data.get("alignment", [])) if isinstance(data, dict) else data
    pairs, seen = [], set()
    for pr in raw or []:
        if not isinstance(pr, (list, tuple)) or len(pr) != 2:
            continue
        try:
            a, b = (int(re.sub(r"\D", "", str(x)) or 0) for x in pr)
        except ValueError:
            continue
        if 1 <= a <= ns and 1 <= b <= nt and (a, b) not in seen:
            seen.add((a, b))
            pairs.append([a, b])
    return pairs


def align_verse(req):
    """-> (payload, http status). Reads the cache, else asks the model."""
    book, lang = req.get("book"), req.get("lang")
    src, tgt = req.get("src") or [], req.get("tgt") or []
    try:
        ch, v = int(req.get("chapter")), int(req.get("v"))
    except (TypeError, ValueError):
        return {"error": "bad chapter/verse"}, 400
    if book not in NAME2META or lang not in TARGETS:
        return {"error": "unknown book or language"}, 400
    if not src or not tgt or len(src) > 200 or len(tgt) > 400 or not all(isinstance(w, str) for w in src + tgt):
        return {"error": "bad word lists"}, 400
    names = {l["name"] for l in LANGS.values()}
    slang = req.get("slang") if req.get("slang") in names else ("Greek" if NAME2META[book]["testament"] == "NT" else "Hebrew")
    h = hashlib.sha1(json.dumps([src, tgt], ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    path = align_path(lang, book, ch)
    with ALIGN_LOCK:                       # one model call at a time; cache file consistent
        cache = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        e = cache.get(str(v))
        if e and e.get("h") == h:
            return {"pairs": e["pairs"], "cached": True}, 200
        user = (f"{book} {ch}:{v}\n\nSource ({slang}):\n"
                + "\n".join(f"s{i} {w}" for i, w in enumerate(src, 1))
                + f"\n\nTranslation ({TARGETS[lang]['name']}):\n"
                + "\n".join(f"t{i} {w}" for i, w in enumerate(tgt, 1))
                + '\n\nReply with JSON only: {"pairs": [[s, t], ...]} using the numbers.')
        payload = {"model": T.CONFIG["model"], "stream": False, "think": False, "format": "json",
                   "options": {"num_ctx": T.CONFIG["num_ctx"], "temperature": 0},
                   "messages": [{"role": "system", "content": ALIGN_SYSTEM},
                                {"role": "user", "content": user}]}
        rq = urllib.request.Request(T.CONFIG["api_url"], data=json.dumps(payload).encode("utf-8"),
                                    headers={"Content-Type": "application/json"})
        t0 = time.time()
        try:
            with urllib.request.urlopen(rq, timeout=1800) as r:      # may queue behind a running chapter
                resp = json.loads(r.read())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as ex:
            return {"error": f"model call failed: {ex}"}, 502
        pairs = _parse_pairs(resp.get("message", {}).get("content", ""), len(src), len(tgt))
        cache[str(v)] = {"h": h, "pairs": pairs, "model": T.CONFIG["model"], "seconds": round(time.time() - t0, 1)}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        return {"pairs": pairs, "cached": False, "seconds": cache[str(v)]["seconds"]}, 200


# ------------------------------------------------------------ the PC's search
# The reader served from here can put a question to the model (scripts/ask.py
# has the how and the why). It asks first whether there is a model to put it
# to, and is told at the same time whether the model is busy: a question takes
# its turn between a running job's requests, and the reader is owed the reason
# a five-second answer is taking forty.
def ask_status():
    with LOCK:
        busy = "a translation" if STATE["running"] else None
    if not busy:
        jobs = [j for j, proc in WORKERS.items() if proc.poll() is None] + [j for j, pids in foreign_jobs().items() if pids]
        busy = f"the {jobs[0]} job" if jobs else None
    return {"ok": True, "model": T.CONFIG["model"], "busy": busy}


# ------------------------------------------------------------------ server
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):       # quiet; keep errors only
        if args and str(args[1]) not in ("200", "204"):
            super().log_message(fmt, *args)

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def _query(self):
        return {k: v[0] for k, v in parse_qs(self.path.split("?", 1)[1]).items()} if "?" in self.path else {}

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        q = self._query()
        if path in ("/", "/index.html"):
            body = (PAGE.replace("__LANGS__", json.dumps({**LANGS, "mixed": MIXED}, ensure_ascii=False))
                        .replace("__TARGETS__", json.dumps({c: {"name": TARGETS[c]["name"], "native": TARGETS[c]["native"],
                                                                "dir": TARGETS[c].get("dir", "ltr"), **lang_menu.extra(c)}
                                                            for c in lang_menu.order(TARGETS)}, ensure_ascii=False))
                        .replace("__DEFAULT__", DEFAULT_TARGET)
                        .replace("__READALOUD_CSS__", RA.CSS)
                        .replace("__READALOUD_JS__", RA.js('#text', '.grid .o, .grid .e, .cmp .row .txt, p.ov, .notes, #text'))).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/state":
            self._json(snapshot(q.get("lang", DEFAULT_TARGET)))
        elif path == "/models":
            self._json(local_models())
        elif path == "/source":
            p = chapter_payload(q.get("book", ""), q.get("ch", "1"), q.get("lang", DEFAULT_TARGET))
            self._json(p or {"error": "no such chapter"}, 200 if p else 404)
        elif path == "/events":
            self.sse(q.get("lang", DEFAULT_TARGET))
        elif path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        elif path.startswith("/morph/") and re.fullmatch(r"/morph/[A-Za-z0-9_]+\.js", path):   # word tags, lexicon, concordance for the reader
            f = ROOT / "site" / "morph" / path.split("/")[-1]
            if not f.exists():
                self._json({"error": "not built — run scripts/build_morph.py"}, 404)
                return
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
        elif re.fullmatch(r"/audio/[a-z-]+\.json|/audio/[a-z-]+/[A-Za-z0-9_]+\.ogg", path):
            # The Taiwanese and Hakka recordings, for the reader's Listen
            # (scripts/build_audio.py). The list changes as the voices record,
            # so it is never cached; a chapter's recording is.
            f = ROOT / "site" / path.lstrip("/")
            if not f.exists():
                self._json({"error": "not recorded yet"}, 404)
                return
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json" if f.suffix == ".json" else "audio/ogg")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache" if f.suffix == ".json" else "max-age=3600")
            self.end_headers()
            self.wfile.write(body)
        elif re.fullmatch(r"/student/(hakka-student/)?run-[A-Za-z0-9_+-]+/(teacher|\d{4}min)\.wav", path):
            # a student's samples and the teacher's reading beside them (taiwanese_student.progress_sample),
            # for the job card's players: /student/<run>/ is the Taiwanese one's, as it was before the Hakka
            # one, whose are /student/hakka-student/<run>/ (work.student_samples)
            who = "hakka-student" if path.startswith("/student/hakka-student/") else "taiwanese-student"
            f = ROOT / "models" / who / Path(path).parent.name / "samples" / Path(path).name
            if not f.exists():
                self._json({"error": "no such sample"}, 404)
                return
            body = f.read_bytes()
            # Chrome will not move along a sound whose server does not answer for
            # part of it: the slider and a paused sample keeping its place need this
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            lo, hi = 0, len(body) - 1
            if m and (m.group(1) or m.group(2)):
                lo, hi = (int(m.group(1)), min(int(m.group(2) or hi), hi)) if m.group(1) else (max(0, len(body) - int(m.group(2))), hi)
            if lo > hi:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(body)}")
                self.end_headers()
                return
            self.send_response(206 if m else 200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Accept-Ranges", "bytes")
            if m:
                self.send_header("Content-Range", f"bytes {lo}-{hi}/{len(body)}")
            self.send_header("Content-Length", str(hi - lo + 1))
            self.send_header("Cache-Control", "no-cache")      # a sample made twice in a minute keeps its name
            self.end_headers()
            self.wfile.write(body[lo:hi + 1])
        elif re.fullmatch(r"/voice/(ort|[a-z]{2,3})/[A-Za-z0-9_.-]+\.(js|mjs|wasm|onnx)|/voice/voices\.json", path):
            # the phone voices the reader runs in the browser where a chapter is not recorded (build_voices.py)
            f = ROOT / "site" / path.lstrip("/")
            if not f.exists():
                self._json({"error": "not built - run scripts/build_voices.py"}, 404)
                return
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", {".js": "text/javascript", ".mjs": "text/javascript", ".wasm": "application/wasm",
                                              ".json": "application/json"}.get(f.suffix, "application/octet-stream"))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/phone":                      # what the mobile preview can do as the APK does (scripts/phone.py)
            try:
                import phone
                self._json({"ok": True, **phone.state()})
            except Exception as e:                  # noqa: BLE001
                self._json({"ok": False, "error": f"{type(e).__name__}: {e}"})
        elif path == "/phone/say":                  # a verse in the phone's Taiwanese or Hakka voice, made as the phone makes it
            try:
                import phone
                body = phone.say(q.get("book", ""), q.get("ch", "0"), q.get("v", "0"), q.get("lang", "nan"))
            except (LookupError, KeyError, ValueError) as e:
                self._json({"error": str(e)}, 404)
                return
            except Exception as e:                  # noqa: BLE001
                self._json({"error": f"{type(e).__name__}: {e}"}, 500)
                return
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
        elif path == "/work":
            self._json(work_progress())
        elif path == "/apk":
            self._json(apk_status())
        elif path == "/shortcuts":                   # the Desktop and Start menu icons (scripts/shortcuts.py)
            try:
                import shortcuts
                self._json(shortcuts.status())
            except Exception as e:                    # noqa: BLE001 - the header says so rather than going blank
                self._json({"supported": False, "error": f"{type(e).__name__}: {e}", "shortcuts": []})
        elif path == "/reader-stale":
            self._json(reader_state())
        elif path == "/ask":
            self._json(ask_status())
        elif path in ("/reader", "/compare"):          # the offline reader, served as it stands; rebuilt behind it when stale
            f = ROOT / "site" / ("index.html" if path == "/reader" else "compare.html")
            if path == "/reader":
                if not f.exists():
                    print("reader: " + rebuild_site())     # nothing to serve yet: this once, the request waits
                elif reader_stale():
                    rebuild_in_background()
            if not f.exists():
                self._json({"error": f"{f.name} could not be built — see the console"}, 404)
                return
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")            # a rebuilt reader must not be served from the browser cache
            self.end_headers()
            self.wfile.write(body)
        else:
            self._json({"error": "not found"}, 404)

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        if self.path == "/start":
            err = start_run(self._body())
            self._json({"ok": err is None, "error": err}, 409 if err else 200)
        elif self.path == "/stop":
            STOP.set()
            self._json({"ok": True})
        elif self.path == "/model":
            err = set_model(self._body().get("model"))
            self._json({"ok": err is None, "error": err}, 409 if err else 200)
        elif self.path == "/reader/rebuild":            # read mode opened on a stale reader: rebuild behind it
            if reader_stale():
                rebuild_in_background()
            self._json({"ok": True, **reader_state()})
        elif self.path == "/work/start":
            err = work_start((self._body().get("job") or "").strip())
            self._json({"ok": err is None, "error": err}, 409 if err else 200)
        elif self.path == "/work/stop":
            self._json({"ok": True, "stopped": work_stop((self._body().get("job") or "").strip() or None)})
        elif self.path == "/phone/meaning":         # the APK's search by meaning, for the mobile preview
            body = self._body()
            try:
                import phone
                t0 = time.time()
                hits = phone.meaning((body.get("lang") or "").strip(), body.get("q") or "", int(body.get("k") or 12))
                self._json({"ok": True, "hits": hits, "seconds": round(time.time() - t0, 3)})
            except LookupError as e:
                self._json({"ok": False, "error": str(e)}, 404)
            except Exception as e:                  # noqa: BLE001
                self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)
        elif self.path == "/work/sample":
            err = work_sample((self._body().get("job") or "").strip())
            self._json({"ok": err is None, "error": err}, 409 if err else 200)
        elif self.path == "/apk/build":
            body = self._body()
            err = apk_start(bool(body.get("setup")), bool(body.get("full")), body.get("langs") or ())
            self._json({"ok": err is None, "error": err}, 409 if err else 200)
        elif self.path == "/apk/stop":
            err = apk_stop()
            self._json({"ok": err is None, "error": err}, 409 if err else 200)
        elif self.path == "/apk/open":
            self._json({"ok": True, "apk": apk_open()})
        elif self.path == "/shortcuts":
            body = self._body()
            try:
                import shortcuts
                act = shortcuts.make if body.get("make") else shortcuts.remove
                self._json({"ok": True, **act(str(body.get("kind")), str(body.get("place")))})
            except Exception as e:                    # noqa: BLE001
                self._json({"ok": False, "error": str(e)}, 409)
        elif self.path == "/rebuild":
            self._json({"ok": True, "output": rebuild_site()})
        elif self.path == "/align":
            payload, code = align_verse(self._body())
            self._json(payload, code)
        elif self.path == "/ask":
            req = self._body()
            payload, code = ASK.ask(req.get("q"), req.get("lang") or DEFAULT_TARGET, bool(req.get("fresh")))
            self._json(payload, code)
        else:
            self._json({"error": "not found"}, 404)

    def sse(self, lang):
        q: queue.Queue = queue.Queue(maxsize=5000)
        with LOCK:
            SUBS.append(q)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self._send("data: " + json.dumps({"type": "snapshot", **snapshot(lang)}, ensure_ascii=False))
            while True:
                try:
                    self._send("data: " + q.get(timeout=15))
                except queue.Empty:
                    self._send(": keepalive")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            with LOCK:
                if q in SUBS:
                    SUBS.remove(q)

    def _send(self, line):
        self.wfile.write((line + "\n\n").encode("utf-8"))
        self.wfile.flush()


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>eBible — live translation</title>
<style>
:root { --bg:#faf8f4; --fg:#22201c; --muted:#7a736a; --accent:#7c5cbf; --ok:#2f8f5b;
        --warn:#c2782a; --err:#c23a3a; --card:#fff; --border:#e4ded4; --hl:#f3e8b8; --soft:#f1ede6; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#181614; --fg:#e8e4dd; --muted:#948d82; --accent:#a98ee6; --ok:#5fbf8b;
          --warn:#e09a4a; --err:#e06060; --card:#221f1c; --border:#37322c; --hl:#4a4020; --soft:#1f1c19; }
}
* { box-sizing:border-box; margin:0; }
body { background:var(--bg); color:var(--fg); font:14px/1.5 system-ui, sans-serif;
  display:flex; flex-direction:column; height:100vh; }
header { display:flex; flex-wrap:wrap; gap:.6rem 1rem; align-items:center; padding:.55rem .9rem;
  border-bottom:1px solid var(--border); background:var(--card); }
.brand { display:flex; align-items:center; gap:.5rem; margin-right:auto; }
.brand b { font:600 17px Georgia, serif; } .brand span.sub { color:var(--muted); font-style:italic; }
.pill { padding:.15rem .6rem; border-radius:999px; font-size:12px; font-weight:600;
  background:var(--soft); color:var(--muted); border:1px solid var(--border); white-space:nowrap; }
.pill.run { background:var(--accent); color:#fff; border-color:var(--accent); animation:pulse 1.4s infinite; }
.pill.err { background:var(--err); color:#fff; border-color:var(--err); }
/* The model pill is a select: same shape as its neighbours, native menu, so
   a keyboard or a screen reader gets the list for nothing. */
select.pill { cursor:pointer; font:inherit; font-size:12px; font-weight:600; max-width:16rem; text-overflow:ellipsis; }
select.pill:disabled { cursor:default; opacity:.7; }
select.pill option { background:var(--card); color:var(--fg); font-weight:400; }
@keyframes pulse { 50% { opacity:.55; } }
.group { display:flex; align-items:center; gap:.35rem; padding:.25rem .4rem; border:1px solid var(--border);
  border-radius:10px; background:var(--bg); }
#mode { gap:.15rem; padding:.2rem; border-radius:999px; }
#mode span { padding:.3rem .8rem; border-radius:999px; cursor:pointer; color:var(--muted); font-size:13px; }
#mode span.on { background:var(--accent); color:#fff; }
.group .lbl { font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:0 .25rem; }
select, input, button { font:13px system-ui, sans-serif; padding:.38rem .55rem; border:1px solid var(--border);
  border-radius:8px; background:var(--card); color:var(--fg); }
select { max-width:12rem; } input#ch { width:5.2rem; text-align:center; }
button { cursor:pointer; } button:hover:not(:disabled) { border-color:var(--accent); }
button.icon { width:2rem; padding:.38rem 0; }
button.primary { background:var(--accent); color:#fff; border-color:var(--accent); font-weight:600; }
button.stop { color:var(--err); }
button:disabled { opacity:.4; cursor:default; }
label.chk { display:flex; align-items:center; gap:.25rem; color:var(--muted); font-size:12px; }
/* Two areas, each its own rectangle with a line drawn between them: above, the
   translation (what the run is doing and what it has cost); below, the model
   work — the analysis jobs and their own token counter. */
.pane { flex:none; margin:.5rem .85rem; border:1px solid var(--border); border-radius:12px; overflow:hidden; background:var(--card); }
#split { flex:none; height:1px; margin:.1rem .85rem .45rem; background:var(--border); }
#work { display:block; padding:.4rem .9rem .5rem; margin-top:0; background:var(--soft); font-size:12px; color:var(--muted); }
#work .grp { display:flex; flex-wrap:wrap; align-items:center; gap:.25rem .8rem; padding:.1rem 0; }
#work .gl { width:6.6rem; flex:none; font-size:10px; text-transform:uppercase; letter-spacing:.07em; color:var(--muted); text-align:right; }
#work .j { display:flex; align-items:center; gap:.3rem; }
#work .j b { color:var(--fg); font-weight:600; font-variant-numeric:tabular-nums; }
#work .j .nm { cursor:pointer; text-decoration:underline dotted var(--border); text-underline-offset:2px; }
#work .j .nm:hover { color:var(--accent); text-decoration-color:var(--accent); }
#work .j .nm.plain { cursor:default; text-decoration:none; }         /* a TTS job: nothing in the reader to open */
#work .j .nm.plain:hover { color:inherit; }
#work .j .b { width:3.6rem; height:5px; background:var(--border); border-radius:3px; overflow:hidden; }
#work .j .b i { display:block; height:100%; background:var(--accent); transition:width .4s; }
#work .j.full .b i { background:var(--ok); }
#work .j.run b { color:var(--accent); } #work .j.run .b i { animation:pulse 1.4s infinite; }
#work .j.none { opacity:.45; }
/* What a job has cost, on its own rung. It used to be readable only by resting
   the pointer on the totals underneath, which on a touch screen meant not at
   all, and the one number a long job is judged by should not be behind a
   hover.

   The muted grey these secondary figures usually take comes to 4.01:1 against
   the panel in the light theme, under the 4.5:1 a reader is owed, so this one
   keeps the foreground colour and steps back by weight and size instead. */
#work .j .tk { color:var(--fg); font-weight:400; font-variant-numeric:tabular-nums; font-size:11px; }
#work .j button { font:11px system-ui,sans-serif; line-height:1; padding:.15rem .3rem; min-width:1.3rem; border:1px solid var(--border);
  border-radius:5px; background:var(--card); color:var(--muted); cursor:pointer; }
#work .j button:hover { border-color:var(--accent); color:var(--fg); }
#work .j button.on { background:var(--err); border-color:var(--err); color:#fff; }
#work .hd { display:flex; align-items:center; gap:.5rem; padding:0 0 .2rem; }
#work .hd b { font-size:11px; text-transform:uppercase; letter-spacing:.07em; color:var(--muted); font-weight:600; }
#work .hd button { font:11px system-ui,sans-serif; padding:.15rem .5rem; border:1px solid var(--border); border-radius:6px;
  background:var(--card); color:var(--fg); cursor:pointer; }
#work .hd button.stopall { color:var(--err); border-color:var(--err); }
#work .wtot { display:flex; flex-wrap:wrap; gap:.2rem 1.6rem; margin:.35rem -.9rem -.5rem; padding:.35rem .9rem .45rem;
  border-top:1px solid var(--border); background:var(--card); }
#work .wtot small { font-size:10px; text-transform:uppercase; letter-spacing:.06em; margin-right:.5rem; }
#work .wtot b { color:var(--fg); font-variant-numeric:tabular-nums; font-weight:600; }
/* The model work's two parts: to do, a card a job, and done, the rungs above. */
#work { max-height:62vh; overflow-y:auto; }
/* While a chapter is being written the text below is what is being watched, and the cards above it
   (62vh of a short window) left it a strip a few pixels high; they keep a scrolling quarter instead. */
body.live #work { max-height:24vh; }
#work .hd { flex-wrap:wrap; }
#work .hd .sp, #work .card .sp { flex:1; }
#work .hd .gpu { font-size:11px; padding:.1rem .5rem; border:1px solid var(--border); border-radius:999px; background:var(--card); white-space:nowrap; }
#work .hd .gpu b, #work .hd .nrun { color:var(--fg); font-weight:600; font-variant-numeric:tabular-nums; }
#work .hd button.go, #work .card button.go { background:var(--accent); border-color:var(--accent); color:#fff; font-weight:600; }
#work .hd button:disabled { opacity:.45; cursor:default; }
#work .sec { display:block; font-size:10px; text-transform:uppercase; letter-spacing:.07em; font-weight:600; color:var(--muted); margin:.45rem 0 .3rem; }
#work .sec span { color:var(--fg); margin-left:.3rem; }
#work summary.sec { cursor:pointer; }
#work .none { padding:.2rem 0 .3rem; }
#work .todo { display:grid; grid-template-columns:repeat(auto-fill, minmax(300px, 1fr)); gap:.5rem; align-items:start; }
#work .card button.mini { padding:.1rem .35rem; min-width:1.6rem; border-color:transparent; background:none; color:var(--fg); font-size:13px; line-height:1; }
#work .card button.mini:hover { border-color:var(--border); }
#work .card.folded { gap:.25rem; }
#work .nums .dot { display:inline-block; vertical-align:-1px; }
#work .card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:.5rem .65rem;
  display:flex; flex-direction:column; gap:.3rem; min-width:0; }
#work .card.run { border-color:var(--accent); } #work .card.warn { border-color:var(--warn); } #work .card.err { border-color:var(--err); }
#work .card .top { display:flex; align-items:center; gap:.45rem; }
#work .card .nm { color:var(--fg); font-weight:600; font-size:13px; text-transform:capitalize; }
#work .card .tag { font-size:9.5px; text-transform:uppercase; letter-spacing:.06em; white-space:nowrap; }
#work .card .what { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
#work .card button { font:12px system-ui,sans-serif; padding:.22rem .7rem; border:1px solid var(--border); border-radius:6px;
  background:var(--card); color:var(--fg); cursor:pointer; }
#work .card button.halt { color:var(--err); border-color:var(--err); }
#work .bar2 { height:7px; background:var(--border); border-radius:99px; overflow:hidden; }
#work .bar2 i { display:block; height:100%; background:var(--accent); transition:width .4s; }
#work .card.run .bar2 i { animation:pulse 1.4s infinite; }
#work .nums b, #work .state b { color:var(--fg); font-variant-numeric:tabular-nums; }
#work .state { display:flex; align-items:center; gap:.35rem; flex-wrap:wrap; }
#work .dot { width:8px; height:8px; border-radius:50%; border:1.5px solid var(--muted); flex:none; }
#work .dot.run { background:var(--ok); border-color:var(--ok); animation:pulse 1.4s infinite; }
#work .dot.warn { background:var(--warn); border-color:var(--warn); } #work .dot.err { background:var(--err); border-color:var(--err); }
#work .why, #work .lg { font:11px ui-monospace, Consolas, monospace; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:var(--fg); }
#work .why { border-left:3px solid var(--err); padding-left:.4rem; }
#work .stats2 { display:grid; grid-template-columns:repeat(auto-fit, minmax(5.2rem, 1fr)); gap:.3rem; }
#work .stats2 div { border:1px solid var(--border); border-radius:6px; padding:.2rem .4rem; min-width:0; }   /* on the card's white: the muted grey is under 4.5:1 on --soft */
#work .stats2 small { display:block; font-size:9.5px; text-transform:uppercase; letter-spacing:.04em; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
#work .stats2 b { color:var(--fg); font-weight:600; font-variant-numeric:tabular-nums; font-size:12px; white-space:nowrap; }
#work .stats2 .quiet, #work .lg.quiet { box-shadow:inset 3px 0 var(--warn); }
#work .lg.quiet { padding-left:.4rem; }
#work .wch { width:100%; height:auto; display:block; }
#work .stats2 .w { display:block; color:var(--fg); font-size:11px; white-space:nowrap; }
#work .flat { color:var(--fg); border-left:3px solid var(--warn); padding-left:.4rem; }
#work .wch.none { padding:.4rem 0; font-size:11px; text-align:center; }
#work label.chk { font-size:11px; }
#work .smp summary { cursor:pointer; color:var(--fg); font-weight:600; font-size:12px; }
#work .smp .hd2 { display:flex; align-items:center; gap:.5rem; flex-wrap:wrap; margin:.3rem 0; font-size:11px; }
#work .smp .list { max-height:15rem; overflow-y:auto; display:flex; flex-direction:column; gap:.35rem; padding-right:.2rem; }
#work .smp .row { display:grid; grid-template-columns:6.2rem 1fr; gap:.4rem; align-items:center; }
#work .smp .row.teacher { border-bottom:1px solid var(--border); padding-bottom:.35rem; }
#work .smp .row b { color:var(--fg); font-variant-numeric:tabular-nums; font-size:12px; display:block; }
#work .smp .row small { font-size:10.5px; font-variant-numeric:tabular-nums; display:block; white-space:nowrap; }
#work .smp audio { width:100%; height:32px; min-width:0; }
@media (max-width:480px) { #work .todo { grid-template-columns:1fr; } }
body.reading #work { display:none; }
#tpane { margin-bottom:.35rem; }
#stats { display:flex; flex-wrap:wrap; gap:.4rem .5rem; padding:.5rem .9rem; align-items:stretch;
  border-bottom:1px solid var(--border); background:var(--bg); }
.stat { display:flex; flex-direction:column; min-width:5.4rem; padding:.3rem .65rem; border-radius:8px; background:var(--card);
  border:1px solid var(--border); }
.stat small { font-size:10px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }
.stat b { font-size:15px; font-variant-numeric:tabular-nums; white-space:nowrap; }
.stat.wide { flex:1; min-width:12rem; justify-content:center; }
#bar { height:6px; background:var(--border); border-radius:3px; overflow:hidden; margin-top:.25rem; }
#bar i { display:block; height:100%; width:0; background:var(--accent); transition:width .4s; }
.tabs { display:flex; flex-wrap:wrap; gap:.25rem; align-self:center; margin-left:auto; align-items:center; }
.tabs span { padding:.3rem .7rem; border:1px solid var(--border); border-radius:999px; cursor:pointer;
  color:var(--muted); font-size:12px; user-select:none; background:var(--card); }
.tabs span.on { color:var(--fg); border-color:var(--accent); box-shadow:inset 0 0 0 1px var(--accent); }
.tabs span.off { opacity:.4; cursor:default; }
.tabs i.sep { width:1px; height:1.1rem; background:var(--border); margin:0 .2rem; }
#totals { display:flex; flex-wrap:wrap; gap:.3rem 2rem; padding:.3rem .9rem;
  font-size:12px; color:var(--muted); background:var(--card); }
#totals small { font-size:10px; text-transform:uppercase; letter-spacing:.06em; margin-right:.5rem; }
#totals b { color:var(--fg); font-variant-numeric:tabular-nums; font-weight:600; }
#strip { display:flex; flex-wrap:wrap; gap:.22rem; padding:.45rem .9rem; border-top:1px solid var(--border);
  background:var(--soft); align-items:center; }
#strip a.on { animation:none; }
#strip a.on.live { animation:pulse 1.4s infinite; }
#strip .lbl { font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin-right:.4rem; }
#strip a { font-size:12px; min-width:1.9rem; text-align:center; padding:.1rem .35rem; border:1px dashed var(--border);
  border-radius:6px; cursor:pointer; color:var(--muted); }
#strip a.tr { color:var(--fg); border-style:solid; background:var(--card); }
#strip a.on { background:var(--accent); color:#fff; border-color:var(--accent); }
.layout { display:flex; flex:1; min-height:0; }
.layout.left { flex-direction:row-reverse; }
#handle { flex:none; width:14px; display:flex; align-items:center; justify-content:center; cursor:pointer;
  background:var(--card); border-left:1px solid var(--border); color:var(--muted); font:11px system-ui; user-select:none; }
#handle:hover { background:var(--soft); color:var(--fg); }
.layout #handle { margin-left:auto; }                  /* spare width (capped plain view) goes to the far side of the text */
.layout.left #handle { margin-left:0; border-left:0; border-right:1px solid var(--border); }
.layout.left #text { margin-right:auto; }
.layout.closed aside { display:none; }
#reader { flex:1; min-width:0; border:0; background:var(--bg); }   /* the offline reader: read mode fills the layout with it */
.layout.reading #text, .layout.reading aside, .layout.reading #handle { display:none; }
body.reading #tpane, body.reading #split { display:none; }   /* read mode: no translation indicators */
body.reading #run { visibility:hidden; }       /* keeps its space, so the header and the toggle do not move between modes */
.phead { display:flex; justify-content:flex-end; gap:.25rem; margin:-.2rem 0 .1rem; }
.phead button { font-size:12px; padding:.15rem .45rem; color:var(--muted); }
#text { flex:1; overflow:auto; padding:1.2rem 1.6rem 4rem; font:17px/1.7 Georgia, "Times New Roman", serif; white-space:pre-wrap; }
#text.plain { max-width:54rem; }
#text sup { color:var(--accent); font:600 11px system-ui; margin-right:.2rem; }
#text .caret { display:inline-block; width:.5em; height:1em; background:var(--accent);
  vertical-align:-.15em; animation:pulse .8s infinite; margin-left:2px; }
.empty { color:var(--muted); font:15px system-ui; white-space:normal; }
.empty h3 { font:600 18px Georgia, serif; color:var(--fg); margin-bottom:.4rem; }
.notes { color:var(--muted); font-size:14px; margin-top:1.2rem; padding:.8rem 1rem; background:var(--card);
  border:1px solid var(--border); border-radius:10px; white-space:pre-wrap; }
.orig { font-family:"SBL Hebrew","Ezra SIL","Taamey Frank CLM","Times New Roman",serif; font-size:1.12em; line-height:2; }
.orig.greek { font-family:"Gentium Plus","SBL Greek","Palatino Linotype","Times New Roman",serif; font-size:1.05em; }
.orig[dir=rtl] { text-align:right; }
.lt { font:600 10px system-ui,sans-serif; color:var(--muted); text-transform:uppercase; letter-spacing:.05em; margin:0 .3em; vertical-align:.5em; }
p.ov { margin:0 0 .5em; white-space:normal; }
.grid { display:grid; grid-template-columns:1fr 1fr; gap:0 2rem; align-items:start; white-space:normal; }
.grid > div { padding:.5rem .3rem; border-bottom:1px solid var(--border); }
.grid .e { white-space:pre-wrap; border-radius:6px; }
.grid .e.todo { color:var(--muted); }
.grid .e.active { background:var(--hl); }
#text .w { cursor:pointer; border-radius:3px; transition:background .12s; }
#text .w:hover, #text .w.hov { background:var(--soft); box-shadow:0 0 0 2px var(--soft); }
#text .w.link { background:var(--hl); box-shadow:0 0 0 2px var(--hl); }
#text .w.sel { background:var(--accent); color:#fff; box-shadow:0 0 0 2px var(--accent); }
.chhead .astat { margin-left:auto; font-style:italic; }
.chhead .astat.busy { color:var(--accent); animation:pulse 1.4s infinite; }
.chhead .follow { margin-left:auto; align-self:center; font:600 13px system-ui; min-height:32px; padding:0 .8rem; border-radius:999px;
                  border:1px solid var(--accent); background:transparent; color:var(--accent); cursor:pointer; }
.chhead .astat + .follow { margin-left:.6rem; }
.chhead .follow:hover, .chhead .follow:focus-visible { background:var(--accent); color:#fff; }
.grid .notes { grid-column:1 / -1; }
.cmp { border-bottom:1px solid var(--border); padding:.5rem 0; white-space:normal; }
.cmp .row { display:grid; grid-template-columns:5.5rem 1fr; gap:.6rem; padding:.12rem 0; align-items:baseline; }
.cmp .row .lab { font:600 11px system-ui,sans-serif; color:var(--muted); text-transform:uppercase; letter-spacing:.05em; text-align:right; }
.cmp .row .txt { white-space:pre-wrap; } .cmp .row .txt.active { background:var(--hl); border-radius:6px; }
[lang="zh"], [lang="ja"] { font-family:Georgia, "Noto Serif CJK SC", "Noto Serif CJK JP", "Source Han Serif", "Yu Mincho", "MS Mincho", "SimSun", "Songti SC", serif; line-height:1.9; }
[lang="th"] { font-family:"Noto Serif Thai", "Leelawadee UI", "Tahoma", sans-serif; line-height:2; }
[lang="yue"], [lang="nan"], [lang="hak"] { font-family:Georgia, "Noto Serif CJK TC", "Source Han Serif TC", "PMingLiU", "Microsoft JhengHei", "Songti TC", serif; line-height:1.95; }
[lang="ja-easy"] { font-family:Georgia, "Noto Serif CJK JP", "Source Han Serif", "Yu Mincho", "MS Mincho", serif; line-height:2.3; }
ruby rt { font-size:.55em; color:var(--muted); letter-spacing:0; }
[lang="ko"] { font-family:"Noto Serif KR", "Batang", "Malgun Gothic", "Apple SD Gothic Neo", serif; line-height:1.9; }
[lang="ug"] { font-family:"Noto Naskh Arabic", "Microsoft Uighur", "UKIJ Tuz Tom", "Segoe UI", "Tahoma", serif; line-height:2.1; font-size:1.06em; }
[dir="rtl"] { text-align:right; }
.chhead { display:flex; align-items:baseline; gap:.7rem; margin-bottom:.9rem; white-space:normal; }
.chhead h2 { font:400 24px Georgia, serif; } .chhead small { color:var(--muted); font:13px system-ui; }
aside { width:290px; flex:none; border-left:0; overflow:auto; padding:.7rem .8rem; font-size:13px; background:var(--card); }
aside h3 { font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:.5rem 0 .35rem; }
.tg { display:flex; flex-wrap:wrap; gap:.25rem; margin-bottom:.4rem; }
.tg span { font-size:11px; padding:.1rem .5rem; border-radius:999px; border:1px solid var(--border); color:var(--muted); cursor:pointer; }
.tg span.on { border-color:var(--accent); color:var(--fg); }
.rec { padding:.3rem .45rem; border-radius:6px; display:flex; justify-content:space-between; gap:.5rem; cursor:pointer; }
.rec:hover { background:var(--soft); }
.rec .ok { color:var(--ok); } .rec .warn { color:var(--warn); } .rec small { color:var(--muted); }
.bk { display:grid; grid-template-columns:1fr 3.2rem 2.6rem; align-items:center; gap:.4rem; padding:.16rem .45rem; border-radius:6px; cursor:pointer; color:var(--muted); }
.bk:hover { background:var(--soft); } .bk.on { background:var(--accent); color:#fff; }
.bk.part { color:var(--fg); } .bk.full { color:var(--ok); }
.bk .b { height:5px; background:var(--border); border-radius:3px; overflow:hidden; }
.bk .b i { display:block; height:100%; background:var(--accent); } .bk.full .b i { background:var(--ok); }
.bk.on .b i { background:#fff; }
.bk .ct { text-align:right; font-variant-numeric:tabular-nums; font-size:11px; }
@media (max-width:820px) { aside, #handle { display:none; } .grid { grid-template-columns:1fr; } .grid .o { border-bottom:0; padding-bottom:.1rem; } }
/* mobile preview: the content area becomes a 390x844 phone screen (scaled to fit), so the reader's own
   responsive rules fire as on a phone; the dashboard view gets its narrow-layout rules by class */
#app { display:flex; flex-direction:column; flex:1; min-height:0; }
body.mobile #app { flex:none; width:410px; height:864px; margin:.6rem auto 0; border:10px solid #15130f; border-radius:30px;   /* 390 x 844 inside the bezel: header, stats and content */
  box-shadow:0 0 0 1px #3a352e, 0 12px 40px rgba(0,0,0,.35); overflow:hidden; background:var(--bg); transform-origin:top center; }
body.mobile { background:var(--soft); }
body.mobile .layout aside, body.mobile .layout #handle { display:none; }
body.mobile .grid { grid-template-columns:1fr; } body.mobile .grid .o { border-bottom:0; padding-bottom:.1rem; }
body.mobile .pane { margin:.35rem .45rem; } body.mobile #split { margin:.05rem .45rem .3rem; }
body.mobile #text.plain { max-width:none; } body.mobile #text { padding:.9rem 1rem 3rem; }
#device { gap:.15rem; padding:.2rem; border-radius:999px; }
#device span { padding:.3rem .8rem; border-radius:999px; cursor:pointer; color:var(--muted); font-size:13px; }
#device span.on { background:var(--accent); color:#fff; }
/* The APK button sits with the other window-wide controls, so it is there in
   read and translate mode alike; its status line says what the build is doing. */
#apk { gap:.45rem; }
#apkKind { display:flex; gap:.15rem; padding:.15rem; border:1px solid var(--border); border-radius:999px; }
#apkKind span { padding:.25rem .6rem; border-radius:999px; cursor:pointer; color:var(--muted); font-size:12px; white-space:nowrap; }
#apkKind span.on { background:var(--accent); color:#fff; }
#apkKind.busy span { cursor:default; opacity:.5; }
#apk button { white-space:nowrap; }
#apkMsg { font-size:12px; color:var(--muted); max-width:24rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
#apkMsg.err { color:var(--err); }
#apkMsg.ok { color:var(--fg); }
#apkLangs { position:relative; }
#apkLangs summary { list-style:none; cursor:pointer; font-size:12px; padding:.28rem .6rem; border:1px solid var(--border);
  border-radius:999px; white-space:nowrap; color:var(--fg); }
#apkLangs summary::-webkit-details-marker { display:none; }
#apkLangs summary::after { content:" \25BE"; color:var(--muted); }
#apkLangs.busy summary { opacity:.5; pointer-events:none; }
#apkLangs .menu { position:absolute; right:0; top:calc(100% + .3rem); z-index:20; min-width:15rem; padding:.45rem;
  background:var(--card); border:1px solid var(--border); border-radius:10px; box-shadow:0 8px 24px rgba(0,0,0,.18);
  max-height:min(70vh, 30rem); overflow-y:auto; }
#apkLangs label { display:flex; align-items:center; gap:.5rem; padding:.3rem .35rem; border-radius:6px; font-size:13px; cursor:pointer; }
#apkLangs label:hover { background:var(--soft); }
#apkLangs label input { padding:0; margin:0; width:1rem; height:1rem; }
#apkLangs label.later { cursor:default; color:var(--muted); }
#apkLangs label.later:hover { background:none; }
#apkLangs label.later .n { margin-left:auto; font-size:11px; font-variant-numeric:tabular-nums; }
#apkLangs .gh { font-size:11px; font-weight:600; color:var(--muted); padding:.4rem .35rem .1rem; }
#apkLangs .grp label { padding-left:.9rem; }
#apkLangs .hint { font-size:11px; color:var(--muted); margin:.35rem .35rem 0; max-width:15rem; }
/* eBible on this PC: the Desktop and Start menu icons, as a small menu beside
   the APK, since both are ways of taking the project out of this window. A
   grid of ticks, one per icon: ticked is there, unticked is not, and a tick
   makes or removes it at once, so the state on screen is the state on disk. */
#lnk[hidden] { display:none; }
#lnkMenu { position:relative; }
#lnkMenu summary { list-style:none; display:flex; align-items:center; gap:.4rem; cursor:pointer; font-size:12px;
  min-height:28px; padding:.2rem .6rem; border-radius:999px; white-space:nowrap; }
#lnkMenu summary::-webkit-details-marker { display:none; }
#lnkMenu summary::after { content:" \25BE"; color:var(--muted); }
#lnkMenu summary svg { width:16px; height:16px; flex:none; fill:none; stroke:currentColor; stroke-width:2; stroke-linecap:round; stroke-linejoin:round; }
#lnkMenu summary .n { color:var(--muted); }
#lnkMenu .menu { position:absolute; right:0; top:calc(100% + .45rem); z-index:20; width:19rem; padding:.6rem;
  background:var(--card); border:1px solid var(--border); border-radius:10px; box-shadow:0 8px 24px rgba(0,0,0,.18); }
#lnkMenu table { width:100%; border-collapse:collapse; font-size:13px; }
#lnkMenu th { font-weight:600; text-align:left; padding:.2rem .3rem; }
#lnkMenu thead th { font-size:11px; font-weight:500; color:var(--muted); text-align:center; }
#lnkMenu td { text-align:center; padding:0; }
#lnkMenu td label { display:flex; align-items:center; justify-content:center; min-width:44px; min-height:40px; border-radius:6px; cursor:pointer; }
#lnkMenu td label:hover { background:var(--soft); }
#lnkMenu td input { width:1.05rem; height:1.05rem; margin:0; accent-color:var(--accent); cursor:pointer; }
#lnkMenu .busy { opacity:.5; pointer-events:none; }
#lnkMenu .hint { font-size:11px; line-height:1.45; color:var(--muted); margin:.45rem .3rem 0; }
#lnkMenu .hint.err { color:var(--err); }
#lnkMenu .hint.ok { color:var(--fg); }
__READALOUD_CSS__
</style></head><body>
<div id="app">
<header>
  <div class="brand"><b>eBible</b><span class="sub">live translation</span><span class="pill" id="pill">idle</span><select class="pill" id="model" title="the model translation runs and new study jobs use; the choice is written to config.json"></select></div>
  <div class="group" id="run"><span class="lbl">Run</span>
    <select id="book"><option value="ALL">All books (canonical order)</option></select>
    <button class="icon" id="prev" title="previous chapter (←)">&#9664;</button>
    <input id="ch" placeholder="ch / 1-3">
    <button class="icon" id="next" title="next chapter (→)">&#9654;</button>
    <select id="lang" title="target language"></select>
    <label class="chk"><input type="checkbox" id="force"> force</label>
    <button class="primary" id="start">Start</button>
    <button class="stop" id="stop" disabled>Stop</button>
  </div>
  <div class="group" id="mode" title="read: the window becomes the reader (rebuilt when translations are newer) · translate: the live dashboard, with the side panel">
    <span data-m="read">read</span><span data-m="translate" class="on">translate</span>
  </div>
  <div class="group" id="device" title="mobile: preview the reader as the phone has it - its screen size (390 x 844), its own Taiwanese and Hakka voices in place of the recordings, and its search model in place of the PC's">
    <span data-d="pc" class="on">PC</span><span data-d="mobile">mobile</span>
  </div>
  <div class="group" id="apk" title="Build an Android app holding the reader alone - larger type, no study tools. It carries only the languages the whole Bible has been translated into; one still in progress is left out until it is finished">
    <span id="apkKind" role="group" aria-label="What goes in the APK">
      <span data-k="reader" class="on" title="The text alone, in every finished language: about a 11 MB APK, 26 MB on the phone">reader</span>
      <span data-k="full" title="The reader with every study layer built so far - word tags, lexicon, concordance, syntax, cross-references, apparatus, themes, places, chronology: about a 26 MB APK, 78 MB on the phone. The layers are frozen as they stand when it is built.">+ study tools</span>
    </span>
    <details id="apkLangs">
      <summary id="apkLangsSum" aria-label="Languages in the APK">all languages</summary>
      <div class="menu" role="group" aria-label="Languages in the APK">
        <div id="apkLangList"></div>
        <p class="hint" id="apkLangsLater"></p>
        <p class="hint">Only a language with every chapter translated can go in. One finished later is ticked on its own.</p>
      </div>
    </details>
    <button id="apkBtn">Make Android APK</button>
    <span id="apkMsg" role="status"></span>
    <button id="apkStop" hidden title="Stop this build and free the machine">stop</button>
    <button id="apkOpen" hidden title="Show the APK in its folder">open folder</button>
  </div>
  <div class="group" id="lnk" hidden>
    <details id="lnkMenu">
      <summary id="lnkSum" title="Put the dashboard and the reader on this PC's Desktop or Start menu, with their own icons"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8M12 17v4"/></svg><span>Desktop icons</span><span class="n" id="lnkCount"></span></summary>
      <div class="menu" role="group" aria-label="eBible on this PC">
        <div id="lnkList"></div>
        <p class="hint" id="lnkNote"></p>
        <p class="hint" id="lnkMsg" role="status" aria-live="polite"></p>
        <p class="hint">A double-click opens it in its own window, as start_dashboard.cmd and start_reader.cmd do. Untick to take the icon away again.</p>
      </div>
    </details>
  </div>
</header>
<div class="pane" id="tpane">
<div id="stats">
  <div class="stat"><small>Chapter</small><b id="cur">—</b></div>
  <div class="stat"><small>Verses</small><b id="vv">—</b></div>
  <div class="stat"><small>Elapsed</small><b id="el">—</b></div>
  <div class="stat"><small>Tokens</small><b id="tok">—</b></div>
  <div class="stat"><small>Speed</small><b><span id="tps">—</span> <span style="font-weight:400;font-size:11px;color:var(--muted)">tok/s</span></b></div>
  <div class="stat"><small>Book</small><b id="bprog">—</b></div>
  <div class="stat wide"><small><span id="tlname">English</span> <span id="prog"></span></small><div id="bar"><i></i></div></div>
  <span class="tabs" id="tabs"></span>
</div>
<div id="totals">
  <span><small>Session</small><b id="ss_ch">0</b> chapters · <b id="ss_tok">0</b> tokens · <b id="ss_time">0s</b> · <b id="ss_tps">—</b> tok/s</span>
  <span><small>Lifetime</small><b id="lt_ch">0</b> chapters · <b id="lt_tok">0</b> tokens out · <b id="lt_ptok">0</b> in · <b id="lt_time">0s</b> · <b id="lt_tps">—</b> tok/s avg</span>
</div>
<div id="strip" hidden></div>
</div>
<div id="split" hidden></div>
<div class="pane" id="work" hidden></div>
<div class="layout" id="layout">
  <div id="text" class="plain"></div>
  <iframe id="reader" title="eBible reader" hidden></iframe>
  <div id="handle" title="Hide / show the panel">&#9666;</div>
  <aside>
    <div class="phead"><button id="dock" title="Move the panel to the other side">&#8644; move</button><button id="hide" title="Hide the panel so the translation gets the whole width (the tab at the edge brings it back)">&#215; hide</button></div>
    <h3>Translations</h3>
    <div class="tg" id="targets"></div>
    <h3>This session</h3>
    <div id="recent"><div class="empty" style="font-size:12px;padding:.2rem .45rem">Nothing translated yet.</div></div>
    <h3 style="margin-top:.9rem">Books · translated / total</h3>
    <div id="books"></div>
  </aside>
</div>
</div>
<script>
const $ = id => document.getElementById(id);
const LANGS = __LANGS__, TARGETS = __TARGETS__, TCODES = Object.keys(TARGETS);
const NL = String.fromCharCode(10);
let engines = {};                                         // {target: model that wrote the chapter on show}
let S = null, cur = null, browsing = null, lastActive = null, translatedSet = new Set(), pending = false, browseSeq = 0;
/* A job running outside the server (watch_jobs) is followed as a run of our own is, until a chapter is
   picked to read: then the panel stays on that, and the chapter head offers to follow the job again. */
let following = true, fresh = new Set();
const watching = () => !!(S && !S.running && S.watch && following);
const liveNow = () => !!(S && S.running) || watching();
let texts = {};                                   // {target code: "[1] ...\n[2] ..." text} for the chapter on screen
let tl = localStorage.getItem('liveTl'); if (!TARGETS[tl]) tl = '__DEFAULT__';
let view = localStorage.getItem('liveView') || 'par';   // tr | orig | par | all
let panel = {side: 'right', open: true};              // the Translations / Books panel: docked side, shown or collapsed
let mode = localStorage.getItem('liveMode') === 'read' ? 'read' : 'translate';   // read: the reader fills the window
try { panel = {...panel, ...JSON.parse(localStorage.getItem('livePanel') || '{}')}; } catch (e) {}
function applyPanel(){
  $('layout').classList.toggle('left', panel.side === 'left');
  $('layout').classList.toggle('closed', !panel.open);
  const towardsPanel = panel.side === 'left' ? '\u25c2' : '\u25b8';       // arrow points where the panel hides
  $('handle').innerHTML = panel.open ? towardsPanel : (panel.side === 'left' ? '\u25b8' : '\u25c2');
  $('handle').title = panel.open ? 'Hide the panel: the translation gets the whole width' : 'Show the panel';
  localStorage.setItem('livePanel', JSON.stringify(panel));
}
function applyMode(){
  const reading = mode === 'read';
  $('layout').classList.toggle('reading', reading);
  document.body.classList.toggle('reading', reading);
  $('reader').hidden = !reading;
  if (reading) showReader();
  $('mode').querySelectorAll('span').forEach(x => x.classList.toggle('on', x.dataset.m === mode));
  localStorage.setItem('liveMode', mode);
  applyDevice();
}
let device = localStorage.getItem('liveDevice') === 'mobile' ? 'mobile' : 'pc';   // PC | mobile preview of the content area
function applyDevice(){
  const mobile = device === 'mobile', app = $('app');
  document.body.classList.toggle('mobile', mobile);
  if (mobile) {                                          // scale the phone down when the window is too short for it
    app.style.transform = `scale(${Math.min(1, (window.innerHeight - 20) / 864).toFixed(3)})`;
  } else app.style.transform = '';
  $('device').querySelectorAll('span').forEach(x => x.classList.toggle('on', x.dataset.d === device));
  localStorage.setItem('liveDevice', device);
  tellReader();
}
/* At phone size the reader also works as the APK does underneath: the phone's
   own Taiwanese and Hakka voices and its search model, run here by scripts/phone.py, in
   place of the PC's recordings and the PC's model (the reader's phonePreview). */
function tellReader(){
  try { const w = $('reader').contentWindow; if (w && w.phonePreview) w.phonePreview(device === 'mobile'); } catch (e) {}
}
$('reader').addEventListener('load', tellReader);
$('device').querySelectorAll('span').forEach(x => x.onclick = () => { device = x.dataset.d; applyDevice(); });
window.addEventListener('resize', () => { if (device === 'mobile') applyDevice(); });
/* The reader is loaded once and kept. It is served as it stands and, when
   translations are newer, rebuilt behind it on the server; once that rebuild
   is done the frame reloads, once, keeping its place (the chapter is in the
   address). It used to be rebuilt while the frame waited, and a frame kept
   waiting a minute for 50 MB gave up and stayed blank. */
let readerWatch = false;
async function showReader(){
  const rd = $('reader');
  if (!rd.src) rd.src = '/reader';
  if (readerWatch) return;
  let s;
  try { s = await (await fetch('/reader-stale')).json(); } catch (e) { return; }
  if (!s.stale && !s.building) return;
  readerWatch = true;
  try {
    if (!s.building) s = await post('/reader/rebuild', {});
    const since = s.built;
    for (let i = 0; i < 120 && mode === 'read'; i++) {
      await new Promise(r => setTimeout(r, 5000));
      try { s = await (await fetch('/reader-stale')).json(); } catch (e) { continue; }
      if (!s.building) { if (s.built > since) rd.contentWindow.location.reload(); break; }
    }
  } finally { readerWatch = false; }
}
$('handle').onclick = () => { panel.open = !panel.open; applyPanel(); };
$('mode').querySelectorAll('span').forEach(x => x.onclick = () => { mode = x.dataset.m; applyMode(); });
$('hide').onclick = () => { panel.open = false; applyPanel(); };
applyMode();
$('dock').onclick = () => { panel.side = panel.side === 'left' ? 'right' : 'left'; applyPanel(); };
applyPanel();

function esc(s){ return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
function ruby(h){ return h.replace(/\{([^{}|\]]+)\|([^{}\]]+)[}\]]/g, '<ruby>$1<rt>$2</rt></ruby>'); }   // {漢字|かんじ} furigana notation
function tdir(t){ return (TARGETS[t] && TARGETS[t].dir) || 'ltr'; }

/* ---------- word alignment (Side by side): click a word, its counterparts light up ---------- */
const SEG = (typeof Intl !== 'undefined' && Intl.Segmenter) ? new Intl.Segmenter(undefined, {granularity:'word'}) : null;
const WRE = /[\p{L}\p{M}\p{N}]+(?:['’][\p{L}\p{M}\p{N}]+)*/gu;
const segCache = new Map();
function segs(text, useSeg){                 // -> [{t, w}], w = is a word. Source: regex (Hebrew splits at maqaf); targets: Intl.Segmenter (zh/ja/th)
  const ck = (useSeg ? '1' : '0') + text; if (segCache.has(ck)) return segCache.get(ck);
  const out = [];
  if (useSeg && SEG) { for (const s of SEG.segment(text)) out.push({t: s.segment, w: !!s.isWordLike}); }
  else { let i = 0; for (const m of text.matchAll(WRE)) { if (m.index > i) out.push({t: text.slice(i, m.index), w:false}); out.push({t: m[0], w:true}); i = m.index + m[0].length; }
         if (i < text.length) out.push({t: text.slice(i), w:false}); }
  if (segCache.size > 3000) segCache.clear();
  segCache.set(ck, out); return out;
}
function wrap(text, side, v, useSeg){ let i = 0; return segs(text, useSeg).map(x => x.w ? `<span class="w" data-k="${side}:${v}:${++i}">${esc(x.t)}</span>` : esc(x.t)).join(''); }
function wordsOf(text, useSeg){ return segs(text, useSeg).filter(x => x.w).map(x => x.t); }
let sel = null, hov = null, alignStatus = '', statusKey = '';   // sel/hov: {side:'s'|'t', v, i}
const aligned = {}, aligning = new Set();       // chapKey|v -> [[s,t],...]
function chapKey(){ return cur ? `${cur.book}|${cur.chapter}|${tl}` : ''; }
function alignKey(v){ return chapKey() + '|' + v; }
function setAlignStatus(s, busy){ alignStatus = s; statusKey = chapKey(); const el = $('astat'); if (el) { el.textContent = s || 'click a word to see its counterpart'; el.className = 'astat' + (busy ? ' busy' : ''); } }
function paint(){
  const box = $('text');
  box.querySelectorAll('.w.sel,.w.link,.w.hov').forEach(x => x.classList.remove('sel','link','hov'));
  if (sel && sel.ck !== chapKey()) sel = null;
  const mark = (p, self, other) => {
    const me = box.querySelector(`.w[data-k="${p.side}:${p.v}:${p.i}"]`); if (me) me.classList.add(self);
    const pairs = aligned[alignKey(p.v)]; if (!pairs) return;
    const os = p.side === 's' ? 't' : 's';
    for (const [a, b] of pairs) { const mine = p.side === 's' ? a : b, theirs = p.side === 's' ? b : a;
      if (mine === p.i) { const o = box.querySelector(`.w[data-k="${os}:${p.v}:${theirs}"]`); if (o) o.classList.add(other); } }
  };
  if (hov) mark(hov, 'hov', 'hov');
  if (sel) mark(sel, 'sel', 'link');
}
async function ensureAlign(v){
  const key = alignKey(v); if (aligned[key] || aligning.has(key)) return;
  const s = cur.src.find(x => x.v === v), {vs, n} = parseVerses(texts[tl]), e = vs[v];
  if (!s || e === undefined) return;
  const running = !!(S && S.running);
  if (running && !browsing && cur.target === tl && n === v) { setAlignStatus(`verse ${v} is still being written`); return; }
  aligning.add(key);
  setAlignStatus(`aligning verse ${v}` + (running ? ' (waits for the running translation)' : '') + '…', true);
  try {
    const r = await post('/align', {book: cur.book, chapter: cur.chapter, v, lang: tl, slang: (LANGS[s.lang] || {}).name,
                                    src: wordsOf(s.text, false), tgt: wordsOf(e, true)});
    if (!r.pairs) throw new Error(r.error || 'no alignment');
    aligned[key] = r.pairs;
    setAlignStatus(r.pairs.length ? (r.cached ? '' : `verse ${v} aligned in ${r.seconds}s`) : `no word links found for verse ${v}`);
    paint();
  } catch (err) { setAlignStatus('alignment failed: ' + err.message); }
  finally { aligning.delete(key); }
}
$('text').addEventListener('click', e => {
  if (e.target.closest('#follow')) { following = true; browsing = null; fresh = new Set(); refresh(); return; }
  const w = e.target.closest('.w');
  if (!w) { if (sel) { sel = null; paint(); } return; }
  const [side, v, i] = w.dataset.k.split(':');
  if (sel && sel.side === side && sel.v === +v && sel.i === +i) { sel = null; paint(); return; }
  sel = {side, v:+v, i:+i, ck: chapKey()}; paint(); ensureAlign(+v);
});
$('text').addEventListener('mouseover', e => {
  const w = e.target.closest('.w'); if (!w) return;
  const [side, v, i] = w.dataset.k.split(':');
  if (!aligned[alignKey(+v)]) return;
  hov = {side, v:+v, i:+i}; paint();
});
$('text').addEventListener('mouseout', e => { if (hov && e.target.closest('.w')) { hov = null; paint(); } });
function schedule(){ if (!pending){ pending = true; requestAnimationFrame(render); } }
function setView(v){ view = v; localStorage.setItem('liveView', v); lastActive = null; render(); }
/* The live stream carries one language's counts. Switching language without
   reopening it left the old language's snapshot arriving over the new one, so
   a language with nothing translated wore English's numbers and looked
   finished - until the app was restarted and the stream opened on it. The
   stream follows the switch now, and the counts are re-read either way.
   A switch that came from the stream itself (a run started in another
   language) leaves the stream alone: closing it mid-run would drop tokens. */
function setTl(t, fromStream){ tl = t; localStorage.setItem('liveTl', t); $('lang').value = t; $('tlname').textContent = TARGETS[t].name;
  if (!fromStream) connect();
  refresh();
  if (browsing) browse(); else render(); }
/* TARGETS comes in the menus' order (scripts/lang_menu.py), and a run of
   languages under one heading - the Chinese ones - is drawn by `wrap`, as the
   reader draws it. One language alone needs no heading over it. */
function inGroups(codes, row, wrap){
  let h = '';
  for (let i = 0; i < codes.length; ) {
    const g = (TARGETS[codes[i]] || {}).group;
    let j = i + 1;
    if (g) while (j < codes.length && (TARGETS[codes[j]] || {}).group === g) j++;
    const rows = codes.slice(i, j).map(row).join('');
    h += g && j - i > 1 ? wrap(g, rows) : rows;
    i = j;
  }
  return h;
}
$('lang').innerHTML = inGroups(TCODES, t => `<option value="${t}">${TARGETS[t].native}</option>`, (g, rows) => `<optgroup label="${g}">${rows}</optgroup>`)
  + '<option value="all">All languages</option>';
$('lang').value = tl; $('tlname').textContent = TARGETS[tl].name;
$('lang').onchange = () => { if ($('lang').value !== 'all') setTl($('lang').value); };

function textFrom(t){ return t ? Object.keys(t.verses).map(Number).sort((a,b)=>a-b).map(n => '[' + n + '] ' + t.verses[n]).join(NL) + (t.notes ? NL + '---' + NL + t.notes : '') : ''; }
function parseVerses(text){           // {vs: {n: text}, notes, n: verse being written}
  const vs = {}, notesL = []; let n = null, inNotes = false;
  for (const line of (text || '').split(NL)) {
    if (line.trim() === '---') { inNotes = true; continue; }
    if (inNotes) { notesL.push(line); continue; }
    const m = line.trim().match(/^\[(\d+)\]\s*(.*)$/);
    if (m) { n = +m[1]; vs[n] = m[2]; }
    else if (n !== null && line.trim()) vs[n] += NL + line.trim();
  }
  return {vs, notes: notesL.join(NL).trim(), n};
}

function renderTabs(v, avail, L){
  const hasLxx = cur && cur.src && cur.src.some(s => s.lxx);
  let html = `<span data-v="orig" class="${v==='orig'?'on':''}">${cur ? L.name : 'Original'}</span>`;
  if (hasLxx) html += `<span data-v="lxx" class="${v==='lxx'?'on':''}" title="Swete's Septuagint">Septuagint</span>`;
  html += `<i class="sep"></i>`;
  for (const t of TCODES) html += `<span data-v="tr" data-t="${t}" class="${v==='tr'&&tl===t?'on':''} ${avail.includes(t)?'':'off'}">${TARGETS[t].native}</span>`;
  html += `<i class="sep"></i><span data-v="par" class="${v==='par'?'on':''} ${avail.includes(tl)?'':'off'}">Side by side</span>`;
  html += `<span data-v="all" class="${v==='all'?'on':''} ${avail.length>1?'':'off'}">Compare</span>`;
  $('tabs').innerHTML = html;
  $('tabs').querySelectorAll('span').forEach(t => t.onclick = () => { if (t.classList.contains('off')) return;
    if (t.dataset.t) { setTl(t.dataset.t); } setView(t.dataset.v); });
}

function render(){
  pending = false;
  const box = $('text');
  const running = liveNow(), job = watching() && !!(cur && cur.job);
  document.body.classList.toggle('live', running);
  const src = cur && cur.src && cur.src.length ? cur.src : null;
  const L = LANGS[(cur && cur.lang) || 'hbo'] || LANGS.hbo;
  const rtl = L.dir === 'rtl', ocls = 'orig ' + L.script.toLowerCase();
  const mixed = cur && cur.lang === 'mixed';
  const tag = s => mixed ? `<span class="lt">${LANGS[s.lang].name}</span>` : '';
  const avail = TCODES.filter(t => texts[t] !== undefined && (texts[t] || (running && cur && cur.target === t)));
  const hasLxx = !!(src && src.some(s => s.lxx));
  $('strip').hidden = !browsing && !(running && cur && cur.chapters);
  let v = view;
  if (!src) v = 'tr';
  if (v === 'lxx' && !hasLxx) v = 'orig';
  if (v === 'all' && avail.length + (hasLxx ? 1 : 0) < 2) v = avail.includes(tl) ? 'par' : 'orig';
  if ((v === 'tr' || v === 'par') && !avail.includes(tl)) v = hasLxx && view === 'lxx' ? 'lxx' : 'orig';
  renderTabs(v, avail, L);
  box.className = (v === 'par' || v === 'all') ? '' : 'plain';
  box.setAttribute('lang', (v === 'orig' || v === 'lxx') ? '' : tl);
  box.setAttribute('dir', (v === 'tr') ? tdir(tl) : 'ltr');
  const live = running && cur && cur.target === tl;
  // A job writes a batch of verses at a time, shortest first, so no one verse is "being written":
  // the ones that just came are lit instead of a caret following the last.
  const caret = live && !job ? '<span class="caret"></span>' : '';
  if (alignStatus && statusKey !== chapKey()) alignStatus = '';   // status belongs to another chapter/language
  const astat = v === 'par' ? `<small class="astat${aligning.size ? ' busy' : ''}" id="astat">${esc(alignStatus || 'click a word to see its counterpart')}</small>` : '';
  const W = S && !S.running && S.watch;
  const follow = W && !following ? `<button type="button" class="follow" id="follow">Follow the ${esc(TARGETS[W.target].name)} job · ${esc(W.book)} ${W.chapter}</button>` : '';
  const doing = job ? ` → ${TARGETS[cur.target].name} · ${esc(cur.phase || 'translating')} · ${Object.keys(parseVerses(texts[cur.target]).vs).length} of ${cur.verses} verses${cur.engine ? ' · ' + esc(cur.engine) : ''}`
    : running ? ' → ' + TARGETS[cur.target].name + ' · translating' : (avail.length ? ' → ' + avail.map(t => TARGETS[t].native).join(' · ') : ' · not translated yet');
  const head = cur ? `<div class="chhead"><h2>${cur.book} ${cur.chapter}</h2><small>${L.name}${doing}</small>${astat}${follow}</div>` : '';
  if (!cur) {
    box.innerHTML = `<div class="empty"><h3>Nothing selected</h3>Pick a book in the list on the right (or the Run box) to read its original text and any translations, or choose a target language and press Start. Text appears here as the model writes it.</div>`;
    return;
  }
  if (v === 'orig') {
    box.innerHTML = head + src.map(s => `<p class="ov ${ocls}" dir="${rtl?'rtl':'ltr'}"><sup>${s.v}</sup>${tag(s)}${esc(s.text)}</p>`).join('');
    return;
  }
  if (v === 'lxx') {
    box.innerHTML = head + src.map(s => `<p class="ov orig greek"><sup>${s.v}</sup>${s.lxx ? esc(s.lxx) : '<i class="empty">— no aligned verse</i>'}</p>`).join('');
    return;
  }
  if (v === 'par') {
    const {vs, notes, n} = parseVerses(texts[tl]);
    let html = head + '<div class="grid">';
    for (const s of src) {
      const e = vs[s.v], writing = live && !job && s.v === n;
      const cls = e === undefined ? 'e todo' : (writing || (job && fresh.has(s.v)) ? 'e active' : 'e');
      html += `<div class="o ${ocls}" dir="${rtl?'rtl':'ltr'}"><sup>${s.v}</sup>${tag(s)}${wrap(s.text, 's', s.v, false)}</div>
        <div class="${cls}" id="row-${s.v}" dir="${tdir(tl)}"><sup>${s.v}</sup>${e === undefined ? '…' : (writing ? ruby(esc(e)) + caret : (tl === 'ja-easy' ? ruby(esc(e)) : wrap(e, 't', s.v, true)))}</div>`;
    }
    if (notes) html += `<div class="notes">${ruby(esc(notes))}</div>`;
    box.innerHTML = html + '</div>';
    paint();
    if (live && !job && n !== lastActive) { lastActive = n; const r = document.getElementById('row-' + n); if (r) r.scrollIntoView({block:'center', behavior:'smooth'}); }
    return;
  }
  if (v === 'all') {
    const parsed = {}; for (const t of avail) parsed[t] = parseVerses(texts[t]);
    let html = head;
    for (const s of src) {
      html += `<div class="cmp" id="row-${s.v}"><div class="row"><span class="lab">${L.name} ${s.v}</span><span class="txt ${ocls}" dir="${rtl?'rtl':'ltr'}">${tag(s)}${esc(s.text)}</span></div>`;
      if (s.lxx) html += `<div class="row"><span class="lab">LXX</span><span class="txt orig greek">${esc(s.lxx)}</span></div>`;
      for (const t of avail) {
        const e = parsed[t].vs[s.v], act = running && cur.target === t && (job ? fresh.has(s.v) : parsed[t].n === s.v);
        html += `<div class="row"><span class="lab" title="${esc(engines[t] ? 'written by ' + engines[t] : '')}">${TARGETS[t].native}</span><span class="txt ${act?'active':''}" lang="${t}" dir="${tdir(t)}">${e === undefined ? '…' : ruby(esc(e)) + (act ? '<span class="caret"></span>' : '')}</span></div>`;
      }
      html += '</div>';
    }
    box.innerHTML = html;
    if (running && !job && cur) { const n = parsed[cur.target] && parsed[cur.target].n; if (n !== lastActive) { lastActive = n; const r = document.getElementById('row-' + n); if (r) r.scrollIntoView({block:'center', behavior:'smooth'}); } }
    return;
  }
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  const raw = texts[tl] || '';
  let html = ruby(esc(raw)).replace(/^\[(\d+)\]\s*/gm, '<sup>$1</sup>');
  const i = html.indexOf(NL + '---');
  if (i >= 0) html = html.slice(0, i) + '<div class="notes">' + html.slice(i + 4).trim() + '</div>';
  if (!raw) html = '<span class="empty">Waiting for the model…</span>';
  box.innerHTML = head + html + caret;
  if (live && atBottom) box.scrollTop = box.scrollHeight;
}

function tick(){
  if (!cur || !liveNow() || !cur.started) return;
  const el = (Date.now()/1000 - cur.started);
  $('el').textContent = el < 60 ? el.toFixed(0)+'s' : Math.floor(el/60)+'m '+Math.floor(el%60)+'s';
  $('tok').textContent = cur.tokens;
  $('tps').textContent = el > 1 ? (cur.tokens/el).toFixed(1) : '—';
}
function bookProgress(name){ const b = S && S.books.find(x => x.name === name || x.code === name); if (b) $('bprog').textContent = b.done + ' / ' + b.total; }
const fmtN = n => n >= 1e6 ? (n/1e6).toFixed(2) + 'M' : n >= 1e4 ? (n/1e3).toFixed(0) + 'k' : String(n || 0);
const fmtT = s => { s = Math.round(s || 0); const h = Math.floor(s/3600), m = Math.floor(s%3600/60); return h ? `${h}h ${m}m` : m ? `${m}m ${s%60}s` : `${s}s`; };
const fmtAge = t => { if (!t) return ''; const m = (Date.now()/1000 - t)/60;
  return m < 60 ? `built ${Math.round(m)} min ago` : (m < 1440 ? `built ${Math.round(m/60)} h ago` : `built ${Math.round(m/1440)} d ago`); };
/* The model work has its own token counter, kept apart from the translation's:
   what the analysis jobs have spent, in this session and over all of them. */
function workTotals(t){
  if (!t || !t.session) return '';
  const row = (lab, x, tip) => `<span title="${esc(tip)}"><small>${lab}</small><b>${fmtN(x.calls)}</b> calls · <b>${fmtN(x.output_tokens)}</b> tokens out`
    + ` · <b>${fmtN(x.prompt_tokens)}</b> in · <b>${fmtT(x.seconds)}</b> · <b>${x.tps || '—'}</b> tok/s</span>`;
  const byJob = Object.entries(t.by_job || {}).sort((a, b) => b[1].output_tokens - a[1].output_tokens)
    .map(([j, x]) => `${j.replace(/-/g, ' ')}: ${fmtN(x.output_tokens)} tokens in ${fmtN(x.calls)} calls`).join(NL);
  return `<div class="wtot">`
    + row('Session', t.session, 'what the analysis has asked of the model since this dashboard started')
    + row('Analysis', t, 'every call the analysis jobs have made, counted apart from the translation above'
          + (byJob ? NL + NL + byJob : '')) + `</div>`;
}
/* The model work in two parts: what is left to do above, a card a job with its
   Start and Stop, how its processes are doing and a chart of how it is getting
   on; what is done below, as short rungs. A job started here is kept running -
   started again if its process ends - until it is done or stopped here, so a
   night's work goes on while nobody watches. "Tonight" ticks the jobs to start
   together with one button at the end of the day; the ticks are this browser's. */
const TONIGHT = 'ebible.tonight', DONE_OPEN = 'ebible.doneOpen';
function tonight(){ try { return new Set(JSON.parse(localStorage.getItem(TONIGHT) || '[]')); } catch (e) { return new Set(); } }
function setTonight(job, on){
  const s = tonight(); on ? s.add(job) : s.delete(job);
  try { localStorage.setItem(TONIGHT, JSON.stringify([...s])); } catch (e) {}
  workBar();
}
/* A card folded to its one line stays folded, in this browser, until opened again. */
const MINI = 'ebible.minimized';
function minis(){ try { return new Set(JSON.parse(localStorage.getItem(MINI) || '[]')); } catch (e) { return new Set(); } }
function setMini(key, on){
  const s = minis(); on ? s.add(key) : s.delete(key);
  try { localStorage.setItem(MINI, JSON.stringify([...s])); } catch (e) {}
  workBar();
}
function doneOpen(){ try { return localStorage.getItem(DONE_OPEN) !== '0'; } catch (e) { return true; } }
function setDoneOpen(on){ try { localStorage.setItem(DONE_OPEN, on ? '1' : '0'); } catch (e) {} }
const ago = t => { if (!t) return ''; const s = Date.now()/1000 - t;
  return s < 90 ? `${Math.max(0, Math.round(s))} s ago` : s < 5400 ? `${Math.round(s/60)} min ago` : s < 172800 ? `${(s/3600).toFixed(1)} h ago` : `${Math.round(s/86400)} days ago`; };
const hrs = h => h == null ? '—' : h < 1 ? `${Math.max(1, Math.round(h*60))} min` : h < 48 ? `${h.toFixed(h < 10 ? 1 : 0)} h` : `${(h/24).toFixed(1)} days`;
const clock = t => new Date(t*1000).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'});
const bytes = b => b >= 1073741824 ? (b/1073741824).toFixed(1) + ' GB' : Math.round(b/1048576) + ' MB';
const QUIET_MIN = 30;                      // a running job whose log says nothing this long is worth a look

/* The chart from the Voice Lab dashboard (ShrineGirl/VoiceLab/dashboard): for
   a voice being taught, the thin line is every reading of its loss and the dots
   the steady ones, lower being better, the top tenth cut off so the first steep
   minutes do not flatten the rest; for any other job, how many are done over
   the time it has run. */
function wchart(pts, steady, o){
  const W = 360, H = 104, L = 42, R = 6, T = 8, B = 16;
  const all = [...pts, ...steady];
  if (all.length < 2) return `<div class="wch none">${esc(o.empty)}</div>`;
  const xs = all.map(p => p[0]), ys = all.map(p => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs, x0 + 1e-9);
  let lo, hi;
  if (o.score) {
    const s = [...ys].sort((a, b) => a - b);
    lo = s[0]; hi = s[Math.floor(s.length * 0.9)] ?? lo;
    const pad = Math.max((hi - lo) * 0.15, 0.002); lo -= pad; hi = Math.max(hi + pad, lo + 0.01);
  } else { lo = Math.min(...ys); hi = Math.max(...ys); if (hi - lo < 1) hi = lo + 1; }
  const X = x => L + (x - x0) / (x1 - x0) * (W - L - R), Y = y => T + (1 - (Math.min(y, hi) - lo) / (hi - lo)) * (H - T - B);
  let g = '';
  let said = null;
  for (let i = 0; i <= 2; i++) {
    const y = lo + (hi - lo) * i / 2, txt = o.yfmt(y);
    g += `<line x1="${L}" x2="${W - R}" y1="${Y(y)}" y2="${Y(y)}" stroke="var(--border)"/>`
       + (txt === said ? '' : `<text x="${L - 4}" y="${Y(y) + 3.5}" text-anchor="end" font-size="9.5" fill="var(--muted)">${txt}</text>`);
    said = txt;                            // a count that has moved by one says each number once
  }
  g += `<text x="${L}" y="${H - 3}" font-size="9.5" fill="var(--muted)">${o.xfmt(x0)}</text>`
     + `<text x="${W - R}" y="${H - 3}" text-anchor="end" font-size="9.5" fill="var(--muted)">${o.xfmt(x1)}</text>`;
  const line = (ps, w, op) => `<path d="${ps.map((p, i) => (i ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[1]).toFixed(1)).join('')}"`
     + ` fill="none" stroke="var(--accent)" stroke-width="${w}" stroke-opacity="${op}" vector-effect="non-scaling-stroke"/>`;
  if (pts.length) g += line(pts, steady.length ? 1.1 : 1.8, steady.length ? 0.45 : 1);
  if (steady.length) {
    g += line(steady, 1.8, 1);
    for (const p of steady) g += `<circle cx="${X(p[0])}" cy="${Y(p[1])}" r="2.4" fill="var(--accent)"/>`;
  } else { const p = pts[pts.length - 1]; g += `<circle cx="${X(p[0])}" cy="${Y(p[1])}" r="3" fill="var(--accent)"/>`; }
  return `<svg class="wch" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.label)}"><title>${esc(o.label)}</title>${g}</svg>`;
}

/* Whether a voice is still learning, as the Voice Lab's "last 10 min" says it:
   the newest score against the score a while back - 30 minutes, or 10 epochs -
   each the mean of three readings, so one noisy reading does not decide it.
   Under 1% either way is levelling off. The steady scores are used when the
   trainer gives them, being measured on the same lessons every time. */
function scoreTrend(sc){
  const s = (sc.scores.length >= 2 ? sc.scores : sc.points).slice().sort((a, b) => a[0] - b[0]);
  const span = sc.x === 'minutes' ? 30 : 10;
  const mean = ps => ps.reduce((n, p) => n + p[1], 0) / ps.length;
  if (!s.length) return {now: null, delta: null, span};
  const end = s[s.length - 1][0], now = mean(s.slice(-3));
  let i = -1;
  for (let k = 0; k < s.length; k++) if (s[k][0] <= end - span) i = k;
  if (i < 0) return {now, delta: null, span};
  const then = mean(s.slice(Math.max(0, i - 1), i + 2)), delta = now - then;
  const word = Math.abs(delta) < 0.01 * Math.abs(then) ? 'levelling off' : delta < 0 ? 'better' : 'worse';
  return {now, delta, span, word};
}
const nice = k => k.replace(/-/g, ' ');
function jobCard(it, group, ticked, mini){
  const run = it.running, waiting = !run && it.restart_in != null, gaveUp = !run && !!it.gave_up;
  const cls = run ? 'run' : waiting ? 'warn' : gaveUp ? 'err' : 'idle';
  const sc = it.scores, unit = sc ? ' ' + sc.x : '';
  const pct = it.total ? Math.min(100, 100 * it.done / it.total) : 0;   // an unfinished job never reads 100%
  const pctTxt = pct >= 99.95 ? '99.9' : pct.toFixed(pct < 10 || pct > 99 ? 1 : 0);
  const quiet = run && it.log_at && (Date.now()/1000 - it.log_at) / 60 > QUIET_MIN;
  const state = run && it.stopping
      ? `<span class="dot warn"></span><b>Stopping</b> · saving its place first, up to two minutes`
    : run
      ? `<span class="dot run"></span><b>Running</b>${it.since ? ' for ' + fmtT(Date.now()/1000 - it.since) : ''}`
        + (it.auto ? ' · started again if it stops' : ' · started outside the dashboard, so not started again if it stops')
    : waiting ? `<span class="dot warn"></span><b>Stopped${it.stopped ? ' at ' + clock(it.stopped) : ''}</b> · starting again in ${fmtT(it.restart_in)}`
    : gaveUp ? `<span class="dot err"></span><b>Kept stopping</b> · started again ${it.restarts} time${it.restarts === 1 ? '' : 's'} in an hour, then left: press Start to try again`
    : `<span class="dot"></span>Not running`;
  const pace = run && it.rate ? ` · ${it.rate >= 10 ? Math.round(it.rate) : it.rate.toFixed(1)}${unit} an hour · about ${hrs(it.left_h)} left` : '';
  const buttons = (it.startable ? `<label class="chk" title="start this with the others ticked, from Start tonight's jobs">`
        + `<input type="checkbox" data-f="t-${it.job}" ${ticked ? 'checked' : ''} onchange="setTonight('${it.job}', this.checked)"> tonight</label>` : '')
    + (it.startable ? (run || waiting
        ? `<button class="halt" data-f="s-${it.job}" onclick="workStop('${it.job}')">Stop</button>`
        : `<button class="go" data-f="g-${it.job}" onclick="workStart('${it.job}')">Start</button>`)
      : `<span class="tag">${it.held ? 'held until step 4' : 'not a job here'}</span>`);
  const fold = `<button class="mini" data-f="m-${it.key}" aria-expanded="${mini ? 'false' : 'true'}" onclick="setMini('${it.key}', ${!mini})"`
    + ` title="${mini ? 'show this card in full' : 'fold this card to one line'}" aria-label="${mini ? 'expand' : 'minimize'} ${esc(nice(it.key))}">${mini ? '▸' : '▾'}</button>`;
  const head = `<div class="top">${fold}<span class="nm">${esc(nice(it.key))}</span><span class="tag">${esc(group)}</span><span class="sp"></span>${buttons}</div>`;
  const bar = `<div class="bar2" role="progressbar" aria-valuemin="0" aria-valuemax="${it.total}" aria-valuenow="${it.done}" aria-label="${esc(nice(it.key))}"><i style="width:${pct.toFixed(1)}%"></i></div>`;
  if (mini) {                              // folded: one line of how it stands; a stop and its reason still shown
    const word = run && it.stopping ? 'Stopping' : run ? 'Running' : waiting ? 'Waiting to restart' : gaveUp ? 'Kept stopping' : 'Not running';
    let m = head + bar + `<div class="nums"><span class="dot ${cls === 'idle' ? '' : cls}"></span> ${word} · <b>${fmtN(it.done)}</b> / ${fmtN(it.total)}${unit} · ${pctTxt}%${pace}</div>`;
    if (waiting || gaveUp) m += `<div class="state">${state}</div>` + (it.why ? `<div class="why" title="${esc(it.why)}">${esc(it.why)}</div>` : '');
    return `<section class="card ${cls} folded">${m}</section>`;
  }
  let body = head
    + `<div class="what" title="${esc(it.what)}">${esc(it.what)}</div>`
    + bar
    + `<div class="nums"><b>${fmtN(it.done)}</b> / ${fmtN(it.total)}${unit} · ${pctTxt}%${pace}</div>`
    + `<div class="state">${state}</div>`;
  if (!run && (waiting || gaveUp) && it.why)
    body += `<div class="why" title="${esc(it.why)}">${it.exit != null ? 'exit ' + it.exit + ': ' : ''}${esc(it.why)}</div>`;
  if (run) {
    const u = it.usage;
    body += `<div class="stats2">`
      + `<div title="times it was started again in the last hour"><small>Restarts · 1 h</small><b>${it.restarts || 0}</b></div>`
      + `<div title="processor (share of one core) and memory, its child processes included"><small>CPU · RAM</small><b>${u ? u.cpu + '% · ' + bytes(u.ram) : '—'}</b></div>`
      + `<div class="${quiet ? 'quiet' : ''}"><small>Last log</small><b>${it.log_at ? ago(it.log_at) + (quiet ? ' · quiet' : '') : '—'}</b></div>`
      + `<div title="process ids: ${(it.pids || []).join(', ')}"><small>Process</small><b>${(it.pids || [])[0] || '—'}${(it.pids || []).length > 1 ? ' +' + (it.pids.length - 1) : ''}</b></div></div>`;
  }
  if (sc && (sc.points.length || sc.scores.length)) {
    const t = scoreTrend(sc);
    body += `<div class="stats2">`
      + `<div title="the newest ${sc.scores.length ? 'steady score (the same lessons every time)' : 'reading'} of the ${esc(sc.label)}; lower is better"><small>Score now</small><b>${t.now != null ? t.now.toFixed(3) : '—'}</b></div>`
      + `<div title="the lowest it has reached"><small>Best</small><b>${sc.best != null ? sc.best.toFixed(3) : '—'}</b></div>`
      + `<div class="${t.word === 'worse' ? 'quiet' : ''}" title="the change over the last ${t.span} ${sc.x}, averaged over the newest readings so one noisy reading does not decide it">`
      + `<small>Last ${t.span} ${sc.x}</small><b>${t.delta == null ? '—' : Math.abs(t.delta) < 0.0005 ? '0.000' : (t.delta > 0 ? '+' : '') + t.delta.toFixed(3)}</b>${t.word ? `<span class="w">${t.word}</span>` : ''}</div></div>`;
    if (t.word === 'levelling off')
      body += `<div class="flat">Hardly changed over the last ${t.span} ${sc.x}: more training at this rate will gain little.</div>`;
    body += wchart(sc.points, sc.scores, {score: true, yfmt: y => y.toFixed(3), xfmt: x => x === sc.points.concat(sc.scores).reduce((m, p) => Math.max(m, p[0]), 0) ? `${Math.round(x)} ${sc.x}` : `${Math.round(x)}`, empty: '',
      label: `${sc.label} by ${sc.x} trained: lower is better${sc.best != null ? '; best ' + sc.best.toFixed(3) : ''}`});
  } else if (run || (it.history || []).length > 1) {
    body += wchart(it.history || [], [], {yfmt: y => fmtN(Math.round(y)), xfmt: clock, empty: 'the chart starts after a few minutes of running',
      label: `${nice(it.key)} done over time`});
  }
  if (sc && sc.can_sample) body += samplesBox(it, sc);
  if (run && it.log) body += `<div class="lg${quiet ? ' quiet' : ''}" title="last line of logs/job_${esc(it.job)}.log">${esc(it.log)}</div>`;
  return `<section class="card ${cls}">${body}</section>`;
}

/* What a voice being taught sounds like, as VoiceLab plays it: the same verses read
   every 15 minutes of training, newest first, under the recording it learns from, so
   an ear can tell what the loss cannot - whether it is getting nearer. */
const SMP_SHUT = 'ebible.samplesShut';
function smpOpen(key){ try { return !JSON.parse(localStorage.getItem(SMP_SHUT) || '[]').includes(key); } catch (e) { return true; } }
function setSmpOpen(key, on){
  try { const s = new Set(JSON.parse(localStorage.getItem(SMP_SHUT) || '[]')); on ? s.delete(key) : s.add(key);
        localStorage.setItem(SMP_SHUT, JSON.stringify([...s])); } catch (e) {}
}
function samplesBox(it, sc){
  const smp = sc.samples || [];
  const when = t => { const d = new Date(t*1000);       // the day only when it is not today
    return (d.toDateString() === new Date().toDateString() ? '' : d.toLocaleDateString([], {month:'short', day:'numeric'}) + ' ') + clock(t); };
  const mins = m => m < 60 ? `${Math.round(m)} min` : `${Math.floor(m/60)} h ${String(Math.round(m % 60)).padStart(2, '0')}`;
  const make = sc.making
    ? `<button data-f="p-${it.job}" disabled>Making a sample…</button><span>${it.running ? 'at its next step' : 'from the newest checkpoint'}</span>`
    : `<button data-f="p-${it.job}" onclick="workSample('${it.job}')" title="${it.running ? 'the voice as it is this minute' : 'the voice as its newest checkpoint holds it'}">Make sample</button>`;
  const what = sc.verses ? `<span>${esc(sc.verses.join(' · '))}</span>` : '';
  const row = (head, sub, url, label, cls) => `<div class="row${cls ? ' ' + cls : ''}"><div><b>${head}</b><small>${sub}</small></div>`
    + `<audio controls preload="none" src="${url}" data-f="a-${url}" aria-label="${esc(label)}"></audio></div>`;
  let list = sc.teacher ? row('Recording', 'what it learns from', sc.teacher, 'the recording it learns from', 'teacher') : '';
  list += smp.map(s => row(mins(s.minutes),
      `${s.score != null ? 'score ' + s.score.toFixed(3) + '<br>' : ''}${when(s.made)}`, s.url,
      `sample after ${Math.round(s.minutes)} minutes of training`)).join('');
  if (!smp.length) list += `<div class="none">The first sample comes after 15 minutes of training.</div>`;
  return `<details class="smp" ${smpOpen(it.key) ? 'open' : ''} ontoggle="setSmpOpen('${it.key}', this.open)">`
    + `<summary>Samples (${smp.length})</summary><div class="hd2">${make}${what}</div><div class="list" data-s="l-${it.job}">${list}</div></details>`;
}
async function workSample(job){
  const r = await post('/work/sample', {job});
  if (!r.ok) alert(r.error || 'could not make a sample');
  setTimeout(workBar, 700);
}

function doneRungs(groups){
  return groups.map(g => {
    const items = g.items.filter(i => i.done || i.count);
    if (!items.length) return '';
    return `<div class="grp"><span class="gl">${esc(g.label)}</span>` + items.map(it => {
      const done = it.done || it.count || 0;
      const tip = `${it.what}${it.unit ? ' — ' + fmtN(it.count) + ' ' + it.unit : ''}${it.built ? ' · ' + fmtAge(it.built) : ''}`;
      const nm = it.view === false ? `<span class="nm plain">${esc(nice(it.key))}</span>`
        : `<span class="nm" onclick="showLayer('${it.key}')" title="show what this has produced">${esc(nice(it.key))}</span>`;
      return `<span class="j full" title="${esc(tip)}">${nm} <span class="b"><i style="width:100%"></i></span> <b>${fmtN(done)}</b></span>`;
    }).join('') + `</div>`;
  }).join('');
}

async function workBar(){
  let w;
  try { w = await (await fetch('/work')).json(); } catch (e) { return; }
  const el = $('work');
  const groups = (w.groups || []).filter(g => g.items.some(i => i.done || i.count || (i.startable && i.total)));
  if (!groups.length) { el.hidden = $('split').hidden = true; return; }
  el.hidden = $('split').hidden = false;
  const isTodo = i => i.job && i.total && i.done < i.total;
  const order = i => i.running ? 0 : i.restart_in != null ? 1 : i.gave_up ? 2 : i.startable ? 3 : 4;
  const todo = groups.flatMap(g => g.items.filter(isTodo).map(i => [i, g.label])).sort((a, b) => order(a[0]) - order(b[0]));
  const done = groups.map(g => ({...g, items: g.items.filter(i => !isTodo(i))}));
  const ticks = tonight(), folded = minis();
  const ready = todo.filter(([i]) => i.startable && ticks.has(i.job) && !i.running && i.restart_in == null);
  const nrun = todo.filter(([i]) => i.running).length;
  const gpu = w.gpu ? `<span class="gpu" title="the graphics card, read every 10 s">GPU <b>${w.gpu.util.toFixed(0)}%</b> · <b>${(w.gpu.mem/1024).toFixed(1)}</b>/${(w.gpu.mem_total/1024).toFixed(0)} GB · <b>${w.gpu.temp.toFixed(0)}°C</b> · <b>${w.gpu.power.toFixed(0)} W</b></span>` : '';
  const ndone = done.reduce((n, g) => n + g.items.filter(i => i.done || i.count).length, 0);
  const keep = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.f : null;
  // Drawing the bar again would cut off a sample being listened to: wait until it ends.
  // One paused part-way keeps its place, and a sample list its scroll.
  const players = [...el.querySelectorAll('audio')];
  if (players.some(a => !a.paused && !a.ended)) { W_LAST = todo; return; }
  const at = {}, scrolled = {};
  players.forEach(a => { if (a.currentTime && !a.ended) at[a.getAttribute('src')] = a.currentTime; });
  el.querySelectorAll('[data-s]').forEach(l => { if (l.scrollTop) scrolled[l.dataset.s] = l.scrollTop; });
  el.innerHTML = `<div class="hd"><b>Model work</b>${gpu}<span class="sp"></span>`
      + `<span class="nrun">${nrun ? nrun + (nrun > 1 ? ' jobs' : ' job') + ' running' : 'nothing running'}`
      + (w.awake ? ` · <span title="Windows is kept from sleeping while the jobs you started run; the screen may still turn off. Stop all to let it sleep.">keeping the PC awake</span>` : '') + `</span>`
      + `<button class="go" data-f="tonight" ${ready.length ? '' : 'disabled'} onclick="startTonight()" title="start every job ticked tonight that is not running">Start tonight's jobs${ready.length ? ' (' + ready.length + ')' : ''}</button>`
      + (w.anyrunning ? `<button class="stopall" data-f="stopall" onclick="workStop()">Stop all — free the GPU</button>`
          : `<button data-f="queue" onclick="workStart('queue')" title="run every unfinished study job, one after another">Run the queue</button>`)
      + `</div>`
      + `<div class="sec">To do <span>${todo.length}</span></div>`
      + (todo.length ? `<div class="todo">${todo.map(([i, g]) => jobCard(i, g, ticks.has(i.job), folded.has(i.key))).join('')}</div>` : `<div class="none">Nothing left to do.</div>`)
      + `<details class="done" ${doneOpen() ? 'open' : ''} ontoggle="setDoneOpen(this.open)"><summary class="sec">Done <span>${ndone}</span></summary>${doneRungs(done)}</details>`
      + workTotals(w.tokens);                 // the counter closes the area, under the last rung
  el.querySelectorAll('audio').forEach(a => { const t = at[a.getAttribute('src')];
    if (t) { a.addEventListener('loadedmetadata', () => { a.currentTime = t; }, {once: true}); a.preload = 'auto'; a.load(); } });
  el.querySelectorAll('[data-s]').forEach(l => { if (scrolled[l.dataset.s]) l.scrollTop = scrolled[l.dataset.s]; });
  if (keep) { const f = el.querySelector(`[data-f="${keep}"]`); if (f) f.focus(); }
  W_LAST = todo;
}
let W_LAST = [];
async function startTonight(){
  const ticks = tonight();
  for (const [i] of W_LAST) if (i.startable && ticks.has(i.job) && !i.running && i.restart_in == null) await post('/work/start', {job: i.job});
  setTimeout(workBar, 700);
}
async function showLayer(key){          // open, in the reader, whatever this layer has produced
  mode = 'read'; applyMode();
  const rd = $('reader');
  for (let i = 0; i < 60 && !(rd.contentWindow && rd.contentWindow.openView); i++) await new Promise(r => setTimeout(r, 200));
  try { await rd.contentWindow.openView(key); } catch (e) { console.warn(e); }
}
async function workStart(job){
  const r = await post('/work/start', {job: job === 'queue' ? 'queue' : job});
  if (!r.ok) alert(r.error || 'could not start');
  setTimeout(workBar, 700);
}
async function workStop(job){ await post('/work/stop', job ? {job} : {}); setTimeout(workBar, 700); }
setInterval(workBar, 8000);
workBar();

function totals(s){
  const ss = s.session, lt = s.lifetime;
  $('ss_ch').textContent = ss.chapters; $('ss_tok').textContent = fmtN(ss.tokens); $('ss_time').textContent = fmtT(ss.seconds); $('ss_tps').textContent = ss.tps || '—';
  $('lt_ch').textContent = lt.chapters; $('lt_tok').textContent = fmtN(lt.output_tokens); $('lt_ptok').textContent = fmtN(lt.prompt_tokens);
  $('lt_time').textContent = fmtT(lt.seconds); $('lt_tps').textContent = lt.tps || '—';
  $('lt_ch').title = Object.entries(lt.by_lang || {}).map(([k,v]) => `${TARGETS[k] ? TARGETS[k].native : k}: ${v}`).join(' · ');
}

/* The header's model select. The list comes from Ollama each time the menu
   is opened, so "in memory" is true when read; the configured model is always
   an option, marked when Ollama does not have it, so a stale config.json is
   visible rather than silently shown as something else. */
let modelsOk = false;
async function loadModels(){
  const sel = $('model');
  let r;
  try { r = await (await fetch('/models')).json(); } catch (e) { r = {ok:false, error:'dashboard not answering', model: sel.value || (S && S.model) || '', models:[]}; }
  modelsOk = r.ok;
  const list = r.models.slice();
  if (!list.some(m => m.name === r.model)) list.unshift({name:r.model, missing:true});
  sel.innerHTML = '';
  for (const m of list) {
    const o = document.createElement('option'); o.value = m.name;
    o.textContent = m.name + (m.missing ? ' · not installed' : ` · ${m.gb} GB`) + (m.loaded ? ' · in memory' : '');
    sel.appendChild(o);
  }
  sel.value = r.model;
  sel.disabled = !r.ok || !!(S && S.running);
  sel.title = r.ok ? 'the model translation runs and new study jobs use; the choice is written to config.json. A job already running keeps the model it started with.'
                   : r.error + ' - the model cannot be changed until it is';
}
$('model').onfocus = loadModels;
$('model').onchange = async () => {
  const sel = $('model'), was = S ? S.model : sel.value;
  const r = await post('/model', {model: sel.value});
  if (!r.ok) { alert(r.error); sel.value = was; return; }
  refresh();
};

function applySnapshot(s){
  S = s;
  const ms = $('model');
  if (ms.value !== s.model && [...ms.options].some(o => o.value === s.model)) ms.value = s.model;
  if (!ms.options.length) { const o = document.createElement('option'); o.value = o.textContent = s.model; ms.appendChild(o); ms.value = s.model; }
  ms.disabled = s.running || !modelsOk;
  const pill = $('pill');
  pill.textContent = s.running ? s.status : (s.error ? 'error' : s.status);
  pill.className = 'pill' + (s.running ? ' run' : (s.error ? ' err' : ''));
  if (!s.running && s.watch) { pill.textContent = `${TARGETS[s.watch.target].name} job: ${s.watch.book} ${s.watch.chapter}`; pill.className = 'pill run'; }
  pill.title = s.run ? `run: ${s.run.book} ${s.run.chapters} → ${s.run.lang}` : '';
  $('start').disabled = s.running; $('stop').disabled = !s.running;
  $('prev').disabled = s.running; $('next').disabled = s.running;
  if (s.current) { cur = s.current; texts = {[cur.target]: cur.text}; if (cur.target !== tl) setTl(cur.target); browsing = null; runStrip(cur);
    if (view === 'orig' || view === 'lxx') { view = 'par'; localStorage.setItem('liveView', view); } }
  else if (!s.running && s.watch && following) { cur = {...s.watch}; texts = {[cur.target]: cur.text}; browsing = null;
    if (cur.target !== tl) setTl(cur.target, true); runStrip(cur);
    if (view === 'orig' || view === 'lxx') { view = 'par'; localStorage.setItem('liveView', view); } }
  else if (!cur && s.last) { cur = s.last; texts = {[cur.target]: cur.text}; }
  if (s.error) texts[tl] = 'ERROR: ' + s.error;
  if (!s.running && !browsing && following && !s.watch && cur && cur.book) {          // a run just ended (or the page loaded after one): hand the
    const b = (s.books || []).find(x => x.name === cur.book);  // chapter to browse mode so the strip is clickable again
    if (b) { $('book').value = b.code; $('ch').value = cur.chapter; browse(); }
  }
  if (cur) {
    $('cur').textContent = cur.book + ' ' + cur.chapter; $('vv').textContent = cur.verses; bookProgress(cur.book);
    if (!s.running && !watching() && cur.started) { $('tok').textContent = cur.tokens; const r = s.recent[0];
      if (r && r.book === cur.book && r.chapter === cur.chapter) { $('el').textContent = r.seconds + 's'; $('tps').textContent = r.tps || '—'; } }
  }
  totals(s);
  $('prog').textContent = s.bible_done + ' / ' + s.bible_total + ' chapters';
  $('bar').firstElementChild.style.width = (100*s.bible_done/Math.max(1,s.bible_total)).toFixed(2)+'%';
  $('targets').innerHTML = TCODES.map(t => `<span data-t="${t}" class="${t===tl?'on':''}" title="${TARGETS[t].name}">${TARGETS[t].native} ${s.targets[t].done}</span>`).join('');
  $('targets').querySelectorAll('span').forEach(x => x.onclick = () => setTl(x.dataset.t));
  const sel = $('book'), keep = sel.value;
  sel.innerHTML = '<option value="ALL">All books (canonical order)</option>' +
    s.books.map(b => `<option value="${b.code}">${b.name} (${b.done}/${b.total})</option>`).join('');
  sel.value = keep || 'ALL';
  const curCode = browsing ? browsing.code : (cur ? (s.books.find(x => x.name === cur.book) || {}).code : null);
  let html = '', lastT = '';
  for (const b of s.books) {
    if (b.testament !== lastT) { html += `<h3>${b.testament === 'OT' ? 'Old Testament' : 'New Testament'}</h3>`; lastT = b.testament; }
    const cls = b.code === curCode ? 'on' : (b.total && b.done >= b.total ? 'full' : (b.done ? 'part' : ''));
    html += `<div class="bk ${cls}" data-code="${b.code}"><span>${b.name}</span><span class="b"><i style="width:${b.total?100*b.done/b.total:0}%"></i></span><span class="ct">${b.done}/${b.total}</span></div>`;
  }
  $('books').innerHTML = html;
  document.querySelectorAll('#books .bk').forEach(d => d.onclick = () => { if (S.running) return; following = false; $('book').value = d.dataset.code; $('ch').value = '1'; browse(); });
  if (s.recent.length) $('recent').innerHTML = s.recent.map(r =>
    `<div class="rec" data-b="${r.book}" data-c="${r.chapter}" data-t="${r.target}"><span>${r.book} ${r.chapter} <small>${TARGETS[r.target].native} · ${r.got}/${r.expected} vv${r.attempts>1?' · 2 tries':''}</small></span>
     <span class="${r.status==='OK'?'ok':'warn'}">${r.status==='OK'?'OK':'WARN'} <small>${r.seconds}s${r.tps?' · '+r.tps+' t/s':''}</small></span></div>`).join('');
  document.querySelectorAll('#recent .rec').forEach(d => d.onclick = () => { if (S.running) return; following = false;
    const b = S.books.find(x => x.name === d.dataset.b); if (b) { $('book').value = b.code; $('ch').value = d.dataset.c; if (d.dataset.t !== tl) setTl(d.dataset.t); browse(); } });
  if (!s.running && !s.current && !browsing && !cur) browse();
  schedule(); tick();
}

/* ---------- chapter strip: browse control when idle, progress display during a run ---------- */
function renderStrip(book, target, chapters, current, doneSet, clickable){
  const strip = $('strip'); strip.hidden = false;
  strip.innerHTML = `<span class="lbl">${book} · ${TARGETS[target].native}</span>` + chapters.map(c =>
    `<a class="${+c === +current ? 'on' : (doneSet.has(String(c)) ? 'tr' : '')}" data-c="${c}">${c}</a>`).join('');
  if (clickable) strip.querySelectorAll('a').forEach(a => a.onclick = () => { following = false; $('ch').value = a.dataset.c; browse(); });
  const on = strip.querySelector('a.on'); if (on) { if (!clickable) on.classList.add('live'); on.scrollIntoView({block:'nearest', inline:'nearest'}); }
}
function runStrip(c){ if (c && c.chapters) renderStrip(c.book, c.target, c.chapters.map(String), c.chapter, new Set((c.translated || []).map(String)), false); }

/* ---------- browse mode: any chapter's original + translations while idle ---------- */
async function browse(){
  if (S && S.running) return;
  const code = $('book').value; if (code === 'ALL') { $('strip').hidden = true; return; }
  const ch = parseInt(($('ch').value || '1').split('-')[0], 10) || 1;
  const seq = ++browseSeq;
  const r = await fetch(`/source?book=${encodeURIComponent(code)}&ch=${ch}&lang=${tl}`);
  if (!r.ok || seq !== browseSeq || (S && S.running)) return;   // superseded, or a run began meanwhile
  const d = await r.json();
  browsing = {code, chapter: d.chapter, chapters: d.chapters};
  translatedSet = new Set((d.translated || []).map(String));
  cur = {book: d.book, chapter: d.chapter, verses: d.verses, lang: d.lang, src: d.src, target: tl, started: 0, tokens: 0};
  texts = {}; engines = {}; for (const t of TCODES) if (d.translations[t]) { texts[t] = textFrom(d.translations[t]); engines[t] = d.translations[t].engine || ''; }
  lastActive = null;
  $('cur').textContent = d.book + ' ' + d.chapter; $('vv').textContent = d.verses;
  $('el').textContent = '—'; $('tok').textContent = '—'; $('tps').textContent = '—';
  bookProgress(code);
  renderStrip(d.book, tl, d.chapters, d.chapter, translatedSet, true);
  const i = d.chapters.indexOf(String(d.chapter));
  $('prev').disabled = i <= 0; $('next').disabled = i >= d.chapters.length - 1;
  document.querySelectorAll('#books .bk').forEach(b => b.classList.toggle('on', b.dataset.code === code));
  $('text').scrollTop = 0;
  schedule();
}
function step(dir){
  if (S && S.running) return;
  following = false;
  if (!browsing) return browse();
  const i = browsing.chapters.indexOf(String(browsing.chapter)) + dir;
  if (i < 0 || i >= browsing.chapters.length) return;
  $('ch').value = browsing.chapters[i]; browse();
}
$('prev').onclick = () => step(-1);
$('next').onclick = () => step(1);
$('book').onchange = () => { following = false; $('ch').value = ''; browse(); };
$('ch').onchange = browse;
document.addEventListener('keydown', e => {
  if (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT' || (S && S.running)) return;
  if (e.key === 'ArrowLeft') step(-1); if (e.key === 'ArrowRight') step(1);
});

/* ---------- live stream ---------- */
let ES = null;
function connect(){
  if (ES) { try { ES.close(); } catch (e) {} }        // one stream at a time, for the language on screen
  const es = ES = new EventSource('/events?lang=' + tl);
  es.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.type === 'snapshot') applySnapshot(m);
    else if (m.type === 'token') { if (cur) { texts[cur.target] = (texts[cur.target] || '') + m.t; cur.tokens++; } schedule(); }
    else if (m.type === 'start') { lastActive = null; browsing = null; following = true;
      if (m.target !== tl) setTl(m.target, true);
      if (view === 'orig' || view === 'lxx') setView('par');      // always watch the text arrive
      cur = {book:m.book, chapter:m.chapter, verses:m.verses, lang:m.lang, src:m.src, target:m.target,
             chapters:m.chapters, translated:m.translated, started:Date.now()/1000, tokens:0};
      texts = {[m.target]: ''}; runStrip(cur);
      $('cur').textContent = m.book+' '+m.chapter; $('vv').textContent = m.verses; bookProgress(m.book);
      $('pill').textContent = 'translating '+m.book+' '+m.chapter+' → '+TARGETS[m.target].name; $('pill').className='pill run'; schedule(); }
    else if (m.type === 'retry') { if (cur) texts[cur.target] += NL + NL + '--- retry: ' + (m.loop ? 'looped on '+JSON.stringify(m.loop)+' ' : '') + (m.missing && m.missing.length ? 'missing '+JSON.stringify(m.missing)+' ' : '') + (m.extra && m.extra.length ? 'extra '+JSON.stringify(m.extra)+' ' : '') + '---' + NL + NL; schedule(); }
    else if (m.type === 'warn') { $('pill').textContent = 'retrying'; $('pill').className = 'pill err'; $('pill').title = m.message; console.warn(m.message); }
    else if (m.type === 'done' || m.type === 'skip') { const a = $('strip').querySelector(`a[data-c="${m.chapter}"]`); if (a && cur && cur.book === m.book) { a.classList.remove('on'); a.classList.add('tr'); } refresh(); }
    else if (m.type === 'run') refresh();
    else if (m.type === 'wstart') { fresh = new Set(); if (S) S.watch = m;
      if (following && !(S && S.running)) { lastActive = null; browsing = null; cur = {...m}; texts = {[m.target]: m.text};
        if (m.target !== tl) setTl(m.target, true);
        if (view === 'orig' || view === 'lxx') setView('par');
        runStrip(cur); $('cur').textContent = m.book + ' ' + m.chapter; $('vv').textContent = m.verses; bookProgress(m.book);
        $('pill').textContent = `${TARGETS[m.target].name} job: ${m.book} ${m.chapter}`; $('pill').className = 'pill run'; }
      schedule(); tick(); }
    else if (m.type === 'wtext') { if (S && S.watch) Object.assign(S.watch, {text: m.text, tokens: m.tokens, phase: m.phase});
      if (watching() && cur && cur.job) { texts[cur.target] = m.text; cur.tokens = m.tokens; cur.phase = m.phase;
        if (m.fresh.length) fresh = new Set(m.fresh);
        schedule(); tick(); } }
    else if (m.type === 'wdone') { const a = $('strip').querySelector(`a[data-c="${m.chapter}"]`); if (a && cur && cur.book === m.book) { a.classList.remove('on'); a.classList.add('tr'); } refresh(); }
    else if (m.type === 'wend') { fresh = new Set(); if (S) S.watch = null; refresh(); }
    else if (m.type === 'model') loadModels();
  };
  es.onerror = () => { es.close(); if (ES === es) setTimeout(connect, 2000); };
}
async function refresh(){ applySnapshot(await (await fetch('/state?lang=' + tl)).json()); }
/* ---------- the Android APK: the reader alone, or the study tools with it ---------- */
let apkT = null;
let apkKind = localStorage.getItem('apkKind') === 'full' ? 'full' : 'reader';
for (const el of document.querySelectorAll('#apkKind span')) el.onclick = () => {
  if ($('apkKind').classList.contains('busy')) return;     // not while one is being built
  apkKind = el.dataset.k; localStorage.setItem('apkKind', apkKind); apkBar();
};
// What is remembered is the languages left out, not the ones put in, so a
// language that finishes after the choice was made goes in without asking.
let apkOut = [];
try { apkOut = JSON.parse(localStorage.getItem('apkOut') || '[]'); } catch (e) {}
let apkLangsSeen = [];
const apkDone = l => l.have >= l.whole && l.whole > 0;
function apkPicked(){ return apkLangsSeen.filter(l => apkDone(l) && !apkOut.includes(l.code)).map(l => l.code); }
function apkLangsDraw(langs, busy){
  apkLangsSeen = langs || [];
  const done = apkLangsSeen.filter(apkDone), picked = apkPicked();
  $('apkLangs').classList.toggle('busy', !!busy);
  if (busy) $('apkLangs').open = false;
  $('apkLangsSum').textContent = !done.length ? 'no finished language'
    : picked.length === done.length ? `all ${done.length} languages`
    : picked.length ? picked.map(c => (apkLangsSeen.find(l => l.code === c) || {}).native || c).join(' · ')
    : 'no language chosen';
  $('apkLangsSum').title = 'Languages this APK will carry: ' + (picked.join(', ') || 'none');
  const list = $('apkLangList');
  if (list.contains(document.activeElement)) return;      // do not redraw under the reader's finger
  // Every language is a row, finished or not. The unfinished ones used to
  // be one grey line underneath, and a language just added (Shan, at 293
  // chapters) looked as if the menu had never heard of it. Only a finished
  // one can be ticked, as before: the others are shown with how far they
  // have got, and cannot go into an APK until every chapter is there.
  const row = l => apkDone(l)
    ? `<label><input type="checkbox" value="${l.code}"${apkOut.includes(l.code) ? '' : ' checked'}>`
      + `<span>${apkEsc(l.native)}${l.native !== (l.menu || l.name) ? ' <span style="color:var(--muted)">' + apkEsc(l.menu || l.name) + '</span>' : ''}</span></label>`
    : `<label class="later" title="${apkEsc(l.name)} is not finished, so it cannot go into the APK yet${apkEsc(apkWhy(l))}"><input type="checkbox" value="${l.code}" disabled>`
      + `<span>${apkEsc(l.native)}${l.native !== (l.menu || l.name) ? ' <span>' + apkEsc(l.menu || l.name) + '</span>' : ''}</span><span class="n">${l.have}/${l.whole}</span></label>`;
  // The finished ones first, as before, and within each part the Chinese
  // languages under their heading when two or more of them stand together.
  const byCode = Object.fromEntries(apkLangsSeen.map(l => [l.code, l]));
  const part = ls => inGroups(ls.map(l => l.code), c => row(byCode[c]),
                              (g, rows) => `<div class="grp" role="group" aria-label="${apkEsc(g)}"><div class="gh" aria-hidden="true">${apkEsc(g)}</div>${rows}</div>`);
  list.innerHTML = part(done) + part(apkLangsSeen.filter(l => !apkDone(l)));
  $('apkLangsLater').textContent = apkLangsSeen.length && !done.length
    ? 'No language is finished yet: the APK carries the original text alone.' : '';
}
// A language can have every file and still not be finished: a chapter whose
// verses are missing does not count, and the row says which, since "1188/1189"
// alone sends nobody to 1 Samuel 13.
const apkWhy = l => l.hollows ? ` - verses are missing in ${l.hollow.join(', ')}${l.hollows > l.hollow.length ? ' and ' + (l.hollows - l.hollow.length) + ' more' : ''} (scripts/verify.py --lang ${l.code})` : '';
const apkEsc = x => String(x).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'})[c]);
$('apkLangList').onchange = e => {
  const c = e.target.value;
  apkOut = e.target.checked ? apkOut.filter(x => x !== c) : [...new Set([...apkOut, c])];
  try { localStorage.setItem('apkOut', JSON.stringify(apkOut)); } catch (err) {}
  apkBar();
};
document.addEventListener('click', e => { if ($('apkLangs').open && !$('apkLangs').contains(e.target)) $('apkLangs').open = false; });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('apkLangs').open) { $('apkLangs').open = false; $('apkLangsSum').focus(); } });
async function apkBar(){
  let s;
  try { s = await (await fetch('/apk')).json(); } catch (e) { apkT = setTimeout(apkBar, 20000); return; }
  const b = $('apkBtn'), m = $('apkMsg'), o = $('apkOpen'), tc = s.toolchain || {};
  apkLangsDraw(s.languages, s.running);
  const none = apkLangsSeen.some(apkDone) && !apkPicked().length;
  b.disabled = !!s.running || none;
  b.textContent = s.running ? 'Building APK…' : 'Make Android APK';
  $('apkKind').classList.toggle('busy', !!s.running);
  for (const el of $('apkKind').children) el.classList.toggle('on', el.dataset.k === apkKind);
  m.className = ''; m.title = '';
  $('apkStop').hidden = !s.running;
  if (s.running) m.textContent = (s.variant === 'full' ? 'with study tools · ' : '') + (s.step || 'working');
  else if (none) m.textContent = 'tick at least one language';
  else if (s.state === 'done' && s.apk) {
    const name = s.apk.split(/[\\/]/).pop(), mins = Math.round((Date.now() / 1000 - (s.finished || 0)) / 60);
    m.textContent = `ready: ${name} · ${(s.size / 1048576).toFixed(1)} MB · ${mins < 1 ? 'just now' : mins < 90 ? mins + ' min ago' : new Date(s.finished * 1000).toLocaleString()}`;
    m.className = 'ok'; m.title = s.apk + (s.chapters ? '\ntranslated chapters: ' + s.chapters : '');
    // The APK in dist/ is the languages of the day it was made. One finished
    // or ticked since is in the menu and not in the file, and "ready" said
    // nothing of it: say which, so the copy handed on is not short of them.
    const built = (s.chapters || '').split(',').map(x => x.split('=')[0].trim()).filter(Boolean);
    const lacks = apkPicked().filter(c => !built.includes(c));
    if (built.length && lacks.length) {
      const names = lacks.map(c => (apkLangsSeen.find(l => l.code === c) || {}).name || c).join(', ');
      m.textContent = `out of date, make it again: ${name} has no ${names}`;   // the long part last, where the ellipsis falls
      m.className = 'err'; m.title = s.apk + '\nhas: ' + built.join(', ') + '\nlacks: ' + lacks.join(', ');
    }
  } else if (s.state === 'failed') {
    m.textContent = 'failed: ' + (s.error || 'see logs/apk_build.log'); m.className = 'err';
    m.title = (s.error || '') + '\n\nThe whole story is in logs/apk_build.log';
  } else if (s.state === 'stopped') m.textContent = 'stopped';
  else if (!tc.ready) m.textContent = 'first time: needs the Android build tools';
  else m.textContent = '';
  o.hidden = !(s.state === 'done' && s.apk && !s.running);
  clearTimeout(apkT);
  apkT = setTimeout(apkBar, s.running ? 2500 : 30000);
}
/* ---------- eBible on this PC: the Desktop and Start menu icons ----------
   scripts/shortcuts.py does the work; this is a grid of ticks over it. Asked
   for again each time the menu opens, because a shortcut can be deleted from
   the Desktop by hand at any moment, and the tick must say what is there. */
const LNK_KINDS = [['dashboard', 'eBible dashboard'], ['reader', 'eBible reader']], LNK_PLACES = [['desktop', 'Desktop'], ['start', 'Start menu']];
function lnkDraw(s, msg, bad){
  const rows = s.shortcuts || [];
  // Off Windows there is nothing to make, so the control is not shown at all;
  // on Windows with PowerShell failing it is, with the reason.
  $('lnk').hidden = !s.supported && !s.error;
  const made = rows.filter(r => r.state === 'here').length;
  $('lnkCount').textContent = made ? `· ${made}` : '';
  $('lnkSum').setAttribute('aria-label', `Desktop icons, ${made} of ${rows.length || 4} made`);
  const cell = (k, p) => {
    const r = rows.find(x => x.kind === k && x.place === p);
    if (!r) return '<td></td>';
    const what = r.state === 'here' ? 'there - untick to remove it' : r.state === 'elsewhere' ? 'there, but it opens another copy - tick to make it open this one' : 'not there - tick to make it';
    return `<td><label title="${apkEsc(r.path)}"><input type="checkbox" data-kind="${k}" data-place="${p}"${r.state === 'here' ? ' checked' : ''}`
      + ` aria-label="${apkEsc(r.label)}: ${what}"></label></td>`;
  };
  const list = $('lnkList'), had = document.activeElement && list.contains(document.activeElement)
    ? [document.activeElement.dataset.kind, document.activeElement.dataset.place] : null;
  list.innerHTML = !s.supported ? '' : '<table><thead><tr><th></th>' + LNK_PLACES.map(([, n]) => `<th scope="col">${n}</th>`).join('') + '</tr></thead><tbody>'
    + LNK_KINDS.map(([k, n]) => `<tr><th scope="row">${n}</th>` + LNK_PLACES.map(([p]) => cell(k, p)).join('') + '</tr>').join('') + '</tbody></table>';
  if (had) { const el = list.querySelector(`input[data-kind="${had[0]}"][data-place="${had[1]}"]`); if (el) el.focus(); }
  const other = rows.filter(r => r.state === 'elsewhere');
  $('lnkNote').textContent = other.length
    ? `${other.map(r => r.label).join(', ')} ${other.length === 1 ? 'is' : 'are'} there already but ${other.length === 1 ? 'opens' : 'open'} another copy of eBible (${other[0].dir || other[0].target}). Tick to make ${other.length === 1 ? 'it' : 'them'} open this one.` : '';
  $('lnkMsg').textContent = msg || s.error || '';
  $('lnkMsg').className = 'hint' + (bad || s.error ? ' err' : msg ? ' ok' : '');
}
async function lnkLoad(msg, bad){
  try { lnkDraw(await (await fetch('/shortcuts')).json(), msg, bad); }
  catch (e) { lnkDraw({supported: true, error: 'The dashboard did not answer: ' + e.message, shortcuts: []}); }
}
$('lnkMenu').addEventListener('toggle', () => { if ($('lnkMenu').open) lnkLoad(); });
$('lnkList').onchange = async e => {
  const el = e.target; if (!el.dataset.kind) return;
  const make = el.checked, name = LNK_KINDS.find(k => k[0] === el.dataset.kind)[1], where = LNK_PLACES.find(p => p[0] === el.dataset.place)[1];
  // One at a time: the boxes are disabled, not only dimmed, so a key press
  // cannot start a second change while the first is being written.
  const key = `input[data-kind="${el.dataset.kind}"][data-place="${el.dataset.place}"]`;
  $('lnkList').classList.add('busy');
  for (const i of $('lnkList').querySelectorAll('input')) i.disabled = true;
  $('lnkMsg').className = 'hint'; $('lnkMsg').textContent = (make ? 'Making ' : 'Removing ') + `${name} · ${where}…`;
  let r;
  try { r = await (await fetch('/shortcuts', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                             body: JSON.stringify({kind: el.dataset.kind, place: el.dataset.place, make})})).json(); }
  catch (err) { r = {ok: false, error: err.message}; }
  $('lnkList').classList.remove('busy');
  if (r.ok) lnkDraw(r, make ? `${name} is on the ${where}.` : `${name} is gone from the ${where}.`);
  else await lnkLoad((make ? 'Could not make it: ' : 'Could not remove it: ') + (r.error || 'no reason given'), true);
  const back = $('lnkList').querySelector(key); if (back) back.focus();      // the redraw would otherwise drop the keyboard
};
document.addEventListener('click', e => { if ($('lnkMenu').open && !$('lnkMenu').contains(e.target)) $('lnkMenu').open = false; });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('lnkMenu').open) { $('lnkMenu').open = false; $('lnkSum').focus(); } });
lnkLoad();
$('apkBtn').onclick = async () => {
  let s = {};
  try { s = await (await fetch('/apk')).json(); } catch (e) {}
  const tc = s.toolchain || {};
  let setup = false;
  if (!tc.ready) {
    // Fetching the SDK is a download of about a gigabyte and an agreement to
    // Google's licence, so it happens only on an explicit yes, here.
    const ok = confirm(
      'Building an APK needs the Android build tools, which are not on this PC yet'
      + (tc.missing && tc.missing.length ? ' (missing: ' + tc.missing.join(', ') + ')' : '') + '.\n\n'
      + 'Install them once, into tools/android/ inside this project? About 1 GB is downloaded:\n'
      + '  • JDK 17 (Eclipse Temurin, adoptium.net)\n'
      + '  • Gradle 8.13 (gradle.org)\n'
      + '  • Android command-line tools and the Android 16 SDK platform (Google)\n\n'
      + 'Installing the Android SDK means accepting the Android SDK License:\n'
      + 'https://developer.android.com/studio/terms\n\n'
      + 'OK: I accept that licence - install the tools, then build the APK.\n'
      + 'Cancel: do nothing.');
    if (!ok) return;
    setup = true;
  }
  // Every finished language ticked is the same as none named: the build
  // then takes whatever is finished at the moment it runs.
  const picked = apkPicked(), all = picked.length === apkLangsSeen.filter(apkDone).length;
  const r = await post('/apk/build', {setup, full: apkKind === 'full', langs: all ? [] : picked});
  if (!r.ok) alert(r.error || 'could not start the build');
  apkBar();
};
$('apkStop').onclick = async () => { const r = await post('/apk/stop', {}); if (!r.ok) alert(r.error); apkBar(); };
$('apkOpen').onclick = () => post('/apk/open', {});
apkBar();

async function post(path, body){ const r = await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})}); return r.json(); }

$('start').onclick = async () => {
  const r = await post('/start', {book:$('book').value, chapters:$('ch').value, force:$('force').checked, lang:$('lang').value});
  if (!r.ok) { alert(r.error); return; }
  browsing = null; schedule(); refresh();
};
$('stop').onclick = () => post('/stop');
setInterval(tick, 500);
connect();
loadModels();
__READALOUD_JS__
</script></body></html>
"""


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    srv.daemon_threads = True
    start_supervisor()
    print(f"live dashboard: http://localhost:{PORT}  (model {T.CONFIG['model']}, "
          f"targets {', '.join(TARGETS)}, Ctrl-C to quit)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        STOP.set()


if __name__ == "__main__":
    main()
