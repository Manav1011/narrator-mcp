import { toast } from 'sonner'
import type { NarrationDetail, NarrationStep } from '@/lib/narration'
import type { Mode } from '@/render/theme'

import { cardScreens, isLongScreens } from '@/lib/cardScreens'

/** The viewer's choice: is this markdown card in the MP4? */
export async function setInVideo(narrationId: string, stepId: string, include: boolean) {
  const res = await fetch(`/api/narrations/${encodeURIComponent(narrationId)}/steps/${encodeURIComponent(stepId)}/video?include=${include ? 1 : 0}`, { method: 'POST' })
  if (!res.ok) throw new Error(`Request failed (${res.status})`)
}

/** Long markdown cards that the next video would include, with their screen counts. */
export async function longCardsInVideo(narrationId: string): Promise<{ step: NarrationStep; screens: number }[]> {
  const res = await fetch(`/api/narrations/${encodeURIComponent(narrationId)}`)
  if (!res.ok) return []
  const detail: NarrationDetail = await res.json()
  const cards = detail.steps.filter((step) => step.file_id === null && step.markdown !== null && !step.exclude_from_video)
  const screens = await Promise.all(cards.map((step) => cardScreens(step.id, step.markdown!).catch(() => 1)))
  return cards.map((step, i) => ({ step, screens: screens[i] })).filter((card) => isLongScreens(card.screens))
}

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
