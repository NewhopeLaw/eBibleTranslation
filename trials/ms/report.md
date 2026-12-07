# Malay trial

Written 2026-12-06 14:29 by scripts/trial_lang.py. Each model translated the same chapters; there is no published Bible to measure them against, so nothing here grades them (see the script's docstring).

"chrF back to English" is the chapter put into English again by NLLB-200 and measured against our English: a rough reading of whether the meaning survived, kinder to NLLB's own chapters than to the others'.

| model | chapter | verses | chrF back to English | in script % | verses with Indonesian spellings |
|---|---|---|---|---|---|
| before-qwen3-32b | Genesis 1 | 31/31 | 59.7 | 100 | 0 |
| before-qwen3-32b | Ruth 1 | 22/22 | 53.5 | 100 | 1 (karena) |
| before-qwen3-32b | Psalms 23 | 6/6 | 57.7 | 100 | 0 |
| before-qwen3-32b | John 1 | 51/51 | 64.3 | 100 | 5 (bahwa, karena, karunia, yaitu) |
| before-qwen3.5-35b-a3b | Genesis 1 | 31/31 | 58.6 | 100 | 6 (bahwa) |
| before-qwen3.5-35b-a3b | Ruth 1 | 22/22 | 56.7 | 100 | 1 (karena) |
| before-qwen3.5-35b-a3b | Psalms 23 | 6/6 | 57.2 | 100 | 1 (karena) |
| before-qwen3.5-35b-a3b | John 1 | 51/51 | 64.1 | 100 | 0 |
| nllb-200 | Genesis 1 | 31/31 | 62.9 | 100 | 0 |
| nllb-200 | Ruth 1 | 22/22 | 56.2 | 100 | 0 |
| nllb-200 | Psalms 23 | 6/6 | 57.8 | 100 | 0 |
| nllb-200 | John 1 | 51/51 | 64.3 | 100 | 3 (karunia) |
| qwen3-32b | Genesis 1 | 31/31 | 57.2 | 100 | 0 |
| qwen3-32b | Ruth 1 | 22/22 | 51.5 | 100 | 1 (bahwa) |
| qwen3-32b | Psalms 23 | 6/6 | 54.7 | 100 | 0 |
| qwen3-32b | John 1 | 51/51 | 63.2 | 100 | 5 (bahwa, karena, yaitu) |
| qwen3.5-35b-a3b | Genesis 1 | 31/31 | 60.5 | 100 | 0 |
| qwen3.5-35b-a3b | Ruth 1 | 22/22 | 53.7 | 100 | 0 |
| qwen3.5-35b-a3b | Psalms 23 | 6/6 | 57.2 | 100 | 1 (karena) |
| qwen3.5-35b-a3b | John 1 | 51/51 | 64.6 | 100 | 0 |

Mean chrF back to English: nllb-200 60.3, before-qwen3.5-35b-a3b 59.1, qwen3.5-35b-a3b 59.0, before-qwen3-32b 58.8, qwen3-32b 56.7
