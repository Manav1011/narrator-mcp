import { useEffect, useMemo, useRef } from 'react'
import { splitWords } from '@/lib/captions'
import type { NarrationStep } from '@/lib/narration'
import { useFollow, useSpans, type Clock } from '@/lib/spoken'
import { cn } from '@/lib/utils'

/**
 * The step's words, with the spoken word marked. A step with parts shows only the words of the part being
 * spoken (from `from` up to `to`).
 */
export function NarrationCaption({
  narrationId, step, clock, from = 0, to,
}: { narrationId: string; step: NarrationStep; clock: Clock; from?: number; to?: number }) {
  const words = useMemo(() => splitWords(step.say), [step.say])
  const current = useFollow(useSpans(narrationId, step), clock, (word) => word) ?? -1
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
  }, [current, from])
  return (
    <p className="narr-words" ref={text}>
      {words.slice(from, to).map((w, i) => (
        <span key={from + i}>
          <span className={cn('narr-word', from + i === current && 'is-now')}>{w.text}</span>{' '}
        </span>
      ))}
    </p>
  )
}
