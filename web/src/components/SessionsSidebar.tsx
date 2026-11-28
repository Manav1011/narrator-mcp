import { ChevronRight, Play, Search } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Kbd } from '@/components/ui/kbd'
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupLabel, SidebarHeader,
  SidebarMenu, SidebarMenuButton, SidebarMenuItem, SidebarMenuSkeleton, SidebarMenuSub,
  SidebarMenuSubButton, SidebarMenuSubItem, useSidebar,
} from '@/components/ui/sidebar'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { byDay, pad, time } from '@/lib/format'
import { useStored } from '@/lib/storage'
import { cn } from '@/lib/utils'
import type { Dashboard } from '@/lib/useDashboard'

export function SessionsSidebar({ dash, onSearch }: { dash: Dashboard; onSearch: () => void }) {
  const { data, connected, route, unread, openSession, openItem } = dash
  // sessions are collapsed until the reader expands them; the choice is remembered
  const [expanded, setExpanded] = useStored<string[]>('expanded', [])
  const toggle = (id: string) =>
    setExpanded(expanded.includes(id) ? expanded.filter((x) => x !== id) : [...expanded, id])
  const { setOpenMobile } = useSidebar()
  const unreadIn = (id: string) => data!.items.filter((r) => r.session_id === id && unread.has(r.id)).length

  return (
    <Sidebar>
      <SidebarHeader className="gap-2 border-b p-2">
        <div className="flex items-center gap-2 text-[13px] font-bold text-foreground">
          <span className="h-4 w-1 rounded-full bg-primary" aria-hidden />
          Agent Renderer
        </div>
        <Button variant="outline" size="sm" className="h-7 justify-start text-xs text-muted-foreground" onClick={onSearch}>
          <Search /> Search <Kbd className="ml-auto">Ctrl K</Kbd>
        </Button>
      </SidebarHeader>
      <SidebarContent className="gap-0">
        {!data && (
          <SidebarMenu className="p-2">
            {[0, 1, 2, 3].map((i) => <SidebarMenuItem key={i}><SidebarMenuSkeleton /></SidebarMenuItem>)}
          </SidebarMenu>
        )}
        {data?.sessions.length === 0 && <p className="p-4 text-sm text-muted-foreground">No sessions yet.</p>}
        {data && byDay(data.sessions, (s) => s.last_activity).map(([label, sessions]) => (
          <SidebarGroup key={label} className="px-1 py-1">
            <SidebarGroupLabel className="h-6 text-[11px]">{label}</SidebarGroupLabel>
            <SidebarMenu>
              {sessions.map((s) => {
                const count = unreadIn(s.id)
                const active = route.sessionId === s.id
                const open = expanded.includes(s.id)
                return (
                  <SidebarMenuItem key={s.id}>
                    <div className="flex items-start gap-0.5">
                      <button
                        type="button"
                        onClick={() => toggle(s.id)}
                        aria-expanded={open}
                        aria-label={`${open ? 'Hide' : 'Show'} renders in ${s.name}`}
                        className="mt-1.5 shrink-0 rounded p-0.5 text-muted-foreground outline-hidden hover:bg-sidebar-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <ChevronRight className={cn('size-3.5 transition-transform duration-150', open && 'rotate-90')} />
                      </button>
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <SidebarMenuButton
                            isActive={active}
                            aria-current={active ? 'true' : undefined}
                            onClick={() => (openSession(s.id), setOpenMobile(false))}
                            className="h-auto min-w-0 flex-1 flex-col items-stretch gap-0 border-l-2 border-transparent py-1 text-xs data-[active=true]:border-primary"
                          >
                            <span className="flex items-center gap-2">
                              <span className="min-w-0 flex-1 truncate text-foreground">{s.name}</span>
                              {count > 0 && <Badge aria-label={`${count} unread`}>{count}</Badge>}
                            </span>
                            <span className="flex justify-between gap-1 text-[11px] font-normal text-muted-foreground">
                              <span className="truncate">
                                {s.agent ?? 'Agent'} · {s.narration_count > 0
                                  ? `${s.render_count + s.narration_count} items` // both kinds; the longer wording gets cut off
                                  : `${s.render_count} ${s.render_count === 1 ? 'render' : 'renders'}`}
                              </span>
                              <span className="shrink-0">{time(s.last_activity)}</span>
                            </span>
                          </SidebarMenuButton>
                        </TooltipTrigger>
                        <TooltipContent side="right" className="font-mono">{s.id}</TooltipContent>
                      </Tooltip>
                    </div>
                    {open && (
                      <SidebarMenuSub aria-label={`Renders in ${s.name}`} className="mr-0 ml-2 gap-0 pr-0 pl-1.5">
                        {s.render_count === 0 && s.narration_count === 0 && <li className="px-2 py-1 text-xs text-muted-foreground">No renders yet.</li>}
                        {data.items.filter((r) => r.session_id === s.id).map((r) => (
                          <SidebarMenuSubItem key={r.id}>
                            <SidebarMenuSubButton asChild isActive={route.itemId === r.id}>
                              <button
                                type="button"
                                title={r.title}
                                aria-current={route.itemId === r.id ? 'page' : undefined}
                                onClick={() => (openItem(r), setOpenMobile(false))}
                                className="w-full gap-1.5 text-left text-xs data-[active=true]:text-foreground"
                              >
                                <span className="shrink-0 font-mono text-[11px] text-muted-foreground">#{pad(r.number)}</span>
                                {r.kind === 'narration' && <Play className="size-3 shrink-0 text-muted-foreground" aria-label="Narration" />}
                                <span className="min-w-0 flex-1 truncate">{r.title}</span>
                                {unread.has(r.id) && <span className="size-2 shrink-0 rounded-full bg-primary" aria-label="Unread" />}
                              </button>
                            </SidebarMenuSubButton>
                          </SidebarMenuSubItem>
                        ))}
                      </SidebarMenuSub>
                    )}
                  </SidebarMenuItem>
                )
              })}
            </SidebarMenu>
          </SidebarGroup>
        ))}
      </SidebarContent>
      <SidebarFooter className="border-t px-3 py-1.5">
        <p className="flex items-center gap-2 text-[11px] text-muted-foreground" role="status">
          <span className={connected ? 'size-2 rounded-full bg-foreground' : 'size-2 rounded-full border border-primary'} aria-hidden />
          {connected ? 'Connected' : 'Disconnected'}
        </p>
      </SidebarFooter>
    </Sidebar>
  )
}
