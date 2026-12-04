import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Captions, CaptionsOff, Check, Download, Play, Pause, RotateCcw, SkipBack, SkipForward, Volume2, VolumeX } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuCheckboxItem, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { NarrationCaption } from '@/components/NarrationCaption'
import { NarrationCard } from '@/components/NarrationCard'
import { NarrationCode } from '@/components/NarrationCode'
import { partOf, partStarts } from '@/lib/captions'
import { useFollow, useSpans } from '@/lib/spoken'
import { downloadCard, pad } from '@/lib/format'
import { setInVideo } from '@/lib/video'
import { isLongScreens, useCardScreens, videoSeconds } from '@/lib/cardScreens'
import { load, save } from '@/lib/storage'
import type { Mode } from '@/render/theme'
import {
  audioUrl, chapterGroups, chapters, formatTime, mergeDetail, shortLabel,
  type NarrationDetail, type NarrationFile, placeAfterRemoval, type NarrationStep,
} from '@/lib/narration'
import { cn } from '@/lib/utils'
import '@/narration.css'

type View = { status: 'loading' } | { status: 'missing' } | { status: 'error' } | { status: 'ready'; detail: NarrationDetail }
const SPEEDS = [0.75, 1, 1.25, 1.5, 2]
// points arriving this soon after the end are the agent still writing, so they play on; later ones wait for a click
const CARRY_ON_MS = 2 * 60 * 1000
const isTyping = (target: EventTarget | null) =>
  (target as HTMLElement | null)?.closest?.('input, textarea, select, [contenteditable=true]') != null

type Props = {
  narrationId: string; sessionId: string; sessionName: string
  tick: number // bumped on every live event, so the narration is fetched again
  mode: Mode
  pointsSlot: HTMLElement | null // where the point list is drawn: the dashboard's right column
  onStart: () => void
}

