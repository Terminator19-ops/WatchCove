import { useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../api.js'
import { useAuth } from '../auth.jsx'

const headings = {
  login: 'Log in', register: 'Create account', 'verify-email': 'Verify email',
  'resend-verification': 'Resend verification', 'forgot-password': 'Request password reset',
  'reset-password': 'Reset password', recovery: 'Recover account', 'change-email': 'Verify new email',
}

export default function AuthPage({ mode }) {
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get('token') || '')
  const auth = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const needsEmail = ['login', 'register', 'resend-verification', 'forgot-password', 'recovery'].includes(mode)
  const needsPassword = ['login', 'register', 'reset-password', 'recovery'].includes(mode)
  const hasToken = ['verify-email', 'reset-password', 'change-email'].includes(mode)

  async function submit(event) {
    event.preventDefault()
    setBusy(true); setError(''); setMessage('')
    const fields = Object.fromEntries(new FormData(event.currentTarget))
    try {
      if (mode === 'login') {
        await auth.login(fields.email, fields.password)
        const destination = location.state?.from
        navigate(typeof destination === 'string' && destination.startsWith('/') && !destination.startsWith('//') ? destination : '/library', {replace:true})
      } else if (mode === 'recovery') {
        await api('/account/recovery', {method:'POST', body:fields})
        await auth.refresh()
        navigate('/library', {replace:true})
      } else {
        const endpoints = {register:'/auth/register', 'verify-email':'/auth/verify-email',
          'resend-verification':'/auth/resend-verification', 'forgot-password':'/auth/password-reset/request',
          'reset-password':'/auth/password-reset/complete', 'change-email':'/account/email/verify'}
        const result = await api(endpoints[mode], {method:'POST', body:fields})
        if (hasToken) {
          window.history.replaceState(null, '', location.pathname)
          if (mode !== 'verify-email') auth.clear()
          setMessage(mode === 'verify-email' ? 'Email verified. You can now log in.' : 'Change complete. Please log in again.')
        } else setMessage(result?.detail || 'If eligible, instructions will be sent by email.')
        event.target.reset()
      }
    } catch (error) { setError(error.status === 401 ? 'Unable to authenticate. Check your credentials, email verification, and account status. You may need to wait before trying again.' : error.message) }
    finally { setBusy(false) }
  }

  return <section><h1>{headings[mode]}</h1>
    {message && <p role="status">{message}</p>}{error && <p role="alert">{error}</p>}
    <form onSubmit={submit}>
      {needsEmail && <label>Email<input name="email" type="email" autoComplete="email" required maxLength={320} /></label>}
      {mode === 'register' && <label>Username<input name="username" required minLength={3} maxLength={30} pattern="[A-Za-z0-9_-]+" autoComplete="username" /><small>3–30 letters, numbers, underscores or hyphens.</small></label>}
      {needsPassword && <label>{mode === 'reset-password' ? 'New password' : 'Password'}<input name="password" type="password" required minLength={['register','reset-password'].includes(mode) ? 12 : undefined} autoComplete={['register','reset-password'].includes(mode) ? 'new-password' : 'current-password'} /></label>}
      {['register','reset-password'].includes(mode) && <p>Use at least 12 characters.</p>}
      {hasToken && (token ? <input name="token" type="hidden" value={token} /> : <label>Link token<input name="token" required autoComplete="off" /></label>)}
      {mode === 'recovery' && <p>Recover an account within 30 days of requesting deletion using its verified email and password.</p>}
      <button disabled={busy}>{busy ? 'Please wait…' : headings[mode]}</button>
    </form>
    {['register','forgot-password','resend-verification'].includes(mode) && import.meta.env.DEV && <p>Local development: open the link printed in the backend terminal. No real email is sent by the development provider.</p>}
    <nav aria-label="Account help"><Link to="/login">Log in</Link><Link to="/register">Create account</Link><Link to="/forgot-password">Forgot password</Link><Link to="/resend-verification">Resend verification</Link><Link to="/recovery">Recover account</Link></nav>
  </section>
}
