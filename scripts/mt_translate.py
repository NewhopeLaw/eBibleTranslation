#!/usr/bin/env python3
"""Put the English into a language the chat model cannot write well, with a translation model.

    python scripts/mt_translate.py --lang ksw --all         # the whole Bible, resuming
    python scripts/mt_translate.py --lang my --all          # Burmese, with NLLB-200
    python scripts/mt_translate.py --lang ksw Gen 1-3       # a book, or some chapters
    python scripts/mt_translate.py --lang ksw --force John  # redo what is already there
    python scripts/mt_translate.py --lang ksw --model google/madlad400-3b-mt

translate.py asks the model in config.json to read the Hebrew and Greek and
write the target language. That works for a language the model has read a
great deal of; it does not work for Sgaw Karen, which it has hardly seen, and
a wrong answer in Myanmar script passes every check verify.py has. So a
target marked "mt" in TARGETS comes through here instead, through a
translation model: from the English translation we already have, verse by
verse, never from the originals. The result is a second-hand translation,
written by a machine and so far read by nobody who knows the language, and it
is presented as one - the TARGETS note says so and the reader shows it.

No model as it comes can write Karen. NLLB-200 knows Burmese and Shan but no
Karen; MADLAD-400 lists ksw, and what it writes under that tag is Shan with
Burmese mixed in and, now and then, a memorised line of the Karen Bible that
means something else (README, "Target languages"). The driver is written for
MADLAD's kind of model - a tag in front of the text - and uses the one
scripts/train_karen.py taught from the Karen Bible (models/madlad-ksw*),
which wrote all of output/ksw; the checks below caught the Shan, which is
why they stay.

Burmese is the other case: the chat models write it fluently, and in a
four-chapter trial now and then said the opposite of the text, where NLLB-200
wrote Bible Burmese (trials/my/report.md). Its two faults there, Zawgyi and
syllable spacing, are dealt with below.

The output has the same shape as translate.py's, so verify.py, build_site.py
and build_apk.py take it up unchanged:

  output/<lang>/<Book>/<Book>_<NN>.md   readable chapter
  output/<lang>/json/<Book>_<NN>.json   {verses, notes, raw, engine}
  logs/mt.jsonl                         one line per chapter: timing, verses flagged

A translation model reads one sentence at a time and grows unreliable past a
couple of hundred words, so a long prose verse is cut at sentence ends and
the pieces joined back afterwards; lines of poetry are translated as lines.
The 10B model's weights take 22 GB of the GPU and four beams over a batch of
sixteen took the rest and more: Windows then quietly spills CUDA memory into
system RAM and a chapter that should take half a minute takes an hour. The
batch is six by default for that reason, and the study queue has to be
stopped first. Needs: pip install torch transformers sentencepiece.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

# Let the allocator grow segments instead of fragmenting; must be set before torch loads.
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

sys.path.insert(0, str(Path(__file__).parent))
from books import BOOKS, TARGETS, slug                                      # noqa: E402
from translate import PIVOT_LANG, find_loop, json_dir, out_dir, render_md   # noqa: E402
from verify import SCRIPTS                                                  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LOG_PATH = ROOT / "logs" / "mt.jsonl"
# The chapter being written, as far as it has got, for the dashboard (live.py)
# to show while it is written: the log has a line only once a chapter is done,
# and a long one with verses in doubt can take a quarter of an hour.
LIVE_DIR = ROOT / "logs" / "live"
PIECE_CHARS = 240            # a prose stretch longer than this is cut at sentence ends
SENTENCE_END = re.compile(r"[.!?;:][\"”’')\]]*\s+")

# Burmese from NLLB-200. It won a four-chapter trial against both Qwens
# (trials/my/report.md), and did two things wrong there that are mended here
# rather than left to a reader: it wrote two verses of John 1 in Zawgyi, the
# pre-Unicode Burmese encoding it met on the web, and it spaced almost all of
# John 1 syllable by syllable, as some Burmese Bibles online are spaced.
# Zawgyi borrows letters Unicode keeps for Mon, Shan and Karen (U+105A-109F)
# for its stacked forms, and standard Burmese never uses them, so no token
# holding one may be generated: a model that cannot write ၾ, ႔ or ႏ cannot stay
# in Zawgyi. Karen needs those letters, so this is Burmese's alone.
NLLB = ROOT / "models" / "nllb-200-distilled-1.3B"
# NLLB is run through CTranslate2 when a converted copy sits beside it. Under
# transformers each step of the beam search costs Python the same time however
# few verses are in the batch, so the run kept one CPU core flat out and the
# 5090 under half busy; a bigger batch spilled the GPU's memory into RAM, and a
# second process made both crawl. CTranslate2 does the search in C++. The copy
# is made once (models/ is not in git):
#   python -c "from ctranslate2.converters import TransformersConverter;
#              TransformersConverter('models/nllb-200-distilled-1.3B').convert(
#                  'models/nllb-200-distilled-1.3B-ct2', quantization='float16')"
CT2 = "-ct2"


def ct2_of(model_name):
    """The CTranslate2 copy of a model on disk, if there is one and the library is here."""
    d = Path(str(model_name).rstrip("/\\") + CT2)
    if not (d / "model.bin").exists():
        return None
    try:
        import ctranslate2  # noqa: F401
    except ImportError:
        return None
    return d
# Shan is held the other way round. It shares the block with Burmese but not
# the alphabet (ၵ ၶ ၸ ၼ ၽ ႁ ဢ for က ခ စ န ဖ ဟ အ), and a verse that slid into
# Burmese would pass every check as "Myanmar script"; with Burmese's own
# letters forbidden it cannot be written.
BANNED = {"my": re.compile("[ၚ-႟]"), "shn": re.compile("[ကခစဆညနဖဟအ]")}
# Zawgyi also keeps ေ and ြ where they are drawn, before the consonant; one at
# the start of a word is Zawgyi whatever letters surround it.
ZAWGYI = re.compile(r"(^|[\s၊။])[ေျ]|ေျ")
MY = "က-႟"
# NLLB leaves a name it has never seen in English letters ("Yachin", "Maon,
# Carmel, Zif"): 21 verses in the first 16,554. Such a verse is tried again,
# and if it still holds English it is named in the log for mending by hand.
LATIN = re.compile(r"[A-Za-z]{2,}")
# NLLB met much of its Burmese on the pages of a study magazine, and for one
# verse in seventeen it answers with that page's furniture instead of the
# verse: "[Footnotes]", "[Picture on page 17]", or a numbered study question
# ("14. What did Abraham gain?"). 951 of the first 16,554 verses were one of
# those, and the run called all but one of them good, because a note in Burmese
# letters is in the right script. Forbidding every token that holds a bracket
# brings the verse back about half the time; the other half the page's next
# piece of furniture comes instead, in good Burmese and nothing to do with the
# verse. And a few verses that show no such mark are no nearer: "What did
# Elijah do?" for a verse of Elijah's.
#
# So nothing NLLB writes is taken on trust. Every piece is put back into
# English by the same model and measured against the English it was made from
# (chrF; an honest piece reads back at about 50, a note under 10). One that
# reads back under SURE is written again - brackets forbidden, four ways, then
# clause by clause, which the model refuses far less often - and the nearest
# is kept. If none comes near, the chapter log names the verse ("doubt") for a
# reader; a short verse or a list of names can land there honestly.
NOTE = re.compile(r"\[[^\]]*\]|^[၀-၉]+[။.]")
SURE = 30.0
CLAUSE = re.compile(r"(?<=[,;:])\s+")


def noted(text, source):
    """Whether a piece holds a note or a paragraph number its English has not."""
    return bool(NOTE.search(text)) and not re.search(r"[\[\]]|^\d", source.strip())


def default_model(lang):
    """The model that writes a language: for Karen the one scripts/train_karen.py
    taught, when it exists, else MADLAD as it comes, which writes Shan (see
    above) and is only a fallback; for Burmese NLLB-200, when on disk."""
    if lang == "ksw":
        taught = [m for m in (ROOT / "models" / "madlad-ksw-names", ROOT / "models" / "madlad-ksw")
                  if (m / "config.json").exists()]
        return str(taught[0]) if taught else "google/madlad400-3b-mt"
    if lang in ("my", "shn") and (NLLB / "config.json").exists():
        return str(NLLB)
    return None


def tidy(lang, text):
    """Burmese as a reader expects it. A syllable-spaced verse (more than one
    space in eight characters; ordinary Burmese spaces only between phrases)
    is closed up and given back a space after each ၊ and ။; any verse loses the
    space NLLB sets before them and before the particles ၌ ၍ ၏, which are
    written onto the word they follow.

    Shan from NLLB puts a hyphen after its ။ or ၊ in four verses of ten,
    something it learnt from the text it was taught on; Shan writes no such
    mark, and in the reader it reads as a stray dash."""
    if lang == "shn":
        return re.sub(r"(?<=[၊။])-", "", text).strip()
    if lang != "my":
        return text
    if text.count(" ") * 8 > len(text):
        text = re.sub(f"(?<=[{MY}]) +(?=[{MY}])", "", text)
        text = re.sub(r"([၊။])(?=[^\s\"”’)])", r"\1 ", text)
    return re.sub(r" +([၊။၌၍၏])", r"\1", text).strip()

# A Windows console still defaults to a code page that cannot hold a Karen
# letter, and a verse printed for information must not be what stops a run.
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")


def pieces(text):
    """Cut one verse into stretches the model translates well; return (pieces, glue).

    Lines are kept as lines - the English keeps poetry that way, and a
    Karen reader deserves the same shape. A long prose line is cut at
    sentence ends and regrouped up to PIECE_CHARS; one sentence longer than
    that goes whole, since cutting mid-sentence would cost more than it saves.
    `glue` says how to put the pieces back: "\\n" before a piece that starts a
    new line, " " before one that continues a line, "" before the first.
    """
    out, glue = [], []
    for li, line in enumerate(text.strip().split("\n")):
        line = line.strip()
        sep = "\n" if li else ""
        if not line:                       # a blank line: nothing to translate, the break stays
            if glue:
                glue[-1] = glue[-1] or sep
            continue
        if len(line) <= PIECE_CHARS:
            out.append(line)
            glue.append(sep)
            continue
        sentences, start = [], 0
        for m in SENTENCE_END.finditer(line):
            sentences.append(line[start:m.end()].strip())
            start = m.end()
        if line[start:].strip():
            sentences.append(line[start:].strip())
        group = ""
        for s in sentences:
            if group and len(group) + 1 + len(s) > PIECE_CHARS:
                out.append(group)
                glue.append(sep)
                sep = " "
                group = s
            else:
                group = f"{group} {s}".strip()
        if group:
            out.append(group)
            glue.append(sep)
    return out, glue


STUTTER = re.compile(r"(.{3,40}?)\1{2,}")   # a unit of 3-40 characters said three or more times running


def stutter(text):
    """The repeated unit when a text stammers, else None. translate.py's loop
    guard was tuned for a chat model's long tirades and wants 150 characters
    of repetition; a model still learning a language stammers on a short
    unit, "ThingThingThing", well under that. A refrain ("holy, holy, holy")
    is let through by its length: three short sayings fall under the stretch
    a stammer covers."""
    m = STUTTER.search(text)
    if m and len(m.group(0)) >= 24:
        return m.group(1)
    return None


def unstutter(text):
    """Cut a stammer down to one saying of its unit: the last resort when the
    retry stammers too. A verse that trails off is better than one that says
    a word forty times, and the chapter log names it."""
    return STUTTER.sub(lambda m: m.group(1), text)


def engine_label(model_name):
    """What the reader's footer calls the model: a taught model by what it was
    taught from, not by the folder it sits in."""
    name = str(model_name).replace(chr(92), "/").rstrip("/").split("/")[-1]
    if name.startswith("madlad-"):
        return f"MADLAD-400 3B taught from the Karen Bible ({name})"
    if name.startswith("nllb-200"):
        return f"NLLB-200 ({name.removeprefix('nllb-200-')}), from our English"
    return name


def english_chapters(book):
    """Chapter numbers the English has for this book - the pivot decides what exists."""
    name = slug(BOOKS[book]["name"])
    return sorted(int(p.stem.rsplit("_", 1)[1]) for p in json_dir(PIVOT_LANG).glob(f"{name}_*.json"))


def english_verses(book, ch):
    name = slug(BOOKS[book]["name"])
    data = json.loads((json_dir(PIVOT_LANG) / f"{name}_{ch:02d}.json").read_text(encoding="utf-8"))
    return {int(n): t for n, t in data["verses"].items() if t.strip()}


class Translator:
    """Two kinds of model. MADLAD-400 is a T5: the target is named by a tag in
    front of the text, "<2ksw> In the beginning...", and there is nothing to
    force at the start of the answer. NLLB-200 is told the source language
    by its tokenizer and the target by the first token of the answer, which
    is forced to the language's code ("mya_Mymr")."""

    def __init__(self, model_name, lang, batch, engine="auto"):
        import torch
        from transformers import AutoConfig, AutoModelForSeq2SeqLM, AutoTokenizer

        self.torch = torch
        self.lang = lang
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        code = TARGETS[lang]["mt"]
        self.nllb = AutoConfig.from_pretrained(model_name).model_type == "m2m_100"
        if self.nllb:
            self.tok = AutoTokenizer.from_pretrained(model_name, src_lang="eng_Latn")
            self.tag, self.first = "", {"forced_bos_token_id": self.tok.convert_tokens_to_ids(code)}
            known = code in self.tok.get_vocab()
        else:
            self.tok = AutoTokenizer.from_pretrained(model_name)
            self.tag, self.first = f"<2{code}> ", {}
            known = self.tag.strip() in self.tok.get_vocab()
        if not known:
            raise SystemExit(f"{model_name} has no code {code} - it does not write {TARGETS[lang]['name']}")
        banned = BANNED.get(lang)
        self.banned = [[i] for piece, i in self.tok.get_vocab().items() if banned and banned.search(piece)]
        self.ct2 = ct2_of(model_name) if self.nllb and engine != "hf" and self.device == "cuda" else None
        if engine == "ct2" and not self.ct2:
            raise SystemExit(f"no CTranslate2 copy of {model_name} (convert it: see CT2 above)")
        if self.ct2:
            import ctranslate2
            self.model = ctranslate2.Translator(str(self.ct2), device="cuda", compute_type="float16")
        else:
            dtype = torch.bfloat16 if self.device == "cuda" else torch.float32
            self.model = AutoModelForSeq2SeqLM.from_pretrained(model_name, torch_dtype=dtype).to(self.device).eval()
        self.runtime = "ctranslate2" if self.ct2 else "transformers"
        # Six is what transformers can take (see above). CTranslate2 holds sixteen in 6 GB, and
        # on seven test chapters went twice as fast as transformers at six; thirty-two was no faster.
        self.batch = batch or (16 if self.ct2 else 6)
        self.brackets = [[i] for piece, i in self.tok.get_vocab().items() if "[" in piece or "]" in piece]
        own = SCRIPTS.get(lang)
        self.own = re.compile(f"[{own[0]}]") if own else None
        self.generated = 0
        self.doubtful = set()      # pieces of the last translate() that no way of writing brought near the English
        self.chrf = None
        self.live = None           # told how the chapter is going (Live), when one is being watched

    def tell(self, phase, out=None, filled=()):
        if self.live:
            self.live(phase, out, filled)

    def _run(self, texts, **extra):
        if self.ct2:
            return self._run_ct2(texts, **extra)
        enc = self.tok([self.tag + t for t in texts], return_tensors="pt", padding=True,
                       truncation=True, max_length=512).to(self.device)
        longest = int(enc["input_ids"].shape[1])
        # Karen in this tokenizer runs to two or three times the English's tokens,
        # and a cap that cuts the beams off leaves a truncated one winning.
        opts = dict(num_beams=4, max_new_tokens=min(384, longest * 3 + 30), **self.first)
        if self.banned:
            opts["bad_words_ids"] = self.banned
        opts.update(extra)
        with self.torch.no_grad():
            gen = self.model.generate(**enc, **opts)
        self.generated += int(gen.numel())
        return [t.strip() for t in self.tok.batch_decode(gen, skip_special_tokens=True)]

    def _run_ct2(self, texts, num_beams=4, forced_bos_token_id=None, bad_words_ids=(), **extra):
        """_run's call made through CTranslate2, with the same meaning: the
        same tokens in, the same cap on the answer, the answer's first token
        forced to the language, the same tokens forbidden (bad_words_ids=None
        forbids nothing, as for transformers; left out, the language's own)."""
        ids = [self.tok(t, truncation=True, max_length=512)["input_ids"] for t in texts]
        longest = max(len(i) for i in ids)
        first = self.tok.convert_ids_to_tokens(forced_bos_token_id or self.first["forced_bos_token_id"])
        forbid = self.banned if bad_words_ids == () else (bad_words_ids or [])
        opts = dict(beam_size=num_beams, max_decoding_length=min(384, longest * 3 + 30),
                    target_prefix=[[first]] * len(texts), return_scores=False)
        if forbid:
            opts["suppress_sequences"] = [self.tok.convert_ids_to_tokens(s) for s in forbid]
        for k in ("no_repeat_ngram_size", "repetition_penalty"):
            if k in extra:
                opts[k] = extra.pop(k)
        assert not extra, f"no CTranslate2 meaning for {sorted(extra)}"
        got = self.model.translate_batch([self.tok.convert_ids_to_tokens(i) for i in ids], **opts)
        hyps = [r.hypotheses[0] for r in got]
        self.generated += sum(len(h) for h in hyps)
        return [self.tok.decode(self.tok.convert_tokens_to_ids(h), skip_special_tokens=True).strip() for h in hyps]

    def back(self, texts):
        """These pieces put into English again by the same model, to see what
        they say. NLLB only: its tokenizer is told the language it is reading."""
        self.tok.src_lang = TARGETS[self.lang]["mt"]
        try:
            return self._run(texts, bad_words_ids=None, forced_bos_token_id=self.tok.convert_tokens_to_ids("eng_Latn"))
        finally:
            self.tok.src_lang = "eng_Latn"

    def near(self, english, source):
        """chrF of a piece's way back against the English it came from."""
        if self.chrf is None:
            from sacrebleu.metrics import CHRF
            self.chrf = CHRF()
        return self.chrf.sentence_score(english, [source]).score

    def how_near(self, outs, sources):
        """How near each piece reads back to the English it was made from: 0
        for an empty one, a note or a stumble, which need no reading back."""
        scores, many = [], self.batch * 3      # the answer is English, a third of the tokens: more fit at once
        for j in range(0, len(outs), many):
            part, src = outs[j:j + many], sources[j:j + many]
            for t, e, en in zip(part, self.back([t.replace("\n", " ") for t in part]), src):
                bad = not t.strip() or noted(t, en) or self.stumbled(t)
                scores.append(0.0 if bad else self.near(e, en.replace("\n", " ")))
        return scores

    def written_again(self, texts, idx, best):
        """The pieces that did not read back near their English, written other
        ways until one does; `best` ({index: (how near, text)}) keeps the
        nearest of all of them, the first writing included."""
        def forbid(part):
            noteless = not any("[" in texts[i] or "]" in texts[i] for i in part)
            return (self.banned + (self.brackets if noteless else [])) or None

        ways = [{}, dict(num_beams=5, no_repeat_ngram_size=3, repetition_penalty=1.2), dict(num_beams=1),
                dict(num_beams=8)]
        for w, way in enumerate(ways, 1):
            need = [i for i in idx if best[i][0] < SURE]
            if need:
                self.tell(f"writing {len(need)} piece{'s' * (len(need) > 1)} again, way {w} of {len(ways)}")
            for j in range(0, len(need), self.batch):
                part = need[j:j + self.batch]
                got = self._run([texts[i] for i in part], bad_words_ids=forbid(part), **way)
                for i, t, how in zip(part, got, self.how_near(got, [texts[i] for i in part])):
                    if how > best[i][0]:
                        best[i] = (how, t)
        for i in [i for i in idx if best[i][0] < SURE]:
            self.tell("writing again clause by clause")
            clauses = [c.strip() for c in CLAUSE.split(texts[i]) if c.strip()]
            if len(clauses) < 2:
                continue
            got = []
            for j in range(0, len(clauses), self.batch):
                got += self._run(clauses[j:j + self.batch], bad_words_ids=forbid([i]))
            joined = " ".join(got)
            how = self.how_near([joined], [texts[i]])[0]
            if how > best[i][0]:
                best[i] = (how, joined)

    def translate(self, texts):
        """Every text, in order, with the ones the model stumbled on tried again,
        after the ones that do not read back as their English (see NOTE).

        Sorted by length inside the run so a batch pads little; put back in
        order before returning. A piece that came back with none of the
        target script, or that trails off repeating itself, gets a second
        try with the repetition curbed - the first setting is left plain
        because a curb on repeated n-grams also spoils honest refrains.
        """
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        out = [""] * len(texts)
        filled = set()
        self.tell("writing", out, filled)
        for i in range(0, len(order), self.batch):
            idx = order[i:i + self.batch]
            for k, t in zip(idx, self._run([texts[j] for j in idx])):
                out[k] = t
            filled.update(idx)
            self.tell("writing", out, filled)
        self.doubtful = set()
        if self.nllb:                      # only NLLB reads its own language back (see NOTE)
            self.tell("reading it back into English")
            live = [i for i, t in enumerate(texts) if t.strip()]
            best = dict(zip(live, zip(self.how_near([out[i] for i in live], [texts[i] for i in live]),
                                      [out[i] for i in live])))
            low = [i for i in live if best[i][0] < SURE]
            self.written_again(texts, low, best)
            for i in low:
                out[i] = best[i][1]
                if best[i][0] < SURE:
                    self.doubtful.add(i)
        retry = [i for i, t in enumerate(out) if texts[i].strip() and self.stumbled(t)]
        if retry:
            self.tell("trying again where it stumbled", out, set(range(len(out))))
        for i in range(0, len(retry), self.batch):
            idx = retry[i:i + self.batch]
            second = self._run([texts[j] for j in idx], num_beams=5, no_repeat_ngram_size=3, repetition_penalty=1.2)
            for k, t in zip(idx, second):
                if not self.stumbled(t) or len(t) < len(out[k]):
                    out[k] = t
        return [unstutter(t) if stutter(t) else t for t in out]

    def stumbled(self, text):
        if self.own and not self.own.search(text):
            return True
        if self.lang == "my" and (ZAWGYI.search(tidy("my", text)) or LATIN.search(text)):
            return True
        return bool(find_loop(text)) or bool(stutter(text))


