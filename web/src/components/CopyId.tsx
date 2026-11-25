import { copy } from '@/lib/format'
import { cn } from '@/lib/utils'

export function CopyId({ id, label, className }: { id: string; label: string; className?: string }) {
  return (
    <button
      type="button"
      onClick={() => copy(id, label)}
      aria-label={`Copy ${label.toLowerCase()} ${id}`}
      title="Click to copy"
      className={cn(
        'rounded px-1 font-mono text-xs text-muted-foreground outline-hidden hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring',
        className,
      )}
    >
      {id}
    </button>
  )
}
