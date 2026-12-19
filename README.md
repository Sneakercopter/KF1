# KF1: keystroke fingerprints for agents

Keystroke timings from four browser agents (Dot, GrokBot, Muse and Perplexity Computer) and from people, all typing into a checkout form. Also KF1, a short string that describes how one text box was typed, plus a classifier that says who typed it.

The method and results are written up in [Using Keystrokes to Fingerprint Always-On Agents](https://TODO/blogs/keystroke-fingerprinting-agents/). The shop the data was collected on is live at [cartographer.sneakercopter.io](https://cartographer.sneakercopter.io). Type out its checkout and it will tell you who it thinks you are.

```
KF1-Lib/
  KF1-Collector.js       encoder: keystrokes -> KF1 string (browser or Node)
  KF1-Validator.py       the same encoder in Python, plus the classifier
  fingerprint_card.json  the trained classifier
Results/
  Datasets/              raw keystrokes, one JSON file per checkout run
  Dataset-Fingerprint-Analysis/   evaluation output (CSV)
```

## Datasets

Agents filled in the checkout on Cartographer between 11 and 16 December 2026, ten times per session, from one machine. The checkout has 13 text boxes (email, first and last name, a shipping address and a billing address). The agents were told to type every field letter by letter, with no paste, no autofill and no Playwright `fill()`. A script on the page recorded every keydown and keyup. It never records which character was typed.

| Folder | Runs | Sessions | Fields |
|---|---|---|---|
| `Dot` | 207 | 19 | 2,691 |
| `GrokBot` | 110 | 11 | 1,430 |
| `Muse` | 110 | 11 | 1,430 |
| `PerplexityComputer` | 89 | 9 | 1,157 |
| `Human` | 188 | | 21,893 |

In `Human`, `Run1` to `Run10` are me typing the same checkout. `Run11` to `Run188` are 178 participants from the CHI 2018 typing study (see [Sources](#sources-and-license)), converted to the same format. Each word they typed is one field (`sentence-01-word-01`, ...), so those fields are words from sentences, not form fields.

The run files don't say which session they belong to. That is in the `session` column of the CSVs in `Dataset-Fingerprint-Analysis` (`S1`, `S2`, ... for agents, `S0` for my typing and `C<n>` for each CHI participant).

### Run files

```json
{
  "version": 2,
  "fields": {
    "checkout-first-name": {
      "keystrokes": [
        {"t": 7373, "holdMs": 2, "kind": "char", "hand": "L", "trusted": true, "repeat": false},
        {"t": 7429, "holdMs": 3, "kind": "char", "hand": "L", "trusted": true, "repeat": false}
      ],
      "digraphs": [{"pair": "L>L", "pressToPressMs": 56, "releaseToPressMs": 54}],
      "summary": {"meanDwellMs": 3.1, "rolloverRatio": 0, "meanInterKeyIntervalMs": 59, "...": "..."},
      "keystrokesPerSecond": 16.95
    }
  }
}
```

| Key | Meaning |
|---|---|
| `t` | keydown time in whole ms (`performance.now()`) |
| `holdMs` | keydown to keyup of the same key; `null` if focus left the box before the key came up |
| `kind` | `char`, `backspace`, `delete`, `navigation`, `modifier`, `shortcut` or `other` (Enter, Escape, ...) |
| `hand` | for `char` keys: `L` or `R` by touch-typing position, `T` for Space, `?` otherwise |
| `trusted` | `event.isTrusted` |
| `repeat` | `event.repeat` (auto-repeat from holding a key down) |

`digraphs`, `summary` and `keystrokesPerSecond` are derived from `keystrokes`. The article has the full list.

### Analysis output

Everything in `Dataset-Fingerprint-Analysis` comes from two tests, named in the `protocol` column. `leave-one-session-out` trains on every group but one and scores the one left out. `temporal` trains on the 11 December sessions and scores 12 to 16 December.

| File | What's in it |
|---|---|
| `fields.csv` | every field, with the answer after 1, 2, ... 10 keys and after the whole field |
| `time_to_identify.csv` | every field: keys and ms until the first right answer, and until 90% and 99% confidence |
| `confusion.csv` | typed by vs named as |
| `accuracy_by_keys.csv` | accuracy per class by number of keys typed |
| `session_eval.csv` | the same, per session |
| `calibration.csv` | stated confidence vs how often it was right |
| `variants.csv` | the classifier with and without some of its tables |
| `agent_metrics.csv` | plain typing stats per agent and session (holds, intervals, rollover, Shift timing) |
| `outsiders.csv` | Claude and Instinct, never trained on, only used to test the "none of these" answer. Their raw runs aren't included. |
| `fingerprint_card.json` | the trained classifier (copy of the one in `KF1-Lib`) |

## The KF1 string

One string per text box:

```
KF1|n|H|P|S|I|E|R
KF1|5|7:2,8:3|1:2,2:1,7:1|6:1|1/4|0|-0.5;16.5;7.20;43;30     Muse typing "Lorem"
```

| Section | |
|---|---|
| `n` | character keys typed |
| `H` | hold histogram, `bin:count` |
| `P` | pause histogram (one key's release to the next key's press), `bin:count` |
| `S` | Shift wraps: a modifier pressed directly before a character. Bin = 1 + 3 × lead bin (0-2, 3-70, 71+ ms) + tail bin (Shift up first, 0-3, 4+ ms) |
| `I` | press-to-press gaps of 21-35 ms / all gaps |
| `E` | 1 if the field ends with a non-character key released within 2 ms |
| `R` | pause median; pause spread; hold SD; longest Shift lead; shortest Shift tail |

`-` means empty or not enough keys to compute it.

| Bin | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Hold, ms | 0 | 1 | 2 | 3-5 | 6-15 | 16-30 | 31-41 | 42-60 | 61-90 | 91-145 | 146+ |
| Pause, ms | < −40 | −40 to −1 | 0-4 | 5-16 | 17-30 | 31-46 | 47-65 | 66-100 | 101-150 | 151-300 | 301+ |

## Using KF1-Lib

```sh
python3 -m venv .venv && .venv/bin/pip install -r KF1-Lib/requirements.txt
(cd KF1-Lib && npm install)     # only for the JS encoder
```

Run from the repo root with the venv's Python. To encode and classify every field in a run file:

```
$ .venv/bin/python KF1-Lib/KF1-Validator.py encode Results/Datasets/GrokBot/Run11.json
Run11/billing-city   KF1|7|1:4,2:3|2:5,3:1|2:1|0/6|1|3;0.5;0.49;1;2   KS1:h1.p2.s2.e1   GrokBot   Dot 0.00 GrokBot 1.00 Muse 0.00 Perplexity 0.00 Human 0.00
Run11/billing-line1  KF1|19|1:12,2:5,3:2|2:13,3:5|2:1,3:1,5:1|0/18|1|3;1;0.68;3;0   KS1:h1.p2.s2.e1   GrokBot   ...
```

The columns are the field, its KF1 string, a short signature (the most common hold, pause and Shift bin, and the ending), the answer and the confidence for each class.

To classify a string you already have:

```
$ .venv/bin/python KF1-Lib/KF1-Validator.py classify 'KF1|5|3:5|6:4|-|0/4|0|54;0;0.63;-;-'
     KF1|5|3:5|6:4|-|0/4|0|54;0;0.63;-;-   KS1:h3.p6.s-.e0   Dot   Dot 1.00 GrokBot 0.00 Muse 0.00 Perplexity 0.00 Human 0.00
```

The answer is one of `Dot`, `GrokBot`, `Muse`, `PerplexityComputer`, `Human` or `none`. It is `none` when the field's timings fall outside anything the top class showed in training, and the check that failed is printed in brackets.

From Python (the hyphen in the file name means it has to be loaded by path):

```python
import importlib.util
spec = importlib.util.spec_from_file_location("kf1", "KF1-Lib/KF1-Validator.py")
kf1 = importlib.util.module_from_spec(spec); spec.loader.exec_module(kf1)

expr = kf1.encode(keystrokes)        # a field's "keystrokes" list, as in the run files
confidences, answer, failed_check = kf1.classify(expr, kf1.load_card())
```

In the browser or Node, encode on the client and send only the string to your server:

```js
const { encodeKF1 } = require("./KF1-Lib/KF1-Collector.js");
encodeKF1([
  { t: 0, holdMs: 3, kind: "char", repeat: false },
  { t: 57, holdMs: 3, kind: "char", repeat: false },
]); // "KF1|2|3:2|6:1|-|0/1|0|54;-;-;-;-"
```

The recorder that builds the `keystrokes` array on Cartographer isn't in this repo. It is a keydown and keyup listener on each text box that records the fields in the table above, with times rounded to whole ms. For the browser, lodash and simple-statistics need to be bundled with it.

The JS and Python encoders must write the same string. To check them against each other:

```
$ .venv/bin/python KF1-Lib/KF1-Validator.py parity Results/Datasets/*/*.json
28601 of 28601 fields identical (28601 lines from JS)
```

`fingerprint_card.json` holds two cards. `deploy` is trained on every field and is what the commands use. `temporal` is trained on 11 December only, for the temporal test; pass `which="temporal"` to `load_card` to use it. If you change any bin edge, it is no longer KF1 and the card has to be retrained.

## Results

Leave one session out, whole field, top answer:

| Typed by | Fields | Named right |
|---|---|---|
| Dot | 2,691 | 99.9% |
| GrokBot | 1,430 | 100% |
| Perplexity Computer | 1,157 | 100% |
| Muse | 1,430 | 90.5% |
| People | 21,893 | 89.2% |

## Sources and license

> **Human data license.** The human data in `Results/Datasets/Human` is built on the dataset from Dhakal, Feit, Kristensson and Oulasvirta, "Observations on Typing from 136 Million Keystrokes", CHI 2018, and is distributed under that dataset's terms, not the licenses below. Read the [dataset page and its terms](https://userinterfaces.aalto.fi/136Mkeystrokes/) before using it, and cite the paper if you do.

The KF1 format borrows its shape from Akamai's passive HTTP/2 fingerprint (Shuster, Black Hat EU 2017).

Code in `KF1-Lib` is MIT licensed. The agent runs and the analysis output in `Results` are CC BY 4.0.