class Live:
    """logs/live/mt_<lang>.json: the chapter being written, the verses whose
    pieces have all come back, and what the model is doing with it, rewritten
    at every batch for the dashboard to show (live.py, watch_jobs). A verse
    shown while the chapter is under way is the first writing; the ones read
    back and written again change at the end, when the chapter is saved.

    The next chapter starts a few milliseconds after one is saved, too soon for
    the dashboard to see it finished, so each file carries the last chapter
    finished as well ("last"), for the dashboard's list of chapters done."""
    last = None

    def __init__(self, tr, lang, meta, ch, spans, glues, model_name):
        self.tr, self.lang, self.meta, self.ch = tr, lang, meta, ch
        self.spans, self.glues = spans, glues
        self.path = LIVE_DIR / f"mt_{lang}.json"
        self.base, self.started = tr.generated, time.time()
        self.verses, self.phase = {}, "starting"
        self.engine = engine_label(model_name)

    def __call__(self, phase, out=None, filled=()):
        self.phase = phase
        if out is not None:
            for n, (a, b) in self.spans.items():
                if all(i in filled for i in range(a, b)):
                    self.verses[n] = tidy(self.lang, "".join(g + p for p, g in zip(out[a:b], self.glues[n])).strip())
        self.write()

    def done(self, parsed, doubt, seconds, status):
        self.verses, self.phase = dict(parsed), "done"
        Live.last = {"book": self.meta["name"], "chapter": self.ch, "got": len(parsed), "expected": len(self.spans),
                     "seconds": round(seconds, 1), "tokens": self.tr.generated - self.base, "status": status}
        self.write(finished=True, doubt=doubt, seconds=round(seconds, 1), status=status)

    def write(self, **more):
        data = {"pid": os.getpid(), "lang": self.lang, "book": self.meta["name"], "chapter": self.ch,
                "total": len(self.spans), "verses": {str(n): t for n, t in sorted(self.verses.items())},
                "phase": self.phase, "started": self.started, "updated": time.time(),
                "tokens": self.tr.generated - self.base, "engine": self.engine, "finished": False,
                "last": Live.last, **more}
        # Written whole and swapped in, so the dashboard never reads half a file;
        # a swap refused because the dashboard has the file open that moment is
        # simply missed - the next batch writes it again.
        try:
            LIVE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


