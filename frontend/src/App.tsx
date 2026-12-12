import { AuthProvider, useAuth } from './AuthContext'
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
  return (
    <AuthProvider>
      <Gate />
    </AuthProvider>
  )
}
