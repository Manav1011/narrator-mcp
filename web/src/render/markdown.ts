import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js/lib/common'

// html:false keeps agent content from injecting markup; breaks:true keeps single line breaks
const md = new MarkdownIt({ html: false, breaks: true, linkify: false })
const esc = md.utils.escapeHtml

export type VizKind = 'mermaid' | 'vega-lite'
export type Block = { block: number; line: number; type: VizKind; source: string }

const langOf = (info: string) => info.trim().split(/\s+/)[0].toLowerCase()
const isViz = (lang: string): lang is VizKind => lang === 'mermaid' || lang === 'vega-lite'

/** Callouts (> [!NOTE]) and task lists (- [ ]). */
md.core.ruler.before('inline', 'callouts_tasks', (state) => {
  const t = state.tokens
  for (let i = 0; i + 2 < t.length; i++) {
    const inline = t[i + 2]
    if (t[i + 1].type !== 'paragraph_open' || inline.type !== 'inline') continue
    if (t[i].type === 'blockquote_open') {
      const m = inline.content.match(/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\][ \t]*(\n|$)?/)
      if (!m) continue
      inline.content = inline.content.slice(m[0].length)
      t[i].attrSet('class', `callout ${m[1].toLowerCase()}`)
      t[i].meta = { callout: m[1] }
    } else if (t[i].type === 'list_item_open') {
      const m = inline.content.match(/^\[([ xX])\] /)
      if (!m) continue
      inline.content = inline.content.slice(m[0].length)
      t[i].attrSet('class', 'task')
      t[i].meta = { task: m[1] === ' ' ? 'open' : 'done' }
    }
  }
})

md.renderer.rules.blockquote_open = (tokens, i, opts, _env, self) => {
  const label = (tokens[i].meta as any)?.callout
  return self.renderToken(tokens, i, opts) + (label ? `<p class="label">${label}</p>` : '')
}
md.renderer.rules.list_item_open = (tokens, i, opts, _env, self) => {
  const task = (tokens[i].meta as any)?.task
  const box = task
    ? `<input type="checkbox" disabled aria-label="${task === 'done' ? 'Done' : 'Not done'}"${task === 'done' ? ' checked' : ''}>`
    : ''
  return self.renderToken(tokens, i, opts) + box
}
md.renderer.rules.link_open = (tokens, i, opts, _env, self) => {
  tokens[i].attrSet('target', '_blank')
  tokens[i].attrSet('rel', 'noopener noreferrer')
  return self.renderToken(tokens, i, opts)
}
md.renderer.rules.table_open = () => '<div class="table-wrap"><table>'
md.renderer.rules.table_close = () => '</table></div>'

const card = (label: string, lang: string, body: string) =>
  `<div class="card"><div class="card-head"><span>${label}</span><span>${esc(lang.toUpperCase())}</span></div>${body}</div>`

md.renderer.rules.fence = (tokens, i) => {
  const lang = langOf(tokens[i].info)
  const source = tokens[i].content
  if (isViz(lang))
    return card(lang === 'mermaid' ? 'DIAGRAM' : 'CHART', lang,
      `<div class="viz" data-kind="${lang}" data-src="${esc(source)}"></div>`)
  const code = hljs.getLanguage(lang) ? hljs.highlight(source, { language: lang }).value : esc(source)
  return card('CODE', lang, `<pre><code>${code}</code></pre>`)
}
md.renderer.rules.code_block = (tokens, i) => card('CODE', '', `<pre><code>${esc(tokens[i].content)}</code></pre>`)

export const toHtml = (source: string) => md.render(source)

/** Diagram and chart blocks, numbered by their position among all fenced blocks. */
export function vizBlocks(source: string): Block[] {
  return md
    .parse(source, {})
    .filter((t) => t.type === 'fence')
    .flatMap((t, i) => {
      const type = langOf(t.info)
      return isViz(type) ? [{ block: i + 1, line: t.map![0] + 1, type, source: t.content }] : []
    })
}
