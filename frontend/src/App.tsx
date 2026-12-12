import { AuthProvider, useAuth } from './AuthContext'
import BuyerEventPage from './BuyerEventPage'
import FakePayPage from './FakePayPage'
import MyTicketsPage from './MyTicketsPage'
import OrderPage from './OrderPage'
import ScannerPage from './ScannerPage'
import Shell from './Shell'
import SignInScreen from './screens/SignInScreen'
import './app.css'

function Gate() {
  const { user } = useAuth()
  if (user === undefined) return <p>Loading…</p>
  return user ? <Shell /> : <SignInScreen />
}

/** The admin panel for tenant staff. */
export default function App() {
  // Buyers open /events/<id> and need no sign-in.
  const match = window.location.pathname.match(/^\/events\/([0-9a-f-]{36})$/)
  if (match) return <BuyerEventPage eventId={match[1]} />
  const order = window.location.pathname.match(/^\/orders\/([0-9a-f-]{36})$/)
  const token = new URLSearchParams(window.location.search).get('token') ?? ''
  if (order) return <OrderPage orderId={order[1]} token={token} />
  if (window.location.pathname === '/scan') return <ScannerPage />
  if (window.location.pathname === '/my-tickets') return <MyTicketsPage token={token} />
  const pay = window.location.pathname.match(/^\/pay\/fake\/([\w-]+)$/)
  if (pay) return <FakePayPage sessionId={pay[1]} />
  return (
    <AuthProvider>
      <Gate />
    </AuthProvider>
  )
}
