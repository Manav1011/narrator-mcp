import { useLayoutEffect, useRef } from 'react'
import { mountVisuals, toHtml } from '@/render'
import type { Mode } from '@/render/theme'

/** A markdown card: the same markdown as a render, drawn on screen while the point is voiced. */
export function NarrationCard({ markdown, mode }: { markdown: string; mode: Mode }) {
  const ref = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = ref.current!
    let cancelled = false
    let cleanup = () => {}
    el.innerHTML = toHtml(markdown) // safe: raw HTML is disabled in the markdown renderer
    mountVisuals(el, mode, () => cancelled).then((done) => {
      if (cancelled) return done()
      cleanup = done
    })
    return () => ((cancelled = true), cleanup())
  }, [markdown, mode]) // eslint-disable-line react-hooks/exhaustive-deps
  // The player's content area is the page: same column and styles as a render, scrolling on its own.
  return (
    <div className="narr-doc narr-fade" tabIndex={0} aria-label="Card">
      <article className={mode === 'light' ? 'doc light' : 'doc'}>
        <div className="doc-main"><div className="body" ref={ref} /></div>
      </article>
    </div>
  )
}
