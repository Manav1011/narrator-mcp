import { useLayoutEffect, useMemo, useRef } from 'react'
import { cn } from '@/lib/utils'
import { highlightLines, highlightedRows, languageOf, type NarrationFile, type NarrationStep } from '@/lib/narration'

const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches

/**
 * The whole file with line numbers. The step's range gets an accent bar and everything else is dimmed.
 * Scrolling follows the step unless the reader has scrolled by hand (onDetach).
 */
export function NarrationCode({
  file, step, focus, followKey, detached, onDetach,
}: {
  file: NarrationFile
  step: NarrationStep
  focus: { start: number; end: number } | null // the lines being spoken, inside the step's range
  followKey: string
  detached: boolean
  onDetach: () => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const lastFile = useRef<number | null>(null)
  const language = languageOf(file.path)
  const html = useMemo(
    () => ({
      old: file.old_lines ? highlightLines(file.old_lines.join('\n'), language) : null,
      new: file.new_lines ? highlightLines(file.new_lines.join('\n'), language) : null,
    }),
    [file, language],
  )
  const { first, last } = useMemo(
    () => (step.start === null || step.end === null ? { first: -1, last: -1 }
      : highlightedRows(file.rows, step.side, step.start, step.end)),
    [file.rows, step.side, step.start, step.end],
  )
  const spoken = useMemo(
    () => (focus ? highlightedRows(file.rows, step.side, focus.start, focus.end) : null),
    [file.rows, step.side, focus],
  )
  const follow = spoken?.first ?? first
  const followEnd = spoken?.last ?? last
  const lastKey = useRef<string | null>(null)

  useLayoutEffect(() => {
    const fileChanged = lastFile.current !== file.id
    lastFile.current = file.id
    if (detached || follow < 0) return
    const target = box.current?.querySelector<HTMLElement>(`[data-row="${follow}"]`)
    const end = box.current?.querySelector<HTMLElement>(`[data-row="${followEnd}"]`)
    if (!box.current || !target || !end) return
    const samePoint = lastKey.current === followKey
    lastKey.current = followKey
    // from part to part the code stays still while the spoken lines are comfortably in view
    const { scrollTop, clientHeight } = box.current
    if (samePoint && target.offsetTop >= scrollTop + 24 && end.offsetTop + end.offsetHeight <= scrollTop + clientHeight - 24) return
    const top = Math.max(0, target.offsetTop - box.current.clientHeight / 3)
    box.current.scrollTo({ top, behavior: fileChanged || reducedMotion() ? 'auto' : 'smooth' })
  }, [followKey, detached, follow, followEnd, file.id])

  return (
    <div className="narr-file narr-fade">
      <div
        ref={box}
        className="narr-code"
        tabIndex={0}
        aria-label={`Code of ${file.display}`}
        onWheel={onDetach}
        onTouchMove={onDetach}
        onPointerDown={onDetach}
        onKeyDown={(e) => {
          if (['PageUp', 'PageDown', 'Home', 'End', 'ArrowUp', 'ArrowDown'].includes(e.key)) onDetach()
        }}
      >
        {file.rows.map((row, r) => {
          const inBlock = r >= first && r <= last
          // with parts, the spoken lines are lit and the rest of the block stays marked
          const lit = spoken ? r >= spoken.first && r <= spoken.last : inBlock
          const text = row.op === '-' ? html.old?.[row.old! - 1] : html.new?.[row.new! - 1]
          return (
            <div
              key={r}
              data-row={r}
              className={cn('narr-line', row.op === '-' && 'is-del', row.op === '+' && 'is-add', first >= 0 && (lit ? 'is-lit' : inBlock ? 'is-block' : 'is-dim'))}
            >
              {file.old_lines && <span className="narr-num">{row.old ?? ''}</span>}
              <span className="narr-num">{row.new ?? ''}</span>
              {file.old_lines && <span className="narr-sign" aria-hidden>{row.op === '-' ? '−' : row.op === '+' ? '+' : ''}</span>}
              <span className="narr-text" dangerouslySetInnerHTML={{ __html: text ?? '' }} />
            </div>
          )
        })}
      </div>
    </div>
  )
}
