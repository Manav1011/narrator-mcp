// The page the server prints to PDF: only the document, no dashboard.
import { createRoot } from 'react-dom/client'
import { Article } from '@/components/Article'
import { getJson, type Doc, type Session } from '@/lib/data'
import { bodyOf, type NarrationDetail } from '@/lib/narration'
import './print.css'

const params = new URLSearchParams(location.search)
const mode = params.get('theme') === 'light' ? 'light' : 'dark'
const narrationId = params.get('narration')
const stepId = params.get('step')

// a narration's markdown card prints like a render: the card's text is the whole document
const loaded: Promise<Doc> = !narrationId ? Promise.reject(new Error('No narration'))
  : stepId
    ? getJson<NarrationDetail>(`/api/narrations/${encodeURIComponent(narrationId)}`).then((n) => {
        const step = n.steps.find((s) => s.id === stepId)
        return { id: narrationId, number: n.number, title: n.title, session_id: n.session_id, markdown: step?.markdown ?? '' }
      })
    // a whole narration: its markdown, without the title line that the page already shows
    : Promise.all([
        getJson<NarrationDetail>(`/api/narrations/${encodeURIComponent(narrationId)}`),
        fetch(`/api/narrations/${encodeURIComponent(narrationId)}/markdown`).then((res) => {
          if (!res.ok) throw new Error(String(res.status))
          return res.text()
        }),
      ]).then(([n, markdown]) => ({
        id: narrationId, number: n.number, title: n.title, session_id: n.session_id, markdown: bodyOf(markdown),
      }))

Promise.all([loaded, getJson<Session[]>('/api/sessions')]).then(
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