/** The player for one narration, shown where a document would be. Audio is one element; the page follows its state. */
export function NarrationPlayer({ narrationId, sessionId, sessionName, tick, mode, pointsSlot, onStart }: Props) {
  const [view, setView] = useState<View>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)
  const [started, setStarted] = useState(false) // the reader has played or picked a point; until then point 1 is shown, paused
  const [idx, setIdx] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [nonce, setNonce] = useState(0) // bumped to force the current point to load again
  const [ended, setEnded] = useState(false)
  const endedAt = useRef(0) // when playback reached the last point
  const [muted, setMuted] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [captions, setCaptions] = useState(true)
  const [detached, setDetached] = useState(false) // the reader scrolled the code by hand
  const [broken, setBroken] = useState<string | null>(null) // a step whose audio would not load
  const [time, setTime] = useState(0) // seconds into the current point's audio
  const audio = useRef<HTMLAudioElement>(null)
  const loaded = useRef<string | null>(null) // step id whose audio is in the element
  const savedAt = useRef(load<number>(`narr.${narrationId}`, 0))

  const detail = view.status === 'ready' ? view.detail : null
  const steps = detail?.steps ?? []
  // points can be removed while the page is open. Adjusted during render, so the audio effect never sees
  // a wrong point in between and the one being played carries on without restarting.
  const [seen, setSeen] = useState<NarrationStep[]>()
  if (detail && detail.steps !== seen) {
    setSeen(detail.steps)
    if (seen?.some((s) => !detail.steps.some((n) => n.id === s.id))) {
      const at = placeAfterRemoval(seen, detail.steps, idx)
      setIdx(at)
      if (detail.steps[at]?.id !== seen[idx]?.id) setTime(0) // the point on screen was removed
      if (!detail.steps.length) (setPlaying(false), setEnded(false))
    }
  }
  const step = steps[idx]
  const audioState = step ? (broken === step.id ? 'failed' : step.audio) : undefined
  const names = useMemo(() => chapters(steps), [steps])
  // file contents never change once saved, so each is fetched once, when first needed (and one point ahead)
  const [contents, setContents] = useState<Record<number, NarrationFile>>({})
  const [fileFailed, setFileFailed] = useState(false)
  const requested = useRef(new Set<number>())
  const fileId = step?.file_id ?? null
  const file = fileId !== null ? contents[fileId] : undefined
  const screens = useCardScreens(step?.id, fileId === null ? step?.markdown : null)
  const nextFileId = steps[idx + 1]?.file_id ?? null
  useEffect(() => {
    for (const id of [fileId, nextFileId]) {
      if (id === null || requested.current.has(id)) continue
      requested.current.add(id)
      fetch(`/api/narrations/${encodeURIComponent(narrationId)}/files/${id}`)
        .then(async (res) => {
          if (!res.ok) throw new Error(String(res.status))
          const body: NarrationFile = await res.json()
          setContents((old) => ({ ...old, [id]: body }))
        })
        .catch(() => {
          requested.current.delete(id) // asked again on the next change or retry
          setFileFailed(true)
        })
    }
  }, [narrationId, fileId, nextFileId, attempt, tick])

  // tell the server which point is on screen, so its voice is made first
  const position = step?.position
  useEffect(() => {
    if (position === undefined) return
    fetch(`/api/narrations/${encodeURIComponent(narrationId)}/focus?position=${position}`, { method: 'POST' }).catch(() => {})
  }, [narrationId, position])
  const allReady = steps.length > 0 && steps.every((s) => s.audio === 'ready')
  const totalSeconds = allReady ? steps.reduce((sum, s) => sum + (s.duration ?? 0), 0) : null
  const covered = [...new Set(steps.map((s) => detail?.files.find((f) => f.id === s.file_id)?.display).filter(Boolean))]

  // fetch on open and whenever the live feed says something changed; only changed points come back
  const rev = useRef(-1)
  useEffect(() => {
    fetch(`/api/narrations/${encodeURIComponent(narrationId)}?since=${rev.current}`)
      .then(async (res) => {
        if (res.status === 404) return setView({ status: 'missing' })
        if (!res.ok) throw new Error(String(res.status))
        const body: NarrationDetail = await res.json()
        if (body.session_id !== sessionId) return setView({ status: 'missing' })
        rev.current = Math.max(rev.current, body.rev)
        setView((old) => ({ status: 'ready', detail: mergeDetail(old.status === 'ready' ? old.detail : null, body) }))
      })
      .catch(() => setView((old) => (old.status === 'ready' ? old : { status: 'error' })))
  }, [narrationId, sessionId, tick, attempt])

  const stepId = step?.id
  const clock = useCallback(() => (loaded.current === stepId ? audio.current?.currentTime ?? null : null), [stepId])
  // a code point with parts: the highlight, caption and Previous/Next move with the part being spoken.
  // part is null without word times (voice not ready or failed): then the whole block and text are shown.
  const parts = step?.parts ?? null
  const firsts = useMemo(() => (parts ? partStarts(parts.map((p) => p.say)) : []), [parts])
  const partSpans = useSpans(narrationId, parts ? step : undefined)
  useSpans(narrationId, steps[idx + 1]?.parts ? steps[idx + 1] : undefined) // fetched ahead: no whole-block flash
  const part = useFollow(partSpans, clock, (word) => partOf(firsts, word))
  const focus = parts && part !== null ? parts[part] : null
  const words = step && (
    <NarrationCaption key={step.id} narrationId={narrationId} step={step} clock={clock}
      from={part !== null && parts ? firsts[part] : 0} to={part !== null && parts ? firsts[part + 1] : undefined} />
  )

  const seek = (to: number, keepPlaying: boolean) => {
    if (!steps.length) return
    loaded.current = null
    setTime(0)
    setIdx(Math.max(0, Math.min(steps.length - 1, to)))
    setNonce((n) => n + 1)
    setEnded(false)
    setDetached(false)
    if (!keepPlaying) setPlaying(false)
  }
  /** The first time the reader plays or picks a point. */
  const engage = () => {
    if (started) return
    setStarted(true)
    onStart()
  }
  // jumping to a point whose voice failed starts the chosen point: "read and press Next"
  const go = (to: number) => {
    const resume = audioState === 'failed'
    engage()
    seek(to, true)
    if (resume) setPlaying(true)
  }
  const begin = (at: number) => {
    engage()
    setPlaying(true)
    seek(at, true)
  }
  const canGoBack = idx > 0 || (part ?? 0) > 0
  const canGoOn = idx < steps.length - 1 || (parts !== null && part !== null && part < parts.length - 1)
  const togglePlay = () => {
    if (!steps.length) return
    if (ended) return begin(more ? idx + 1 : 0)
    if (audioState === 'failed') return
    engage()
    if (!playing) setDetached(false) // playing again re-attaches the code; pausing leaves it where it is
    setPlaying((p) => !p)
  }

  /** Jump within the current point, like a video: playing stays playing, paused stays paused. */
  const scrub = (to: number) => {
    if (!audio.current) return
    engage()
    setEnded(false)
    audio.current.currentTime = to
    setTime(to)
  }

  /** Previous and Next: through the parts of a point first, then to the neighbouring point. */
  const move = (by: 1 | -1) => {
    const target = part === null ? -1 : part + by
    if (!ended && parts && partSpans && target >= 0 && target < parts.length) {
      setDetached(false)
      // just past the word's start, so that word is the current one
      return scrub(target === 0 ? 0 : partSpans[firsts[target]].start + 0.001)
    }
    if (idx + by >= 0 && idx + by < steps.length) go(idx + by)
  }

  // the one place that changes the audio source and play/pause
  useEffect(() => {
    const a = audio.current
    if (!a) return
    if (!step) {
      a.pause() // every point was removed
      loaded.current = null
      return
    }
    if (audioState === 'failed') {
      a.pause()
      if (playing) setPlaying(false)
      return
    }
    if (audioState !== 'ready') {
      a.pause() // "Preparing voice": wait for the audio, then start
      return
    }
    if (loaded.current !== step.id) {
      loaded.current = step.id
      a.src = audioUrl(narrationId, step.id)
      a.playbackRate = speed
    }
    if (playing) {
      a.play().catch((error: DOMException) => {
        if (error?.name !== 'AbortError') setPlaying(false) // a blocked play() must not break the page
      })
    } else {
      a.pause()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [started, step?.id, audioState, playing, nonce, narrationId])

  useEffect(() => {
    if (audio.current) audio.current.playbackRate = speed
  }, [speed])
  useEffect(() => {
    if (audio.current) audio.current.muted = muted
  }, [muted])
  useEffect(() => {
    if (started) save(`narr.${narrationId}`, idx)
  }, [started, idx, narrationId])

  // points the reader has not been shown yet are marked "New". The first visit counts everything as known.
  const knownKey = `narr.known.${narrationId}`
  const [known, setKnown] = useState<Set<string> | null>(() => {
    const ids = load<string[] | null>(knownKey, null)
    return ids ? new Set(ids) : null
  })
  const remember = (next: Set<string>) => (setKnown(next), save(knownKey, [...next]))
  const announced = useRef(new Set<string>())
  useEffect(() => {
    if (!detail) return
    if (known === null) return remember(new Set(steps.map((s) => s.id)))
    const fresh = steps.filter((s) => !known.has(s.id) && !announced.current.has(s.id))
    if (!fresh.length) return
    fresh.forEach((s) => announced.current.add(s.id))
    const first = steps.indexOf(fresh[0])
    toast(`${fresh.length} new ${fresh.length === 1 ? 'point' : 'points'} added`, {
      description: shortLabel(fresh[0].say),
      action: { label: 'Show', onClick: () => go(first) },
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [steps])
  useEffect(() => {
    if (step && known && !known.has(step.id)) remember(new Set(known).add(step.id))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step?.id, known])

  // points added while on the end screen; the current position never moves otherwise
  const more = ended ? Math.max(0, steps.length - idx - 1) : 0
  useEffect(() => {
    if (!more || Date.now() - endedAt.current > CARRY_ON_MS) return
    seek(idx + 1, true)
    setPlaying(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [steps.length])

  const onEnded = () => {
    if (!steps.length) return
    if (idx < steps.length - 1) return seek(idx + 1, true)
    endedAt.current = Date.now()
    setEnded(true)
    setPlaying(false)
  }

  useEffect(() => {
    pointsSlot?.querySelector('[aria-current=step]')?.scrollIntoView({ block: 'nearest' })
  }, [idx, pointsSlot])

  // Space always plays or pauses, whatever has focus. It is caught first (capture) and cancelled on both
  // keydown and keyup, so a focused button, link, menu opener or code view does not also act on it.
  // Only text fields and an open dialog or menu keep their own Space.
  useEffect(() => {
    const onSpace = (e: KeyboardEvent) => {
      if (e.key !== ' ' || e.ctrlKey || e.metaKey || e.altKey) return
      const typing = (e.target as HTMLElement).closest?.('textarea, input:not([type=range]), [contenteditable=true]')
      if (typing || document.querySelector('[role=dialog], [role=menu]')) return
      e.preventDefault()
      e.stopPropagation()
      if (e.type === 'keydown' && !e.repeat) togglePlay() // holding the key down toggles once
    }
    addEventListener('keydown', onSpace, true)
    addEventListener('keyup', onSpace, true)
    return () => (removeEventListener('keydown', onSpace, true), removeEventListener('keyup', onSpace, true))
  })

  // keys: Left and Right previous/next
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || isTyping(e.target) || document.querySelector('[role=dialog], [role=menu]')) return
      if (e.key === 'ArrowRight') move(1)
      else if (e.key === 'ArrowLeft') move(-1)
    }
    addEventListener('keydown', onKey)
    return () => removeEventListener('keydown', onKey)
  })

  const points = (
    <nav className="narr-list" aria-label="Points">
      {steps.length === 0 && <p className="narr-muted narr-list-empty">No points yet.</p>}
      {chapterGroups(steps).map((group) => (
        <section key={group.first}>
          {group.name && <h3 className="narr-chapter-name">{group.name}</h3>}
          <ol>
            {group.items.map((i) => (
              <li key={steps[i].id}>
                <button
                  type="button"
                  aria-current={i === idx ? 'step' : undefined}
                  onClick={() => go(i)}
                  className={cn('narr-point', i === idx && 'is-current', i < idx && 'is-done')}
                >
                  <span className="narr-tick" aria-hidden>{i < idx ? <Check /> : null}</span>
                  <span>{shortLabel(steps[i].say)}</span>
                  {known && !known.has(steps[i].id) && <span className="narr-new">New</span>}
                </button>
              </li>
            ))}
          </ol>
        </section>
      ))}
    </nav>
  )

  let body
  if (view.status === 'loading') {
    body = <div className="narr-center"><p className="narr-muted">Loading narration…</p></div>
  } else if (view.status === 'missing') {
    body = (
      <div className="narr-center">
        <h2 className="narr-h2">Narration not found</h2>
        <p className="narr-muted">This link does not match a saved narration.</p>
      </div>
    )
  } else if (view.status === 'error') {
    body = (
      <div className="narr-center">
        <h2 className="narr-h2">Could not load this narration</h2>
        <Button variant="outline" onClick={() => setAttempt((n) => n + 1)}>Try again</Button>
      </div>
    )
  } else if (steps.length === 0) {
    body = (
      <div className="narr-center">
        <h2 className="narr-h2">{detail!.title}</h2>
        <p className="narr-muted">No points yet. They appear here as the agent adds them.</p>
      </div>
    )
  } else if (ended) {
    body = (
      <div className="narr-center narr-end">
        <h2 className="narr-h2">You are at the end</h2>
        {more > 0 ? (
          <Button onClick={() => begin(idx + 1)}><Play /> Continue with {more} new {more === 1 ? 'point' : 'points'}</Button>
        ) : (
          <p className="narr-muted">Points added later appear here.</p>
        )}
        {covered.length > 0 && (
          <div>
            <p className="narr-muted">Files covered</p>
            <ul className="narr-files">{covered.map((name) => <li key={name}>{name}</li>)}</ul>
          </div>
        )}
        <Button onClick={() => begin(0)}><RotateCcw /> Replay</Button>
      </div>
    )
  } else if (!step) {
    body = <div className="narr-center"><p className="narr-muted">Waiting for the first point.</p></div>
  } else if (fileId === null && step.markdown !== null) {
    // keyed by step, so each card starts at the top
    body = <NarrationCard key={step.id} markdown={step.markdown} mode={mode} />
  } else if (fileId === null) {
    body = (
      <div className="narr-center">
        <div className="narr-card"><div className="narr-card-text">{words}</div></div>
      </div>
    )
  } else if (!file) {
    body = (
      <div className="narr-center">
        <p className="narr-muted">{fileFailed ? 'Could not load this file' : 'Loading file…'}</p>
        {fileFailed && <Button variant="outline" onClick={() => (setFileFailed(false), setAttempt((n) => n + 1))}>Try again</Button>}
      </div>
    )
  } else {
    body = (
      <div className="narr-stage">
        <div className="narr-where">
          <span className="narr-file-name">{file.display}</span>
          {step.start !== null && (
            <span className="narr-muted">
              lines {step.start}{step.end !== step.start && `-${step.end}`}{step.side === 'old' && ' (old)'}
              {focus && ` · now ${focus.start}${focus.end !== focus.start ? `-${focus.end}` : ''}`}
            </span>
          )}
        </div>
        <NarrationCode
          key={file.id}
          file={file}
          step={step}
          focus={focus}
          followKey={`${step.id}:${nonce}`}
          detached={detached}
          onDetach={() => setDetached(true)} // manual scroll stops following the code; the audio carries on
        />
        {detached && (
          <Button className="narr-back" onClick={() => setDetached(false)}>Back to current point</Button>
        )}
      </div>
    )
  }

  const length = step?.duration ?? 0

  // before the reader starts, the status line says how long it is and offers the saved position
  const resumeAt = !started && savedAt.current > 0 && savedAt.current < steps.length ? savedAt.current : null
  const statusText =
    ended ? null
      : audioState === 'failed' ? 'Voice unavailable — read and press Next'
      : audioState === 'pending' && playing ? 'Preparing voice…'
      : !started ? `${steps.length} ${steps.length === 1 ? 'point' : 'points'}${totalSeconds !== null ? ` · ${formatTime(totalSeconds)}` : ''}`
      : null

  return (
    <div className="narr-root">
      {pointsSlot && createPortal(points, pointsSlot)}
      <audio
        ref={audio}
        preload="auto"
        onEnded={onEnded}
        onTimeUpdate={(e) => setTime(e.currentTarget.currentTime)}
        onError={() => step && setBroken(step.id)}
      />
      <div className={cn('narr-frame', mode === 'light' && 'light')}>
        <div className="narr-band">
          <span>NARRATION{detail && ` / ${pad(detail.number)}`}</span>
          <small>{names[idx] || sessionName}</small>
          {step && fileId === null && step.markdown !== null && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button className="narr-mode" aria-label="Download menu"><Download /></button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => void downloadCard(narrationId, step.id, 'pdf', mode).catch(() => toast.error('Could not download the PDF. Check that the server is running.'))}>Download PDF</DropdownMenuItem>
                <DropdownMenuItem onSelect={() => void downloadCard(narrationId, step.id, 'markdown', mode).catch(() => toast.error('Could not download the markdown. Check that the server is running.'))}>Download markdown</DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuCheckboxItem
                  checked={!step.exclude_from_video}
                  onCheckedChange={(on) => void setInVideo(narrationId, step.id, on === true).catch(() => toast.error('Could not change the video choice. Check that the server is running.'))}
                >
                  Include in video
                </DropdownMenuCheckboxItem>
                {screens !== null && isLongScreens(screens) && (
                  <DropdownMenuLabel className="max-w-56 text-xs font-normal text-muted-foreground">
                    This card is about {screens} screens: it adds about {videoSeconds(screens)} seconds to the video.
                  </DropdownMenuLabel>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        </div>
        <div className="narr-main">{body}</div>
      {steps.length > 0 && (
        <footer className="narr-foot">
          {captions && <div className="narr-caption">{words}</div>}
          <input
            type="range"
            className="narr-progress"
            aria-label="Position in this point"
            aria-valuetext={`${formatTime(time)} of ${formatTime(length)}`}
            min={0}
            max={length || 1}
            step={0.1}
            value={Math.min(time, length || 1)}
            disabled={audioState !== 'ready'}
            onChange={(e) => scrub(Number(e.target.value))}
            style={{ '--done': `${length ? Math.min(100, (time / length) * 100) : 0}%` } as React.CSSProperties}
          />
          <div className="narr-controls">
            <span className="narr-time">{formatTime(time)} / {formatTime(length)}</span>
            <span className="narr-count" aria-live="off">{idx + 1} of {steps.length}</span>
            {parts && part !== null && <span className="narr-part">part {part + 1} of {parts.length}</span>}
            <div className="narr-status">
              <span role="status">{statusText}</span>
              {resumeAt !== null && (
                <Button variant="outline" size="sm" onClick={() => begin(resumeAt)}>Resume from point {resumeAt + 1}</Button>
              )}
            </div>
            <Button variant="ghost" size="icon-sm" aria-label="Previous" disabled={!canGoBack} onClick={() => move(-1)}>
              <SkipBack />
            </Button>
            <Button size="icon-sm" aria-label={ended ? 'Replay' : playing ? 'Pause' : 'Play'} onClick={togglePlay}
              disabled={audioState === 'failed' && !ended}>
              {ended ? <RotateCcw /> : playing ? <Pause /> : <Play />}
            </Button>
            <Button variant="ghost" size="icon-sm" aria-label="Next" disabled={!canGoOn} onClick={() => move(1)}>
              <SkipForward />
            </Button>
            <select className="narr-speed" aria-label="Speed" value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
              {SPEEDS.map((s) => <option key={s} value={s}>{s}×</option>)}
            </select>
            <Button variant="ghost" size="icon-sm" aria-label={muted ? 'Unmute' : 'Mute'} onClick={() => setMuted((m) => !m)}>
              {muted ? <VolumeX /> : <Volume2 />}
            </Button>
            <Button variant="ghost" size="icon-sm" aria-label={captions ? 'Hide captions' : 'Show captions'} onClick={() => setCaptions((c) => !c)}>
              {captions ? <Captions /> : <CaptionsOff />}
            </Button>
          </div>
        </footer>
      )}
      </div>
    </div>
  )
}
