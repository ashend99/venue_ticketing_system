import { useEffect, useState } from 'react'

import { api } from '../api'
import type { EventInfo, PublicLayout } from '../types'
import { Panel } from '../ui'

/**
 * Says which price each section of the seating plan uses for this event.
 *
 * Seats can only be sold once every section has a price. The prices themselves are the list above
 * ("Prices"); this panel just connects each section to one of them.
 */
export default function SectionPrices({
  event,
  attempt,
}: {
  event: EventInfo
  attempt: (run: () => Promise<unknown>, done: string) => Promise<boolean>
}) {
  const [layouts, setLayouts] = useState<PublicLayout[]>([])
  // Keyed "layoutId:sectionKey" like the server's `section_prices`; the value lists price ids.
  const [choice, setChoice] = useState<Record<string, string[]>>(event.section_prices)

  // Every plan used by this event: its default one and any a date uses.
  const layoutIds = [
    ...new Set(
      [event.default_layout_id, ...event.occurrences.map((o) => o.layout_id)].filter(
        (id): id is string => Boolean(id),
      ),
    ),
  ]
  const idsKey = layoutIds.join(',')

  useEffect(() => {
    let live = true
    Promise.all(
      idsKey
        .split(',')
        .filter(Boolean)
        .map((id) => api<PublicLayout>('GET', `/layouts/${id}`)),
    ).then(
      (loaded) =>
        // A section with no seats can never be sold, so it is not shown.
        live &&
        setLayouts(
          loaded.map((l) => ({
            ...l,
            sections: l.sections.filter((sec) => l.seats.some((seat) => seat.section === sec.key)),
          })),
        ),
      () => live && setLayouts([]),
    )
    return () => {
      live = false
    }
  }, [idsKey])

  if (layouts.length === 0) return null

  const missing = layouts.flatMap((layout) =>
    layout.sections.filter((s) => !event.section_prices[`${layout.id}:${s.key}`]?.length),
  ).length

  /** Ticks or unticks one price for a section. The first ticked price (in list order) is the default. */
  function toggle(id: string, tierId: string, on: boolean) {
    const now = choice[id] ?? []
    const next = on ? [...now, tierId] : now.filter((t) => t !== tierId)
    // Keep the event's price order, so the first price in the list above is the default.
    setChoice({ ...choice, [id]: event.tiers.map((t) => t.id).filter((t) => next.includes(t)) })
  }

  function save() {
    void attempt(async () => {
      for (const layout of layouts) {
        const assignments: Record<string, string[]> = {}
        for (const section of layout.sections) {
          const picked = choice[`${layout.id}:${section.key}`]
          if (picked?.length) assignments[section.key] = picked
        }
        if (Object.keys(assignments).length > 0) {
          await api('PUT', `/admin/events/${event.id}/section-prices`, {
            layout: layout.id,
            assignments,
          })
        }
      }
    }, 'Section prices saved.')
  }

  return (
    <Panel
      title="Price by section"
      hint={
        event.tiers.length === 0
          ? 'Add a price above first, then choose it for each section.'
          : missing > 0
            ? `${missing} ${missing === 1 ? 'section has' : 'sections have'} no price yet. Dates cannot be published until every section has one.`
            : 'Every section has a price. Tick several for a section, such as Adult and Child; buyers pick one for each seat.'
      }
    >
      {event.tiers.length > 0 && (
        <>
          {layouts.map((layout) => (
            <div key={layout.id} className="fields">
              {layouts.length > 1 && <h3>{layout.name}</h3>}
              {layout.sections.map((section) => (
                <fieldset key={section.key} className="option-set">
                  <legend>{section.name}</legend>
                  {event.tiers.map((tier) => {
                    const id = `${layout.id}:${section.key}`
                    const ticked = choice[id] ?? []
                    return (
                      <label key={tier.id}>
                        <input
                          type="checkbox"
                          checked={ticked.includes(tier.id)}
                          onChange={(e) => toggle(id, tier.id, e.target.checked)}
                        />
                        {tier.name} ({tier.amount_display})
                        {ticked[0] === tier.id && ticked.length > 1 && <small> default</small>}
                      </label>
                    )
                  })}
                </fieldset>
              ))}
            </div>
          ))}
          <div className="form-actions">
            <button type="button" onClick={save}>
              Save section prices
            </button>
          </div>
        </>
      )}
    </Panel>
  )
}
