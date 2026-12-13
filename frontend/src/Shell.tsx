import { useState } from 'react'
import type { ComponentType } from 'react'

import { useAuth } from './AuthContext'
import ApprovalsScreen from './screens/ApprovalsScreen'
import BoxOfficeScreen from './screens/BoxOfficeScreen'
import CentralEventsScreen from './screens/CentralEventsScreen'
import CentralHealthScreen from './screens/CentralHealthScreen'
import CentralPackagesScreen from './screens/CentralPackagesScreen'
import CentralReleasesScreen from './screens/CentralReleasesScreen'
import CentralTenantsScreen from './screens/CentralTenantsScreen'
import EventsScreen from './screens/EventsScreen'
import LayoutsScreen from './screens/LayoutsScreen'
import OrdersScreen from './screens/OrdersScreen'
import OverviewScreen from './screens/OverviewScreen'
import PrintedTicketsScreen from './screens/PrintedTicketsScreen'
import ReportsScreen from './screens/ReportsScreen'
import ReservationsScreen from './screens/ReservationsScreen'
import ScannersScreen from './screens/ScannersScreen'
import SetupScreen from './screens/SetupScreen'
import StaffScreen from './screens/StaffScreen'

interface MenuItem {
  key: string
  label: string
  /** Shown only when the user's role is allowed at least one of these actions. */
  needs?: string[]
  screen: ComponentType
}

const MENU: MenuItem[] = [
  {
    key: 'overview',
    label: 'Overview',
    needs: ['report.view_sales', 'order.sell_desk'],
    screen: OverviewScreen,
  },
  { key: 'setup', label: 'Setup', needs: ['settings.manage'], screen: SetupScreen },
  { key: 'events', label: 'Events', needs: ['event.manage'], screen: EventsScreen },
  { key: 'layouts', label: 'Layouts', needs: ['layout.manage'], screen: LayoutsScreen },
  { key: 'orders', label: 'Orders', needs: ['order.view'], screen: OrdersScreen },
  { key: 'box', label: 'Box office', needs: ['order.sell_desk'], screen: BoxOfficeScreen },
  {
    key: 'reservations',
    label: 'Reservations',
    needs: ['reservation.create', 'reservation.convert', 'reservation.release'],
    screen: ReservationsScreen,
  },
  {
    key: 'printed',
    label: 'Printed tickets',
    needs: ['order.sell_desk'],
    screen: PrintedTicketsScreen,
  },
  {
    key: 'scanners',
    label: 'Scanners',
    needs: ['scanner.manage', 'ticket.admit_manual'],
    screen: ScannersScreen,
  },
  {
    key: 'reports',
    label: 'Reports',
    needs: ['report.view_sales', 'report.export', 'order.sell_desk'],
    screen: ReportsScreen,
  },
  { key: 'approvals', label: 'Approvals', screen: ApprovalsScreen },
  { key: 'c-tenants', label: 'Tenants', needs: ['central.view'], screen: CentralTenantsScreen },
  { key: 'c-packages', label: 'Packages', needs: ['central.view'], screen: CentralPackagesScreen },
  { key: 'c-releases', label: 'Releases', needs: ['central.view'], screen: CentralReleasesScreen },
  {
    key: 'c-events',
    label: 'Events received',
    needs: ['central.view'],
    screen: CentralEventsScreen,
  },
  { key: 'c-health', label: 'Tenant health', needs: ['central.view'], screen: CentralHealthScreen },
  {
    key: 'staff',
    label: 'Staff and permissions',
    needs: ['staff.manage', 'role.manage'],
    screen: StaffScreen,
  },
]

/** The signed-in frame: a menu that only shows what the user's role allows, and the screen. */
export default function Shell() {
  const { user, modeFor, signOut } = useAuth()
  const visible = MENU.filter(
    (item) => !item.needs || item.needs.some((action) => modeFor(action) === 'allowed'),
  )
  const [current, setCurrent] = useState(visible[0]?.key)
  const active = visible.find((item) => item.key === current) ?? visible[0]
  const Screen = active?.screen

  return (
    <div className="shell">
      <nav aria-label="Main menu">
        <div className="brand">Ticketing</div>
        <ul>
          {visible.map((item) => (
            <li key={item.key}>
              <button
                type="button"
                aria-current={item.key === active?.key ? 'page' : undefined}
                onClick={() => setCurrent(item.key)}
              >
                {item.label}
              </button>
            </li>
          ))}
        </ul>
        <p className="who">
          {user?.name || user?.email} <small>({user?.role.name})</small>
        </p>
        <button type="button" onClick={() => void signOut()}>
          Sign out
        </button>
      </nav>
      <div className="content">{Screen && <Screen />}</div>
    </div>
  )
}
