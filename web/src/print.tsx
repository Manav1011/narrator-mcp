// The page the server prints to PDF: only the document, no dashboard.
import { createRoot } from 'react-dom/client'
import { Article } from '@/components/Article'
import { getJson, renderUrl, type FullRender, type Session } from '@/lib/data'
import './print.css'

const params = new URLSearchParams(location.search)
const id = params.get('id') ?? ''
const mode = params.get('theme') === 'light' ? 'light' : 'dark'

Promise.all([getJson<FullRender>(renderUrl(id, Number(params.get('version')) || undefined)), getJson<Session[]>('/api/sessions')]).then(
  ([doc, sessions]) =>
    createRoot(document.getElementById('root')!).render(
      <Article
        doc={doc}
        sessionName={sessions.find((s) => s.id === doc.session_id)?.name ?? ''}
        mode={mode}
        onLayout={(done) => {
          if (done) document.body.dataset.ready = 'true'
        }}
      />,
    ),
)
