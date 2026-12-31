/** Shapes returned by the backend API. */

export type Mode = 'allowed' | 'needs_approval' | 'not_allowed'

export interface User {
  id: string
  email: string
  name: string
  second_step_required: boolean
  role: { key: string; name: string }
  permissions: Record<string, Mode>
}

export interface ActionInfo {
  key: string
  label: string
  group: string
  valid_modes: Mode[]
}

export interface PermissionCell {
  mode: Mode
  default: Mode | null
  edited: boolean
}

export interface Role {
  id: string
  key: string
  name: string
  built_in: boolean
  requires_second_step: boolean
  user_count: number
  permissions: Record<string, PermissionCell>
}

export interface StaffMember {
  id: string
  email: string
  name: string
  role: string
  role_name: string
  is_active: boolean
  has_authenticator: boolean
}

export interface PendingInvitation {
  id: string
  email: string
  name: string
  role: string
  expires_at: string
}

export interface Approval {
  id: string
  action: string
  action_label: string
  summary: string
  status: 'pending' | 'approved' | 'rejected' | 'cancelled' | 'expired' | 'used'
  requester_email: string
  created_at: string
  decided_by_email: string | null
  decision_note: string
}

export interface SetupItem {
  key: string
  label: string
  required: boolean
  done: boolean
  available: boolean
  hint: string
}

export interface CancellationWindow {
  hours_before: number
  percent: number
}

export interface SetupState {
  live: boolean
  items: SetupItem[]
  settings: Record<string, string | boolean | number | CancellationWindow[]>
  options?: { time_zones: string[]; currencies: { code: string; symbol: string }[] }
  /** Every saved version of the terms, newest first. */
  terms_history?: { version: string; text: string; saved_at: string }[]
}

export interface LayoutSummary {
  id: string
  name: string
  kind: string
  seat_count: number
  out_of_service_count: number
  accepted: boolean
  locked: boolean
  copied_from: string | null
  /** Seats the layout actually sells (the rest are left out). */
  used_seat_count?: number
}

export interface RoomNode {
  id: string
  name: string
  gap_minutes: number
  model?: string
  layouts: LayoutSummary[]
}

export interface LocationNode {
  id: string
  name: string
  address: string
  rooms: RoomNode[]
}

export interface VenueTree {
  levels: { show_locations: boolean; show_rooms: boolean; show_layouts: boolean }
  locations: LocationNode[]
  /** The 3D models that can be chosen. */
  models?: { key: string; name: string; folder: string }[]
}

/** What the 3D viewer needs to show a registered room model. */
export interface ModelInfo {
  /** Where the browser downloads the model from. */
  url: string
  view: {
    /** The point a seated buyer looks at (the middle of the screen or stage). */
    focus: [number, number, number]
    /** How far above the seat position the buyer's eyes are. */
    eyeHeight: number
    /** The starting view from above: where to look, the angles and the distance. */
    overview: {
      target: [number, number, number]
      alpha: number
      beta: number
      radius: number
      minRadius: number
      maxRadius: number
      /** How far the view may tilt, measured down from straight above. */
      minBeta?: number
      maxBeta?: number
      /** For a model with walls: the space the camera must stay inside, as two corners. */
      bounds?: { min: [number, number, number]; max: [number, number, number] }
    }
  }
}

/** A registered model as the Models page lists it. */
export interface RegisteredModel {
  id: string
  name: string
  folder: string
  /** Null when the model's files can no longer be read. */
  seat_count: number | null
  room_count: number
}

export interface Tier {
  id: string
  name: string
  amount_minor: number
  amount_display: string
}

export interface OccurrenceInfo {
  id: string
  room: string
  location: string
  layout_id: string
  starts_at: string
  ends_at: string
  public_sales_open_at: string
  sale_status: 'draft' | 'coming_soon' | 'on_sale' | 'closed' | 'paused' | 'cancelled' | 'postponed'
  status?: 'draft' | 'published' | 'paused' | 'cancelled' | 'postponed'
  postponement?: { new_starts_at: string | null; message: string }
  problems?: { code: string; message: string }[]
  clashes?: string[]
}

