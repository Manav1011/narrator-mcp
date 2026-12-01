import { useState } from 'react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import type { NarrationStep } from '@/lib/narration'
import { exportVideo, longCardsInVideo, setInVideo } from '@/lib/video'
import { videoSeconds } from '@/lib/cardScreens'
import type { Mode } from '@/render/theme'

const cardName = (step: NarrationStep) =>
  (step.markdown ?? '').split('\n').find((line) => line.trim())?.replace(/^#+\s*/, '').slice(0, 70) || 'Markdown card'

/** Starts an MP4 export. Long cards still in the video are listed first, so the viewer chooses which to keep. */
export function useVideoExport(mode: Mode) {
  const [asking, setAsking] = useState<{ id: string; cards: { step: NarrationStep; screens: number }[] } | null>(null)
  const [keep, setKeep] = useState<Set<string>>(new Set())

  const start = async (id: string) => {
    const cards = await longCardsInVideo(id).catch(() => [])
    if (cards.length === 0) return exportVideo(id, mode)
    setKeep(new Set()) // left out unless ticked: a long card makes a long video
    setAsking({ id, cards })
  }

  const make = async () => {
    if (!asking) return
    const { id, cards } = asking
    setAsking(null)
    try {
      await Promise.all(cards.filter((card) => !keep.has(card.step.id)).map((card) => setInVideo(id, card.step.id, false)))
    } catch {
      toast.error('Could not change which cards are in the video. Check that the server is running.')
      return
    }
    await exportVideo(id, mode)
  }

  const toggle = (stepId: string) =>
    setKeep((current) => {
      const next = new Set(current)
      if (next.has(stepId)) next.delete(stepId)
      else next.add(stepId)
      return next
    })

  const dialog = (
    <Dialog open={asking !== null} onOpenChange={(open) => !open && setAsking(null)}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Long cards in this video</DialogTitle>
          <DialogDescription>
            Long cards scroll slowly and make the video much longer. Tick the ones to keep; the rest are left out of the
            video. They still play in the page.
          </DialogDescription>
        </DialogHeader>
        <ul className="flex flex-col gap-2">
          {asking?.cards.map((card) => (
            <li key={card.step.id}>
              <label className="flex cursor-pointer items-center gap-2 text-sm">
                <input type="checkbox" checked={keep.has(card.step.id)} onChange={() => toggle(card.step.id)} />
                <span>Point {card.step.position}: {cardName(card.step)}</span>
                <span className="text-muted-foreground">about {videoSeconds(card.screens)} s</span>
              </label>
            </li>
          ))}
        </ul>
        <DialogFooter>
          <Button variant="ghost" onClick={() => setAsking(null)}>Cancel</Button>
          <Button onClick={() => void make()}>Make video</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )

  return { start, dialog }
}