def translate_chapter(tr, lang, book, ch, model_name, force):
    meta = BOOKS[book]
    name = slug(meta["name"])
    md_path = out_dir(lang) / name / f"{name}_{ch:02d}.md"
    json_path = json_dir(lang) / f"{name}_{ch:02d}.json"
    if json_path.exists() and not force:
        return None
    verses = english_verses(book, ch)
    if not verses:
        print(f"  {meta['name']} {ch}: the English has no verses; skipped")
        return None
    t0 = time.time()
    flat, spans, glues = [], {}, {}
    for n in sorted(verses):
        parts, glue = pieces(verses[n])
        spans[n] = (len(flat), len(flat) + len(parts))
        glues[n] = glue
        flat.extend(parts)
    tr.live = live = Live(tr, lang, meta, ch, spans, glues, model_name)
    try:
        done = tr.translate(flat)
    finally:
        tr.live = None
    # Give the cached blocks back after every chapter. Windows cannot grow CUDA
    # segments in place, so the allocator fragments over a long run until it
    # spills into system RAM and a chapter takes five times as long: Esther 1
    # took 113 s with 28 GB of "GPU" memory in RAM.
    if tr.device == "cuda":
        tr.torch.cuda.empty_cache()
    parsed = {}
    for n, (a, b) in spans.items():
        text = ""
        for piece, glue in zip(done[a:b], glues[n]):
            text += glue + piece
        parsed[n] = tidy(lang, text.strip())
    bare = [n for n, t in parsed.items() if tr.own and not tr.own.search(t)]
    loops = [n for n, t in parsed.items() if find_loop(t)]
    zawgyi = [n for n, t in parsed.items() if lang == "my" and ZAWGYI.search(t)]
    latin = [n for n, t in parsed.items() if lang == "my" and LATIN.search(t)]
    doubt = [n for n, (a, b) in spans.items() if tr.doubtful & set(range(a, b))]
    dt = time.time() - t0

    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(render_md(meta, ch, parsed, ""), encoding="utf-8")
    json_path.write_text(json.dumps(
        {"book": meta["name"], "chapter": ch, "lang": lang,
         "verses": {str(k): v for k, v in sorted(parsed.items())},
         "notes": "", "raw": "", "engine": engine_label(model_name), "pivot": PIVOT_LANG},
        ensure_ascii=False, indent=1), encoding="utf-8")
    LOG_PATH.parent.mkdir(exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "book": meta["name"], "chapter": ch,
                            "lang": lang, "model": model_name, "runtime": tr.runtime, "seconds": round(dt, 1),
                            "verses": len(parsed), "pieces": len(flat), "bare": bare, "loop": loops,
                            "zawgyi": zawgyi, "latin": latin, "doubt": doubt}) + "\n")
    status = "OK" if not (bare or loops or zawgyi or latin or doubt) else "WARN " + " ".join(
        s for s in (f"no-script={bare}" if bare else "", f"loop={loops}" if loops else "",
                    f"zawgyi={zawgyi}" if zawgyi else "", f"english={latin}" if latin else "",
                    f"doubt={doubt}" if doubt else "") if s)
    live.done(parsed, doubt, dt, status)
    print(f"  {meta['name']} {ch} [{lang}]: {len(parsed)} vv in {len(flat)} pieces, {dt:.0f}s [{status}]", flush=True)
    return parsed


