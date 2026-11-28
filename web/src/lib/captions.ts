// Which caption word is being spoken. The voice model gives no word timings, so they are estimated:
// the pauses found in the audio pin down the punctuation, and words in between are spread by length.
// No imports: tests/test_narration.py runs this file directly with node.

export type Pause = [start: number, end: number] // seconds
export type Word = { text: string; sentence: number }
export type Span = { start: number; end: number }

export function splitWords(say: string): Word[] {
  let sentence = 0
  return say.trim().split(/\s+/).map((text) => {
    const word = { text, sentence }
    if (/[.!?]["')\]]*$/.test(text)) sentence++
    return word
  })
}

/** Roughly how long a word takes to say: digits are read as whole words. */
const weight = (text: string) => {
  const letters = text.replace(/[^\p{L}\p{N}]/gu, '').length
  return Math.max(2, letters + 3 * (text.match(/\p{N}/gu)?.length ?? 0)) + 1
}
const stops = (text: string) => (/[.!?]["')\]]*$/.test(text) ? 2 : /[,;:]["')\]]*$/.test(text) ? 1 : 0)

export function wordSpans(words: Word[], duration: number, pauses: Pause[]): Span[] {
  // silence before the first word and after the last is not speech
  let from = 0
  let to = duration
  for (const [a, b] of pauses) {
    if (a <= 0.05) from = Math.max(from, b)
    if (b >= duration - 0.05) to = Math.min(to, a)
  }
  if (to - from < 0.2) [from, to] = [0, duration]
  const inner = pauses.filter(([a, b]) => a > from && b < to)

  const weights = words.map((w) => weight(w.text))
  const before: number[] = [0]
  for (const w of weights) before.push(before[before.length - 1] + w)
  const marks = words.map((w, i) => ({ i, kind: stops(w.text) })).filter((m) => m.kind && m.i < words.length - 1)

  // match punctuation to pauses, in order, with the least total mismatch; either side may stay unmatched
  const expected = marks.map((m) => from + (before[m.i + 1] / before[words.length]) * (to - from))
  const skip = (kind: number) => (kind === 2 ? 2 : 0.8)
  const cost = Array.from({ length: marks.length + 1 }, () => new Array<number>(inner.length + 1).fill(0))
  for (let m = 1; m <= marks.length; m++) cost[m][0] = cost[m - 1][0] + skip(marks[m - 1].kind)
  const match = (m: number, p: number) => {
    const off = Math.abs(inner[p - 1][0] - expected[m - 1])
    return off > 3 ? Infinity : cost[m - 1][p - 1] + off
  }
  for (let m = 1; m <= marks.length; m++)
    for (let p = 1; p <= inner.length; p++)
      cost[m][p] = Math.min(cost[m][p - 1], cost[m - 1][p] + skip(marks[m - 1].kind), match(m, p))
  const anchors: { i: number; pause: Pause }[] = []
  for (let m = marks.length, p = inner.length; m > 0 && p > 0; ) {
    if (cost[m][p] === match(m, p)) anchors.unshift({ i: marks[--m].i, pause: inner[--p] })
    else if (cost[m][p] === cost[m][p - 1]) p--
    else m--
  }

  const spans: Span[] = []
  let first = 0
  let start = from
  for (const anchor of [...anchors, { i: words.length - 1, pause: [to, to] as Pause }]) {
    const total = before[anchor.i + 1] - before[first]
    const length = Math.max(0, anchor.pause[0] - start)
    for (let i = first; i <= anchor.i; i++) {
      const at = start + ((before[i] - before[first]) / total) * length
      spans.push({ start: at, end: at + (weights[i] / total) * length })
    }
    first = anchor.i + 1
    start = anchor.pause[1]
  }
  return spans
}

/** Where each part begins, as a word index into the joined text (the parts joined by spaces). */
export function partStarts(says: string[]) {
  let next = 0
  return says.map((say) => {
    const first = next
    next += splitWords(say).length
    return first
  })
}

/** The part that holds this word; the first one before anything is spoken. */
export function partOf(starts: number[], word: number) {
  let part = 0
  while (part + 1 < starts.length && starts[part + 1] <= word) part++
  return part
}

/** The word being said at `time`; during a pause the last one stays lit. -1 before the first. */
export function wordAt(spans: Span[], time: number) {
  let index = -1
  while (index + 1 < spans.length && spans[index + 1].start <= time) index++
  return index
}
