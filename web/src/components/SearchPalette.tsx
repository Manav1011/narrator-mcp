import { Play } from 'lucide-react'
import { CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from '@/components/ui/command'
import { pad } from '@/lib/format'
import type { Dashboard } from '@/lib/useDashboard'

type Props = { dash: Dashboard; open: boolean; onOpenChange: (open: boolean) => void }

export function SearchPalette({ dash, open, onOpenChange }: Props) {
  const { data, openSession, openItem } = dash
  const names = new Map(data?.sessions.map((s) => [s.id, s.name]))
  const pick = (action: () => void) => () => (action(), onOpenChange(false))
  return (
    <CommandDialog open={open} onOpenChange={onOpenChange} title="Search" description="Search sessions and render titles">
      <CommandInput placeholder="Search sessions and render titles…" />
      <CommandList>
        <CommandEmpty>No matches.</CommandEmpty>
        <CommandGroup heading="Sessions">
          {data?.sessions.map((s) => (
            <CommandItem key={s.id} value={s.id} keywords={[s.name, s.agent ?? '']} onSelect={pick(() => openSession(s.id))}>
              <span className="truncate">{s.name}</span>
              <span className="ml-auto text-xs text-muted-foreground">{s.agent}</span>
            </CommandItem>
          ))}
        </CommandGroup>
        <CommandGroup heading="Renders">
          {data?.items.map((r) => (
            <CommandItem key={r.id} value={r.id} keywords={[r.title]} onSelect={pick(() => openItem(r))}>
              <span className="font-mono text-xs text-muted-foreground">#{pad(r.number)}</span>
              {r.kind === 'narration' && <Play className="size-3" aria-label="Narration" />}
              <span className="truncate">{r.title}</span>
              <span className="ml-auto max-w-40 truncate text-xs text-muted-foreground">{names.get(r.session_id)}</span>
            </CommandItem>
          ))}
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  )
}