export interface EventInfo {
  id: string
  name: string
  description: string
  image_url: string
  /** A YouTube link buyers can watch, and a video file for the screen of the 3D view. */
  promo_youtube_url?: string
  promo_video_url?: string
  /** When sales open for this event's dates; null means as soon as a date is published. */
  sales_open_at: string | null
  /** Set when a published event was deleted; its history is kept. */
  removed_at?: string | null
  default_layout_id: string | null
  tiers: Tier[]
  section_prices: Record<string, string[]>
  occurrences: OccurrenceInfo[]
}

export interface DisplaySettings {
  tenant_name: string
  time_zone: string
  support_email?: string
  terms_text?: string
  site_cancellation_enabled?: boolean
  site_cancellation_rules?: CancellationWindow[]
  /** False until the organisation goes live. */
  live?: boolean
}

export interface LayoutSeat {
  seat_key: string
  section: string
  row: string
  number: string
  /** The seat's place in the layout's 3D model, when it has one. */
  x?: number | null
  y?: number | null
  z?: number | null
}

export interface PublicLayout {
  id: string
  name: string
  /** The room's 3D model. Null when there is none. */
  model?: ModelInfo | null
  sections: { key: string; name: string }[]
  seats: LayoutSeat[]
}

export interface AvailabilityInfo {
  sale_status: string
  availability?: string
  tag?: string
}

export interface HoldInfo {
  id: string
  occurrence_id: string
  expires_at: string
  seconds_left: number
  items: { seat_key: string; tier?: string; price_minor: number; price_display: string }[]
  total_minor: number
  total_display: string
}

export interface TicketInfo {
  id: string
  seat_key: string
  status: string
  token: string
}

export interface OrderInfo {
  id: string
  reference: string
  status: 'pending' | 'paid' | 'expired' | 'refunded' | 'cancelled'
  email: string
  total_minor: number
  total_display: string
  occurrence: { id: string; event: string; starts_at: string; room: string; location: string }
  items: { seat_key: string; tier: string; price_display: string; cancelled: boolean }[]
  tickets: TicketInfo[]
  cancellation: {
    available: boolean
    reason: string
    percent: number
    refund_minor: number
    refund_display: string
    cutoff_at: string | null
  }
  refunded: { returned_display: string | null; pending_display: string | null }
  postponement: {
    option: 'keep' | 'keep_refund' | 'start_over'
    old_starts_at: string
    new_starts_at: string | null
    message: string
    refund_offer: {
      until: string
      percent: number
      refund_minor: number
      refund_display: string
    } | null
  } | null
  payment_attempts_left: number
  order_token?: string
  payment?: 'ready' | 'not_required' | 'not_started' | 'payment_unavailable'
  checkout_url?: string
}

export interface OrderRow {
  id: string
  reference: string
  email: string
  status: string
  total_display: string
  event: string
  starts_at: string
}

export interface SeatChangeInfo {
  id: string
  old_seat_key: string
  new_seat_key: string
  status: string
  settlement: string
  difference_display: string
  reference: string
}

export interface StaffOrder {
  id: string
  reference: string
  status: string
  email: string
  total_display: string
  occurrence: { id: string; event: string; starts_at: string; room: string; location: string }
  items: StaffOrderItem[]
  tickets: { id: string; seat_key: string; status: string }[]
  seat_changes: SeatChangeInfo[]
  refunds: RefundRow[]
  refundable_minor: number
  /** Where the order came from: website, desk, phone, reservation or free. */
  channel?: string
  reason?: string
  sold_by?: string
}

export interface StaffOrderItem {
  seat_key: string
  tier: string
  price_minor: number
  price_display: string
  cancelled: boolean
  refunded_minor: number
}

