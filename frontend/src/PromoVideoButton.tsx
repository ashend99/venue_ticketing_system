import { useState } from 'react'

import { youtubeId } from './promoVideo'

/**
 * A button that opens the event's YouTube video in YouTube's own player, over the page. Nothing
 * is loaded from YouTube until the buyer asks for it. Shows nothing without a usable link.
 */
export default function PromoVideoButton({ link, title }: { link?: string; title: string }) {
  const [open, setOpen] = useState(false)
  const id = youtubeId(link ?? '')
  if (!id) return null
  return (
    <>
      <button type="button" className="promo-button" onClick={() => setOpen(true)}>
        ▶ Watch promo video
      </button>
      {open && (
        <div
          className="overlay"
          onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}
          onClick={(e) => e.target === e.currentTarget && setOpen(false)}
        >
          <div className="dialog promo-dialog" role="dialog" aria-modal="true" aria-label={title}>
            <iframe
              title={`Promo video for ${title}`}
              // The no-cookie address: YouTube stores nothing until the video is played.
              src={`https://www.youtube-nocookie.com/embed/${id}?autoplay=1&rel=0`}
              allow="autoplay; encrypted-media; picture-in-picture; fullscreen"
              // YouTube refuses to play when it is not told which site is embedding it.
              referrerPolicy="strict-origin-when-cross-origin"
              allowFullScreen
            />
            <div className="form-actions">
              <button type="button" autoFocus onClick={() => setOpen(false)}>
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
