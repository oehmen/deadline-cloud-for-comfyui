// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// The values the Int Values, Float Values and Text Values nodes produce, and the preview line each
// node shows. They follow src/deadline/comfyui_submitter/values.py, which the nodes run, so the
// preview says what a run makes. This module imports nothing, so it runs in Node for the tests.

export const RANGE = "Range";
export const LIST = "List";
// The whole numbers Int Values takes: 64-bit seeds, as KSampler's seed takes them, and negative
// 64-bit numbers.
export const MIN_INT = -(2n ** 63n);
export const MAX_INT = 2n ** 64n - 1n;
// The most values or combinations one node makes, as values.py's MAX_VALUES.
export const MAX_VALUES = 10_000;
// Combine Values' inputs and outputs, a to p.
export const COMBINE_NAMES = "abcdefghijklmnop".split("");
// A preview shows every value up to this many, and otherwise the first few and the last.
const SHOWN_VALUES = 7;

const INT = /^[+-]?[0-9]+$/;
const FLOAT = /^[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$/;
const LINE_BREAK = /\r\n|\r|\n/;
const BLANK = /^[ \t]*$/;

// What a node says is wrong, as values.py says it. They fit a node's width.
const NO_VALUES = "Type at least one value";
const TOO_MANY_VALUES = `More than ${MAX_VALUES.toLocaleString("en-US")} values`;
export const TOO_MANY_COMBINATIONS = `More than ${MAX_VALUES.toLocaleString("en-US")} combinations`;
// Widget values the widgets themselves don't allow, from API or hand-edited workflows.
const BAD_SETTINGS = "Check the node's settings";

function invalid(text: string): Error {
  return new Error(`'${text}' isn't a valid value`);
}

// Strips spaces and tabs only, as values.py does with strip(" \t").
function trimBlanks(text: string): string {
  return text.replace(/^[ \t]+|[ \t]+$/g, "");
}

// The comma-separated items of a list. Empty ones, as in 1,,2, are skipped.
function listItems(text: unknown): string[] {
  if (typeof text !== "string") {
    throw new Error(BAD_SETTINGS);
  }
  const items = text
    .split(",")
    .map(trimBlanks)
    .filter((item) => item);
  if (!items.length) {
    throw new Error(NO_VALUES);
  }
  return items;
}

function checkCount(count: bigint | number) {
  if (BigInt(count) > BigInt(MAX_VALUES)) {
    throw new Error(TOO_MANY_VALUES);
  }
}

// Refuses a value that's in the list twice, as file names show it, such as 5 and 5.0.
function checkRepeats(shown: string[]) {
  const seen = new Set<string>();
  for (const text of shown) {
    if (seen.has(text)) {
      throw new Error(`'${text}' is repeated`);
    }
    seen.add(text);
  }
}

function abs(value: bigint): bigint {
  return value < 0n ? -value : value;
}

// The whole numbers of an Int Values node, or an Error with what's wrong.
export function intValues(mode: unknown, start: unknown, end: unknown, step: unknown, values: unknown): bigint[] {
  let numbers: bigint[];
  if (mode === LIST) {
    numbers = listItems(values).map((item) => {
      if (!INT.test(item) || BigInt(item) < MIN_INT || BigInt(item) > MAX_INT) {
        throw invalid(item);
      }
      return BigInt(item);
    });
    checkCount(numbers.length);
  } else if (mode === RANGE) {
    const parts = [start, end, step];
    // From 1e21 up, the prompt's JSON writes a number with an exponent, which values.py reads as
    // a float.
    const whole = (value: unknown) => typeof value === "number" && Number.isInteger(value) && Math.abs(value) < 1e21;
    if (!parts.every(whole) || (step as number) < 1) {
      throw new Error(BAD_SETTINGS);
    }
    // As the prompt's JSON writes them, which values.py reads: a number over 2**53 is the nearest
    // float, and JSON writes its shortest digits, so 2**63 is 9223372036854776000.
    const [first, last, size] = parts.map((value) => BigInt(String(value)));
    const count = abs(last - first) / size + 1n;
    checkCount(count);
    const direction = last >= first ? 1n : -1n;
    numbers = Array.from({ length: Number(count) }, (_, index) => first + direction * size * BigInt(index));
    for (const number of numbers) {
      if (number < MIN_INT || number > MAX_INT) {
        throw invalid(String(number));
      }
    }
  } else {
    throw new Error(BAD_SETTINGS);
  }
  checkRepeats(numbers.map(String));
  return numbers;
}

// A float as an exact decimal: mantissa × 10^exponent, from the shortest text that reads back as
// the same float, as values.py reads it with repr().
interface Decimal {
  mantissa: bigint;
  exponent: number;
}

function toDecimal(value: unknown): Decimal {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(BAD_SETTINGS);
  }
  const [digits, power] = value.toExponential().split("e");
  const [whole, fraction = ""] = digits.split(".");
  return { mantissa: BigInt(whole + fraction), exponent: Number(power) - fraction.length };
}

function scaled(value: Decimal, exponent: number): bigint {
  return value.mantissa * 10n ** BigInt(value.exponent - exponent);
}

// The float nearest an exact decimal, as Python's int / int division gives it.
function toFloat(mantissa: bigint, exponent: number): number {
  return Number(`${mantissa}e${exponent}`);
}

