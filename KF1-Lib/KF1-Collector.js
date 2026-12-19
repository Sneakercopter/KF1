/*
 * KF1 keystroke fingerprint: browser-side encoder
 * ===============================================
 *
 * Turns the keystrokes typed into ONE text box into a short fingerprint string, e.g.
 *
 *     KF1|5|7:2,8:3|1:2,2:1,7:1|6:1|1/4|0|-0.5;16.5;7.20;43;30
 *
 * The input is the per-field `keystrokes` array from the Run JSON files (see README.md). Each entry looks like
 * { t, holdMs, kind, repeat, ... }:
 *   t       keydown time in whole ms
 *   holdMs  how long the key was held, in whole ms (null if we never saw it come up)
 *   kind    "char", "modifier", "other", "backspace", ...
 *   repeat  true for auto-repeat keydowns, which we ignore
 *
 * The string never contains what was typed or which key was pressed, only timings sorted into ranges.
 * README.md describes every section. The Python version (KF1-Validator.py) must produce exactly the
 * same string: `python3 KF1-Lib/KF1-Validator.py parity Results/Datasets/Dot/*.json` checks this.
 *
 * Dependencies: lodash and simple-statistics (`npm install` in KF1-Lib/; see package.json).
 * In the browser they need to be bundled with your keystroke recorder.
 *
 * Usage from the command line (used for that check):
 *     node KF1-Lib/KF1-Collector.js Results/Datasets/Dot/Run10.json Results/Datasets/Human/Run3.json ...
 * prints one line per field: "<agent>/<run>/<field><TAB><fingerprint or ->".
 */
"use strict";

const { countBy, maxBy, minBy, sortBy, sortedLastIndex } = require("lodash");
const { median, standardDeviation } = require("simple-statistics");

// ---------------------------------------------------------------------------------------------------
// Settings. These are part of the KF1 format: changing any of them means a new version (KF2).
// Each list holds bin edges: a value goes in the first bin whose edge is above it.
// ---------------------------------------------------------------------------------------------------

const KF1 = {
  version: "KF1",

  // How long a key is held, in ms. Bins: 0 | 1 | 2 | 3-5 | 6-15 | 16-30 | 31-41 | 42-60 | 61-90 | 91-145 | 146+
  holdEdges: [1, 2, 3, 6, 16, 31, 42, 61, 91, 146],

  // Release of one character key to the press of the next, in ms (negative = keys overlapped).
  // Bins: below -40 | -40..-1 | 0-4 | 5-16 | 17-30 | 31-46 | 47-65 | 66-100 | 101-150 | 151-300 | 301+
  pauseEdges: [-40, 0, 5, 17, 31, 47, 66, 101, 151, 301],

  // Shift (any modifier) pressed directly before a character key:
  //   lead = Shift down -> letter down. Bins: 0-2 | 3-70 | 71+
  //   tail = letter up -> Shift up.     Bins: below 0 (Shift let go first) | 0-3 | 4+
  shiftLeadEdges: [3, 71],
  shiftTailEdges: [0, 4],

  // Two character keys pressed this close together (ms, inclusive) count as a "fast interval".
  fastIntervalMin: 21,
  fastIntervalMax: 35,

  // A field that ends with a non-character key released this quickly (ms) is an "instant ending".
  instantEndingMaxHold: 2,

  // The pause spread and the hold standard deviation are only written once there are enough values.
  minPausesForSpread: 3,
  minHoldsForSd: 4,
};

// ---------------------------------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------------------------------

function wasReleased(key) {
  return key.holdMs !== null && key.holdMs !== undefined;
}

function releaseTime(key) {
  return key.t + key.holdMs;
}

// The bin a value falls in: the index of the first edge greater than the value
// (lodash's sortedLastIndex, the same as Python's bisect_right).
function binFor(edges, value) {
  return sortedLastIndex(edges, value);
}

// Counts per bin, written as "bin:count,bin:count" in ascending bin order, or "-" if there are none.
function writeHistogram(bins) {
  const counts = countBy(bins);
  const sortedBins = sortBy(Object.keys(counts).map(Number));
  if (sortedBins.length === 0) {
    return "-";
  }
  return sortedBins.map((bin) => `${bin}:${counts[bin]}`).join(",");
}

// Whole numbers are written without a decimal point (54, not 54.0). Medians can end in .5 and
// spreads in .25; JavaScript writes those exactly, the same way Python does.
function writeNumber(value) {
  return String(value);
}

// Population standard deviation of the hold times, with exactly two decimals ("7.20").
function writeHoldSd(holds) {
  return standardDeviation(holds).toFixed(2);
}

// ---------------------------------------------------------------------------------------------------
// The encoder
// ---------------------------------------------------------------------------------------------------

