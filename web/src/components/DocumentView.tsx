import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Moon, Sun } from 'lucide-react'
import { getJson, renderUrl, type FullRender } from '@/lib/data'
import { Article } from './Article'
import type { Mode } from '@/render/theme'
import { DocumentSkeleton, Message } from './States'

// scroll position per render, kept while the page is open
const scrollMemory = new Map<string, number>()

type Props = {
  renderId: string; sessionId: string; sessionName: string
  latestVersion?: number // changes when the render is edited, so it is fetched again
  oldVersion?: number // set while the reader is looking at an earlier version
  mode: Mode; onMode: () => void
}

export function DocumentView({ renderId, sessionId, sessionName, latestVersion, oldVersion, mode, onMode }: Props) {
  const [state, setState] = useState<{ doc?: FullRender; error?: 'missing' | 'failed' }>({})
  const [attempt, setAttempt] = useState(0)
  const scroller = useRef<HTMLDivElement>(null)
  const touched = useRef(false)

  useEffect(() => {
    let stale = false
    setState((s) => ({ doc: s.doc })) // keep the old document on screen to avoid layout jumps
    getJson<FullRender>(renderUrl(renderId, oldVersion))
      .then((doc) => !stale && setState(doc.session_id === sessionId ? { doc } : { error: 'missing' }))
      .catch((e) => !stale && setState({ error: e.status === 404 ? 'missing' : 'failed' }))
    return () => void (stale = true)
  }, [renderId, sessionId, attempt, latestVersion, oldVersion])

  const { doc, error } = state

  useLayoutEffect(() => {
    touched.current = false
  }, [doc?.id, doc?.version])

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
        <>
          <div className="sticky top-0 z-10 flex justify-end pb-2">
            <Button variant="outline" size="icon-sm" aria-label={mode === 'dark' ? 'Render in light mode' : 'Render in dark mode'} title={mode === 'dark' ? 'Light render' : 'Dark render'} onClick={onMode}>
              {mode === 'dark' ? <Sun /> : <Moon />}
            </Button>
          </div>
          <Article key={`${doc.id}:${doc.version}`} doc={doc} sessionName={sessionName} mode={mode} onLayout={restore} />
        </>
      )}
    </div>
  )
}
