import { AuthProvider, useAuth } from './AuthContext'
import BuyerEventPage from './BuyerEventPage'
import FakePayPage from './FakePayPage'
import MyTicketsPage from './MyTicketsPage'
import OrderPage from './OrderPage'
import ScannerPage from './ScannerPage'
import Shell from './Shell'
import SignInScreen from './screens/SignInScreen'
import HomePage from './site/HomePage'
import SiteLayout from './site/SiteLayout'
import './app.css'

function Gate() {
  const { user } = useAuth()
  if (user === undefined) return <p>Loading…</p>
  return user ? <Shell /> : <SignInScreen />
}

/** The staff dashboard (main address) and the buyer website (under /site). */
export default function App() {
  const path = window.location.pathname
  const token = new URLSearchParams(window.location.search).get('token') ?? ''
  if (path === '/scan') return <ScannerPage />

  // The buyer website lives under /site; everything else is the staff dashboard.
  if (path !== '/site' && !path.startsWith('/site/'))
    return (
      <AuthProvider>
        <Gate />
      </AuthProvider>
    )

  const event = path.match(/^\/site\/events\/([0-9a-f-]{36})$/)
  const order = path.match(/^\/site\/orders\/([0-9a-f-]{36})$/)
  const pay = path.match(/^\/site\/pay\/fake\/([\w-]+)$/)
  return (
    <SiteLayout>
      {event ? (
        <BuyerEventPage eventId={event[1]} />
      ) : order ? (
        <OrderPage orderId={order[1]} token={token} />
      ) : path === '/site/my-tickets' ? (
        <MyTicketsPage token={token} />
      ) : pay ? (
        <FakePayPage sessionId={pay[1]} />
      ) : (
        <HomePage />
      )}
    </SiteLayout>
  )
}
