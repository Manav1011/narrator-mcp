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

export async function copy(text: string, what: string) {
  try {
    await navigator.clipboard.writeText(text)
    toast.success(`${what} copied`, { duration: 1500 })
  } catch {
    toast.error(`Could not copy ${what.toLowerCase()}`)
  }
}
