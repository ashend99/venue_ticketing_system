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
