import { Play } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { ScrollArea } from '@/components/ui/scroll-area'
import { byDay, pad, time } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { Item } from '@/lib/data'
import { CopyId } from './CopyId'

type Props = { renders: Item[]; currentId?: string; unread: Set<string>; onOpen: (r: Item) => void }

export function HistoryList({ renders, currentId, unread, onOpen }: Props) {
  if (!renders.length) return <p className="p-4 text-sm text-muted-foreground">No renders yet.</p>
  const latestId = renders[0].id
  return (
    <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:block!">
      {byDay(renders, (r) => r.created_at).map(([label, items]) => (
        <section key={label} className="p-2">
          <h3 className="px-2 py-1 text-xs font-medium text-muted-foreground">{label}</h3>
          <ol>
            {items.map((r) => (
              <li
                key={r.id}
                className={cn(
                  'rounded-md border-l-2 border-transparent transition-colors hover:bg-accent/60',
                  r.id === currentId && 'border-primary bg-accent',
                )}
              >
                <button
                  type="button"
                  onClick={() => onOpen(r)}
                  aria-current={r.id === currentId ? 'page' : undefined}
                  className="w-full rounded-md px-2 pt-2 text-left outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <span className="flex items-center gap-2">
                    {unread.has(r.id) && <span className="size-2 shrink-0 rounded-full bg-primary" aria-label="Unread" />}
                    <span className="font-mono text-xs text-muted-foreground">#{pad(r.number)}</span>
                    {r.kind === 'narration' && <Play className="size-3 shrink-0 text-muted-foreground" aria-label="Narration" />}
                    <span className="min-w-0 flex-1 truncate text-sm text-foreground">{r.title}</span>
                    {r.id === latestId && <Badge variant="outline">Latest</Badge>}
                  </span>
                </button>
                <div className="flex items-center gap-1 px-1 pb-1.5">
                  <span className="px-1 text-xs text-muted-foreground">{time(r.created_at)}</span>
                  <CopyId id={r.id} label={r.kind === 'narration' ? 'Narration ID' : 'Render ID'} />
                  {r.kind === 'narration' && (
                    <span className="ml-auto pr-1 text-xs whitespace-nowrap text-muted-foreground">
                      {r.step_count} {r.step_count === 1 ? 'point' : 'points'}
                    </span>
                  )}
                  {r.version > 1 && <span className="ml-auto pr-1 font-mono text-xs text-muted-foreground">v{r.version}</span>}
                </div>
              </li>
            ))}
          </ol>
        </section>
      ))}
    </ScrollArea>
  )
}
