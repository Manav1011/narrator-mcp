import { toast } from 'sonner'

export const pad = (n: number) => String(n).padStart(3, '0')
export const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })

export function day(iso: string) {
  const d = new Date(iso)
  const today = new Date()
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1)
  if (d.toDateString() === today.toDateString()) return 'Today'
  if (d.toDateString() === yesterday.toDateString()) return 'Yesterday'
  return d.toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' })
}

/** Groups an already sorted list by calendar day. */
export function byDay<T>(items: T[], date: (item: T) => string): [string, T[]][] {
  const groups = new Map<string, T[]>()
  for (const item of items) {
    const key = day(date(item))
    groups.set(key, [...(groups.get(key) ?? []), item])
  }
  return [...groups]
}

/** Over plain http on a network address there is no navigator.clipboard, so the older copy event is used. */
function copyByEvent(text: string) {
  let filled = false
  const fill = (e: ClipboardEvent) => {
    e.clipboardData?.setData('text/plain', text)
    e.preventDefault()
    filled = true
  }
  document.addEventListener('copy', fill)
  const ran = document.execCommand('copy')
  document.removeEventListener('copy', fill)
  return ran && filled
}

export async function copy(text: string, what: string, shown?: string) {
  const done = () => toast.success(`${what} copied`, shown ? { description: shown, duration: 6000 } : { duration: 1500 })
  try {
    await navigator.clipboard.writeText(text)
    done()
  } catch {
    if (copyByEvent(text)) done()
    // the text is shown, so it can still be selected and copied by hand
    else toast.error(`Could not copy ${what.toLowerCase()}`, { description: text, duration: 15000 })
  }
}

/** The link that opens only this render or narration, with an address other devices can reach. */
export async function copyShareLink(id: string) {
  const res = await fetch('/api/share-origin').catch(() => null)
  const origin: string | null = res?.ok ? (await res.json()).origin : null
  const link = `${origin ?? location.origin}/view/${encodeURIComponent(id)}`
  await copy(link, 'Share link', link)
}

/** One markdown card of a narration, as a PDF or markdown file, the same way a render is downloaded. */
export async function downloadCard(narrationId: string, stepId: string, kind: 'pdf' | 'markdown', mode: 'light' | 'dark') {
  const base = `/api/narrations/${encodeURIComponent(narrationId)}/steps/${encodeURIComponent(stepId)}`
  await saveFrom(kind === 'pdf' ? `${base}/pdf?theme=${mode}` : `${base}/markdown`, `${narrationId}.${kind === 'pdf' ? 'pdf' : 'md'}`)
}

/** A whole render or narration as one PDF or markdown file: every point in order. */
export async function downloadRender(narrationId: string, kind: 'pdf' | 'markdown', mode: 'light' | 'dark') {
  const base = `/api/narrations/${encodeURIComponent(narrationId)}`
  await saveFrom(kind === 'pdf' ? `${base}/pdf?theme=${mode}` : `${base}/markdown`, `${narrationId}.${kind === 'pdf' ? 'pdf' : 'md'}`)
}

async function saveFrom(url: string, fallbackName: string) {
  const res = await fetch(url)
  if (!res.ok) throw new Error(`Request failed (${res.status})`)
  const link = document.createElement('a')
  link.href = URL.createObjectURL(await res.blob())
  link.download = res.headers.get('content-disposition')?.match(/filename="(.+?)"/)?.[1] ?? fallbackName
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 10_000)
}
