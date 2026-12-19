#!/usr/bin/env python3
"""KF1: a compact keystroke fingerprint expression for one form field, and its classifier.

One string per text box, in the spirit of the passive HTTP/2 fingerprint (Shuster, Black Hat EU 2017):
fixed sections separated by "|", entries by ",", id and value by ":". It holds exactly what the
classifier in fingerprint_card.json needs for its whole-field answer, and nothing about what was typed:

    KF1|n|H|P|S|I|E|R
    KF1|5|7:1,8:3,9:1|1:2,2:1,5:1|5:1|1/4|0|5;12;9.62;35;8

    n  character keys typed (repeats left out)
    H  hold histogram: bin:count over the 11 hold bins (0, 1, 2, 3-5, 6-15, 16-30, 31-41, 42-60,
       61-90, 91-145, 146+ ms); keys whose release was not seen are left out
    P  pause histogram (a character key's release to the next one's press): bin:count over the 11
       pause bins (below -40, -40 to -1, 0-4, 5-16, 17-30, 31-46, 47-65, 66-100, 101-150, 151-300,
       301+ ms); "-" if none
    S  Shift wraps (a modifier directly followed by a character key, both released): bin:count over
       the 9 (lead x tail) bins 1-9, bin = 1 + 3 * lead bin (0-2 | 3-70 | 71+ ms) + tail bin
       (below 0 | 0-3 | 4+ ms); "-" if none
    I  fast/intervals: press-to-press gaps of 21-35 ms between consecutive character keys / all gaps
    E  1 if the field's last key is a non-character key ("other") released within 2 ms, else 0
    R  pause median;pause spread;hold SD;longest Shift lead;shortest Shift tail ("-" if undefined)

The classifier reads only the expression and fingerprint_card.json, so it can run anywhere.
KF1-Collector.js is the matching browser-side encoder. Needs numpy and scipy
(`pip install -r KF1-Lib/requirements.txt`).

Usage, from the repository root:
    python3 KF1-Lib/KF1-Validator.py encode Results/Datasets/Human/Run3.json     # expressions + verdicts
    python3 KF1-Lib/KF1-Validator.py classify 'KF1|5|...'
    python3 KF1-Lib/KF1-Validator.py parity Results/Datasets/*/*.json             # same strings as the JS?
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import shutil
import statistics
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.special import softmax

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent

VERSION = "KF1"
HOLD_EDGES = (1, 2, 3, 6, 16, 31, 42, 61, 91, 146)
PAUSE_EDGES = (-40, 0, 5, 17, 31, 47, 66, 101, 151, 301)
SHIFT_LEAD_EDGES = (3, 71)
SHIFT_TAIL_EDGES = (0, 4)
FAST_IKI_MS = (21, 35)
TRAILING_HOLD_MAX_MS = 2
MIN_PAUSES_FOR_SPREAD = 3
MIN_HOLDS_FOR_SD = 4
TELL_SHIFT_BIN = 2          # lead 0-2 ms, tail 0-3 ms: GrokBot's Shift tell
NONE = "none"
STATS = ("band_share", "pause_median", "pause_spread", "rollover_share", "hold_sd", "shift_lead_max",
         "shift_tail_min")
R_FIELDS = ("pause_median", "pause_spread", "hold_sd", "shift_lead_max", "shift_tail_min")
KEY_BUCKETS = ((1, 1), (2, 2), (3, 3), (4, 5), (6, 7), (8, 10), (11, 10 ** 6))


# ----------------------------------------------------------------------------- encoding

def _num(v) -> str:
    """A number as the expression writes it: integers without a decimal point, otherwise the shortest
    exact decimal (pause medians and spreads are multiples of 0.25)."""
    if v == int(v):
        return str(int(v))
    return repr(float(v))


def _hist(bins: list) -> str:
    c = Counter(bins)
    return ",".join(f"{b}:{c[b]}" for b in sorted(c)) or "-"


def encode(keystrokes: list) -> str | None:
    """The KF1 expression of one field from the tracker's keystroke records (t, holdMs, kind, repeat).
    None for a field without any keystroke."""
    presses = [k for k in keystrokes if not k["repeat"]]
    if not presses:
        return None
    chars = [k for k in presses if k["kind"] == "char"]
    for k in presses:
        if k["holdMs"] is not None and k["holdMs"] != int(k["holdMs"]):
            raise ValueError("KF1 expects whole-millisecond holds")
    holds = [k["holdMs"] for k in chars if k["holdMs"] is not None]
    pauses = [b["t"] - a["t"] - a["holdMs"] for a, b in zip(chars, chars[1:]) if a["holdMs"] is not None]
    up = lambda k: k["t"] + k["holdMs"]  # noqa: E731
    wraps = [(b["t"] - a["t"], up(a) - up(b)) for a, b in zip(presses, presses[1:])
             if a["kind"] == "modifier" and b["kind"] == "char" and a["holdMs"] is not None
             and b["holdMs"] is not None]
    gaps = [b["t"] - a["t"] for a, b in zip(chars, chars[1:])]
    last = presses[-1]
    end = int(last["kind"] == "other" and last["holdMs"] is not None and last["holdMs"] <= TRAILING_HOLD_MAX_MS)

    r = []
    if pauses:
        med = statistics.median(pauses)
        r.append(_num(med))
        spread = statistics.median([abs(g - med) for g in pauses])
        r.append(_num(spread) if len(pauses) >= MIN_PAUSES_FOR_SPREAD else "-")
    else:
        r += ["-", "-"]
    if len(holds) >= MIN_HOLDS_FOR_SD:
        r.append(f"{statistics.pstdev(holds):.2f}")
    else:
        r.append("-")
    if wraps:
        r += [_num(max(w[0] for w in wraps)), _num(min(w[1] for w in wraps))]
    else:
        r += ["-", "-"]
    return "|".join([
        VERSION, str(len(chars)),
        _hist([bisect.bisect_right(HOLD_EDGES, h) for h in holds]),
        _hist([bisect.bisect_right(PAUSE_EDGES, g) for g in pauses]),
        _hist([1 + 3 * bisect.bisect_right(SHIFT_LEAD_EDGES, lead) + bisect.bisect_right(SHIFT_TAIL_EDGES, tail)
               for lead, tail in wraps]),
        f"{sum(FAST_IKI_MS[0] <= g <= FAST_IKI_MS[1] for g in gaps)}/{len(gaps)}",
        str(end),
        ";".join(r),
    ])


def decode(expr: str) -> dict:
    parts = expr.split("|")
    if len(parts) != 8 or parts[0] != VERSION:
        raise ValueError(f"not a {VERSION} expression: {expr!r}")

    def hist(s):
        return {} if s == "-" else {int(b): int(c) for b, c in (x.split(":") for x in s.split(","))}

    fast, intervals = (int(x) for x in parts[5].split("/"))
    r = [None if x == "-" else float(x) for x in parts[7].split(";")]
    return {"n": int(parts[1]), "hold": hist(parts[2]), "pause": hist(parts[3]), "shift": hist(parts[4]),
            "fast": fast, "intervals": intervals, "end": int(parts[6]), **dict(zip(R_FIELDS, r))}


def reencode(d: dict) -> str:
    def hist(h):
        return ",".join(f"{b}:{h[b]}" for b in sorted(h)) or "-"

    def val(name):
        v = d[name]
        if v is None:
            return "-"
        return f"{v:.2f}" if name == "hold_sd" else _num(v)
    return "|".join([VERSION, str(d["n"]), hist(d["hold"]), hist(d["pause"]), hist(d["shift"]),
                     f"{d['fast']}/{d['intervals']}", str(d["end"]), ";".join(val(x) for x in R_FIELDS)])


def signature(expr: str) -> str:
    """KS1: modal hold bin, modal pause bin, modal Shift bin (or -), ending. Ties go to the lower bin.
    For describing and grouping only; it does not decide."""
    d = decode(expr)

    def mode(h):
        return str(max(sorted(h), key=lambda b: h[b])) if h else "-"
    return f"KS1:h{mode(d['hold'])}.p{mode(d['pause'])}.s{mode(d['shift'])}.e{d['end']}"


# ----------------------------------------------------------------------------- classification

def _count_vector(hist: dict, size: int):
    v = np.zeros(size)
    for b, n in hist.items():
        v[b] = n
    return v


def _bucket(k: int) -> int:
    return next(i for i, (lo, hi) in enumerate(KEY_BUCKETS) if lo <= k <= hi)


def _bin_range(edges: tuple, b: int) -> tuple:
    """Whole-ms values covered by a bin: (first, last); None for an open end."""
    return (None if b == 0 else edges[b - 1], None if b == len(edges) else edges[b] - 1)


def _share_in(h: dict, edges: tuple, lo: float, hi: float) -> float:
    inside = 0
    for b, c in h.items():
        first, last = _bin_range(edges, b)
        a = first if first is not None else -math.inf
        z = last if last is not None else math.inf
        if lo <= a and (z < hi or z == hi == math.inf):
            inside += c
        elif not (z < lo or a >= hi):
            raise ValueError("a hold bin straddles a band edge")
    return inside / sum(h.values())


def _fits(spans: list, v: float) -> bool:
    for s in spans:
        lo = -math.inf if s["range"][0] is None else s["range"][0]
        hi = math.inf if s["range"][1] is None else s["range"][1]
        if lo <= v <= hi:
            return True
    return False


def _misfit(d: dict, prof: dict, band: tuple) -> str:
    holds = sum(d["hold"].values())
    pauses = sum(d["pause"].values())
    for name in STATS:
        if name == "band_share":
            if not holds:
                continue
            v = _share_in(d["hold"], HOLD_EDGES, *band)
        elif name == "rollover_share":
            if pauses < MIN_PAUSES_FOR_SPREAD:
                continue
            v = (d["pause"].get(0, 0) + d["pause"].get(1, 0)) / pauses
        else:
            v = d[name]
            if v is None:
                continue
        if not _fits(prof[name], v):
            return name
    return ""


def load_card(path: Path = HERE / "fingerprint_card.json", which: str = "deploy") -> dict:
    card = json.loads(path.read_text())[which]
    extra = set(card.get("features", [])) - {"fast_iki_mh"}
    if extra:
        raise SystemExit(f"KF1 does not carry the signals {sorted(extra)}: a new expression version is needed")
    return card


def classify(expr: str, card: dict, prior: dict | None = None) -> tuple:
    """(confidences per class, answer, failed check) for a whole field, from the expression alone."""
    d = decode(expr)
    classes = card["classes"]
    if not d["hold"]:
        return {c: None for c in classes}, NONE, "no released keys"
    prior = prior or card["prior"]["default"]

    # How many keys fell in each bin of each table; the points are then one matrix product per table.
    counts = {
        "hold": _count_vector(d["hold"], len(HOLD_EDGES) + 1),
        "pause": _count_vector(d["pause"], len(PAUSE_EDGES) + 1),
        "shift": _count_vector({0: d["n"] - sum(d["shift"].values()), **d["shift"]}, 10),
        "fast_iki_mh": np.array([d["intervals"] - d["fast"], d["fast"]], dtype=float),
        "end": np.array([1.0, 0.0] if d["end"] else [0.0, 1.0]),
    }
    scores = np.zeros(len(classes))
    for table, count in counts.items():
        if table not in card["log_probabilities"][classes[0]]:
            continue
        points = np.array([card["log_probabilities"][c][table] for c in classes])  # classes x bins
        scores += points @ count

    temp = list(card["temperature_by_keys_so_far"].values())[_bucket(d["n"])]
    p = softmax(scores / temp + np.log([prior[c] for c in classes]))
    tell = bool(d["end"]) or d["shift"].get(TELL_SHIFT_BIN, 0) > 0
    g = classes.index("GrokBot")
    if tell:  # GrokBot's tell decides; the others share the rest in proportion
        conf = card["grokbot_tell_confidence"]
        rest = p.sum() - p[g]
        p = p / rest * (1 - conf) if rest else np.full(len(p), (1 - conf) / (len(p) - 1))
        p[g] = conf
    top = classes[int(np.argmax(p))]  # ties go to the first class, as in the card
    why = ""
    if not (top == "GrokBot" and tell):
        if top == "Human":
            band = (card["human_band"][0], math.inf if card["human_band"][1] is None else card["human_band"][1])
            prof = list(card["human_profile_by_keys_so_far"].values())[_bucket(d["n"])]
        else:
            v1 = card["four_agent_card"]
            order, cuts = v1["hold_order"], v1["hold_cuts_ms"]
            i = order.index(top)
            band = (cuts[i - 1] if i > 0 else -math.inf, cuts[i] if i < len(cuts) else math.inf)
            prof = v1["profiles"][top]
        why = _misfit(d, prof, band)
    if not why and top in card["four_agent_card"]["tell_required_by_end_of_field"] and not tell:
        why = "no tell"
    return dict(zip(classes, p.tolist())), NONE if why else top, why


# ----------------------------------------------------------------------------- JS parity

def _labelled_expressions(files: list) -> list:
    """One "<typist>/<run>/<field><TAB><expression or ->" line per field, the format KF1-Collector.js prints."""
    lines = []
    for path in files:
        for fid, f in json.loads(path.read_text())["fields"].items():
            expr = encode(f["keystrokes"])
            lines.append(f"{path.parent.name}/{path.stem}/{fid}\t{expr if expr else '-'}")
    return lines


def parity(files: list) -> int:
    """Encode every field with this file and with KF1-Collector.js and count identical lines."""
    node = shutil.which("node")
    if not node:
        raise SystemExit("node not found: the JS encoder cannot be run")
    py = _labelled_expressions(files)
    js = subprocess.run([node, str(HERE / "KF1-Collector.js"), *map(str, files)], capture_output=True, text=True,
                        check=True).stdout.rstrip("\n").split("\n")
    same = sum(a == b for a, b in zip(py, js))
    print(f"{same} of {len(py)} fields identical ({len(js)} lines from JS)")
    for a, b in [(a, b) for a, b in zip(py, js) if a != b][:20]:
        print(f"  python: {a}\n  js:     {b}")
    return 0 if same == len(py) == len(js) else 1


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("encode", help="print every field's expression and verdict for Run JSON files")
    e.add_argument("files", nargs="+", type=Path)
    c = sub.add_parser("classify", help="classify expressions")
    c.add_argument("exprs", nargs="+")
    v = sub.add_parser("parity", help="check that KF1-Collector.js writes the same expressions (needs node)")
    v.add_argument("files", nargs="+", type=Path)
    for p in (e, c):
        p.add_argument("--card", type=Path, default=HERE / "fingerprint_card.json")
    args = ap.parse_args()
    if args.cmd == "parity":
        sys.exit(parity(args.files))
    card = load_card(args.card)

    def show(label, expr):
        if expr is None:
            print(f"{label}\t-\tno keystrokes")
            return
        conf, answer, why = classify(expr, card)
        confs = " ".join(f"{k[:10]} {v:.2f}" for k, v in conf.items()) if conf["Dot"] is not None else ""
        print(f"{label}\t{expr}\t{signature(expr)}\t{answer}{f' ({why})' if why else ''}\t{confs}")
    if args.cmd == "encode":
        for path in args.files:
            for fid, f in json.loads(path.read_text())["fields"].items():
                show(f"{path.stem}/{fid}", encode(f["keystrokes"]))
    else:
        for expr in args.exprs:
            show("", expr)


if __name__ == "__main__":
    main()
