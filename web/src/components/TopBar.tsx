import { ChevronLeft, ChevronRight, Copy, Download, History, Loader2, Moon, Sun } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { SidebarTrigger } from '@/components/ui/sidebar'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { getJson, renderUrl, type FullRender, type Session, type Summary } from '@/lib/data'
import { copy, downloadFile, pad } from '@/lib/format'
import { isNarration, pathFor } from '@/lib/useDashboard'
import type { Mode } from '@/render/theme'
import { toast } from 'sonner'
import { exportVideo } from '@/lib/video'
import { CopyId } from './CopyId'

type Props = {
  session?: Session; current?: Summary; position: number; total: number
  oldVersion?: number; onVersion: (version?: number) => void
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

export function TopBar({ session, current, position, total, oldVersion, onVersion, onOlder, onNewer, onLatest, onHistory, mode, onMode }: Props) {
  const [exporting, setExporting] = useState(false)
  const exportFile = async (kind: 'pdf' | 'markdown') => {
    setExporting(true)
    await downloadFile(current!.id, oldVersion, kind, mode).catch(() => toast.error(`Could not download the ${kind === 'pdf' ? 'PDF' : 'markdown'}. Check that the server is running.`))
    setExporting(false)
  }
  const narration = isNarration(current?.id)
  const exportMp4 = async () => {
    setExporting(true)
    await exportVideo(current!.id, mode)
    setExporting(false)
  }
  const copyMarkdown = async () => {
    const full = await getJson<FullRender>(renderUrl(current!.id, oldVersion))
    copy(full.markdown, 'Markdown')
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
          {current.version > 1 && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="sm" aria-label="Version history" className="font-mono">v{oldVersion ?? current.version}</Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="max-h-72">
                {Array.from({ length: current.version }, (_, i) => current.version - i).map((v) => (
                  <DropdownMenuItem key={v} onSelect={() => onVersion(v === current.version ? undefined : v)}>
                    Version {v}{v === current.version && ' (latest)'}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="Download menu" disabled={exporting}>
                {exporting ? <Loader2 className="animate-spin" /> : <Download />}
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {narration ? (
                <DropdownMenuItem onSelect={() => void exportMp4()}>Download MP4</DropdownMenuItem>
              ) : (
                <>
                  <DropdownMenuItem onSelect={() => void exportFile('pdf')}>Download PDF</DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => void exportFile('markdown')}>Download markdown</DropdownMenuItem>
                </>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label="Copy menu"><Copy /></Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {!narration && <DropdownMenuItem onSelect={() => void copyMarkdown().catch(() => toast.error('Could not copy markdown'))}>Copy markdown</DropdownMenuItem>}
              <DropdownMenuItem onSelect={() => copy(current.id, narration ? 'Narration ID' : 'Render ID')}>Copy {narration ? 'narration' : 'render'} ID</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => copy(`${location.origin}${pathFor({ sessionId: current.session_id, itemId: current.id })}`, 'Link')}>Copy link</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      )}
      <IconButton label={mode === 'dark' ? 'Light mode' : 'Dark mode'} onClick={onMode}>{mode === 'dark' ? <Sun /> : <Moon />}</IconButton>
      <IconButton label="Show or hide history  H" onClick={onHistory}><History /></IconButton>
    </header>
  )
}
