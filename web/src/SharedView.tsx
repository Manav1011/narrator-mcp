// A shared link: one render, shown as in the dashboard, with no way to the others.
import { Download, List, Loader2, Moon, Sun } from 'lucide-react'
import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { RenderView } from '@/components/RenderView'
import { DocumentSkeleton, Message } from '@/components/States'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { getJson } from '@/lib/data'
import { downloadRender, pad } from '@/lib/format'
import { useStored } from '@/lib/storage'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { useVideoExport } from '@/components/VideoExport'
import type { Mode } from '@/render/theme'

type Shared = { id: string; session_id: string; session_name: string; number: number; title: string }

export function SharedView({ id }: { id: string }) {
  const [item, setItem] = useState<Shared>()
  const [error, setError] = useState<'missing' | 'failed'>()
  const [tick, setTick] = useState(0) // bumped when this item changes, so it is fetched again
  const [mode, setMode] = useStored<Mode>('mode', 'dark')
  useEffect(() => { document.documentElement.classList.toggle('dark', mode === 'dark') }, [mode])
  const wide = useMediaQuery('(min-width: 900px)')
  const [drawer, setDrawer] = useState(false)
  const [pointsSlot, setPointsSlot] = useState<HTMLDivElement | null>(null)
  const [exporting, setExporting] = useState(false)
  const video = useVideoExport(mode)

  useEffect(() => {
    const events = new EventSource('/events')
    events.onopen = () => setTick((t) => t + 1) // also after a reconnect, so nothing is missed
    events.onmessage = (message) => {
      const event = JSON.parse(message.data)
      if (event.id === id) setTick((t) => t + 1)
    }
    return () => events.close()
  }, [id])

  useEffect(() => {
    let stale = false
    getJson<Shared>(`/api/shared/${encodeURIComponent(id)}`)
      .then((found) => !stale && (setItem(found), setError(undefined)))
      .catch((e) => !stale && setError(e.status === 404 ? 'missing' : 'failed'))
    return () => void (stale = true)
  }, [id, tick])

  useEffect(() => { if (item) document.title = item.title }, [item])

  if (!item)
    return (
      <div className="h-svh overflow-auto">
        {error === 'missing' ? <Message title="Not found">This link does not match anything that was shared.</Message>
          : error ? <Message title="Could not open this link">Check that the server is running, then reload.</Message>
          : <div className="p-5"><DocumentSkeleton /></div>}
      </div>
    )

  const download = async (kind: 'pdf' | 'markdown' | 'mp4') => {
    setExporting(true)
    if (kind === 'mp4') await video.start(item.id)
    else await downloadRender(item.id, kind, mode).catch(() => toast.error(`Could not download the ${kind === 'pdf' ? 'PDF' : 'markdown'}.`))
    setExporting(false)
  }

  return (
    <div className="flex h-svh flex-col overflow-hidden">
      <header className="flex min-h-10 items-center gap-2 border-b px-3 py-1">
        <h1 className="min-w-0 flex-1 truncate text-[13px]">#{pad(item.number)} {item.title}</h1>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon-sm" aria-label="Download menu" disabled={exporting}>
              {exporting ? <Loader2 className="animate-spin" /> : <Download />}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => void download('pdf')}>Download PDF</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => void download('markdown')}>Download markdown</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => void download('mp4')}>Download MP4</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <Button variant="ghost" size="icon-sm" aria-label={mode === 'dark' ? 'Light mode' : 'Dark mode'} onClick={() => setMode(mode === 'dark' ? 'light' : 'dark')}>
          {mode === 'dark' ? <Sun /> : <Moon />}
        </Button>
        {!wide && (
          <Button variant="ghost" size="icon-sm" aria-label="Show points" onClick={() => setDrawer(true)}><List /></Button>
        )}
      </header>
      <div className="flex min-h-0 flex-1">
        <main className="min-w-0 flex-1">
          <RenderView narrationId={item.id} sessionId={item.session_id} sessionName={item.session_name}
            tick={tick} mode={mode} pointsSlot={pointsSlot} onStart={() => {}} />
        </main>
        {wide && (
          <aside className="flex w-[216px] shrink-0 flex-col border-l" aria-label="Points">
            <h2 className="border-b px-3 py-2 text-[11px] font-bold text-muted-foreground">POINTS</h2>
            <div ref={setPointsSlot} className="flex min-h-0 flex-1 flex-col" />
          </aside>
        )}
      </div>
      {!wide && (
        <Sheet open={drawer} onOpenChange={setDrawer}>
          <SheetContent className="w-[300px] gap-0">
            <SheetHeader className="border-b">
              <SheetTitle>Points</SheetTitle>
              <SheetDescription className="sr-only">The points of this narration</SheetDescription>
            </SheetHeader>
            <div ref={setPointsSlot} className="flex min-h-0 flex-1 flex-col" />
          </SheetContent>
        </Sheet>
      )}
      {video.dialog}
    </div>
  )
}