/**
 * The KF1 fingerprint of one text box, or null if nothing was typed into it.
 * @param {Array<{t:number, holdMs:number|null, kind:string, repeat:boolean}>} keystrokes
 * @returns {string|null}
 */
function encodeKF1(keystrokes) {
  // Auto-repeat keydowns are the keyboard's doing, not the typist's.
  const presses = keystrokes.filter((key) => !key.repeat);
  if (presses.length === 0) {
    return null;
  }
  for (const key of presses) {
    if (wasReleased(key) && !Number.isInteger(key.holdMs)) {
      throw new Error("KF1 expects whole-millisecond holds");
    }
  }
  const characterKeys = presses.filter((key) => key.kind === "char");

  // H: how long each character key was held (keys we never saw released are left out).
  const holds = characterKeys.filter(wasReleased).map((key) => key.holdMs);

  // P: the pause from each character key's release to the next one's press.
  // I: how many of the press-to-press gaps were "fast".
  const pauses = [];
  let fastIntervals = 0;
  for (let i = 1; i < characterKeys.length; i++) {
    const previous = characterKeys[i - 1];
    const current = characterKeys[i];
    const gap = current.t - previous.t;
    if (gap >= KF1.fastIntervalMin && gap <= KF1.fastIntervalMax) {
      fastIntervals++;
    }
    if (wasReleased(previous)) {
      pauses.push(current.t - releaseTime(previous));
    }
  }
  const intervals = Math.max(characterKeys.length - 1, 0);

  // S: every modifier pressed directly before a character key, with both released.
  const shiftWraps = [];
  for (let i = 1; i < presses.length; i++) {
    const modifier = presses[i - 1];
    const letter = presses[i];
    if (modifier.kind === "modifier" && letter.kind === "char" && wasReleased(modifier) && wasReleased(letter)) {
      shiftWraps.push({
        lead: letter.t - modifier.t,
        tail: releaseTime(modifier) - releaseTime(letter),
      });
    }
  }

  // E: did the field end with a non-character key released almost instantly?
  const lastKey = presses[presses.length - 1];
  const instantEnding = lastKey.kind === "other" && wasReleased(lastKey) && lastKey.holdMs <= KF1.instantEndingMaxHold;

  // R: the five profile values, "-" when there is not enough to compute one.
  let pauseMedian = "-";
  let pauseSpread = "-";
  if (pauses.length > 0) {
    const middle = median(pauses);
    pauseMedian = writeNumber(middle);
    if (pauses.length >= KF1.minPausesForSpread) {
      pauseSpread = writeNumber(median(pauses.map((pause) => Math.abs(pause - middle))));
    }
  }
  const holdSd = holds.length >= KF1.minHoldsForSd ? writeHoldSd(holds) : "-";
  let longestShiftLead = "-";
  let shortestShiftTail = "-";
  if (shiftWraps.length > 0) {
    longestShiftLead = writeNumber(maxBy(shiftWraps, "lead").lead);
    shortestShiftTail = writeNumber(minBy(shiftWraps, "tail").tail);
  }

  const holdBins = holds.map((hold) => binFor(KF1.holdEdges, hold));
  const pauseBins = pauses.map((pause) => binFor(KF1.pauseEdges, pause));
  const shiftBins = shiftWraps.map(
    (wrap) => 1 + 3 * binFor(KF1.shiftLeadEdges, wrap.lead) + binFor(KF1.shiftTailEdges, wrap.tail)
  );

  return [
    KF1.version,
    String(characterKeys.length), // n
    writeHistogram(holdBins), // H
    writeHistogram(pauseBins), // P
    writeHistogram(shiftBins), // S
    `${fastIntervals}/${intervals}`, // I
    instantEnding ? "1" : "0", // E
    [pauseMedian, pauseSpread, holdSd, longestShiftLead, shortestShiftTail].join(";"), // R
  ].join("|");
}

// ---------------------------------------------------------------------------------------------------
// Exports and command line
// ---------------------------------------------------------------------------------------------------

if (typeof module !== "undefined") {
  module.exports = { encodeKF1, KF1 };
}

// node KF1-Collector.js <Run.json> ... prints every field's fingerprint (for the parity check).
function printFingerprintsOfFiles(files) {
  const fs = require("fs");
  const path = require("path");
  const lines = [];
  for (const file of files) {
    const agent = path.basename(path.dirname(file));
    const run = path.basename(file, ".json");
    const fields = JSON.parse(fs.readFileSync(file, "utf8")).fields;
    for (const [fieldId, field] of Object.entries(fields)) {
      const fingerprint = encodeKF1(field.keystrokes);
      lines.push(`${agent}/${run}/${fieldId}\t${fingerprint === null ? "-" : fingerprint}`);
    }
  }
  process.stdout.write(lines.join("\n") + "\n");
}

if (typeof require !== "undefined" && require.main === module) {
  printFingerprintsOfFiles(process.argv.slice(2));
}
