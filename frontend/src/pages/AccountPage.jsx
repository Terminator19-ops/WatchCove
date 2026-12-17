import { useEffect, useState } from 'react'
import { api } from '../api.js'
import { useAuth } from '../auth.jsx'

export default function AccountPage() {
  const auth = useAuth()
  const [profile, setProfile] = useState(null)
  const [sessions, setSessions] = useState([])
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function load() {
    try { const [p, s] = await Promise.all([api('/account'), api('/account/sessions')]); setProfile(p); setSessions(s) }
    catch (error) { setError(error.message) }
  }
  useEffect(() => { Promise.resolve().then(load) }, [])
  async function change(event, path, method, invalidates = false) {
    event.preventDefault(); setBusy(true); setError(''); setMessage('')
    const form = event.currentTarget
    const body = Object.fromEntries(new FormData(form))
    if (path === '/account/deletion') {
      if (!window.confirm('Request account deletion? Your sessions will end. Your media is retained for a 30-day recovery period.')) { setBusy(false); return }
      body.confirm = true
    }
    try {
      const result = await api(path, {method, body})
      form.reset()
      if (invalidates) auth.clear()
      else { setMessage(result?.detail || 'Saved.'); await auth.refresh(); await load() }
    } catch (error) { setError(error.message) } finally { setBusy(false) }
  }
  async function revoke(id) {
    setError('')
    try { await api(`/account/sessions/${id}`, {method:'DELETE'}); await auth.refresh(); await load() }
    catch (error) { setError(error.message) }
  }
  return <section><h1>Account</h1>{message && <p role="status">{message}</p>}{error && <p role="alert">{error}</p>}
    {profile && <><p>User ID: {profile.id}</p><p>Username: {profile.username}</p><p>Email: {profile.email} ({profile.email_verified ? 'verified' : 'unverified'})</p><p>Plan: {profile.plan}; status: {profile.status}</p><p>Session idle limit: {Math.round(profile.session_policy.idle_seconds / 86400)} days; total limit: {Math.round(profile.session_policy.absolute_seconds / 86400)} days.</p></>}
    <h2>Change username</h2><form onSubmit={e => change(e, '/account/username', 'PATCH')}><label>New username<input name="username" required minLength={3} maxLength={30} pattern="[A-Za-z0-9_-]+" /></label><button disabled={busy}>Save username</button></form>
    <h2>Change email</h2><p>Your current email remains active until the new address is verified. Verification ends all sessions.</p><form onSubmit={e => change(e, '/account/email', 'POST')}><label>New email<input name="email" type="email" required /></label><Password /><button disabled={busy}>Send verification</button></form>
    <h2>Change password</h2><p>Changing your password ends every session and requires a fresh login.</p><form onSubmit={e => change(e, '/account/password', 'POST', true)}><Password /><label>New password<input name="password" type="password" required minLength={12} autoComplete="new-password" /></label><button disabled={busy}>Change password</button></form>
    <h2>Sessions</h2><ul>{sessions.map(session => <li key={session.id}>{session.current ? 'This session' : session.device_label || 'Browser session'} — created {new Date(session.created_at).toLocaleString()} {session.revoked_at ? '(ended)' : <button onClick={() => revoke(session.id)}>Revoke session</button>}</li>)}</ul>
    <button onClick={async () => { try { await api('/account/sessions/logout-all', {method:'POST'}); auth.clear() } catch (error) { setError(error.message) } }}>Log out all sessions</button>
    <h2>Delete account</h2><p>Your account becomes unavailable immediately. You can recover it for 30 days. Media stays stored and counts toward storage quota during that period.</p><form onSubmit={e => change(e, '/account/deletion', 'POST', true)}><Password /><label className="checkbox"><input type="checkbox" required />I understand the 30-day recovery period.</label><button disabled={busy}>Request account deletion</button></form>
  </section>
}
function Password() { return <label>Current password<input name="current_password" type="password" autoComplete="current-password" required /></label> }
