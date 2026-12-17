import test, { after, before } from 'node:test'
import assert from 'node:assert/strict'
import React, { act } from 'react'
import { createRoot } from 'react-dom/client'
import { JSDOM } from 'jsdom'
import { createServer } from 'vite'

let server, App, dom, root
before(async () => {
  server = await createServer({ server: { middlewareMode: true } })
  App = (await server.ssrLoadModule('/src/App.jsx')).default
})
after(async () => { await server.close() })

async function mount(path, responder) {
  dom = new JSDOM('<div id="root"></div>', { url: `http://localhost${path}` })
  globalThis.window = dom.window
  globalThis.document = dom.window.document
  globalThis.FormData = dom.window.FormData
  globalThis.Event = dom.window.Event
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  globalThis.fetch = responder
  const { BrowserRouter } = await import('react-router-dom')
  root = createRoot(document.getElementById('root'))
  await act(async () => { root.render(React.createElement(BrowserRouter, null, React.createElement(App))) })
}
async function unmount() { await act(async () => root.unmount()); dom.window.close() }
function fill(name, value) { document.querySelector(`[name="${name}"]`).value = value }
async function submit() { await act(async () => { document.querySelector('form').dispatchEvent(new dom.window.Event('submit', {bubbles:true,cancelable:true})) }) }
const unauthenticated = () => Response.json({detail:'Authentication required'}, {status:401})

test('registration form validates fields and submits canonical API payload', async () => {
  let sent
  await mount('/register', async (url, options) => {
    if (url === '/api/auth/register') { sent = JSON.parse(options.body); return Response.json({detail:'Instructions sent if eligible.'}, {status:202}) }
    return unauthenticated()
  })
  assert.match(document.querySelector('h1').textContent, /Create account/)
  assert.equal(document.querySelector('form').checkValidity(), false)
  fill('email','member@example.org'); fill('username','member_1'); fill('password','a sufficiently long password')
  assert.equal(document.querySelector('form').checkValidity(), true)
  await submit()
  assert.equal(sent.email, 'member@example.org')
  assert.equal(sent.username, 'member_1')
  assert.match(document.querySelector('[role="status"]').textContent, /Instructions/)
  await unmount()
})

test('verification consumes a fragment token without displaying it', async () => {
  let sent
  await mount('/verify-email#token=development-test-token', async (url, options) => {
    if (url === '/api/auth/verify-email') { sent = JSON.parse(options.body); return new Response(null, {status:204}) }
    return unauthenticated()
  })
  assert.equal(document.querySelector('[name="token"]').type, 'hidden')
  await submit()
  assert.deepEqual(sent, {token:'development-test-token'})
  assert.equal(window.location.hash, '')
  assert.match(document.querySelector('[role="status"]').textContent, /Email verified/)
  await unmount()
})

test('private pages redirect visitors to login', async () => {
  await mount('/account', async () => unauthenticated())
  assert.equal(window.location.pathname, '/login')
  assert.equal(document.querySelector('h1').textContent, 'Log in')
  await unmount()
})

test('expired session returns an authenticated page to login', async () => {
  let active = true
  await mount('/account', async url => {
    if (!active) return unauthenticated()
    if (url === '/api/auth/me') return Response.json({id:'member-id', username:'member', email:'member@example.org', email_verified:true, plan:'free'})
    if (url === '/api/auth/csrf') return Response.json({csrf_token:'csrf-test'})
    if (url === '/api/account/sessions') return Response.json([])
    return Response.json({id:'member-id', username:'member', email:'member@example.org', email_verified:true, plan:'free', status:'active', session_policy:{idle_seconds:604800, absolute_seconds:2592000}})
  })
  assert.equal(document.querySelector('h1').textContent, 'Account')
  active = false
  await act(async () => window.dispatchEvent(new dom.window.Event('watchcove:unauthenticated')))
  assert.equal(window.location.pathname, '/login')
  await unmount()
})

test('a delayed bootstrap cannot erase a newer successful login', async () => {
  let finishBootstrap
  await mount('/login', async url => {
    if (url === '/api/auth/me') return new Promise(resolve => { finishBootstrap = resolve })
    if (url === '/api/auth/login') return Response.json({user:{id:'member-id',username:'member'}, csrf_token:'csrf-test'})
    if (url === '/api/videos') return Response.json([])
    return Response.json({used_bytes:0, quota_bytes:100, remaining_bytes:100, used_seconds:0, allowance_seconds:600, remaining_seconds:600})
  })
  fill('email','member@example.org'); fill('password','password for testing')
  await submit()
  await act(async () => finishBootstrap(unauthenticated()))
  assert.equal(window.location.pathname, '/library')
  assert.ok([...document.querySelectorAll('button')].some(button => button.textContent === 'Log out'))
  await unmount()
})

test('retry after an outage clears stale connectivity errors for a visitor', async () => {
  let offline = true
  await mount('/login', async () => { if (offline) throw new TypeError('offline'); return unauthenticated() })
  assert.match(document.querySelector('[role="alert"]').textContent, /Cannot connect/)
  offline = false
  const retry = [...document.querySelectorAll('button')].find(button => button.textContent === 'Retry connection')
  await act(async () => retry.click())
  assert.equal(document.querySelector('[role="alert"]'), null)
  await unmount()
})

test('logout supersedes an in-flight account refresh', async () => {
  let refreshes = 0, finishRefresh
  const user = {id:'member-id',username:'member'}
  await mount('/account', async url => {
    if (url === '/api/auth/me') {
      refreshes += 1
      if (refreshes > 1) return new Promise(resolve => { finishRefresh = resolve })
      return Response.json(user)
    }
    if (url === '/api/auth/csrf') return Response.json({csrf_token:'csrf-test'})
    if (url === '/api/auth/logout') return new Response(null, {status:204})
    if (url === '/api/account/sessions') return Response.json([])
    return Response.json({...user, session_policy:{idle_seconds:604800, absolute_seconds:2592000}})
  })
  await act(async () => window.dispatchEvent(new dom.window.Event('watchcove:unauthenticated')))
  const logout = [...document.querySelectorAll('button')].find(button => button.textContent === 'Log out')
  await act(async () => logout.click())
  await act(async () => finishRefresh(Response.json(user)))
  assert.equal(window.location.pathname, '/login')
  assert.equal(document.querySelector('h1').textContent, 'Log in')
  await unmount()
})
