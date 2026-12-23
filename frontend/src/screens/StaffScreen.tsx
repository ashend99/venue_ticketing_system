import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Badge, Notices, PageHeader } from '../ui'

import { api, ApiError } from '../api'
import { useAuth } from '../AuthContext'
import type { ActionInfo, Mode, PendingInvitation, Role, StaffMember } from '../types'

const MODE_LABEL: Record<Mode, string> = {
  allowed: 'Allowed',
  needs_approval: 'Needs approval',
  not_allowed: 'Not allowed',
}

/** Staff list, invitations, and the permission table for each role. */
export default function StaffScreen() {
  const { modeFor } = useAuth()
  const canStaff = modeFor('staff.manage') === 'allowed'
  const canRoles = modeFor('role.manage') === 'allowed'

  const [staff, setStaff] = useState<StaffMember[]>([])
  const [invitations, setInvitations] = useState<PendingInvitation[]>([])
  const [roles, setRoles] = useState<Role[]>([])
  const [actions, setActions] = useState<ActionInfo[]>([])
  const [inviteEmail, setInviteEmail] = useState('')
  const [inviteRole, setInviteRole] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  // Fetching is kept apart from setting state so the effect can apply results in a callback.
  const fetchAll = useCallback(async () => {
    const rolesData = canRoles
      ? await api<{ actions: ActionInfo[]; roles: Role[] }>('GET', '/admin/roles')
      : null
    const staffData = canStaff
      ? await api<{ staff: StaffMember[]; invitations: PendingInvitation[] }>('GET', '/admin/staff')
      : null
    return { rolesData, staffData }
  }, [canRoles, canStaff])
  const apply = useCallback(({ rolesData, staffData }: Awaited<ReturnType<typeof fetchAll>>) => {
    if (rolesData) {
      setActions(rolesData.actions)
      setRoles(rolesData.roles)
    }
    if (staffData) {
      setStaff(staffData.staff)
      setInvitations(staffData.invitations)
    }
  }, [])
  const fail = (caught: unknown) =>
    setError(caught instanceof ApiError ? caught.message : 'Could not load this screen.')

  useEffect(() => {
    fetchAll().then(apply, fail)
  }, [fetchAll, apply])

  async function attempt(action: () => Promise<unknown>, done: string) {
    setError('')
    setMessage('')
    try {
      await action()
      setMessage(done)
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'That did not work.')
    }
    await fetchAll().then(apply, fail)
  }

  function invite(event: FormEvent) {
    event.preventDefault()
    const role = inviteRole || roles[0]?.id
    void attempt(
      () => api('POST', '/admin/staff/invitations', { email: inviteEmail, role }),
      `Invitation sent to ${inviteEmail}.`,
    ).then(() => setInviteEmail(''))
  }

  const changeMode = (role: Role, action: string, mode: Mode) =>
    attempt(
      () => api('PATCH', `/admin/roles/${role.id}`, { permissions: { [action]: mode } }),
      `Updated ${role.name}.`,
    )

  const groups = [...new Set(actions.map((item) => item.group))]

  return (
    <section>
      <PageHeader
        title="Staff and permissions"
        subtitle="Invite people, switch them off, and choose what each role can do."
      />
      <Notices message={message} error={error} />

      {canStaff && (
        <>
          <h2>Staff</h2>
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Email</th>
                <th>Role</th>
                <th>Status</th>
                <th aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              {staff.map((member) => (
                <tr key={member.id}>
                  <td>{member.name || '—'}</td>
                  <td>{member.email}</td>
                  <td>{member.role_name}</td>
                  <td>
                    <Badge tone={member.is_active ? 'good' : 'bad'}>
                      {member.is_active ? 'Active' : 'Switched off'}
                    </Badge>
                  </td>
                  <td className="end">
                    <button
                      type="button"
                      onClick={() =>
                        attempt(
                          () =>
                            api('PATCH', `/admin/staff/${member.id}`, {
                              is_active: !member.is_active,
                            }),
                          'Saved.',
                        )
                      }
                    >
                      {member.is_active ? 'Switch off' : 'Switch on'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          {invitations.length > 0 && (
            <>
              <h3>Waiting to accept</h3>
              <ul>
                {invitations.map((item) => (
                  <li key={item.id}>
                    {item.email} ({item.role})
                  </li>
                ))}
              </ul>
            </>
          )}

          <form onSubmit={invite}>
            <h2>Invite someone</h2>
            <label>
              Email
              <input
                type="email"
                value={inviteEmail}
                onChange={(event) => setInviteEmail(event.target.value)}
                required
              />
            </label>
            {canRoles && (
              <label>
                Role
                <select value={inviteRole} onChange={(event) => setInviteRole(event.target.value)}>
                  {roles.map((role) => (
                    <option key={role.id} value={role.id}>
                      {role.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <div className="form-actions">
              <button type="submit">Send invitation</button>
            </div>
          </form>
        </>
      )}

      {canRoles && (
        <>
          <h2>What each role can do</h2>
          <table>
            <thead>
              <tr>
                <th>Action</th>
                {roles.map((role) => (
                  <th key={role.id}>{role.name}</th>
                ))}
              </tr>
            </thead>
            {groups.map((group) => (
              <tbody key={group}>
                <tr>
                  <th colSpan={roles.length + 1}>{group}</th>
                </tr>
                {actions
                  .filter((item) => item.group === group)
                  .map((item) => (
                    <tr key={item.key}>
                      <td>{item.label}</td>
                      {roles.map((role) => {
                        const cell = role.permissions[item.key]
                        return (
                          <td key={role.id}>
                            <select
                              aria-label={`${item.label} for ${role.name}`}
                              value={cell.mode}
                              onChange={(event) =>
                                changeMode(role, item.key, event.target.value as Mode)
                              }
                            >
                              {item.valid_modes.map((mode) => (
                                <option key={mode} value={mode}>
                                  {MODE_LABEL[mode]}
                                </option>
                              ))}
                            </select>
                            {cell.edited && (
                              <span title="Changed from the starting setting"> *</span>
                            )}
                          </td>
                        )
                      })}
                    </tr>
                  ))}
              </tbody>
            ))}
          </table>
          <p>* Changed from the starting setting.</p>
        </>
      )}
    </section>
  )
}
