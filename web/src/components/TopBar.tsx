import { ChevronLeft, ChevronRight, Copy, Download, History, Loader2, Moon, Share2, Sun } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { SidebarTrigger } from '@/components/ui/sidebar'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import type { Session } from '@/lib/data'
import { copy, copyShareLink, downloadRender, pad } from '@/lib/format'
import type { NarrationSummary } from '@/lib/narration'
import { pathFor } from '@/lib/useDashboard'
import type { Mode } from '@/render/theme'
import { toast } from 'sonner'
import { useVideoExport } from './VideoExport'
import { CopyId } from './CopyId'

type Props = {
  session?: Session; current?: NarrationSummary; position: number; total: number
  onOlder?: () => void; onNewer?: () => void; onLatest?: () => void; onHistory: () => void
  mode: Mode; onMode: () => void
}

function IconButton({ label, children, ...props }: React.ComponentProps<typeof Button> & { label: string }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label={label} {...props}>{children}</Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  )
}

export function TopBar({ session, current, position, total, onOlder, onNewer, onLatest, onHistory, mode, onMode }: Props) {
  const [exporting, setExporting] = useState(false)
  const video = useVideoExport(mode)
  const exportFile = async (kind: 'pdf' | 'markdown') => {
    setExporting(true)
    await downloadRender(current!.id, kind, mode).catch(() => toast.error(`Could not download the ${kind === 'pdf' ? 'PDF' : 'markdown'}. Check that the server is running.`))
    setExporting(false)
  }
  const exportMp4 = async () => {
    setExporting(true)
    await video.start(current!.id)
    setExporting(false)
  }
  return (
    <header className="flex min-h-10 flex-wrap items-center gap-x-2 border-b px-2 py-1">
      <SidebarTrigger aria-label="Show or hide sessions" />
      <div className="flex min-w-40 flex-1 items-center gap-2">
        <div className="min-w-0 truncate text-[13px]">
          {session && <span className="text-muted-foreground">{session.name}{current && ' / '}</span>}
          {current && <span className="text-foreground">#{pad(current.number)} {current.title}</span>}
        </div>
        {session && <CopyId id={session.id} label="Session ID" className="hidden shrink-0 text-[11px] lg:block" />}
      </div>
      {current && (
        <div className="order-last flex w-full items-center gap-1 sm:order-none sm:w-auto">
          <IconButton label="Previous render  [" disabled={!onOlder} onClick={onOlder}><ChevronLeft /></IconButton>
          <span className="text-xs whitespace-nowrap text-muted-foreground">{position} of {total}</span>
          <IconButton label="Next render  ]" disabled={!onNewer} onClick={onNewer}><ChevronRight /></IconButton>
          <Button size="sm" variant="outline" disabled={!onLatest} onClick={onLatest}>Latest</Button>
          <IconButton label="Copy share link" onClick={() => void copyShareLink(current.id)}><Share2 /></IconButton>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="Download menu" disabled={exporting}>
                {exporting ? <Loader2 className="animate-spin" /> : <Download />}
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => void exportFile('pdf')}>Download PDF</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void exportFile('markdown')}>Download markdown</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void exportMp4()}>Download MP4</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="Copy menu"><Copy /></Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => copy(current.id, 'Narration ID')}>Copy narration ID</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => copy(`${location.origin}${pathFor({ sessionId: current.session_id, itemId: current.id })}`, 'Link')}>Copy link</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      )}
      <IconButton label={mode === 'dark' ? 'Light mode' : 'Dark mode'} onClick={onMode}>{mode === 'dark' ? <Sun /> : <Moon />}</IconButton>
      <IconButton label="Show or hide history  H" onClick={onHistory}><History /></IconButton>
      {video.dialog}
    </header>
  )
}
