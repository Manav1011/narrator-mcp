import { Search } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Kbd } from '@/components/ui/kbd'
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupLabel, SidebarHeader,
  SidebarMenu, SidebarMenuButton, SidebarMenuItem, SidebarMenuSkeleton, useSidebar,
} from '@/components/ui/sidebar'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { byDay, time } from '@/lib/format'
import type { Dashboard } from '@/lib/useDashboard'

export function SessionsSidebar({ dash, onSearch }: { dash: Dashboard; onSearch: () => void }) {
  const { data, connected, route, unread, openSession } = dash
  const { setOpenMobile } = useSidebar()
  const unreadIn = (id: string) => data!.renders.filter((r) => r.session_id === id && unread.has(r.id)).length

  return (
    <Sidebar>
      <SidebarHeader className="gap-3 border-b p-3">
        <div className="flex items-center gap-2 text-sm font-bold text-foreground">
          <span className="h-4 w-1 rounded-full bg-primary" aria-hidden />
          Agent Renderer
        </div>
        <Button variant="outline" size="sm" className="justify-start text-muted-foreground" onClick={onSearch}>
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
          <SidebarGroup key={label}>
            <SidebarGroupLabel>{label}</SidebarGroupLabel>
            <SidebarMenu>
              {sessions.map((s) => {
                const count = unreadIn(s.id)
                const active = route.sessionId === s.id
                return (
                  <SidebarMenuItem key={s.id}>
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <SidebarMenuButton
                          isActive={active}
                          aria-current={active ? 'true' : undefined}
                          onClick={() => (openSession(s.id), setOpenMobile(false))}
                          className="h-auto flex-col items-stretch gap-1 border-l-2 border-transparent py-2 data-[active=true]:border-primary"
                        >
                          <span className="flex items-center gap-2">
                            <span className="min-w-0 flex-1 truncate text-foreground">{s.name}</span>
                            {count > 0 && <Badge aria-label={`${count} unread`}>{count}</Badge>}
                          </span>
                          <span className="flex justify-between gap-2 text-xs font-normal text-muted-foreground">
                            <span className="truncate">{s.agent ?? 'Agent'} · {s.render_count} {s.render_count === 1 ? 'render' : 'renders'}</span>
                            <span>{time(s.last_activity)}</span>
                          </span>
                        </SidebarMenuButton>
                      </TooltipTrigger>
                      <TooltipContent side="right" className="font-mono">{s.id}</TooltipContent>
                    </Tooltip>
                  </SidebarMenuItem>
                )
              })}
            </SidebarMenu>
          </SidebarGroup>
        ))}
      </SidebarContent>
      <SidebarFooter className="border-t p-3">
        <p className="flex items-center gap-2 text-xs text-muted-foreground" role="status">
          <span className={connected ? 'size-2 rounded-full bg-foreground' : 'size-2 rounded-full border border-primary'} aria-hidden />
          {connected ? 'Connected' : 'Disconnected'}
        </p>
      </SidebarFooter>
    </Sidebar>
  )
}
