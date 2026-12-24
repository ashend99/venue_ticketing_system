import { api } from './api'
import type { Approval, Mode } from './types'

/** What each action is called when asking a manager to approve it. */
export const ACTION_LABEL: Record<string, string> = {
  'order.correct_email': "Correct an order's email",
  'order.change_seat': "Change a buyer's seat",
  'order.waive_difference': 'Waive a price difference',
  'order.cancel': 'Cancel tickets',
  'refund.create': 'Refund',
  'occurrence.cancel': 'Cancel a showing or an event',
  'occurrence.postpone': 'Postpone a showing',
  'event.delete': 'Delete a published event',
  'order.complimentary': 'Give free tickets',
  'order.discount': 'Change the price on a sale',
  'reservation.create': 'Reserve seats',
  'reservation.release': 'Release a reservation',
  'reservation.convert': 'Convert a reservation to tickets',
  'occurrence.open_staff_sales': 'Open staff sales early',
}

/**
 * Finds an approved request for an action, or asks for one when the role needs it.
 * Returns an approval id to send, nothing when none is needed, or a message when the user
 * must wait for a manager.
 */
export async function approvalFor(
  mode: Mode,
  action: string,
  summary: string,
): Promise<{ id?: string; stop?: string }> {
  if (mode !== 'needs_approval') return {}
  const mine = await api<Approval[]>('GET', '/admin/approvals?status=approved')
  const found = mine.find((a) => a.action === action)
  if (found) return { id: found.id }
  await api('POST', '/admin/approvals', { action, summary: `${ACTION_LABEL[action]}: ${summary}` })
  return {
    stop: "This needs a manager's approval. We asked for it. Try again once it is approved.",
  }
}
