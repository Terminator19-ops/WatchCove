import test from 'node:test'
import assert from 'node:assert/strict'
import { api, setCsrfToken } from './api.js'

test('API sends cookies and session CSRF on JSON mutations', async () => {
  setCsrfToken('test-csrf')
  globalThis.fetch = async (url, options) => {
    assert.equal(url, '/api/account/username')
    assert.equal(options.credentials, 'include')
    assert.equal(options.headers['X-CSRF-Token'], 'test-csrf')
    assert.equal(options.body, '{"username":"member"}')
    return new Response(null, { status: 204 })
  }
  assert.equal(await api('/account/username', {method: 'PATCH', body: {username:'member'}}), null)
})

test('API exposes safe errors and keeps tokens out of read requests', async () => {
  globalThis.fetch = async (_url, options) => {
    assert.equal(options.headers['X-CSRF-Token'], undefined)
    return Response.json({detail: 'Authentication required'}, {status:401})
  }
  await assert.rejects(api('/auth/me'), error => error.status === 401 && error.message === 'Authentication required')
})