def recheck(tr, lang, model_name):
    """Every chapter already written, read back verse by verse (see NOTE), and
    the verses that do not read back as their English written again and set
    back in the chapter; nothing else in it is touched. The run before
    2026-11-22 took a note for a verse 951 times in 630 chapters."""
    mended = doubted = seen = 0
    for book in sorted(BOOKS, key=lambda c: BOOKS[c]["num"]):
        meta = BOOKS[book]
        name = slug(meta["name"])
        for ch in english_chapters(book):
            json_path = json_dir(lang) / f"{name}_{ch:02d}.json"
            if not json_path.exists():
                continue
            data = json.loads(json_path.read_text(encoding="utf-8"))
            english = english_verses(book, ch)
            have = [n for n in sorted(english) if str(n) in data["verses"]]
            was = dict(zip(have, tr.how_near([data["verses"][str(n)] for n in have], [english[n] for n in have])))
            bad = [n for n in have if was[n] < SURE]
            seen += len(have)
            if not bad:
                continue
            flat, spans, glues = [], {}, {}
            for n in bad:
                parts, glue = pieces(english[n])
                spans[n], glues[n] = (len(flat), len(flat) + len(parts)), glue
                flat.extend(parts)
            done = tr.translate(flat)
            new = {}
            for n, (a, b) in spans.items():
                text = ""
                for piece, glue in zip(done[a:b], glues[n]):
                    text += glue + piece
                new[n] = tidy(lang, text.strip())
            now = dict(zip(bad, tr.how_near([new[n] for n in bad], [english[n] for n in bad])))
            better = [n for n in bad if now[n] > was[n]]
            doubt = [n for n in bad if max(now[n], was[n]) < SURE]
            if tr.device == "cuda":
                tr.torch.cuda.empty_cache()
            if better:
                for n in better:
                    data["verses"][str(n)] = new[n]
                json_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                (out_dir(lang) / name / f"{name}_{ch:02d}.md").write_text(
                    render_md(meta, ch, {int(k): v for k, v in data["verses"].items()}, data.get("notes", "")),
                    encoding="utf-8")
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "book": meta["name"], "chapter": ch,
                                    "lang": lang, "model": model_name, "mended": better, "doubt": doubt}) + "\n")
            mended += len(better)
            doubted += len(doubt)
            print(f"  {meta['name']} {ch} [{lang}]: mended {better}" + (f" [WARN doubt={doubt}]" if doubt else ""),
                  flush=True)
    print(f"{seen} verses read back, {mended} mended, {doubted} still in doubt")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("book", nargs="?", help="OSIS book code, e.g. Gen")
    ap.add_argument("chapters", nargs="?", help="chapter or range, e.g. 1-3")
    ap.add_argument("--all", action="store_true", help="every book in order")
    ap.add_argument("--lang", required=True, help="a target marked mt in TARGETS, e.g. ksw")
    ap.add_argument("--model", help="default: the language's own (see default_model)")
    ap.add_argument("--batch", type=int, help="pieces per model call (memory: see above); default 6, "
                                              "or 16 under CTranslate2")
    ap.add_argument("--force", action="store_true", help="redo chapters already written")
    ap.add_argument("--engine", choices=["auto", "ct2", "hf"], default="auto",
                    help="how NLLB is run: CTranslate2 when its copy is on disk (auto), or transformers (hf)")
    ap.add_argument("--recheck", action="store_true",
                    help="read the chapters already written back into English and write again the verses that "
                         "are not their English (see NOTE); NLLB targets only")
    args = ap.parse_args()
    if not (args.all or args.book or args.recheck):
        ap.error("give a book code or --all")
    target = TARGETS.get(args.lang, {})
    if not target.get("mt"):
        raise SystemExit(f"{args.lang!r} is not a machine-translation target; TARGETS in scripts/books.py "
                         f"marks those with an \"mt\" code (known: "
                         f"{', '.join(c for c, t in TARGETS.items() if t.get('mt')) or 'none'})")
    if target.get("kept"):
        raise SystemExit(f"{target['name']} is kept as it was when a published Bible took its language's place; "
                         f"nothing writes it further (see TARGETS in scripts/books.py)")
    if target.get("published"):
        raise SystemExit(f"{target['name']} is {target['published']}, set to our verse numbers; "
                         f"a model run here would write over it (see TARGETS in scripts/books.py)")
    if args.book and args.book not in BOOKS:
        raise SystemExit(f"unknown book {args.book!r}")
    args.model = args.model or default_model(args.lang)
    if not args.model:
        raise SystemExit(f"no model on disk writes {target['name']}; name one with --model")

    if args.recheck:
        tr = Translator(args.model, args.lang, args.batch, args.engine)
        if not tr.nllb:
            raise SystemExit(f"{args.model} cannot read {target['name']} back into English; --recheck is NLLB's")
        recheck(tr, args.lang, args.model)
        return

    books = sorted(BOOKS, key=lambda c: BOOKS[c]["num"]) if args.all else [args.book]
    jobs = []
    for book in books:
        chapters = english_chapters(book)
        if args.chapters and not args.all:
            a, _, b = args.chapters.partition("-")
            want = set(range(int(a), int(b or a) + 1))
            chapters = [c for c in chapters if c in want]
        jobs += [(book, c) for c in chapters]
    pending = [(b, c) for b, c in jobs
               if args.force or not (json_dir(args.lang) / f"{slug(BOOKS[b]['name'])}_{c:02d}.json").exists()]
    print(f"{args.lang} <- {PIVOT_LANG} via {args.model}: {len(jobs)} chapters asked, "
          f"{len(jobs) - len(pending)} already there, {len(pending)} to do", flush=True)
    if not pending:
        return
    tr = Translator(args.model, args.lang, args.batch, args.engine)
    print(f"run through {tr.runtime}, {tr.batch} pieces a call", flush=True)
    started, verses, flagged = time.time(), 0, 0
    for i, (book, ch) in enumerate(pending, 1):
        parsed = translate_chapter(tr, args.lang, book, ch, args.model, args.force)
        if parsed:
            verses += len(parsed)
            flagged += sum(1 for t in parsed.values() if tr.stumbled(t))
        if i % 25 == 0 or i == len(pending):
            rate = (time.time() - started) / i
            print(f"-- {i}/{len(pending)} chapters, {verses} verses, {flagged} flagged, "
                  f"{rate:.1f}s per chapter, about {rate * (len(pending) - i) / 60:.0f} min left", flush=True)


if __name__ == "__main__":
    main()
