import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { api, setCsrfToken } from './api.js'

const AuthContext = createContext(null)
export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const generation = useRef(0)
  const clear = useCallback(() => { generation.current += 1; setUser(null); setCsrfToken(null); setError(''); setLoading(false) }, [])
  const refresh = useCallback(async () => {
    const attempt = ++generation.current
    try {
      const current = await api('/auth/me')
      const csrf = await api('/auth/csrf')
      if (attempt !== generation.current) return null
      setCsrfToken(csrf.csrf_token)
      setUser(current)
      setError('')
      return current
    } catch (error) {
      if (attempt !== generation.current) return null
      setUser(null); setCsrfToken(null)
      setError(error.status === 401 ? '' : 'Cannot connect to WatchCove. Please check the server and try again.')
      return null
    } finally { if (attempt === generation.current) setLoading(false) }
  }, [])
  useEffect(() => {
    Promise.resolve().then(refresh)
    window.addEventListener('watchcove:unauthenticated', refresh)
    return () => window.removeEventListener('watchcove:unauthenticated', refresh)
  }, [refresh, clear])
  async function login(email, password) {
    const attempt = ++generation.current
    const result = await api('/auth/login', { method: 'POST', body: {email, password} })
    if (attempt !== generation.current) return null
    setCsrfToken(result.csrf_token)
    setUser(result.user)
    setError('')
    setLoading(false)
    return result.user
  }
  async function logout() {
    generation.current += 1
    await api('/auth/logout', {method:'POST'})
    clear()
  }
  return <AuthContext.Provider value={{user, loading, error, refresh, login, logout, clear}}>{children}</AuthContext.Provider>
}
// Kept with the provider to keep the authentication boundary in one module.
// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() { return useContext(AuthContext) }
