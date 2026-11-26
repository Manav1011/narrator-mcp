import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { getJson, readKey, type Session, type Summary } from './data'
import { load, save } from './storage'

/** 'all' follows every session, a session id follows one, null means following is paused. */
export type Follow = string | null
export type Route = { sessionId?: string; renderId?: string }

export const pathFor = (r: Route) =>
  !r.sessionId ? '/' : r.renderId ? `/s/${r.sessionId}/r/${r.renderId}` : `/s/${r.sessionId}`

function parsePath(path: string): Route {
  const m = path.match(/^\/s\/([^/]+)(?:\/r\/([^/]+))?\/?$/)
  return m ? { sessionId: m[1], renderId: m[2] } : {}
}

type Nav = { route: Route; follow: Follow | undefined } // undefined = decide once data has loaded

const readLocation = (): Nav => {
  const route = parsePath(location.pathname)
  const stored = history.state?.follow as Follow | undefined
  const follow = stored !== undefined ? stored : !route.sessionId ? 'all' : !route.renderId ? route.sessionId : undefined
  return { route, follow }
}

export function useDashboard() {
  const [data, setData] = useState<{ sessions: Session[]; renders: Summary[] } | null>(null)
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
      const [renders, sessions] = await Promise.all([
        getJson<Summary[]>('/api/renders'),
        getJson<Session[]>('/api/sessions'),
      ])
      if (request !== latestRequest.current) return // ignore stale replies
      setData({ sessions, renders })
      setConnected(true)
    } catch {
      setConnected(false)
    }
  }, [])

  useEffect(() => {
    const events = new EventSource('/events')
    events.onopen = () => (setConnected(true), refresh()) // refetch so nothing is missed
    events.onmessage = () => refresh()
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

  const renders = data?.renders // newest first
  const latestOf = useCallback(
    (sessionId?: string) => renders?.find((r) => !sessionId || r.session_id === sessionId),
    [renders],
  )

  // A shared link counts as choosing that render: follow only if it is the session's latest.
  // While following, jump to whatever is newest.
  useEffect(() => {
    if (!data) return
    const { route, follow } = nav
    if (follow === undefined)
      return go(route, latestOf(route.sessionId)?.id === route.renderId ? route.sessionId! : null, true)
    if (follow === null) return
    const target = latestOf(follow === 'all' ? undefined : follow)
    if (target && target.id !== route.renderId)
      go({ sessionId: target.session_id, renderId: target.id }, follow, true)
  }, [data, nav, go, latestOf])

  useEffect(() => {
    if (!renders) return
    const current = renders.find((r) => r.id === nav.route.renderId)
    setRead((old) => {
      if (!old) return new Set(renders.map(readKey)) // first visit: nothing is unread
      return current && !old.has(readKey(current)) ? new Set(old).add(readKey(current)) : old
    })
  }, [renders, nav.route.renderId])
  useEffect(() => {
    if (read) save('read', [...read])
  }, [read])

  const unread = useMemo(
    () => new Set((renders ?? []).filter((r) => read && !read.has(readKey(r))).map((r) => r.id)),
    [renders, read],
  )

  const openSession = useCallback(
    (id: string) => go({ sessionId: id, renderId: latestOf(id)?.id }, id),
    [go, latestOf],
  )
  const openRender = useCallback(
    (r: Summary) =>
      go({ sessionId: r.session_id, renderId: r.id }, latestOf(r.session_id)?.id === r.id ? r.session_id : null),
    [go, latestOf],
  )

  return { data, connected, route: nav.route, follow: nav.follow, unread, openSession, openRender, latestOf }
}

export type Dashboard = ReturnType<typeof useDashboard>
