export type Session = {
  id: string; name: string; agent: string | null; created_at: string
  narration_count: number; last_activity: string
}

/** A whole render on one page: its markdown is the server's, the same as the download. */
export type Doc = { id: string; session_id: string; number: number; title: string; markdown: string }

export async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url)
  if (!res.ok) throw Object.assign(new Error(`Request failed (${res.status})`), { status: res.status })
  return res.json()
}