// The numbers of a Float Values node, or an Error with what's wrong. A range is worked out in
// decimal, so 5.0 to 8.0 in steps of 0.5 is exactly 7 values.
export function floatValues(mode: unknown, start: unknown, end: unknown, step: unknown, values: unknown): number[] {
  let numbers: number[];
  if (mode === LIST) {
    numbers = listItems(values).map((item) => {
      const number = FLOAT.test(item) ? Number(item) : NaN;
      if (!Number.isFinite(number)) {
        throw invalid(item);
      }
      return number;
    });
    checkCount(numbers.length);
  } else if (mode === RANGE) {
    const decimals = [start, end, step].map(toDecimal);
    const exponent = Math.min(...decimals.map((decimal) => decimal.exponent));
    const [first, last, size] = decimals.map((decimal) => scaled(decimal, exponent));
    if (size <= 0n) {
      throw new Error(BAD_SETTINGS);
    }
    const count = abs(last - first) / size + 1n;
    checkCount(count);
    const direction = last >= first ? 1n : -1n;
    numbers = Array.from({ length: Number(count) }, (_, index) => toFloat(first + direction * size * BigInt(index), exponent));
  } else {
    throw new Error(BAD_SETTINGS);
  }
  // -0.0 reads the same as 0.0.
  numbers = numbers.map((number) => number + 0);
  checkRepeats(numbers.map(formatFloat));
  return numbers;
}

// The lines of a Text Values node, one value each. Blank lines are skipped.
export function textValues(values: unknown): string[] {
  if (typeof values !== "string") {
    throw new Error(BAD_SETTINGS);
  }
  const lines = values.split(LINE_BREAK).filter((line) => !BLANK.test(line));
  if (!lines.length) {
    throw new Error(NO_VALUES);
  }
  checkCount(lines.length);
  return lines;
}

// A float as file names and Deadline Cloud monitor show it, as Python's repr() writes it, always
// with a decimal point: 5.0, 6.5, 0.0001, 1.0e-05, 1.0e+16.
export function formatFloat(value: number): string {
  if (!Number.isFinite(value)) {
    return String(value);
  }
  const number = value + 0;
  const sign = number < 0 ? "-" : "";
  const [digits, power] = Math.abs(number).toExponential().split("e");
  const significant = digits.replace(".", "");
  const exponent = Number(power);
  let mantissa: string;
  if (exponent < -4 || exponent >= 16) {
    mantissa = significant.length > 1 ? `${significant[0]}.${significant.slice(1)}` : `${significant}.0`;
    const shown = String(Math.abs(exponent)).padStart(2, "0");
    return `${sign}${mantissa}e${exponent < 0 ? "-" : "+"}${shown}`;
  }
  const point = exponent + 1;
  if (point <= 0) {
    mantissa = `0.${"0".repeat(-point)}${significant}`;
  } else if (point >= significant.length) {
    mantissa = `${significant}${"0".repeat(point - significant.length)}.0`;
  } else {
    mantissa = `${significant.slice(0, point)}.${significant.slice(point)}`;
  }
  return sign + mantissa;
}

function plural(count: number | bigint, noun: string): string {
  const shown = typeof count === "bigint" ? count.toLocaleString("en-US") : count.toLocaleString("en-US");
  return `${shown} ${noun}${count === 1 || count === 1n ? "" : "s"}`;
}

// "4 values: 1, 2, 3, 4", shortened to the first few and the last for long lists.
export function listPreview(shown: string[]): string {
  const values =
    shown.length <= SHOWN_VALUES
      ? shown.join(", ")
      : `${shown.slice(0, 3).join(", ")}, …, ${shown[shown.length - 1]}`;
  return `${plural(shown.length, "value")}: ${values}`;
}

// What a value node's preview line says, and how many values it makes, or null when its widgets
// don't make any: then the line says what's wrong.
export interface ValuePreview {
  count: number | null;
  text: string;
}

export function valuePreview(classType: string, widgets: Record<string, unknown>): ValuePreview {
  const { mode, start, end, step, values } = widgets;
  try {
    if (classType === "DeadlineTextValues") {
      // Its lines by number, as file names show them.
      const count = textValues(values).length;
      return { count, text: count === 1 ? "1 value: line 1" : `${plural(count, "value")}: lines 1–${count}` };
    }
    const shown =
      classType === "DeadlineIntValues"
        ? intValues(mode, start, end, step, values).map(String)
        : floatValues(mode, start, end, step, values).map(formatFloat);
    return { count: shown.length, text: listPreview(shown) };
  } catch (error) {
    return { count: null, text: error instanceof Error ? error.message : String(error) };
  }
}

// What a Combine Values node's preview line says, from the number of values of each connected
// list, or null for a list whose number isn't known until it runs.
export function combinePreview(counts: (number | null)[]): string {
  if (!counts.length) {
    return "Connect two or more lists";
  }
  const shown = counts.map((count) => (count === null ? "?" : count.toLocaleString("en-US")));
  if (counts.some((count) => count === null)) {
    return `${shown.join(" × ")} combinations`;
  }
  const total = counts.reduce((product, count) => product! * count!, 1)!;
  // The node makes at most MAX_VALUES, as values.py's combinations does.
  if (total > MAX_VALUES) {
    return TOO_MANY_COMBINATIONS;
  }
  if (counts.length === 1) {
    return plural(total, "combination");
  }
  return `${shown.join(" × ")} = ${plural(total, "combination")}`;
}
