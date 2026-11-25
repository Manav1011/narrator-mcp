import type { ReactNode } from 'react'
import { Copy } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { Skeleton } from '@/components/ui/skeleton'
import { copy } from '@/lib/format'

export function Message({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return (
    <Empty className="h-full">
      <EmptyHeader>
        <EmptyTitle>{title}</EmptyTitle>
        <EmptyDescription>{children}</EmptyDescription>
      </EmptyHeader>
      {action && <EmptyContent className="max-w-xl">{action}</EmptyContent>}
    </Empty>
  )
}

export function NoSessions() {
  const command = `claude mcp add --transport http renderer ${location.origin}/mcp`
  return (
    <Message
      title="Connect an agent"
      action={
        <div className="flex w-full items-center gap-2 rounded-md border bg-card p-2">
          <code className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap text-left font-mono text-sm">{command}</code>
          <Button size="icon" variant="ghost" aria-label="Copy connect command" onClick={() => copy(command, 'Command')}>
            <Copy />
          </Button>
        </div>
      }
    >
      Run this command, then ask your agent to explain something using the renderer.
    </Message>
  )
}

export function DocumentSkeleton() {
  return (
    <div className="mx-auto max-w-[900px] overflow-hidden rounded-2xl border bg-card" aria-label="Loading render" role="status">
      <Skeleton className="h-14 rounded-none" />
      <div className="space-y-4 p-7">
        <Skeleton className="h-9 w-2/3" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-5/6" />
        <Skeleton className="h-40 w-full" />
      </div>
    </div>
  )
}
