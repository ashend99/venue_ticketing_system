import { Fragment, useState } from 'react'
import type { ComponentType } from 'react'

import { useAuth } from './AuthContext'
import { useRoute } from './router'
import ApprovalsScreen from './screens/ApprovalsScreen'
import BoxOfficeScreen from './screens/BoxOfficeScreen'
import CentralEventsScreen from './screens/CentralEventsScreen'
import CentralHealthScreen from './screens/CentralHealthScreen'
import CentralPackagesScreen from './screens/CentralPackagesScreen'
import CentralReleasesScreen from './screens/CentralReleasesScreen'
import CentralTenantsScreen from './screens/CentralTenantsScreen'
import EventsScreen from './screens/EventsScreen'
import ModelsScreen from './screens/ModelsScreen'
import RoomsScreen from './screens/RoomsScreen'
import OrdersScreen from './screens/OrdersScreen'
import OverviewScreen from './screens/OverviewScreen'
import PrintedTicketsScreen from './screens/PrintedTicketsScreen'
import ReportsScreen from './screens/ReportsScreen'
import ReservationsScreen from './screens/ReservationsScreen'
import ScannersScreen from './screens/ScannersScreen'
import SetupScreen from './screens/SetupScreen'
import StaffScreen from './screens/StaffScreen'
import { chooseTheme, storedTheme, type ThemeChoice } from './theme'

interface MenuItem {
  key: string
  label: string
  /** The menu heading this item sits under. */
  group: string
  /** Shown only when the user's role is allowed at least one of these actions. */
  needs?: string[]
  screen: ComponentType
}

const MENU: MenuItem[] = [
  {
    key: 'overview',
    group: 'Home',
    label: 'Overview',
    needs: ['report.view_sales', 'order.sell_desk'],
    screen: OverviewScreen,
  },
  {
    key: 'setup',
    group: 'Manage',
    label: 'Setup',
    needs: ['settings.manage'],
    screen: SetupScreen,
  },
  {
    key: 'events',
    group: 'Manage',
    label: 'Events',
    needs: ['event.manage'],
    screen: EventsScreen,
  },
  {
    key: 'models',
    group: 'Manage',
    label: 'Models',
    needs: ['layout.manage'],
    screen: ModelsScreen,
  },
  {
    key: 'rooms',
    group: 'Manage',
    label: 'Rooms',
    needs: ['layout.manage'],
    screen: RoomsScreen,
  },
  { key: 'orders', group: 'Selling', label: 'Orders', needs: ['order.view'], screen: OrdersScreen },
  {
    key: 'box',
    group: 'Selling',
    label: 'Box office',
    needs: ['order.sell_desk'],
    screen: BoxOfficeScreen,
  },
  {
    key: 'reservations',
    group: 'Selling',
    label: 'Reservations',
    needs: ['reservation.create', 'reservation.convert', 'reservation.release'],
    screen: ReservationsScreen,
  },
  {
    key: 'printed',
    group: 'Selling',
    label: 'Printed tickets',
    needs: ['order.sell_desk'],
    screen: PrintedTicketsScreen,
  },
  {
    key: 'scanners',
    group: 'Entry',
    label: 'Scanners',
    needs: ['scanner.manage', 'ticket.admit_manual'],
    screen: ScannersScreen,
  },
  {
    key: 'reports',
    group: 'Insight',
    label: 'Reports',
    needs: ['report.view_sales', 'report.export', 'order.sell_desk'],
    screen: ReportsScreen,
  },
  { key: 'approvals', group: 'Insight', label: 'Approvals', screen: ApprovalsScreen },
  {
    key: 'c-tenants',
    group: 'Central',
    label: 'Tenants',
    needs: ['central.view'],
    screen: CentralTenantsScreen,
  },
  {
    key: 'c-packages',
    group: 'Central',
    label: 'Packages',
    needs: ['central.view'],
    screen: CentralPackagesScreen,
  },
  {
    key: 'c-releases',
    group: 'Central',
    label: 'Releases',
    needs: ['central.view'],
    screen: CentralReleasesScreen,
  },
  {
    key: 'c-events',
    group: 'Central',
    label: 'Events received',
    needs: ['central.view'],
    screen: CentralEventsScreen,
  },
  {
    key: 'c-health',
    group: 'Central',
    label: 'Tenant health',
    needs: ['central.view'],
    screen: CentralHealthScreen,
  },
  {
    key: 'staff',
    group: 'Team',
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
  const [route, go] = useRoute()
  const active = visible.find((item) => item.key === route[0]) ?? visible[0]
  const Screen = active?.screen
  const [theme, setTheme] = useState(storedTheme)

  const pickTheme = (choice: ThemeChoice) => {
    chooseTheme(choice)
    setTheme(choice)
  }

  return (
    <div className="shell">
      <nav aria-label="Main menu">
        <div className="brand">Ticketing</div>
        <ul>
          {visible.map((item, index) => (
            <Fragment key={item.key}>
              {item.group !== visible[index - 1]?.group && (
                <li className="group" aria-hidden="true">
                  {item.group}
                </li>
              )}
              <li>
                <button
                  type="button"
                  aria-current={item.key === active?.key ? 'page' : undefined}
                  onClick={() => go(item.key)}
                >
                  {item.label}
                </button>
              </li>
            </Fragment>
          ))}
        </ul>
        <p className="who">
          {user?.name || user?.email} <small>({user?.role.name})</small>
        </p>
        <label className="theme-choice">
          Theme
          <select value={theme} onChange={(e) => pickTheme(e.target.value as ThemeChoice)}>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
            <option value="system">Match device</option>
          </select>
        </label>
        <button type="button" onClick={() => void signOut()}>
          Sign out
        </button>
      </nav>
      <div className="content">{Screen && <Screen />}</div>
    </div>
  )
}
