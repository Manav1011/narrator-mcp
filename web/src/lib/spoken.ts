// Follows the voice of one step: when each word is said, and anything that depends on the current word.
import { useEffect, useMemo, useState } from 'react'
import { splitWords, wordAt, wordSpans, type Pause, type Span } from '@/lib/captions'
import { audioUrl, type NarrationStep } from '@/lib/narration'

/** Where playback is in this step's audio, or null when its audio is not the one loaded. */
export type Clock = () => number | null

// pauses already fetched, so a point fetched ahead has its word times on its first frame
const fetched = new Map<string, Pause[]>()
const NO_PAUSES: Pause[] = []

/** The estimated time of every word, or null until the step's audio is ready. */
export function useSpans(narrationId: string, step: NarrationStep | undefined): Span[] | null {
  const id = step?.id
  const ready = step?.audio === 'ready'
  const key = step && `${step.id}\n${step.say}` // changed words mean a new clip
  const [answer, setAnswer] = useState<{ key: string; ok: boolean }>()
  useEffect(() => {
    if (!id || !key || !ready || fetched.has(key)) return
    let stale = false
    fetch(audioUrl(narrationId, id).replace(/audio$/, 'pauses'))
      .then(async (res) => {
        if (!res.ok) throw new Error(String(res.status))
        fetched.set(key, await res.json())
        if (!stale) setAnswer({ key, ok: true })
      })
      .catch(() => !stale && setAnswer({ key, ok: false }))
    return () => void (stale = true)
  }, [narrationId, id, key, ready])

  // without pauses (the request failed) the words are spread over the whole clip
  const failed = answer?.key === key && answer?.ok === false
  const pauses = ready && key ? fetched.get(key) ?? (failed ? NO_PAUSES : null) : null
  return useMemo(
    () => (pauses && step?.duration ? wordSpans(splitWords(step.say), step.duration, pauses) : null),
    [pauses, step?.say, step?.duration],
  )
}

/**
 * pick(index of the word being said, -1 before the first), checked every frame. It re-renders only when
 * the result changes, so the code around it is left alone. Null while there are no word times.
 */
export function useFollow<T>(spans: Span[] | null, clock: Clock, pick: (word: number) => T): T | null {
  const [state, setState] = useState<{ spans: Span[]; value: T }>()
  useEffect(() => {
    if (!spans) return
    let frame = 0
    const follow = () => {
      const time = clock()
      const value = pick(time === null || time <= 0 ? -1 : wordAt(spans, time))
      setState((old) => (old && old.spans === spans && Object.is(old.value, value) ? old : { spans, value }))
      frame = requestAnimationFrame(follow)
    }
    follow()
    return () => cancelAnimationFrame(frame)
  }, [spans, clock]) // eslint-disable-line react-hooks/exhaustive-deps -- pick only depends on what spans come from
  if (!spans) return null
  return state && state.spans === spans ? state.value : pick(-1)
}
