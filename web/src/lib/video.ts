import { toast } from 'sonner'
import type { Mode } from '@/render/theme'

type Status = { state: 'none' | 'waiting' | 'running' | 'done' | 'error'; progress?: number; error?: string | null }

async function ask(url: string, method = 'GET'): Promise<Status> {
  const res = await fetch(url, { method })
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(body.error ?? `Request failed (${res.status})`)
  return body
}

/** Has the server make the MP4, shows how far it is, then downloads it. */
export async function exportVideo(narrationId: string, mode: Mode) {
  const url = `/api/narrations/${encodeURIComponent(narrationId)}/video`
  const note = toast.loading('Making the video…', { duration: Infinity })
  try {
    let status = await ask(`${url}?theme=${mode}`, 'POST')
    while (status.state === 'waiting' || status.state === 'running') {
      toast.loading(status.state === 'waiting' ? 'Waiting for another video to finish…' : `Making the video… ${Math.round((status.progress ?? 0) * 100)}%`, { id: note, duration: Infinity })
      await new Promise((done) => setTimeout(done, 1000))
      status = await ask(url)
    }
    if (status.state !== 'done') throw new Error(status.error ?? 'The export stopped. Was the server restarted?')
    const link = document.createElement('a')
    link.href = `${url}/file` // the server names the file; the browser streams it straight to disk
    link.download = ''
    link.click()
    toast.success('Video ready. Your browser is downloading it.', { id: note, duration: 4000 })
  } catch (error) {
    toast.error(`Could not make the video. ${(error as Error).message}`, { id: note, duration: 8000 })
  }
}
