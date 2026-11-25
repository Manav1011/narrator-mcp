// Shared by the viewer and the validator, so both judge content the same way.
import mermaid from 'mermaid'
import '@fontsource/ubuntu/400.css'
import '@fontsource/ubuntu/500.css'
import '@fontsource/ubuntu/700.css'
import '@fontsource/ubuntu-mono/400.css'
import { renderChart } from './chart'
import { toHtml, vizBlocks, type VizKind } from './markdown'
import { mermaidTheme } from './theme'
import './document.css'

export { toHtml }

mermaid.initialize({
  startOnLoad: false, securityLevel: 'strict', suppressErrorRendering: true,
  // 'classic' is the flat look; the newer default adds gradients and shadows
  theme: 'base', look: 'classic', themeVariables: mermaidTheme,
  flowchart: { nodeSpacing: 30, rankSpacing: 36, padding: 8 },
})

const loadFonts = () =>
  Promise.all(['400', '500', '700'].map((w) => document.fonts.load(`${w} 16px Ubuntu`)))

let counter = 0

async function renderDiagram(el: HTMLElement, source: string) {
  if (source.includes('%%{') || source.trimStart().startsWith('---'))
    throw new Error('Mermaid directives (%%{...}%%) and frontmatter config are not allowed.')
  const { svg } = await mermaid.render(`mmd-${++counter}`, source)
  el.innerHTML = svg
  // never shrink below 80% (small labels get unreadable); wider diagrams scroll in their card
  const drawn = el.querySelector('svg')
  const width = drawn?.viewBox.baseVal?.width
  if (drawn && width) drawn.style.minWidth = `${Math.round(width * 0.8)}px`
}

const renderViz = async (el: HTMLElement, kind: VizKind, source: string) =>
  kind === 'mermaid' ? renderDiagram(el, source) : renderChart(el, source)

const message = (e: unknown) => String((e as Error)?.message ?? e).slice(0, 1500)

/** Draws every diagram and chart under root. A broken block shows an error card. */
export async function mountVisuals(root: HTMLElement, cancelled: () => boolean = () => false) {
  const cleanups: (() => void)[] = []
  await loadFonts()
  for (const el of root.querySelectorAll<HTMLElement>('.viz')) {
    if (cancelled()) break
    try {
      const done = await renderViz(el, el.dataset.kind as VizKind, el.dataset.src!)
      if (done) cleanups.push(done)
    } catch (e) {
      el.innerHTML = ''
      const box = el.appendChild(document.createElement('div'))
      box.className = 'viz-error'
      box.textContent = `This block could not be rendered.\n${message(e)}`
    }
  }
  return () => cleanups.forEach((f) => f())
}

export type RenderError = { block: number; type: string; line: number; message: string }

const MAX_BLOCKS = 30

export async function validate(source: string): Promise<RenderError[]> {
  const blocks = vizBlocks(source)
  if (blocks.length > MAX_BLOCKS)
    return [{ block: 0, type: 'document', line: 1, message: `Too many diagram and chart blocks (max ${MAX_BLOCKS}).` }]
  await loadFonts()
  const errors: RenderError[] = []
  const host = document.body.appendChild(document.createElement('div'))
  host.className = 'doc'
  host.innerHTML = toHtml(source) // the whole document must convert too
  host.replaceChildren()
  for (const b of blocks) {
    const el = host.appendChild(document.createElement('div'))
    try {
      const done = await renderViz(el, b.type, b.source)
      done?.()
    } catch (e) {
      errors.push({ block: b.block, type: b.type, line: b.line, message: message(e) })
    }
    el.remove()
  }
  host.remove()
  return errors
}
