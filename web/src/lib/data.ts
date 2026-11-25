export type Session = {
  id: string; name: string; agent: string | null; created_at: string
  render_count: number; last_activity: string
}
export type Summary = { id: string; session_id: string; number: number; title: string; created_at: string }
export type FullRender = Summary & { subtitle: string | null; section: string | null; markdown: string }

export async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url)
  if (!res.ok) throw Object.assign(new Error(`Request failed (${res.status})`), { status: res.status })
  return res.json()
}
