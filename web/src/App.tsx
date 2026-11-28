import { useEffect, useState, useSyncExternalStore } from 'react'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { SidebarInset, SidebarProvider } from '@/components/ui/sidebar'
import { DocumentView } from '@/components/DocumentView'
import { HistoryList } from '@/components/HistoryList'
import { NarrationPlayer } from '@/components/NarrationPlayer'
import { SearchPalette } from '@/components/SearchPalette'
import { SessionsSidebar } from '@/components/SessionsSidebar'
import { DocumentSkeleton, Message, NoSessions } from '@/components/States'
import { TopBar } from '@/components/TopBar'
import { useStored } from '@/lib/storage'
import type { Mode } from '@/render/theme'
import { isNarration, useDashboard } from '@/lib/useDashboard'

function useMediaQuery(query: string) {
  return useSyncExternalStore(
    (onChange) => {
      const m = matchMedia(query)
      m.addEventListener('change', onChange)
      return () => m.removeEventListener('change', onChange)
    },
    () => matchMedia(query).matches,
  )
}

export default function App() {
  const dash = useDashboard()
  const { data, connected, tick, route, follow, unread, openItem, pauseFollow, latestOf } = dash
  const [searching, setSearching] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useStored('sidebar', true)
  const [historyOpen, setHistoryOpen] = useStored('history', true)
  const [historyDrawer, setHistoryDrawer] = useState(false)
  // one colour mode for the whole site, toggled from the top bar
  const [mode, setMode] = useStored<Mode>('mode', 'dark')
  useEffect(() => { document.documentElement.classList.toggle('dark', mode === 'dark') }, [mode])
  // an earlier version being viewed; it applies only to the render it was picked on
  const [picked, setPicked] = useState<{ renderId: string; version: number }>()
  const wide = useMediaQuery('(min-width: 1100px)')
  // while a narration is open the right column also holds its points; the player draws them into this slot
  const narrating = isNarration(route.itemId)
  const [panelTab, setPanelTab] = useState<'points' | 'history'>('points')
  const [pointsSlot, setPointsSlot] = useState<HTMLDivElement | null>(null)

  const session = data?.sessions.find((s) => s.id === route.sessionId)
  const renders = data?.items.filter((r) => r.session_id === route.sessionId) ?? [] // newest first
  const index = renders.findIndex((r) => r.id === route.itemId)
  const current = renders[index]
  const oldVersion = picked && picked.renderId === current?.id ? picked.version : undefined
  useEffect(() => (setPicked(undefined), setPanelTab('points')), [route.itemId])
  const older = index >= 0 ? renders[index + 1] : undefined
  const newer = index > 0 ? renders[index - 1] : undefined
  // Latest is available when we are behind, or when following is paused or covers all sessions
  const latest = renders[0] && (index !== 0 || follow !== route.sessionId) ? renders[0] : undefined
  const missed = follow === null ? data?.items.find((r) => unread.has(r.id)) : undefined

  const toggleHistory = () => (wide ? setHistoryOpen(!historyOpen) : setHistoryDrawer((o) => !o))
  const goLatest = () => latestOf(route.sessionId) && openItem(latestOf(route.sessionId)!)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        return setSearching((s) => !s)
      }
      const typing = (e.target as HTMLElement).closest?.('input, textarea, select, [contenteditable=true]')
      if (typing || e.ctrlKey || e.metaKey || e.altKey || document.querySelector('[role=dialog], [role=menu]')) return
      if (e.key === '[' && older) openItem(older)
      else if (e.key === ']' && newer) openItem(newer)
      else if (e.key.toLowerCase() === 'l') goLatest()
      else if (e.key.toLowerCase() === 'h') toggleHistory()
    }
    addEventListener('keydown', onKey)
    return () => removeEventListener('keydown', onKey)
  })

  const history = (
    <HistoryList
      renders={renders}
      currentId={route.itemId}
      unread={unread}
      onOpen={(r) => (openItem(r), setHistoryDrawer(false))}
    />
  )
  const panel = !narrating ? history : (
    <>
      <div className="flex gap-1 border-b p-1" role="group" aria-label="Side panel">
        {(['points', 'history'] as const).map((tab) => (
          <Button key={tab} size="sm" variant={panelTab === tab ? 'secondary' : 'ghost'} aria-pressed={panelTab === tab}
            className="h-7 flex-1 text-xs capitalize" onClick={() => setPanelTab(tab)}>
            {tab}
          </Button>
        ))}
      </div>
      {panelTab === 'points' ? <div ref={setPointsSlot} className="flex min-h-0 flex-1 flex-col" /> : history}
    </>
  )

  const content = !data ? (
    connected ? (
      <div className="p-5"><DocumentSkeleton /></div>
    ) : (
      <Message title="Server disconnected">Start it with python server.py. This page reconnects by itself.</Message>
    )
  ) : data.sessions.length === 0 ? (
    <NoSessions />
  ) : route.sessionId && !session ? (
    <Message title="Session not found">This link does not match a saved session. Pick one from the list.</Message>
  ) : narrating && session ? (
    <NarrationPlayer
      key={route.itemId}
      narrationId={route.itemId!}
      sessionId={session.id}
      sessionName={session.name}
      tick={tick}
      mode={mode}
      pointsSlot={pointsSlot}
      onStart={pauseFollow}
    />
  ) : route.itemId && session ? (
    <DocumentView
      renderId={route.itemId}
      sessionId={session.id}
      sessionName={session.name}
      latestVersion={current?.version}
      oldVersion={oldVersion}
      mode={mode}
    />
  ) : session ? (
    <Message title="No renders yet">This session has not rendered anything. New renders appear here.</Message>
  ) : (
    <Message title="No renders yet">Pick a session, or wait for an agent to render something.</Message>
  )

  return (
    <SidebarProvider
      open={sidebarOpen}
      onOpenChange={setSidebarOpen}
      style={{ '--sidebar-width': '212px' } as React.CSSProperties}
      className="h-svh min-h-0 overflow-hidden"
    >
      <SessionsSidebar dash={dash} onSearch={() => setSearching(true)} />
      <SidebarInset className="min-h-0 min-w-0">
        <TopBar
          session={session}
          current={current}
          position={renders.length - index}
          total={renders.length}
          oldVersion={oldVersion}
          onVersion={(version) => setPicked(version ? { renderId: current!.id, version } : undefined)}
          onOlder={older && (() => openItem(older))}
          onNewer={newer && (() => openItem(newer))}
          onLatest={latest && goLatest}
          onHistory={toggleHistory}
          mode={mode}
          onMode={() => setMode(mode === 'dark' ? 'light' : 'dark')}
        />
        {!connected && data && (
          <p role="alert" className="border-b border-primary bg-card px-4 py-2 text-sm text-red-text">
            Server disconnected. Reconnecting…
          </p>
        )}
        {oldVersion && (
          <div role="status" className="flex items-center justify-between gap-3 border-b bg-card px-4 py-2 text-sm">
            <span>Viewing version {oldVersion} of {current!.version}</span>
            <Button size="sm" variant="outline" onClick={() => setPicked(undefined)}>Back to latest version</Button>
          </div>
        )}
        <div className="flex min-h-0 flex-1">
          <div className="relative min-w-0 flex-1">
            {content}
            {missed && (
              <Button
                // the player's controls are at the bottom, so the notice moves to the top there
                className={`absolute left-1/2 z-20 -translate-x-1/2 shadow-lg ${narrating ? 'top-3' : 'bottom-5'}`}
                onClick={() => openItem(missed)}
              >
                {missed.kind === 'narration' ? 'New narration' : missed.version > 1 ? 'Updated render' : 'New render'}
              </Button>
            )}
          </div>
          {wide && historyOpen && (
            <aside className="flex w-[216px] shrink-0 flex-col border-l" aria-label={narrating ? 'Points and history' : 'History'}>
              {!narrating && <h2 className="border-b px-3 py-2 text-[11px] font-bold text-muted-foreground">HISTORY</h2>}
              {panel}
            </aside>
          )}
        </div>
      </SidebarInset>
      {!wide && (
        <Sheet open={historyDrawer} onOpenChange={setHistoryDrawer}>
          <SheetContent className="w-[300px] gap-0">
            <SheetHeader className="border-b">
              <SheetTitle>{narrating ? 'Points and history' : 'History'}</SheetTitle>
              <SheetDescription className="sr-only">Past renders in this session</SheetDescription>
            </SheetHeader>
            {panel}
          </SheetContent>
        </Sheet>
      )}
      <SearchPalette dash={dash} open={searching} onOpenChange={setSearching} />
    </SidebarProvider>
  )
}
