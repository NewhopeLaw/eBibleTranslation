"""Canonical book metadata shared by the pipeline scripts.

Keys are the OSIS/SBLGNT file codes used by the source repositories.
`name` is the English book name used for output files and prompts.
`num` gives canonical (Protestant) order, 1-66.
"""

BOOKS = {
    # --- Old Testament (WLC OSIS codes) ---
    "Gen":    {"num": 1,  "name": "Genesis",         "testament": "OT"},
    "Exod":   {"num": 2,  "name": "Exodus",          "testament": "OT"},
    "Lev":    {"num": 3,  "name": "Leviticus",       "testament": "OT"},
    "Num":    {"num": 4,  "name": "Numbers",         "testament": "OT"},
    "Deut":   {"num": 5,  "name": "Deuteronomy",     "testament": "OT"},
    "Josh":   {"num": 6,  "name": "Joshua",          "testament": "OT"},
    "Judg":   {"num": 7,  "name": "Judges",          "testament": "OT"},
    "Ruth":   {"num": 8,  "name": "Ruth",            "testament": "OT"},
    "1Sam":   {"num": 9,  "name": "1 Samuel",        "testament": "OT"},
    "2Sam":   {"num": 10, "name": "2 Samuel",        "testament": "OT"},
    "1Kgs":   {"num": 11, "name": "1 Kings",         "testament": "OT"},
    "2Kgs":   {"num": 12, "name": "2 Kings",         "testament": "OT"},
    "1Chr":   {"num": 13, "name": "1 Chronicles",    "testament": "OT"},
    "2Chr":   {"num": 14, "name": "2 Chronicles",    "testament": "OT"},
    "Ezra":   {"num": 15, "name": "Ezra",            "testament": "OT"},
    "Neh":    {"num": 16, "name": "Nehemiah",        "testament": "OT"},
    "Esth":   {"num": 17, "name": "Esther",          "testament": "OT"},
    "Job":    {"num": 18, "name": "Job",             "testament": "OT"},
    "Ps":     {"num": 19, "name": "Psalms",          "testament": "OT"},
    "Prov":   {"num": 20, "name": "Proverbs",        "testament": "OT"},
    "Eccl":   {"num": 21, "name": "Ecclesiastes",    "testament": "OT"},
    "Song":   {"num": 22, "name": "Song of Songs",   "testament": "OT"},
    "Isa":    {"num": 23, "name": "Isaiah",          "testament": "OT"},
    "Jer":    {"num": 24, "name": "Jeremiah",        "testament": "OT"},
    "Lam":    {"num": 25, "name": "Lamentations",    "testament": "OT"},
    "Ezek":   {"num": 26, "name": "Ezekiel",         "testament": "OT"},
    "Dan":    {"num": 27, "name": "Daniel",          "testament": "OT"},
    "Hos":    {"num": 28, "name": "Hosea",           "testament": "OT"},
    "Joel":   {"num": 29, "name": "Joel",            "testament": "OT"},
    "Amos":   {"num": 30, "name": "Amos",            "testament": "OT"},
    "Obad":   {"num": 31, "name": "Obadiah",         "testament": "OT"},
    "Jonah":  {"num": 32, "name": "Jonah",           "testament": "OT"},
    "Mic":    {"num": 33, "name": "Micah",           "testament": "OT"},
    "Nah":    {"num": 34, "name": "Nahum",           "testament": "OT"},
    "Hab":    {"num": 35, "name": "Habakkuk",        "testament": "OT"},
    "Zeph":   {"num": 36, "name": "Zephaniah",       "testament": "OT"},
    "Hag":    {"num": 37, "name": "Haggai",          "testament": "OT"},
    "Zech":   {"num": 38, "name": "Zechariah",       "testament": "OT"},
    "Mal":    {"num": 39, "name": "Malachi",         "testament": "OT"},
    # --- New Testament (SBLGNT file codes) ---
    "Matt":   {"num": 40, "name": "Matthew",         "testament": "NT"},
    "Mark":   {"num": 41, "name": "Mark",            "testament": "NT"},
    "Luke":   {"num": 42, "name": "Luke",            "testament": "NT"},
    "John":   {"num": 43, "name": "John",            "testament": "NT"},
    "Acts":   {"num": 44, "name": "Acts",            "testament": "NT"},
    "Rom":    {"num": 45, "name": "Romans",          "testament": "NT"},
    "1Cor":   {"num": 46, "name": "1 Corinthians",   "testament": "NT"},
    "2Cor":   {"num": 47, "name": "2 Corinthians",   "testament": "NT"},
    "Gal":    {"num": 48, "name": "Galatians",       "testament": "NT"},
    "Eph":    {"num": 49, "name": "Ephesians",       "testament": "NT"},
    "Phil":   {"num": 50, "name": "Philippians",     "testament": "NT"},
    "Col":    {"num": 51, "name": "Colossians",      "testament": "NT"},
    "1Thess": {"num": 52, "name": "1 Thessalonians", "testament": "NT"},
    "2Thess": {"num": 53, "name": "2 Thessalonians", "testament": "NT"},
    "1Tim":   {"num": 54, "name": "1 Timothy",       "testament": "NT"},
    "2Tim":   {"num": 55, "name": "2 Timothy",       "testament": "NT"},
    "Titus":  {"num": 56, "name": "Titus",           "testament": "NT"},
    "Phlm":   {"num": 57, "name": "Philemon",        "testament": "NT"},
    "Heb":    {"num": 58, "name": "Hebrews",         "testament": "NT"},
    "Jas":    {"num": 59, "name": "James",           "testament": "NT"},
    "1Pet":   {"num": 60, "name": "1 Peter",         "testament": "NT"},
    "2Pet":   {"num": 61, "name": "2 Peter",         "testament": "NT"},
    "1John":  {"num": 62, "name": "1 John",          "testament": "NT"},
    "2John":  {"num": 63, "name": "2 John",          "testament": "NT"},
    "3John":  {"num": 64, "name": "3 John",          "testament": "NT"},
    "Jude":   {"num": 65, "name": "Jude",            "testament": "NT"},
    "Rev":    {"num": 66, "name": "Revelation",      "testament": "NT"},
}

