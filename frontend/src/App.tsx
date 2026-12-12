import { AuthProvider, useAuth } from './AuthContext'
import BuyerEventPage from './BuyerEventPage'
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
  return (
    <AuthProvider>
      <Gate />
    </AuthProvider>
  )
}
