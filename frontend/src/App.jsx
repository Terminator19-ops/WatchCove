import { Link, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { AuthProvider, useAuth } from './auth.jsx'
import AuthPage from './pages/AuthPage.jsx'
import AccountPage from './pages/AccountPage.jsx'
import UploadPage from './pages/uploadpage.jsx'
import LibraryPage from './pages/librarypage.jsx'
import PlayerPage from './pages/playerpage.jsx'

export default function App() { return <AuthProvider><Layout /></AuthProvider> }
function Layout() {
  const auth = useAuth()
  return <><header><Link to="/">WatchCove</Link><nav aria-label="Main navigation">
    {auth.user ? <><Link to="/library">Library</Link><Link to="/upload">Upload</Link><Link to="/account">Account</Link><button onClick={() => auth.logout().catch(() => window.alert('Logout failed. Please try again.'))}>Log out</button></> : <><Link to="/login">Log in</Link><Link to="/register">Create account</Link></>}
  </nav></header><main>{auth.error && <p role="alert">{auth.error} <button onClick={auth.refresh}>Retry connection</button></p>}
    <Routes><Route path="/" element={auth.user ? <Navigate to="/library" replace /> : <Welcome />} />
      {['login','register','verify-email','resend-verification','forgot-password','reset-password','recovery','change-email'].map(mode => <Route key={mode} path={`/${mode}`} element={<AuthPage key={mode} mode={mode} />} />)}
      <Route element={<Protected />}><Route path="/library" element={<LibraryPage />} /><Route path="/upload" element={<UploadPage />} /><Route path="/player" element={<Navigate to="/library" replace />} /><Route path="/player/:videoId" element={<PlayerPage />} /><Route path="/account" element={<AccountPage />} /></Route>
      <Route path="*" element={<p>Page not found. <Link to="/">Go home</Link></p>} />
    </Routes></main></>
}
function Protected() {
  const auth = useAuth()
  const location = useLocation()
  if (auth.loading) return <p role="status">Checking your session…</p>
  if (auth.error) return <p>Your account is unavailable until the connection is restored.</p>
  return auth.user ? <Outlet /> : <Navigate to="/login" state={{from:location.pathname}} replace />
}
function Welcome() { return <section><h1>WatchCove</h1><p>Your private video library.</p><p><Link to="/login">Log in</Link> or <Link to="/register">create an account</Link> to get started.</p></section> }
