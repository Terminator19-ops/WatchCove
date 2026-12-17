let csrfToken = null
export function setCsrfToken(token) { csrfToken = token }

export async function api(path, options = {}) {
  const method = (options.method || 'GET').toUpperCase()
  const headers = { ...options.headers }
  let body = options.body
  if (body && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(body)
  }
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && csrfToken) headers['X-CSRF-Token'] = csrfToken
  const response = await fetch(`/api${path}`, { ...options, method, headers, body, credentials: 'include' })
  const data = response.status === 204 ? null : await response.json().catch(() => null)
  if (!response.ok) {
    const error = new Error(typeof data?.detail === 'string' ? data.detail : 'The request could not be completed. Please try again.')
    error.status = response.status
    if (response.status === 401 && !['/auth/me', '/auth/csrf', '/auth/login', '/account/recovery'].includes(path) && typeof window !== 'undefined') window.dispatchEvent(new Event('watchcove:unauthenticated'))
    throw error
  }
  return data
}
