#!/usr/bin/env python3
"""The work queue: long model jobs, run one after another until they are done.

    python scripts/work.py                 # run the whole queue, resuming everything
    python scripts/work.py --list          # what is queued and how far along it is
    python scripts/work.py --only lexicon,domains
    python scripts/work.py --hours 8       # stop starting new jobs after this long

Every job here is resumable: each writes its results as it goes and skips what
is already written, so the queue can be stopped with Ctrl-C or a reboot and
started again. Nothing in the queue touches a translation run — if the
dashboard is translating, both share the GPU and simply go slower.

Progress is appended to logs/work.log; `--list` reads the same counts the jobs
themselves use, so it is accurate after an interrupted run.
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from books import TARGETS   # noqa: E402
from trial_lang import trial_total   # noqa: E402
from mt_translate import default_model   # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LEX = ROOT / "targets" / "lexicon"
LOG = ROOT / "logs" / "work.log"
S = ROOT / "scripts"


def count_lines(p):
    return sum(1 for line in p.read_text(encoding="utf-8").splitlines() if line.strip()) if p.exists() else 0


def lexeme_total(min_count=2):
    f = ROOT / "site" / "morph" / "conc.js"
    if not f.exists():
        return 0
    s = f.read_text(encoding="utf-8")
    conc = json.loads(s[s.index("=") + 1:].rstrip().rstrip(";\n").rstrip(";"))
    return sum(1 for v in conc.values() if len(v) >= min_count)


def sortable_total():
    """The lexemes the fields job can sort: concordance tags with a description
    in lex.js or in our own lexicon. Counting every concordance tag owed it
    tags nothing describes, and the bar stopped at 99.8%."""
    from build_domains import sortable
    try:
        return len(sortable(1)[0])
    except (OSError, ValueError):            # conc.js or lex.js not built yet
        return lexeme_total(1)


# The TTS processing jobs: Hakka and Taiwanese made from our Mandarin and read
# aloud, and the Sgaw Karen voice being taught. The dashboard starts and stops
# them in a section of their own, and the queue leaves them alone: an
# overnight queue should not start a voice training someone is tuning by
# hand, nor a thousand-chapter language nobody asked it for. `--only <name>`
# runs one.
TTS_JOBS = ("hakka-text", "hakka-voice", "taiwanese-text", "taiwanese-voice", "karen-voice", "taiwanese-student",
            "hakka-student")


def held(name):
    """A job the queue lists but does not run until the work it rests on is done.

    The lexicon's translations: the entries they translate were written on the
    reference lexeme set, and step 4 of docs/from-the-text.md rewrites every
    entry once our own lexemes replace it. Thirteen languages at some 10,700
    calls each would be spent on entries that are about to change. `--only`
    still runs one by hand."""
    return name.startswith("lexicon-")
KAREN_RUNS = ROOT / "models" / "mms" / "karen-runs"
KAREN_TRAIN = ROOT / "NGAW KAREN TTS" / "train_mms.py"


def voiced_counts(lang):
    """Chapters written in a language, and how many are recorded as they now read."""
    text = sorted((ROOT / "output" / lang / "json").glob("*.json"))
    audio = ROOT / "audio" / lang
    voiced = sum(1 for f in text if (audio / f"{f.stem}.wav").exists()
                 and (audio / f"{f.stem}.wav").stat().st_mtime >= f.stat().st_mtime)
    return len(text), voiced


def karen_voice_job():
    """Carry the newest Karen voice run on to the epochs it was set for.

    A run is a folder under models/mms/karen-runs with run.json (and a
    run_from_eNNNN.json for each time it was carried on); log.jsonl has a
    line per epoch and a G_eNNNN.pth is saved every so many. Starting this
    carries the run on from its last checkpoint with the settings it began
    with; a new experiment - other data, another name - is still begun by
    hand. (what, epochs done, epochs planned, command), or None."""
    runs = sorted((p for p in KAREN_RUNS.glob("*/run.json")), key=lambda p: p.stat().st_mtime)
    if not runs:
        return None
    run = runs[-1].parent
    cfg = json.loads(runs[-1].read_text(encoding="utf-8"))
    target = cfg.get("epochs", 200)
    for f in run.glob("run_from_e*.json"):
        c = json.loads(f.read_text(encoding="utf-8"))
        target = max(target, int(f.stem.rsplit("e", 1)[1]) + c.get("epochs", 0))
    done = 0
    for line in (run / "log.jsonl").read_text(encoding="utf-8").splitlines() if (run / "log.jsonl").exists() else []:
        try:
            done = json.loads(line).get("epoch", done)
        except json.JSONDecodeError:
            pass
    ckpts = sorted(run.glob("G_e*.pth"), key=lambda p: int(p.stem[3:]))
    cmd = [sys.executable, str(KAREN_TRAIN), "--train"]
    if ckpts:
        at = int(ckpts[-1].stem[3:])
        cmd += ["--from", str(ckpts[-1]), "--epochs", str(max(1, target - at))]
    else:
        cmd += ["--name", run.name, "--epochs", str(target)]
    for key, flag in (("speaker", "--speaker"), ("list", "--list"), ("batch", "--batch"), ("lr", "--lr"),
                      ("val_every", "--val-every"), ("save_every", "--save-every"), ("seed", "--seed")):
        if cfg.get(key) is not None:
            cmd += [flag, str(cfg[key])]
    if cfg.get("unconfirmed"):
        cmd.append("--unconfirmed")
    return (f"teach the Sgaw Karen voice: carry run {run.name} on to epoch {target}", done, target, cmd)


def thin(points, most=300):
    """Every other point dropped until no more than `most` are left, the last always kept."""
    while len(points) > most:
        points = points[:-1:2] + points[-1:]
    return points


def scores(name):
    """How a voice being taught is getting on, for the dashboard's chart: {"x": what the
    axis counts, "points": [[x, score], ...], "scores": [[x, steady score], ...], "best"}.
    Lower is better. None for a job that is not teaching a voice."""
    if name == "karen-voice":
        runs = sorted(KAREN_RUNS.glob("*/run.json"), key=lambda p: p.stat().st_mtime)
        f = runs[-1].parent / "log.jsonl" if runs else None
        if not f or not f.exists():
            return None
        pts = []
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                pts.append([r["epoch"], r["mel"]])
            except (json.JSONDecodeError, KeyError):
                pass
        return {"x": "epochs", "label": "mel loss", "points": thin(pts), "scores": [],
                "best": min((p[1] for p in pts), default=None)} if pts else None
    if name in STUDENTS:
        runs = sorted((MODELS / name).glob("run-*/progress.json"), key=lambda p: p.stat().st_mtime)
        if not runs:
            return None
        try:
            p = json.loads(runs[-1].read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
        best = p.get("best")
        if best is None:                                    # before its first steady score: the best reading so far
            best = min((q[1] for q in p.get("scores") or p.get("points") or []), default=None)
        return {"x": "minutes", "label": "mel loss", "points": thin(p.get("points") or []),
                "scores": thin(p.get("scores") or []), "best": best, **student_samples(name, runs[-1].parent)}
    return None


def student_samples(name, run):
    """The run's samples to listen to, newest first, each {minutes, score, made, url}, and the
    teacher's reading of the same verses ({"teacher": url}), as live.py serves them. The
    Taiwanese student's keep the address they had before there was a second student."""
    d, out = run / "samples", []
    at = f"/student/{run.name}" if name == "taiwanese-student" else f"/student/{name}/{run.name}"
    for j in sorted(d.glob("*min.json"), reverse=True):
        try:
            meta = json.loads(j.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if j.with_suffix(".wav").exists():
            out.append({**meta, "url": f"{at}/{j.stem}.wav"})
    teacher = d / "teacher.wav"
    return {"samples": out, "verses": out[0].get("verses") if out else None,
            "teacher": f"{at}/teacher.wav" if teacher.exists() else None,
            "asked": (MODELS / name / "SAMPLE").exists()}


# The phone-sized voices, each taught by a voice's recordings: job -> its script and the
# language it teaches. Both are one trainer (taiwanese_student.py; hakka_student.py sets it
# for Hakka), and each keeps its runs, samples and phone file under models/<job>/.
MODELS = ROOT / "models"
STUDENTS = {"taiwanese-student": ("taiwanese_student.py", "Taiwanese"), "hakka-student": ("hakka_student.py", "Hakka")}
STUDENT = MODELS / "taiwanese-student"
# Coqui TTS and its torch are in the system Python, not a venv of their own.
STUDENT_PY = Path.home() / "AppData" / "Local" / "Programs" / "Python" / "Python312" / "python.exe"
STUDENT_MINUTES = 360          # the trial: one night at full speed, then listened to beside the recordings
# Jobs that can be asked to stop and save before they are made to: the dashboard's Stop
# writes the file and waits for the job to go (live.work_stop). The trainer saves its place
# and leaves within a step when it appears.
STOP_FILES = {name: MODELS / name / "STOP" for name in STUDENTS}
STUDENT_STOP = STOP_FILES["taiwanese-student"]


def student_py():
    return str(STUDENT_PY if STUDENT_PY.exists() else sys.executable)


# The dashboard's Make sample: while the trainer runs it is asked, by this file, to read the
# sample verses at its next step (the voice as it is that minute, and no second model on the
# GPU); when it is not running, the newest checkpoint is read by a process of its own.
SAMPLERS = {name: (MODELS / name / "SAMPLE", lambda script=script: [student_py(), str(S / script), "sample"])
            for name, (script, _) in STUDENTS.items()}
STUDENT_SAMPLE = SAMPLERS["taiwanese-student"][0]


def student_job(name="taiwanese-student"):
    """A phone-sized voice taught by the recordings (scripts/taiwanese_student.py and
    docs/taiwanese-student.md; scripts/hakka_student.py and docs/hakka-student.md): carry the
    newest run on to the minutes it was set for. (what, minutes done, minutes planned,
    command), or None before the script is here or its lessons are cut."""
    script, lang = STUDENTS[name]
    if not (S / script).exists() or not (MODELS / name / "data" / "metadata.csv").exists():
        return None
    script = S / script
    done, target = 0, STUDENT_MINUTES                   # the plan is ours: --minutes carries any run on to it
    runs = sorted((MODELS / name).glob("run-*/progress.json"), key=lambda p: p.stat().st_mtime)
    if runs:
        try:
            p = json.loads(runs[-1].read_text(encoding="utf-8"))
            done = int(p.get("minutes") or 0)
        except (json.JSONDecodeError, OSError, ValueError):
            pass
    cmd = [student_py(), str(script), "train", "--resume", "newest", "--minutes", str(target)]
    return (f"teach the phone-sized {lang} voice from the recordings, at full speed", done, target, cmd)


def jobs():
    """Each: name, what it does, how many are done, how many there are, the command."""
    out = [
        ("lexemes", "grow our own lexeme inventory from every word form in the text",
         count_lines(ROOT / "targets" / "lexemes" / "forms.jsonl"), 80894,
         [sys.executable, str(S / "build_lexemes.py")]),
        ("lexicon", "write a lexicon entry for every lexeme, from its occurrences",
         count_lines(LEX / "entries.jsonl"), lexeme_total(2),
         [sys.executable, str(S / "build_lexicon.py"), "--min-count", "2"]),
        ("domains", "sort every lexeme into this project's fields of meaning",
         count_lines(LEX / "domains.jsonl"), sortable_total(),
         [sys.executable, str(S / "build_domains.py")]),
    ]
    out.append(("themes", "read every chapter and say what it is about",
                count_lines(ROOT / "targets" / "themes" / "chapters.jsonl"), 1189,
                [sys.executable, str(S / "build_themes.py"), "--chapters", "--consolidate", "--pack"]))
    out.append(("theme-names", "name each theme in the language of the text",
                count_lines(ROOT / "targets" / "themes" / "faces.jsonl"), 300,
                [sys.executable, str(S / "build_themes.py"), "--faces", "--pack"]))
    out.append(("topics", "write the line that lets each verse be found by someone who cannot quote it",
                count_lines(ROOT / "targets" / "search" / "topics.jsonl"), 1189,
                [sys.executable, str(S / "build_topics.py")]))
    # build_people.py is not queued. It has been run on one chapter and nothing
    # reads what it writes yet, and a queue left running overnight should not
    # spend 1,189 calls on a job nobody has looked at the output of. Run it by
    # hand - python scripts/build_people.py --chapters --gather --pack - and put
    # it back here once a book's worth has been read and found right.
    out.append(("book-arguments", "say what each book argues, from its chapter themes",
                count_lines(ROOT / "targets" / "themes" / "books.jsonl"), 66,
                [sys.executable, str(S / "build_theology.py"), "--books", "--pack"]))
    out.append(("trajectories", "trace how each theme develops across the canon",
                count_lines(ROOT / "targets" / "themes" / "trajectories.jsonl"), 300,
                [sys.executable, str(S / "build_theology.py"), "--trajectories", "--pack"]))
    # A language on trial: each candidate model writes a few chapters, scored
    # against a published Bible, before one of them is given the whole of it.
    # A few dozen calls, so it goes ahead of the lexicon translations.
    for code, t in TARGETS.items():
        if t.get("trial"):
            done, total = trial_total(code)
            out.append((f"trial-{code}", f"try the candidate models on a few {t['name']} chapters and score them",
                        done, total, [sys.executable, str(S / "trial_lang.py"), "--lang", code]))
    for code in TARGETS:
        if code == "en" or TARGETS[code].get("mt") or TARGETS[code].get("trial") or TARGETS[code].get("kept"):
            continue                                        # mt: the chat model does not write it (README); kept: its language has one
        out.append((f"lexicon-{code}", f"translate the lexicon into {TARGETS[code]['name']}",
                    count_lines(LEX / f"{code}.jsonl"), count_lines(LEX / "entries.jsonl"),
                    [sys.executable, str(S / "translate_lexicon.py"), "--lang", code]))
    # A language the chat model cannot write is put through a translation model
    # taught for it (scripts/mt_translate.py), from our English. The job exists
    # once a taught model does; it resumes, so it is safe in the overnight queue,
    # and its progress is the chapters on disk, as for any translation.
    english = len(list((ROOT / "output" / "en" / "json").glob("*.json")))
    for code, t in TARGETS.items():
        # A published Bible stands in for a target (Mason's, for Karen): no model writes it.
        model = default_model(code) if t.get("mt") and not t.get("published") else None
        # Karen's fallback, MADLAD as it comes, writes Shan: only a taught model is queued.
        if not model or (code == "ksw" and not Path(model).exists()):
            continue
        out.append((f"translate-{code}", f"put our English into {t['name']} with {Path(model).name}",
                    len(list((ROOT / "output" / code / "json").glob("*.json"))), english,
                    [sys.executable, str(S / "mt_translate.py"), "--lang", code, "--all", "--model", model]))
    mandarin = len(list((ROOT / "output" / "zh" / "json").glob("*.json")))
    hak_text, hak_voiced = voiced_counts("hak")
    out.append(("hakka-text", "make the Hakka from our Mandarin: word replacement, then the model mends what is left",
                hak_text, mandarin, [sys.executable, str(S / "hakka_from_zh.py"), "--all"]))
    out.append(("hakka-voice", "read every Hakka chapter aloud with the FormoSpeech Sixian voice",
                hak_voiced, hak_text, [sys.executable, str(S / "hakka_speech.py"), "--all"]))
    nan_text, nan_voiced = voiced_counts("nan")
    out.append(("taiwanese-text", "make the Taiwanese from our Mandarin: word replacement, then the model mends "
                "what is left", nan_text, mandarin, [sys.executable, str(S / "taiwanese_from_zh.py"), "--all"]))
    out.append(("taiwanese-voice", "read every Taiwanese chapter aloud with the SuíSiann voice (ga642381)",
                nan_voiced, nan_text,
                [sys.executable, str(S / "taiwanese_speech.py"), "--all", "--workers", "4"]))
    karen = karen_voice_job()
    if karen:
        out.append(("karen-voice", *karen))
    for name in STUDENTS:
        student = student_job(name)
        if student:
            out.append((name, *student))
    out.append(("rebuild", "rebuild every layer and the reader page", 0, 1,
                [sys.executable, str(S / "build_all.py")]))
    total_left = sum(max(0, t - d) for name, _, d, t, _ in out if t and name not in TTS_JOBS and not held(name))
    out.append(("queue", "every unfinished job, one after another",
                0 if total_left else 1, 1 if total_left else 1,
                [sys.executable, str(S / "work.py")]))
    return out


def log(line):
    LOG.parent.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"{stamp} {line}\n")
    print(line, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--only", default="", help="comma-separated job names")
    ap.add_argument("--hours", type=float, default=0, help="stop starting new jobs after this many hours")
    a = ap.parse_args()
    todo = jobs()
    if a.only:
        want = {x.strip() for x in a.only.split(",")}
        todo = [j for j in todo if j[0] in want]
    elif not a.list:
        todo = [j for j in todo if j[0] not in TTS_JOBS and not held(j[0])]
    if a.list:
        print(f"{'job':<16}{'done':>8}{'of':>9}   what it does")
        for name, what, done, total, _ in todo:
            left = max(0, total - done)
            print(f"{name:<16}{done:>8}{total:>9}   {what}" + ("   [complete]" if not left else
                                                               "   [held until step 4]" if held(name) else ""))
        return
    t0 = time.time()
    for name, what, done, total, cmd in todo:
        if a.hours and (time.time() - t0) / 3600 >= a.hours:
            log(f"stopping: {a.hours} h reached, {name} not started")
            break
        if total and done >= total and name != "rebuild":
            log(f"{name}: already complete ({done}/{total})")
            continue
        log(f"{name}: starting — {what} ({done}/{total} done)")
        started = time.time()
        r = subprocess.run(cmd, cwd=str(ROOT))
        mins = (time.time() - started) / 60
        log(f"{name}: finished in {mins:.0f} min (exit {r.returncode})")
    log("queue done")


if __name__ == "__main__":
    main()
