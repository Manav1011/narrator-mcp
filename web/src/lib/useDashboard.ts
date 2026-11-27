import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { getJson, readKey, type Item, type Session, type Summary } from './data'
import type { NarrationSummary } from './narration'
import { load, save } from './storage'

/** 'all' follows every session, a session id follows one, null means following is paused. */
export type Follow = string | null
export type Route = { sessionId?: string; itemId?: string }

export const isNarration = (id?: string) => !!id?.startsWith('n_')

export const pathFor = (r: Route) =>
  !r.sessionId ? '/' : r.itemId ? `/s/${r.sessionId}/${isNarration(r.itemId) ? 'n' : 'r'}/${r.itemId}` : `/s/${r.sessionId}`

function parsePath(path: string): Route {
  const m = path.match(/^\/s\/([^/]+)(?:\/[rn]\/([^/]+))?\/?$/)
  return m ? { sessionId: m[1], itemId: m[2] } : {}
}

type Nav = { route: Route; follow: Follow | undefined } // undefined = decide once data has loaded

const readLocation = (): Nav => {
  const route = parsePath(location.pathname)
  const stored = history.state?.follow as Follow | undefined
  const follow = stored !== undefined ? stored : !route.sessionId ? 'all' : !route.itemId ? route.sessionId : undefined
  return { route, follow }
}

export function useDashboard() {
  const [data, setData] = useState<{ sessions: Session[]; items: Item[] } | null>(null)
  // bumped on every live event; the narration player refetches on it
  const [tick, setTick] = useState(0)
  const [connected, setConnected] = useState(true)
  const [nav, setNav] = useState<Nav>(readLocation)
  // ponytail: read ids grow with history; switch to a per-session high-water mark if it gets large
  const [read, setRead] = useState<Set<string> | null>(() => {
    const ids = load<string[] | null>('read', null)
    return ids && new Set(ids)
  })
  const latestRequest = useRef(0)

  const refresh = useCallback(async () => {
    const request = ++latestRequest.current
    try {
      const [renders, sessions, narrations] = await Promise.all([
        getJson<Summary[]>('/api/renders'),
        getJson<Session[]>('/api/sessions'),
        getJson<NarrationSummary[]>('/api/narrations'),
      ])
      if (request !== latestRequest.current) return // ignore stale replies
      const items: Item[] = [
        ...renders.map((r) => ({ ...r, kind: 'render' as const })),
        ...narrations.map((n) => ({ ...n, version: 1, kind: 'narration' as const })),
      ].sort((x, y) => y.created_at.localeCompare(x.created_at)) // newest first
      setData({ sessions, items })
      setConnected(true)
    } catch {
      setConnected(false)
    }
  }, [])

  useEffect(() => {
    const events = new EventSource('/events')
    events.onopen = () => (setConnected(true), refresh(), setTick((t) => t + 1)) // refetch so nothing is missed
    events.onmessage = (message) => {
      if (!JSON.parse(message.data).audio) refresh() // a voice clip finishing changes nothing in the lists
      setTick((t) => t + 1)
    }
    events.onerror = () => setConnected(false)
    refresh()
    return () => events.close()
  }, [refresh])

  const go = useCallback((route: Route, follow: Follow, replace = false) => {
    history[replace ? 'replaceState' : 'pushState']({ follow }, '', pathFor(route))
    setNav({ route, follow })
  }, [])

  useEffect(() => {
    const onPop = () => setNav(readLocation())
    addEventListener('popstate', onPop)
    return () => removeEventListener('popstate', onPop)
  }, [])

  const items = data?.items // newest first
  const latestOf = useCallback(
    (sessionId?: string) => items?.find((r) => !sessionId || r.session_id === sessionId),
    [items],
  )

  // A shared link counts as choosing that render: follow only if it is the session's latest.
  // While following, jump to whatever is newest.
  useEffect(() => {
    if (!data) return
    const { route, follow } = nav
    if (follow === undefined)
      return go(route, latestOf(route.sessionId)?.id === route.itemId ? route.sessionId! : null, true)
    if (follow === null) return
    const target = latestOf(follow === 'all' ? undefined : follow)
    if (target && target.id !== route.itemId)
      go({ sessionId: target.session_id, itemId: target.id }, follow, true)
  }, [data, nav, go, latestOf])

  useEffect(() => {
    if (!items) return
    const current = items.find((r) => r.id === nav.route.itemId)
    setRead((old) => {
      if (!old) return new Set(items.map(readKey)) // first visit: nothing is unread
      return current && !old.has(readKey(current)) ? new Set(old).add(readKey(current)) : old
    })
  }, [items, nav.route.itemId])
  useEffect(() => {
    if (read) save('read', [...read])
  }, [read])

  const unread = useMemo(
    () => new Set((items ?? []).filter((r) => read && !read.has(readKey(r))).map((r) => r.id)),
    [items, read],
  )

  const openSession = useCallback(
    (id: string) => go({ sessionId: id, itemId: latestOf(id)?.id }, id),
    [go, latestOf],
  )
  const openItem = useCallback(
    (r: Summary) =>
      go({ sessionId: r.session_id, itemId: r.id }, latestOf(r.session_id)?.id === r.id ? r.session_id : null),
    [go, latestOf],
  )
  /** Stop following: used once a narration is playing, so something new never pulls the reader away. */
  const pauseFollow = useCallback(() => {
    history.replaceState({ follow: null }, '')
    setNav((old) => ({ ...old, follow: null }))
  }, [])

  return {
    data, connected, tick, route: nav.route, follow: nav.follow, unread,
    openSession, openItem, pauseFollow, latestOf,
  }
}

export type Dashboard = ReturnType<typeof useDashboard>