# Aramaic sections of the OT, as (chapter, verse) inclusive ranges per book.
# Gen 31:47 is only two words inside a Hebrew verse, so it is not tagged.
ARAMAIC = {
    "Dan":  [((2, 4), (7, 28))],
    "Ezra": [((4, 8), (6, 18)), ((7, 12), (7, 26))],
    "Jer":  [((10, 11), (10, 11))],
}


def is_aramaic(code: str, chapter: int, verse: int) -> bool:
    for (c1, v1), (c2, v2) in ARAMAIC.get(code, []):
        if (c1, v1) <= (chapter, verse) <= (c2, v2):
            return True
    return False


def slug(name: str) -> str:
    """File-system-safe book name: '1 Samuel' -> '1_Samuel'."""
    return name.replace(" ", "_")


# --- Original languages -------------------------------------------------
# One table for the whole pipeline: the driver labels prompts with it, the
# reader and live dashboard render with it. Codes are ISO 639-3 as used in the
# normalized sources (OT verses carry "lang": "arc" in the Aramaic sections:
# Daniel 2:4-7:28, Ezra 4:8-6:18 and 7:12-26, Jeremiah 10:11; NT is all Greek).
LANGS = {
    "hbo": {"name": "Hebrew",  "dir": "rtl", "script": "Hebrew",
            "source": "Westminster Leningrad Codex"},
    "arc": {"name": "Aramaic", "dir": "rtl", "script": "Hebrew",
            "source": "Westminster Leningrad Codex"},
    "grc": {"name": "Greek",   "dir": "ltr", "script": "Greek",
            "source": "SBLGNT"},
}
MIXED = {"name": "Hebrew / Aramaic", "dir": "rtl", "script": "Hebrew"}

# Reference witness for the Old Testament: the Septuagint (Greek, ~3rd-2nd c.
# BCE). NOT a source: wherever Hebrew/Aramaic exists it alone is translated.
# Verses carry the Greek as "lxx" in the normalized JSON (scripts/add_lxx.py);
# the prompt appends it as a clearly marked reference block, the reader and
# dashboard show it as its own tab and Compare row for comparison.
LXX = {"name": "Septuagint", "short": "LXX", "dir": "ltr", "script": "Greek",
       "source": "Swete, The Old Testament in Greek (1901-1909), First1KGreek edition, CC BY-SA 4.0"}


def verse_lang(meta, verse) -> str:
    """Language code of one normalized verse record."""
    return "grc" if meta["testament"] == "NT" else verse.get("lang", "hbo")


def chapter_lang(meta, verses) -> str:
    """'hbo' | 'arc' | 'grc' | 'mixed' for a list of normalized verses."""
    langs = {verse_lang(meta, v) for v in verses}
    return next(iter(langs)) if len(langs) == 1 else "mixed"


