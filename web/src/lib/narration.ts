import hljs from 'highlight.js/lib/common'

export type NarrationSummary = {
  id: string; session_id: string; number: number; title: string; created_at: string
  step_count: number
}
export type NarrationPart = { say: string; start: number; end: number }
export type NarrationStep = {
  id: string; say: string; markdown: string | null; parts: NarrationPart[] | null; chapter: string | null; side: 'new' | 'old' | null; file_id: number | null
  start: number | null; end: number | null; audio: 'pending' | 'ready' | 'failed'; duration: number | null
  position: number; rev: number; exclude_from_video: boolean
}
export type DiffRow = { op: ' ' | '+' | '-'; old: number | null; new: number | null }
export type NarrationFile = {
  id: number; path: string; display: string; rows: DiffRow[]; old_lines: string[] | null; new_lines: string[] | null
}
export type NarrationDetail = {
  id: string; session_id: string; number: number; title: string; created_at: string
  rev: number; ids: string[]; steps: NarrationStep[]; files: Pick<NarrationFile, 'id' | 'path' | 'display'>[]; compare: boolean
}

/** Adds a reply holding only changed steps to what is already loaded, and drops removed ones.
 * Replies may arrive out of order: the newest one says which steps exist. */
export function mergeDetail(old: NarrationDetail | null, next: NarrationDetail): NarrationDetail {
  if (!old) return next
  const steps = new Map(old.steps.map((s) => [s.id, s]))
  for (const s of next.steps) if (s.rev >= (steps.get(s.id)?.rev ?? -1)) steps.set(s.id, s)
  const newest = next.rev >= old.rev ? next : old
  const exists = new Set(newest.ids)
  return { ...newest, steps: [...steps.values()].filter((s) => exists.has(s.id)).sort((a, b) => a.position - b.position) }
}

/** Where the reader is after steps were removed: on the same step, or on the one that took its place. */
export function placeAfterRemoval(old: { id: string }[], next: { id: string }[], index: number) {
  const same = next.findIndex((s) => s.id === old[index]?.id)
  if (same >= 0) return same
  const exists = new Set(next.map((s) => s.id))
  const before = old.slice(0, index).filter((s) => exists.has(s.id)).length
  return Math.max(0, Math.min(next.length - 1, before))
}

/** A whole render's markdown without its leading "# title" line, which the page shows as its heading. */
export const bodyOf = (markdown: string) => markdown.replace(/^# [^\n]*\n+/, '')

export const audioUrl = (nid: string, stepId: string) =>
  `/api/narrations/${encodeURIComponent(nid)}/steps/${encodeURIComponent(stepId)}/audio`

/** A step without its own chapter continues the chapter before it. */
export function chapters(steps: NarrationStep[]): (string | null)[] {
  let current: string | null = null
  return steps.map((s) => (s.chapter !== null ? (current = s.chapter) : current))
}

/** Consecutive points under one chapter name, for the point list. */
export function chapterGroups(steps: NarrationStep[]) {
  const names = chapters(steps)
  const groups: { name: string | null; first: number; items: number[] }[] = []
  steps.forEach((_, i) => {
    const last = groups[groups.length - 1]
    if (last && last.name === names[i]) last.items.push(i)
    else groups.push({ name: names[i], first: i, items: [i] })
  })
  return groups
}

export const shortLabel = (say: string, max = 60) => {
  const text = say.trim()
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text
}

export const formatTime = (seconds: number) => {
  const total = Math.round(seconds)
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

export const escapeHtml = (text: string) =>
  text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

const LANGUAGES: Record<string, string> = {
  py: 'python', ts: 'typescript', tsx: 'typescript', js: 'javascript', jsx: 'javascript', mjs: 'javascript',
  json: 'json', md: 'markdown', sh: 'bash', css: 'css', html: 'xml', xml: 'xml', yml: 'yaml', yaml: 'yaml',
  rs: 'rust', go: 'go', java: 'java', sql: 'sql', c: 'c', h: 'c', cpp: 'cpp', rb: 'ruby', toml: 'ini', ini: 'ini',
}

export const languageOf = (path: string) => {
  const ext = path.split('.').pop()?.toLowerCase() ?? ''
  const name = LANGUAGES[ext]
  return name && hljs.getLanguage(name) ? name : null
}

/**
 * Splits highlight.js HTML into lines. Spans open at a newline are closed there and reopened on the
 * next line, so multi-line strings and comments stay valid. Only hljs output goes in here.
 */
export function splitHighlighted(html: string): string[] {
  const out: string[] = []
  const open: string[] = []
  let current = ''
  for (const token of html.match(/<[^>]+>|[^<]+/g) ?? []) {
    if (token.startsWith('<')) {
      if (token.startsWith('</')) open.pop()
      else open.push(token)
      current += token
      continue
    }
    token.split('\n').forEach((part, i) => {
      if (i > 0) {
        out.push(current + '</span>'.repeat(open.length))
        current = open.join('')
      }
      current += part
    })
  }
  out.push(current + '</span>'.repeat(open.length))
  return out
}

/** One HTML string per line, highlighted as a whole file. Unknown languages get escaped text. */
export function highlightLines(text: string, language: string | null): string[] {
  if (!language) return text.split('\n').map(escapeHtml)
  return splitHighlighted(hljs.highlight(text, { language, ignoreIllegals: true }).value)
}

/**
 * Which rows of a file a step points at. "new" ranges use new numbers and also take in removed rows
 * sitting inside or next to the range; "old" ranges use old numbers.
 */
export function highlightedRows(rows: DiffRow[], side: 'new' | 'old' | null, start: number, end: number) {
  const hit = (row: DiffRow) => {
    const n = side === 'old' ? row.old : row.new
    return n !== null && n >= start && n <= end
  }
  let first = rows.findIndex(hit)
  if (first < 0) return { first: -1, last: -1 }
  let last = rows.length - 1 - [...rows].reverse().findIndex(hit)
  if (side !== 'old') {
    while (first > 0 && rows[first - 1].op === '-') first--
    while (last < rows.length - 1 && rows[last + 1].op === '-') last++
  }
  return { first, last }
}
