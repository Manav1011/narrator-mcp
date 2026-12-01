import { useState } from 'react'
import { NarrationPlayer } from '@/components/NarrationPlayer'
import { RenderDocument } from '@/components/RenderDocument'
import { Button } from '@/components/ui/button'

type Props = React.ComponentProps<typeof NarrationPlayer>

/** A render shown as Play (the voiced player, the default) or Read (the whole render on one page). */
export function RenderView(props: Props) {
  const { narrationId, sessionId, sessionName, tick, mode } = props
  const [read, setRead] = useState(false)
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div role="group" aria-label="Render view" className="flex shrink-0 items-center gap-1 border-b px-2 py-1">
        <Button size="sm" variant={read ? 'ghost' : 'secondary'} aria-label="Play view" aria-pressed={!read} onClick={() => setRead(false)}>Play</Button>
        <Button size="sm" variant={read ? 'secondary' : 'ghost'} aria-label="Read view" aria-pressed={read} onClick={() => setRead(true)}>Read</Button>
      </div>
      <div className="min-h-0 flex-1">
        {read ? (
          <RenderDocument narrationId={narrationId} sessionId={sessionId} sessionName={sessionName} tick={tick} mode={mode} />
        ) : (
          <NarrationPlayer {...props} />
        )}
      </div>
    </div>
  )
}
