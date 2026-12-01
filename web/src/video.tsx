// The page the server photographs to make an MP4: the player's code view and cards, without its controls.
// The server calls window.videoPlan() once, then window.videoShow(step, shot) and window.videoScroll(top).
import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import { NarrationCard } from '@/components/NarrationCard'
import { NarrationCode } from '@/components/NarrationCode'
import { partOf, partStarts, splitWords, wordSpans, type Pause } from '@/lib/captions'
import { getJson, type Session } from '@/lib/data'
import { pad } from '@/lib/format'
import { audioUrl, chapters, type NarrationDetail, type NarrationFile, type NarrationStep } from '@/lib/narration'
import type { Mode } from '@/render/theme'
import './theme.css'
import './narration.css'
import './video.css'

const params = new URLSearchParams(location.search)
const id = params.get('id') ?? ''
const mode: Mode = params.get('theme') === 'light' ? 'light' : 'dark'
document.documentElement.classList.toggle('dark', mode === 'dark')

/** One subtitle: from `at` seconds into the step's clip, the words from..to, with that part's lines lit. */
type Shot = { at: number; from: number; to: number; part: number | null }
type Planned = { id: string; card: boolean; shots: Shot[] }

declare global {
  interface Window {
    videoPlan: () => Promise<Planned[]>
    videoShow: (step: number, shot: number) => Promise<number[]>
    videoScroll: (top: number) => Promise<void>
  }
}

const painted = () => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done())))

/** A subtitle for every sentence, and for every part. */
function shotsOf(step: NarrationStep, pauses: Pause[]): Shot[] {
  const words = splitWords(step.say)
  const spans = wordSpans(words, step.duration!, pauses)
  const firsts = step.parts ? partStarts(step.parts.map((p) => p.say)) : []
  const starts = words.map((_, i) => i)
    .filter((i) => i === 0 || words[i].sentence !== words[i - 1].sentence || firsts.includes(i))
  return starts.map((from, n) => ({
    at: n === 0 ? 0 : spans[from].start, from, to: starts[n + 1] ?? words.length,
    part: step.parts ? partOf(firsts, from) : null,
  }))
}

/** Where to hold the view, top to bottom, so all of the wanted area is seen. */
function positions(box: HTMLElement, top: number, bottom: number, lead: number) {
  const view = box.clientHeight
  const max = Math.max(0, box.scrollHeight - view)
  const clamp = (y: number) => Math.round(Math.max(0, Math.min(max, y)))
  const margin = 24
  if (bottom - top <= view - 2 * margin) return [clamp(top - Math.min(lead, view - (bottom - top) - margin))]
  const first = clamp(top - margin)
  const last = clamp(bottom + margin - view)
  const pages = Math.ceil((last - first) / (view * 0.75)) + 1
  return [...new Set(Array.from({ length: pages }, (_, i) => clamp(first + ((last - first) * i) / Math.max(1, pages - 1))))]
}

async function main() {
  const [detail, sessions] = await Promise.all([
    getJson<NarrationDetail & { session_id: string }>(`/api/narrations/${encodeURIComponent(id)}`),
    getJson<Session[]>('/api/sessions'),
  ])
  const steps = detail.steps.filter((s) => !s.exclude_from_video) // long cards are left out of the video
  const sessionName = sessions.find((s) => s.id === detail.session_id)?.name ?? ''
  const names = chapters(steps)
  const files = new Map<number, NarrationFile>()
  for (const f of detail.files)
    files.set(f.id, await getJson<NarrationFile>(`/api/narrations/${encodeURIComponent(id)}/files/${f.id}`))

  const plan: Planned[] = []
  for (const step of steps) {
    const pauses = await getJson<Pause[]>(audioUrl(id, step.id).replace(/audio$/, 'pauses'))
    plan.push({ id: step.id, card: step.file_id === null, shots: shotsOf(step, pauses) })
  }

  const root = createRoot(document.getElementById('root')!)
  let shown = ''
  let ready: Promise<void> = Promise.resolve()

  window.videoPlan = async () => plan

  window.videoShow = async (index, shotIndex) => {
    const step = steps[index]
    const shot = plan[index].shots[shotIndex]
    const file = step.file_id === null ? undefined : files.get(step.file_id)
    const focus = step.parts && shot.part !== null ? step.parts[shot.part] : null
    let drawn = () => {}
    if (shown !== step.id && step.markdown !== null) ready = new Promise<void>((done) => (drawn = done))
    shown = step.id
    flushSync(() => root.render(
      <div className={mode === 'light' ? 'video-frame light' : 'video-frame'}>
        <div className="narr-band">
          <span>NARRATION / {pad(detail.number)}</span>
          <small>{names[index] || sessionName}</small>
        </div>
        <div className="narr-main">
          {file ? (
            <div className="narr-stage">
              <div className="narr-where">
                <span className="narr-file-name">{file.display}</span>
                <span className="narr-muted">
                  lines {step.start}{step.end !== step.start && `-${step.end}`}{step.side === 'old' && ' (old)'}
                  {focus && ` · now ${focus.start}${focus.end !== focus.start ? `-${focus.end}` : ''}`}
                </span>
              </div>
              {/* detached: the server does the scrolling, one photographed position at a time */}
              <NarrationCode key={step.id} file={file} step={step} focus={focus} followKey={step.id} detached onDetach={() => {}} />
            </div>
          ) : step.markdown !== null ? (
            <NarrationCard key={step.id} markdown={step.markdown} mode={mode} onReady={() => drawn()} />
          ) : (
            <div className="narr-center"><div className="narr-card"><p className="narr-card-text">{step.say}</p></div></div>
          )}
        </div>
        <div className="video-subtitle">{splitWords(step.say).slice(shot.from, shot.to).map((w) => w.text).join(' ')}</div>
      </div>,
    ))
    await ready
    await document.fonts.ready
    await painted()
    if (file) {
      const box = document.querySelector<HTMLElement>('.narr-code')!
      const lines = [...box.querySelectorAll<HTMLElement>('.is-lit')] // the spoken part, or the whole block
      if (!lines.length) return [0]
      const last = lines[lines.length - 1]
      return positions(box, lines[0].offsetTop, last.offsetTop + last.offsetHeight, box.clientHeight / 3)
    }
    const page = document.querySelector<HTMLElement>('.narr-doc')
    return page ? positions(page, 0, page.scrollHeight, 0) : [0]
  }

  window.videoScroll = async (top) => {
    const box = document.querySelector<HTMLElement>('.narr-code, .narr-doc')
    if (box) box.scrollTop = top
    await painted()
  }

  document.body.dataset.ready = 'true'
}

void main()
