import { useEffect, useState } from 'react'
import { mountVisuals, toHtml } from '@/render'

// These mirror video.py and video.css: the MP4 frame and its long-card timing.
export const CARD_PAGE_SECONDS = 4 // video.py: a card gets at least this long per screen
export const LONG_CARD_SCREENS = 2 // a card taller than this many screens is "long"
const FRAME_WIDTH = 1280 // video.py viewport
const FRAME_HEIGHT = 720
const BAND_HEIGHT = 40 // the video frame's top band, about this tall
const SUBTITLE_HEIGHT = 96 // video.css .video-subtitle

export const videoSeconds = (screens: number) => Math.round(screens * CARD_PAGE_SECONDS)
export const isLongScreens = (screens: number) => screens > LONG_CARD_SCREENS

/** Measures a markdown card in a hidden frame the size of the video's, one at a time. */
async function measure(markdown: string): Promise<number> {
  const frame = document.createElement('div')
  frame.setAttribute('aria-hidden', 'true')
  frame.style.cssText = `position:fixed;left:-20000px;top:0;width:${FRAME_WIDTH}px;height:${FRAME_HEIGHT}px;display:flex;flex-direction:column;overflow:hidden;visibility:hidden`
  frame.innerHTML =
    `<div style="height:${BAND_HEIGHT}px;flex-shrink:0"></div>` +
    '<div class="narr-doc" style="flex:1;min-height:0;overflow:hidden"><article class="doc"><div class="doc-main"><div class="body"></div></div></article></div>' +
    `<div style="height:${SUBTITLE_HEIGHT}px;flex-shrink:0"></div>`
  document.body.append(frame)
  let cleanup: (() => void) | undefined
  try {
    const scroller = frame.querySelector<HTMLElement>('.narr-doc')!
    const body = frame.querySelector<HTMLElement>('.body')!
    body.innerHTML = toHtml(markdown) // same as NarrationCard: raw HTML is disabled in the renderer
    cleanup = await mountVisuals(body, 'dark')
    await document.fonts.ready
    return Math.max(1, Math.ceil(scroller.scrollHeight / scroller.clientHeight))
  } finally {
    cleanup?.()
    frame.remove()
  }
}

const cache = new Map<string, Promise<number>>()
let queue: Promise<unknown> = Promise.resolve()

/** How many video screens a markdown card takes. Cached by step id and markdown; never blocks the page. */
export function cardScreens(stepId: string, markdown: string): Promise<number> {
  const key = `${stepId}\n${markdown}`
  let found = cache.get(key)
  if (!found) {
    found = queue.then(() => measure(markdown))
    queue = found.catch(() => {})
    found.catch(() => cache.delete(key))
    cache.set(key, found)
  }
  return found
}

/** The screens of a markdown card, or null until measured. */
export function useCardScreens(stepId: string | undefined, markdown: string | null | undefined): number | null {
  const [screens, setScreens] = useState<number | null>(null)
  useEffect(() => {
    setScreens(null)
    if (!stepId || markdown == null) return
    let alive = true
    cardScreens(stepId, markdown).then(
      (n) => alive && setScreens(n),
      () => {},
    )
    return () => {
      alive = false
    }
  }, [stepId, markdown])
  return screens
}
