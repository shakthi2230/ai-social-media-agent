const base = (import.meta.env.VITE_API_BASE_URL ?? (import.meta.env.DEV ? '' : 'http://127.0.0.1:8000')).replace(/\/$/, '')
async function request(path, options = {}) {
  let response
  const { timeoutMs = 30000, ...fetchOptions } = options
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)
  try { response = await fetch(`${base}${path}`, { ...fetchOptions, signal: controller.signal, headers: { ...(options.body && !(options.body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}), ...options.headers } }) }
  catch (error) { if (error.name === 'AbortError') throw new Error(`This request took longer than ${Math.round(timeoutMs / 1000)} seconds. Check the server and try again.`); throw new Error(`Can't reach the API at ${base}. Start the FastAPI backend and check VITE_API_BASE_URL.`) }
  finally { clearTimeout(timer) }
  const data = await response.json().catch(() => ({}))
  if (!response.ok) { const error = new Error(data.detail || `Request failed (${response.status})`); error.status = response.status; throw error }
  return data
}
const json = (method, body) => ({ method, body: JSON.stringify(body) })
export const api = {
  health: () => request('/health'), companies: () => request('/api/company'), company: id => request(`/api/company/${id}`),
  updateCompany: (id, value) => request(`/api/company/${id}`, json('PUT', value)), analyze: website_url => request('/api/company/analyze', json('POST', { website_url })),
  extractLogo: id => request(`/api/company/${id}/logo/extract`, { method: 'POST' }),
  uploadLogo: (id, file) => { const body = new FormData(); body.append('file', file); return request(`/api/company/${id}/logo`, { method: 'POST', body }) },
  research: id => request(`/api/research/${id}`, { method: 'POST' }), posts: id => request(`/api/posts/${id}`),
  ensureToday: (id, force = false) => request(`/api/posts/ensure-today/${id}?force=${force}`, { method: 'POST' }),
  dailyStatus: id => request(`/api/posts/daily-status/${id}`),
  generate: (id, withoutLogo = false) => request(`/api/posts/generate/${id}${withoutLogo ? '?without_logo=true' : ''}`, { method: 'POST', timeoutMs: 420000 }), approve: id => request(`/api/posts/${id}/approve`, { method: 'POST' }),
  makeImage: (id, withoutLogo = false) => request(`/api/posts/${id}/image${withoutLogo ? '?without_logo=true' : ''}`, { method: 'POST', timeoutMs: 180000 }),
  updatePost: (id, body) => request(`/api/posts/${id}`, json('PUT', body)), publish: id => request(`/api/posts/${id}/publish`, { method: 'POST', timeoutMs: 180000 }),
  duplicatePost: id => request(`/api/posts/${id}/duplicate`, { method: 'POST' }),
  deleteCompany: id => request(`/api/company/${id}`, { method: 'DELETE' }),
}
export const assetUrl = path => path?.startsWith('http') ? path : path ? `${base}${path}` : ''