def lang_info(code) -> dict:
    return MIXED if code == "mixed" else LANGS[code]


# --- Target languages ---------------------------------------------------
# Each target has its own prompt rules (prompts/targets/<code>.txt), glossary
# and name table (targets/<code>/), and output tree (output/<code>/). `latin`
# says whether the verifier's capitalised-name consistency check applies.
# `ratio` is the verifier's truncation floor: translation length / source length
# (source measured without vowel points and accents), below which a verse is
# flagged SHORT. Latin-script prose runs ~2x the consonantal Hebrew; Chinese
# and Japanese ~0.5x; Thai ~1.5x.
TARGETS = {
    "en": {"name": "English",  "native": "English", "latin": True,  "ratio": 0.8},
    # "published" on zh, ja, th, vi, ko and my: since 2026-12-08 these are a
    # public-domain Bible set to our verse numbers (scripts/public_bibles.py),
    # as Karen is Mason's, and no model writes them; this project's own
    # translation of each is kept beside it as <code>-mt, at the end of TARGETS.
    "zh": {"name": "Chinese",  "native": "中文",     "latin": False, "ratio": 0.2, "note": "Simplified script",
           "published": "the Chinese Union Version (1919)"},
    "es": {"name": "Spanish",  "native": "Español", "latin": True,  "ratio": 0.8},
    "ja": {"name": "Japanese", "native": "日本語",   "latin": False, "ratio": 0.25,
           "published": "the Japanese Freedom Bible (public domain)"},
    "th": {"name": "Thai",     "native": "ไทย",     "latin": False, "ratio": 0.6,
           "published": "the Thai Freedom Bible (public domain)"},
    "yue": {"name": "Cantonese", "native": "粵語", "latin": False, "ratio": 0.2, "note": "written colloquial Cantonese, Traditional characters"},
    "nan": {"name": "Taiwanese Hokkien", "native": "台語", "latin": False, "ratio": 0.2, "note": "Han-character prose, MOE recommended characters"},
    "hak": {"name": "Hakka", "native": "客語", "latin": False, "ratio": 0.2, "note": "Han-character prose (Sixian), MOE recommended characters"},
    "vi": {"name": "Vietnamese", "native": "Tiếng Việt", "latin": True, "ratio": 0.8,
           "published": "the Vietnamese Bible of 1923/1934 (Kinh Thánh)"},
    "ko": {"name": "Korean", "native": "한국어", "latin": False, "ratio": 0.35,
           "published": "the Korean Revised Version (1952/1961)"},
    "id": {"name": "Indonesian", "native": "Bahasa Indonesia", "latin": True, "ratio": 0.8},
    "ms": {"name": "Malay", "native": "Bahasa Melayu", "latin": True, "ratio": 0.8},
    # Written by Claude agents in a Claude Code session (scripts/session_chapter.py),
    # not by the model on the GPU: the user asked for it to be done that way,
    # fifty agents at once, rather than wait weeks for qwen on one card.
    "tl": {"name": "Tagalog", "native": "Tagalog", "latin": True, "ratio": 0.9,
           "note": "written by Claude agents from the Hebrew and Greek, not yet read by a Tagalog speaker"},
    "ja-easy": {"name": "Easy Japanese", "native": "やさしい日本語", "latin": False, "ratio": 0.3,
                "note": "yasashii nihongo: short sentences, common words, furigana as {漢字|かんじ}"},
    # Written by NLLB-200 from our English (scripts/mt_translate.py). A trial
    # of four chapters (scripts/trial_lang.py, trials/my/report.md) put it
    # well ahead of both Qwens, which wrote fluent Burmese that at times said
    # the opposite of the text. The "mt" code is NLLB's name for Burmese.
    # "trial": True on a target instead runs that trial and keeps the queue's
    # lexicon jobs off a language not yet decided on.
    "my": {"name": "Burmese", "native": "မြန်မာ", "latin": False, "ratio": 0.6, "mt": "mya_Mymr",
           "published": "Judson's Burmese Bible (1840)",
           "note": "Judson's Burmese Bible of 1840, set to this Bible's verse numbers; not translated by this project"},
    # Mason's Karen Bible of 1853, set to our verse numbers (scripts/
    # mason_karen.py). Qwen answers in Burmese, NLLB-200 has no Karen and
    # MADLAD-400's "ksw" is Shan, so MADLAD was taught Karen from Mason
    # (scripts/train_karen.py) and wrote output/ksw from our English; twenty
    # Claude reviewers read it against Mason on 2026-12-06 and found two verses
    # in three wrong - Solomon called Saul, negatives dropped - and in place of
    # mending it verse by verse, Mason's own text replaced it. "published" says
    # the text is a printed translation, not ours, and keeps mt_translate.py and
    # the queue from writing over it; "mt" still keeps the chat model off it.
    "ksw": {"name": "Sgaw Karen", "native": "ကညီကျိာ်", "latin": False, "ratio": 0.6, "mt": "ksw",
            "published": "Mason's Karen Bible (1853)",
            "note": "Mason's Karen Bible of 1853, set to this Bible's verse numbers; not translated by this project"},
    # Shan (Tai Yai). The trial (scripts/trial_lang.py, trials/shn/report.md)
    # put NLLB-200 ahead on the one measure there was, how much of our English
    # is left when the Shan is put back, and neither chat model here wrote Shan
    # at all; so "trial" gave way to "mt" on 2026-11-22, as it did for Burmese.
    # Genesis to 2 Samuel 13 were written earlier that day by Claude agents from
    # the Hebrew (scripts/session_chapter.py) and are left as they are: each
    # chapter's engine line says which wrote it.
    "shn": {"name": "Shan", "native": "တႆး", "latin": False, "ratio": 0.6, "mt": "shn_Mymr",
            "note": "Tai Yai, in Shan script; machine translation, not yet read by a Shan speaker"},
    # Lao and Khmer, on trial since 2026-12-06: Thai's two neighbours, and the
    # two languages of the region NLLB-200 and MADLAD-400 both list that had
    # no Bible here. Which model writes each is what the trial is for.
    "lo": {"name": "Lao", "native": "ລາວ", "latin": False, "ratio": 0.6, "trial": True,
           "note": "on trial, not yet read by a Lao speaker"},
    "km": {"name": "Khmer", "native": "ខ្មែរ", "latin": False, "ratio": 0.6, "trial": True,
           "note": "on trial, not yet read by a Khmer speaker"},
    # This project's own translations of the languages that now carry a
    # public-domain Bible under their own code, kept as far as they had got on
    # 2026-12-08 (Vietnamese 942 chapters of 1189). "kept" says no job writes
    # them any further; "of" is the language they are written in.
    "zh-mt": {"name": "Chinese (AI translation)", "native": "中文（AI 翻译）", "latin": False, "ratio": 0.2,
              "kept": True, "of": "zh", "note": "this project's translation from the Hebrew and Greek by qwen3:32b"},
    "ja-mt": {"name": "Japanese (AI translation)", "native": "日本語（AI翻訳）", "latin": False, "ratio": 0.25,
              "kept": True, "of": "ja", "note": "this project's translation from the Hebrew and Greek by qwen3:32b"},
    "th-mt": {"name": "Thai (AI translation)", "native": "ไทย (แปลด้วย AI)", "latin": False, "ratio": 0.6,
              "kept": True, "of": "th", "note": "this project's translation from the Hebrew and Greek by qwen3:32b"},
    "my-mt": {"name": "Burmese (AI translation)", "native": "မြန်မာ (AI ဘာသာပြန်)", "latin": False, "ratio": 0.6,
              "kept": True, "of": "my",
              "note": "machine translation from the English (NLLB-200), not yet read by a Burmese speaker"},
    "vi-mt": {"name": "Vietnamese (AI translation)", "native": "Tiếng Việt (bản dịch AI)", "latin": True, "ratio": 0.8,
              "kept": True, "of": "vi", "note": "this project's translation from the Hebrew and Greek by qwen3:32b"},
    "ko-mt": {"name": "Korean (AI translation)", "native": "한국어 (AI 번역)", "latin": False, "ratio": 0.35,
              "kept": True, "of": "ko", "note": "this project's translation from the Hebrew and Greek by qwen3:32b"},
}
DEFAULT_TARGET = "en"


def parse_targets(arg) -> list:
    """'en' | 'en,zh' | 'all' -> ordered list of target codes."""
    if not arg or arg == "all":
        return list(TARGETS) if arg == "all" else [DEFAULT_TARGET]
    codes = [c.strip() for c in arg.split(",") if c.strip()]
    bad = [c for c in codes if c not in TARGETS]
    if bad:
        raise SystemExit(f"unknown target language(s) {bad}; known: {', '.join(TARGETS)}")
    return codes
