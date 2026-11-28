import { useLayoutEffect, useRef } from 'react'
import { Minus, Plus } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useStored } from '@/lib/storage'
import { mountVisuals, toHtml } from '@/render'
import type { Mode } from '@/render/theme'

const ZOOMS = [0.5, 0.67, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2]

/** A markdown card: the same markdown as a render, drawn on screen while the point is voiced. */
export function NarrationCard({ markdown, mode, onReady }: { markdown: string; mode: Mode; onReady?: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  // one zoom for all cards, remembered, like a PDF viewer
  const [stored, setZoom] = useStored('zoom', 1)
  const zoom = ZOOMS.includes(stored) ? stored : 1
  const scroller = useRef<HTMLDivElement>(null)
  const anchor = useRef<{ top: number; left: number }>(null)
  const zoomTo = (next: number) => {
    const el = scroller.current!
    const ratio = next / zoom
    const middle = (at: number, size: number) => (at + size / 2) * ratio - size / 2
    anchor.current = {
      top: el.scrollTop && middle(el.scrollTop, el.clientHeight), // at the top, stay at the top
      left: el.scrollLeft && middle(el.scrollLeft, el.clientWidth), // and the same at the left edge: lines keep their start
    }
    setZoom(next)
  }
  // keep what the reader was looking at in place
  useLayoutEffect(() => {
    if (anchor.current) scroller.current!.scrollTo(anchor.current)
  }, [zoom])
  useLayoutEffect(() => {
    const el = ref.current!
    let cancelled = false
    let cleanup = () => {}
    el.innerHTML = toHtml(markdown) // safe: raw HTML is disabled in the markdown renderer
    mountVisuals(el, mode, () => cancelled).then((done) => {
      if (cancelled) return done()
      cleanup = done
      onReady?.()
    })
    return () => ((cancelled = true), cleanup())
  }, [markdown, mode]) // eslint-disable-line react-hooks/exhaustive-deps
  // The player's content area is the page: same column and styles as a render, scrolling on its own.
  const at = ZOOMS.indexOf(zoom)
  return (
    <>
      <div ref={scroller} className="narr-doc narr-fade" tabIndex={0} aria-label="Card">
        <article className={mode === 'light' ? 'doc light' : 'doc'} style={{ zoom }}>
          <div className="doc-main"><div className="body" ref={ref} /></div>
        </article>
      </div>
      <div className="narr-zoom" role="group" aria-label="Zoom">
        <Button variant="ghost" size="icon-sm" aria-label="Zoom out" title="Zoom out" disabled={at === 0} onClick={() => zoomTo(ZOOMS[at - 1])}>
          <Minus />
        </Button>
        <Button variant="ghost" size="sm" className="w-14 tabular-nums" aria-label={`Zoom ${Math.round(zoom * 100)}%, reset to 100%`} title="Reset zoom" onClick={() => zoomTo(1)}>
          {Math.round(zoom * 100)}%
        </Button>
        <Button variant="ghost" size="icon-sm" aria-label="Zoom in" title="Zoom in" disabled={at === ZOOMS.length - 1} onClick={() => zoomTo(ZOOMS[at + 1])}>
          <Plus />
        </Button>
      </div>
    </>
  )
}
