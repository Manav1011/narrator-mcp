export type Session = {
  id: string; name: string; agent: string | null; created_at: string
  render_count: number; narration_count: number; last_activity: string
}
export type Summary = {
  id: string; session_id: string; number: number; title: string; created_at: string; version: number
}
export type FullRender = Summary & {
  subtitle: string | null; section: string | null; markdown: string; latest_version: number
}

/** One entry in a session's timeline: a document or a narration. Narrations are always version 1. */
export type Item = Summary & { kind: 'render' | 'narration'; step_count?: number }

/** Leave version out for the latest content. */
export const renderUrl = (id: string, version?: number, suffix = '') =>
  `/api/renders/${encodeURIComponent(id)}${suffix}${version ? `?version=${version}` : ''}`

/** What "read" is tracked by: an edited render counts as unread again. */
export const readKey = (r: Summary) => (r.version > 1 ? `${r.id}@${r.version}` : r.id)

export async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url)
  if (!res.ok) throw Object.assign(new Error(`Request failed (${res.status})`), { status: res.status })
  return res.json()
}
