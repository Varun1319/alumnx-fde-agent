// Anonymous per-browser identity: lets a visitor come back to their own chats without a login.
function userId() {
  let id = localStorage.getItem('alumnx_uid')
  if (!id) {
    id = 'u_' + crypto.randomUUID().replace(/-/g, '')
    localStorage.setItem('alumnx_uid', id)
  }
  return id
}

export function adminHeader() {
  const k = sessionStorage.getItem('alumnx_admin_key')
  return k ? { 'X-Admin-Token': k } : {}
}

async function call(path, opts = {}) {
  const headers = { 'X-User-Id': userId(), ...(opts.headers || {}) }
  const res = await fetch('/api' + path, { ...opts, headers })
  if (!res.ok) {
    let detail = 'Something went wrong.'
    try { detail = (await res.json()).detail || detail } catch { /* not json */ }
    const err = new Error(detail)
    err.status = res.status
    throw err
  }
  return res.json()
}

const json = (body) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export const api = {
  health: () => call('/health'),
  list: () => call('/conversations'),
  create: () => call('/conversations', { method: 'POST' }),
  get: (id) => call(`/conversations/${id}`),
  remove: (id) => call(`/conversations/${id}`, { method: 'DELETE' }),
  send: (id, text) => call(`/conversations/${id}/messages`, json({ text })),
  upload: (id, file) => {
    const fd = new FormData()
    fd.append('file', file)
    return call(`/conversations/${id}/resume`, { method: 'POST', body: fd })
  },
  feedback: (id, message_id, rating) => call(`/conversations/${id}/feedback`, json({ message_id, rating })),
  // the dashboard key (if the deployment sets ADMIN_TOKEN) lives only for this browser tab
  analytics: () => call('/analytics', { headers: adminHeader() }),
  analyticsConversation: (id) => call(`/analytics/conversations/${id}`, { headers: adminHeader() }),
}

export const usd = (n) => (n < 0.01 ? '$' + (n || 0).toFixed(5) : '$' + n.toFixed(4))
