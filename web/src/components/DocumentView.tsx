import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { getJson, type FullRender } from '@/lib/data'
import { pad } from '@/lib/format'
import { mountVisuals, toHtml } from '@/render'
import { DocumentSkeleton, Message } from './States'

// scroll position per render, kept while the page is open
const scrollMemory = new Map<string, number>()

function Body({ markdown, onReady }: { markdown: string; onReady: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = ref.current!
    let cancelled = false
    let cleanup = () => {}
    el.innerHTML = toHtml(markdown) // safe: raw HTML is disabled in the markdown renderer
    onReady()
    mountVisuals(el, () => cancelled).then((done) => {
      if (cancelled) return done()
      cleanup = done
      onReady()
    })
    return () => ((cancelled = true), cleanup())
  }, [markdown]) // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="body" ref={ref} />
}

export function DocumentView({ renderId, sessionId, sessionName }: { renderId: string; sessionId: string; sessionName: string }) {
  const [state, setState] = useState<{ doc?: FullRender; error?: 'missing' | 'failed' }>({})
  const [attempt, setAttempt] = useState(0)
  const scroller = useRef<HTMLDivElement>(null)
  const touched = useRef(false)

  useEffect(() => {
    let stale = false
    setState((s) => ({ doc: s.doc })) // keep the old document on screen to avoid layout jumps
    getJson<FullRender>(`/api/renders/${encodeURIComponent(renderId)}`)
      .then((doc) => !stale && setState(doc.session_id === sessionId ? { doc } : { error: 'missing' }))
      .catch((e) => !stale && setState({ error: e.status === 404 ? 'missing' : 'failed' }))
    return () => void (stale = true)
  }, [renderId, sessionId, attempt])

  const { doc, error } = state

  useLayoutEffect(() => {
    touched.current = false
  }, [doc?.id])

  // restore now and again once diagrams have taken their space, unless the reader already scrolled
  const restore = () => {
    if (doc && !touched.current && scroller.current) scroller.current.scrollTop = scrollMemory.get(doc.id) ?? 0
  }
  const userScrolled = () => void (touched.current = true)

  return (
    <div
      ref={scroller}
      className="h-full overflow-y-auto px-3 py-5 sm:px-6"
      tabIndex={0}
      onWheel={userScrolled}
      onTouchStart={userScrolled}
      onPointerDown={userScrolled}
      onKeyDown={userScrolled}
      onScroll={(e) => {
        if (doc && touched.current) scrollMemory.set(doc.id, e.currentTarget.scrollTop)
      }}
    >
      {error === 'missing' ? (
        <Message title="Render not found">This link does not match a saved render. Pick a session from the list.</Message>
      ) : error ? (
        <Message title="Could not load this render" action={<Button onClick={() => setAttempt((a) => a + 1)}>Try again</Button>}>
          Check that the server is running.
        </Message>
      ) : !doc ? (
        <DocumentSkeleton />
      ) : (
        <article className="doc" key={doc.id}>
          <div className="band">
            <span>DOCS / {pad(doc.number)}</span>
            <small>{sessionName}</small>
          </div>
          <div className="doc-main">
            {doc.section && <p className="eyebrow">{doc.section}</p>}
            <h1 className="doc-title">{doc.title}</h1>
            {doc.subtitle && <p className="subtitle">{doc.subtitle}</p>}
            <hr className="head-rule" />
            <Body markdown={doc.markdown} onReady={restore} />
          </div>
          <div className="band foot">End of section — {pad(doc.number)}</div>
        </article>
      )}
    </div>
  )
}
