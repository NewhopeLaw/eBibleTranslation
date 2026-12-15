# Indonesian trial

Written 2026-12-06 13:47 by scripts/trial_lang.py. Each model translated the same chapters; there is no published Bible to measure them against, so nothing here grades them (see the script's docstring).

"chrF back to English" is the chapter put into English again by NLLB-200 and measured against our English: a rough reading of whether the meaning survived, kinder to NLLB's own chapters than to the others'.

| model | chapter | verses | chrF back to English | in script % | verses with Malay spellings |
|---|---|---|---|---|---|
| nllb-200 | Genesis 1 | 31/31 | 61.2 | 100 | 0 |
| nllb-200 | Ruth 1 | 22/22 | 56.4 | 100 | 0 |
| nllb-200 | Psalms 23 | 6/6 | 57.8 | 100 | 0 |
| nllb-200 | John 1 | 51/51 | 64.4 | 100 | 0 |
| qwen3-32b | Genesis 1 | 31/31 | 54.9 | 100 | 0 |
| qwen3-32b | Ruth 1 | 22/22 | 52.6 | 100 | 0 |
| qwen3-32b | Psalms 23 | 6/6 | 54.2 | 100 | 0 |
| qwen3-32b | John 1 | 51/51 | 64.2 | 100 | 0 |
| qwen3.5-35b-a3b | Genesis 1 | 31/31 | 59.4 | 100 | 0 |
| qwen3.5-35b-a3b | Ruth 1 | 22/22 | 54.4 | 100 | 0 |
| qwen3.5-35b-a3b | Psalms 23 | 6/6 | 57.2 | 100 | 0 |
| qwen3.5-35b-a3b | John 1 | 51/51 | 64.5 | 100 | 0 |

Mean chrF back to English: nllb-200 60.0, qwen3.5-35b-a3b 58.9, qwen3-32b 56.5
