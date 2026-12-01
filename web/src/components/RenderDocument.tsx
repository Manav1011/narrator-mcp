import { useEffect, useState } from 'react'
import { Article } from '@/components/Article'
import { DocumentSkeleton, Message } from '@/components/States'
import type { Doc } from '@/lib/data'
import { bodyOf, type NarrationDetail } from '@/lib/narration'
import type { Mode } from '@/render/theme'

type View = { status: 'loading' } | { status: 'missing' } | { status: 'error' } | { status: 'ready'; doc: Doc }

/** The whole render on one page, in order: the Read view. The markdown is the server's, the same as the download. */
export function RenderDocument({ narrationId, sessionId, sessionName, tick, mode }: {
  narrationId: string; sessionId: string; sessionName: string; tick: number; mode: Mode
}) {
  const [view, setView] = useState<View>({ status: 'loading' })

  // fetch on open and whenever the live feed says something changed
  useEffect(() => {
    const base = `/api/narrations/${encodeURIComponent(narrationId)}`
    Promise.all([fetch(base), fetch(`${base}/markdown`)])
      .then(async ([detailRes, markdownRes]) => {
        if (detailRes.status === 404) return setView({ status: 'missing' })
        if (!detailRes.ok || !markdownRes.ok) throw new Error('request failed')
        const detail: NarrationDetail = await detailRes.json()
        if (detail.session_id !== sessionId) return setView({ status: 'missing' })
        const markdown = bodyOf(await markdownRes.text())
        setView({
          status: 'ready',
          doc: { id: detail.id, session_id: detail.session_id, number: detail.number, title: detail.title, markdown },
        })
      })
      .catch(() => setView((old) => (old.status === 'ready' ? old : { status: 'error' })))
  }, [narrationId, sessionId, tick])

  if (view.status === 'missing') return <Message title="Not found">This render does not exist in this session.</Message>
  if (view.status === 'error') return <Message title="Could not open this render">Check that the server is running, then reload.</Message>
  if (view.status === 'loading') return <div className="p-5"><DocumentSkeleton /></div>

  return (
    <div className="h-full overflow-y-auto">
      <Article doc={view.doc} sessionName={sessionName} mode={mode} />
    </div>
  )
}