export interface RefundRow {
  id: string
  order_id: string
  reference: string
  route: 'purchase_error' | 'staff' | 'postponement_offer' | 'site_policy'
  status: 'pending' | 'succeeded' | 'failed' | 'needs_staff' | 'manual'
  amount_minor: number
  amount_display: string
  reason: string
  last_error: string
  manual_reference: string
}

export interface ShowingProgress {
  occurrence_id: string
  status: string
  total: number
  remaining: number
}

export interface PostponementDetail {
  plan: { new_starts_at: string | null; option: string } | null
  emails_sent?: number
  emails_waiting?: number
  total?: number
  remaining?: number
  call_list: { order_id: string; reference: string; email: string; name: string }[]
}

/** A showing the box office can sell for or reserve on. */
export interface BoxShowing {
  id: string
  event: string
  room: string
  location: string
  layout_id: string
  starts_at: string
  sale_status: string
  public_sales_open_at: string
  staff_sales_open_at: string | null
}

export interface StaffSeats {
  occurrence_id: string
  layout_id: string
  sale_status: string
  availability: string
  tag: string
}

export interface SaleResult {
  payment: string
  checkout_url?: string
  order: { id: string; reference: string; total_display: string }
}

export interface ReservationRow {
  id: string
  occurrence_id: string
  event: string
  starts_at: string
  holder_name: string
  note: string
  status: string
  ends_at: string
  seat_keys: string[]
  created_by: string
}

export interface PrintData {
  order_id: string
  reference: string
  paper_size: 'a4' | 'a5' | 'roll'
  reprint: boolean
  reissued: boolean
  event: string
  room: string
  location: string
  starts_at: string
  tickets: {
    id: string
    seat_key: string
    tier: string
    price_display: string
    print_count: number
  }[]
}

export interface SalesRow {
  key: string
  label: string
  tickets_sold: number
  tickets_cancelled: number
  tickets_net: number
  // Money is left out for roles that may not see it.
  income_display?: string
  refunds_display?: string
  net_display?: string
}

export interface SeatsRow {
  occurrence_id: string
  event: string
  room: string
  starts_at: string
  total: number
  sold: number
  held: number
  reserved: number
  blocked: number
  free: number
  percent_sold: number
}

export interface OverviewInfo {
  day: string
  today: SalesRow
  seats: SeatsRow[]
  attention: { refunds: number; approvals: number }
}

export interface ExportRow {
  id: string
  kind: string
  date_from: string
  date_to: string
  status: string
  filename: string
  expires_at: string | null
}

export interface CentralTenant {
  id: string
  slug: string
  name: string
  domain: string
  region: string
  status: 'active' | 'suspended'
  package: string | null
  package_id: string | null
  features: string[]
  version: string
  state: 'waiting' | 'healthy' | 'degraded' | 'late' | 'silent'
  last_heartbeat_at: string | null
  queue_size: number
  orders_paid: number
  orders_cancelled: number
  orders_refunded: number
  revenue_minor: number
  tickets_scanned: number
  occurrences_published: number
}

export interface CentralPackage {
  id: string
  name: string
  description: string
  features: string[]
}

export interface CentralRelease {
  id: string
  version: string
  notes: string
  created_at: string
  rollouts: { id: string; tenant: string; status: string; tenant_version: string }[]
}

export interface CentralFeed {
  events: { id: string; tenant: string; type: string; occurred_at: string }[]
  alerts: { id: string; tenant: string; state: string; previous_state: string; at: string }[]
}

/** A seat as the room and layout pages show it. */
export interface PreviewSeat extends LayoutSeat {
  used?: boolean
  out_of_service?: boolean
}

/** The sections and seats of a room model or a layout. */
export interface SeatSet {
  model?: ModelInfo | null
  sections: { key: string; name: string }[]
  seats: PreviewSeat[]
}
