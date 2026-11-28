import { useEffect, useMemo, useRef, useState } from 'react'
import { splitWords, wordAt, wordSpans, type Pause } from '@/lib/captions'
import { audioUrl, type NarrationStep } from '@/lib/narration'
import { cn } from '@/lib/utils'

/** Where playback is in this step's audio, or null when its audio is not the one loaded. */
export type Clock = () => number | null

/**
 * The step's words, with the spoken word marked. It follows the audio itself every frame
 * and re-renders only when the word changes, so the code around it is left alone.
 */
export function NarrationCaption({ narrationId, step, clock }: { narrationId: string; step: NarrationStep; clock: Clock }) {
  const [pauses, setPauses] = useState<Pause[] | null>(null)
  const ready = step.audio === 'ready'
  useEffect(() => {
    setPauses(null)
    if (!ready) return
    let stale = false
    fetch(audioUrl(narrationId, step.id).replace(/audio$/, 'pauses'))
      .then((res) => (res.ok ? res.json() : []))
      .catch(() => []) // without pauses the words are spread over the whole clip
      .then((found) => !stale && setPauses(found))
    return () => void (stale = true)
  }, [narrationId, step.id, ready])

  const words = useMemo(() => splitWords(step.say), [step.say])
  const spans = useMemo(
    () => (pauses && step.duration ? wordSpans(words, step.duration, pauses) : null),
    [words, step.duration, pauses],
  )
  const [current, setCurrent] = useState(-1)
  useEffect(() => {
    setCurrent(-1)
    if (!spans) return
    let frame = 0
    const follow = () => {
      const time = clock()
      setCurrent(time === null || time <= 0 ? -1 : wordAt(spans, time))
      frame = requestAnimationFrame(follow)
    }
    follow()
    return () => cancelAnimationFrame(frame)
  }, [spans, clock])
  // a long caption scrolls inside its box (never the page) to keep the spoken word in view
  const text = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    const box = text.current?.parentElement
    if (!box) return
    const word = text.current!.querySelector('.is-now')?.getBoundingClientRect()
    if (!word) {
      if (current < 0) box.scrollTop = 0
      return
    }
    const frame = box.getBoundingClientRect()
    if (word.top < frame.top || word.bottom > frame.bottom) box.scrollTop += word.top - frame.top - 3
  }, [current])
  return (
    <p className="narr-words" ref={text}>
      {words.map((w, i) => (
        <span key={i}>
          <span className={cn('narr-word', i === current && 'is-now')}>{w.text}</span>{' '}
        </span>
      ))}
    </p>
  )
}
