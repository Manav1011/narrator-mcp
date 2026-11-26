import { useLayoutEffect, useRef } from 'react'
import type { FullRender } from '@/lib/data'
import { pad } from '@/lib/format'
import { mountVisuals, toHtml } from '@/render'

/** onLayout runs when the text is in place and again (done = true) once diagrams and charts are drawn. */
type OnLayout = (done: boolean) => void

function Body({ markdown, onLayout }: { markdown: string; onLayout?: OnLayout }) {
  const ref = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = ref.current!
    let cancelled = false
    let cleanup = () => {}
    el.innerHTML = toHtml(markdown) // safe: raw HTML is disabled in the markdown renderer
    onLayout?.(false)
    mountVisuals(el, () => cancelled).then((done) => {
      if (cancelled) return done()
      cleanup = done
      onLayout?.(true)
    })
    return () => ((cancelled = true), cleanup())
  }, [markdown]) // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="body" ref={ref} />
}

/** The document itself, shared by the dashboard and the PDF page. */
export function Article({ doc, sessionName, onLayout }: { doc: FullRender; sessionName: string; onLayout?: OnLayout }) {
  return (
    <article className="doc">
      <div className="band">
        <span>DOCS / {pad(doc.number)}</span>
        <small>{sessionName}</small>
      </div>
      <div className="doc-main">
        {doc.section && <p className="eyebrow">{doc.section}</p>}
        <h1 className="doc-title">{doc.title}</h1>
        {doc.subtitle && <p className="subtitle">{doc.subtitle}</p>}
        <hr className="head-rule" />
        <Body markdown={doc.markdown} onLayout={onLayout} />
      </div>
      <div className="band foot">End of section — {pad(doc.number)}</div>
    </article>
  )
}
