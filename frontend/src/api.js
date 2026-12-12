// Small fetch wrapper that turns any failure into a short, readable message.

const MAX_MESSAGE = 300

function shortMessage(status, statusText, body) {
  const text = typeof body === 'string' ? body.trim() : ''
  const looksHtml = /^<(!doctype|html|head|body)/i.test(text) || /<\/(html|body|div|p|h1)>/i.test(text)
  if (!text || looksHtml || text.length > MAX_MESSAGE) {
    return `Server returned HTTP ${status}${statusText ? ' ' + statusText : ''}.`
  }
  return text
}

function detailMessage(detail) {
  if (typeof detail === 'string') return detail
  // FastAPI validation errors: [{loc, msg, ...}]
  if (Array.isArray(detail)) return detail.map(d => d?.msg || String(d)).join('; ')
  return null
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

export async function api(path, opts) {
  let r
  try {
    r = await fetch(path, opts)
  } catch {
    throw new ApiError('Could not reach the server (network error).', 0)
  }
  const isJson = (r.headers.get('content-type') || '').includes('json')
  let body
  try {
    body = isJson ? await r.json() : await r.text()
  } catch {
    body = ''
  }
  if (!r.ok) {
    const msg = (isJson && body && detailMessage(body.detail)) || shortMessage(r.status, r.statusText, isJson ? '' : body)
    throw new ApiError(msg.length > MAX_MESSAGE ? msg.slice(0, MAX_MESSAGE) + '…' : msg, r.status)
  }
  return body
}

// Upload limits: the defaults of MAX_COBOL_BYTES / MAX_INPUT_BYTES in backend/app/config.py.
// The server can override them via environment variables and always re-checks, so these only
// catch obvious problems before uploading.
export const MAX_COBOL_BYTES = 200000
export const MAX_INPUT_BYTES = 1000000
export const COBOL_EXTENSIONS = ['.cbl', '.cob', '.cpy', '.txt']

const fmt = n => n.toLocaleString('en-US')

export function checkCobolFile(f) {
  const ext = (f.name.match(/\.[^.]+$/) || [''])[0].toLowerCase()
  if (!COBOL_EXTENSIONS.includes(ext)) return `“${f.name}” is not a COBOL file. Use ${COBOL_EXTENSIONS.join(', ')}.`
  if (f.size === 0) return `“${f.name}” is empty.`
  if (f.size > MAX_COBOL_BYTES) return `“${f.name}” is ${fmt(f.size)} bytes; the limit is ${fmt(MAX_COBOL_BYTES)}.`
  return ''
}

export function checkInputFile(f) {
  if (f.size === 0) return `“${f.name}” is empty.`
  if (f.size > MAX_INPUT_BYTES) return `“${f.name}” is ${fmt(f.size)} bytes; the limit is ${fmt(MAX_INPUT_BYTES)}.`
  return ''
}
