// Pure helpers that derive what the UI shows from a job / result exactly as the backend returns it.
// Nothing here invents progress or results: every value comes from job.events or job.result.

export const fmtNum = n => (n ?? 0).toLocaleString('en-US')
export const fmtRanges = rs => rs.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(', ')
export const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`

export function fmtSeconds(s) {
  if (s == null || isNaN(s)) return '–'
  if (s < 60) return `${Math.round(s * 10) / 10}s`
  const m = Math.floor(s / 60), r = Math.round(s - m * 60)
  return `${m}m ${String(r).padStart(2, '0')}s`
}

// A saved run's real time (from /api/runs run_time), shown in UTC; null when nothing recorded it.
export const fmtRunTime = rt => {
  const d = rt?.at ? new Date(rt.at) : null
  return d && !isNaN(d) ? `${d.toISOString().slice(0, 16).replace('T', ' ')} UTC` : null
}

export const programId = src => (src || '').match(/PROGRAM-ID\.\s*([A-Za-z0-9-]+)/i)?.[1] || null

// The narrowest function whose `key` ranges contain `line`.
export function narrowestFunction(functions, key, line) {
  let best = null
  for (const f of functions || []) {
    const ranges = key === 'python_lines' ? (f.python_lines ? [f.python_lines] : []) : f[key] || []
    for (const [a, b] of ranges) {
      if (line >= a && line <= b && (!best || b - a < best.width)) best = { name: f.name, width: b - a }
    }
  }
  return best?.name || null
}

// Gemini retries / model fallbacks, from the real call log (only available once the run is done).
export function geminiIssues(result) {
  const log = result?.gemini_log || []
  const failed = log.filter(e => e.status !== 200)
  const fallbacks = []
  log.forEach((e, i) => {
    if (e.status !== 200 || !e.model) return
    const prevFail = log.slice(0, i).reverse().find(p => p.stage === e.stage && p.status !== 200 && p.model && p.model !== e.model)
    const prevOk = log.slice(0, i).some(p => p.stage === e.stage && p.status === 200)
    if (prevFail && !prevOk) fallbacks.push({ stage: e.stage, from: prevFail.model, status: prevFail.status, to: e.model })
  })
  return { failed, fallbacks, retries: result?.usage?.retries || 0, nFallbacks: result?.usage?.fallbacks || 0 }
}

// Fixed stages of backend/app/pipeline.py, in order. Verification attempts are added from events.
// The COBOL reference run comes first (fail fast, no tokens spent); edge cases run in parallel
// with translation, so they come before it here and report their own finish event.
export const STAGES = [
  { id: 'compile', label: 'Compile', detail: 'GnuCOBOL cobc' },
  { id: 'run', label: 'Run COBOL', detail: 'reference outputs' },
  { id: 'understand', label: 'Understand', detail: 'Gemini: business rules (parallel)' },
  { id: 'edge_cases', label: 'Edge cases', detail: 'Gemini: test records (parallel)' },
  { id: 'translate', label: 'Translate', detail: 'Gemini: COBOL → Python' },
]

const ATTEMPT_DONE = /^Attempt (\d+): (\d+)\/(\d+) identical \(([\d.]+)%\)/
const ATTEMPT_START = /^Attempt (\d+): running/

// Pipeline view of a job, derived only from its recorded events.
// Each stage: { id, label, state: pending|running|done|failed|skipped, t, dur }
export function pipelineFromJob(job) {
  const events = job?.events || []
  const running = !!job && job.state !== 'done'
  // a parallel stage's "ready" event does not end the stage that is still running
  const PARALLEL = ['understand', 'edge_cases']
  const lastMain = [...events].reverse().find(e => !(PARALLEL.includes(e.stage) && /^(ready|skipped):/.test(e.message)))
  const failedStage = job?.result?.error?.stage
  const stageEvents = id => events.filter(e => e.stage === id)
  const nextT = idx => events.slice(idx + 1).find(Boolean)?.t

  const stages = STAGES.map(s => {
    const evs = stageEvents(s.id)
    if (!evs.length) {
      const laterReached = events.some(e => STAGES.findIndex(x => x.id === e.stage) > STAGES.findIndex(x => x.id === s.id) || e.stage === 'verify')
      return { ...s, state: laterReached ? 'skipped' : job?.state === 'done' && job.result?.error ? 'not-run' : 'pending' }
    }
    const first = events.indexOf(evs[0])
    const skipped = evs.some(e => /^skipped:/.test(e.message))
    const failed = evs.some(e => /^FAILED:/.test(e.message)) || (failedStage === s.id && !running)
    const finish = evs.find(e => /^ready:/.test(e.message))
    const isCurrent = running && lastMain && (lastMain.stage === s.id || (PARALLEL.includes(s.id) && !finish && !skipped && PARALLEL.concat('translate').includes(lastMain.stage)))
    // Time spent in this stage = the gaps after each of its events (a stage can recur, e.g. the
    // COBOL run on edge cases). A parallel stage that reports its own finish uses that instead.
    let dur = null
    if (finish) dur = finish.t - evs[0].t
    else evs.forEach(e => { const n = nextT(events.indexOf(e)); if (n != null) dur = (dur || 0) + (n - e.t) })
    return {
      ...s, t: evs[0].t, dur,
      state: failed ? 'failed' : skipped ? 'skipped' : isCurrent ? 'running' : 'done',
      note: skipped ? evs.find(e => /^skipped:/.test(e.message)).message.replace(/^skipped:\s*/, '') : null,
      first,
    }
  })

  // A failure reported under a stage outside STAGES (e.g. "config") belongs to the stage that was running.
  if (job?.state === 'done' && job.result?.error && !stages.some(s => s.state === 'failed') && !events.some(e => e.stage === 'verify')) {
    const lastStarted = [...stages].reverse().find(s => s.state === 'done')
    if (lastStarted) lastStarted.state = 'failed'
  }

  // Verification attempts and the repairs between them.
  const attempts = []
  events.forEach((e, idx) => {
    let m
    if (e.stage === 'verify' && (m = e.message.match(ATTEMPT_START))) {
      attempts.push({ n: +m[1], t: e.t, state: running && idx === events.length - 1 ? 'running' : 'done' })
    } else if (e.stage === 'verify' && (m = e.message.match(ATTEMPT_DONE))) {
      const a = attempts.find(x => x.n === +m[1]) || (attempts.push({ n: +m[1], t: e.t }), attempts[attempts.length - 1])
      Object.assign(a, { identical: +m[2], total: +m[3], pct: +m[4], dur: e.t - a.t, state: +m[4] === 100 ? 'pass' : 'partial' })
    } else if (e.stage === 'repair') {
      const prev = attempts[attempts.length - 1]
      if (!prev) return
      if (/^FAILED:/.test(e.message)) prev.repair = { state: 'failed', message: e.message }
      else if (/Repair limit/.test(e.message)) prev.repairLimit = e.message
      else prev.repair = { state: running && idx === events.length - 1 ? 'running' : 'done', t: e.t, message: e.message }
    }
  })
  return { stages, attempts, running }
}

// Line markers for the Python editor from a unified diff (difflib format, old -> new).
// Returns { [newLine]: 'add' | 'mod' | 'del-after' }.
export function diffMarkers(udiff) {
  const marks = {}
  if (!udiff) return marks
  let newLine = 0, pendingDel = 0
  for (const l of udiff.split('\n')) {
    const h = l.match(/^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/)
    if (h) { newLine = +h[1]; pendingDel = 0; continue }
    if (!newLine || l.startsWith('---') || l.startsWith('+++')) continue
    if (l.startsWith('-')) { pendingDel += 1; continue }
    if (l.startsWith('+')) {
      marks[newLine] = pendingDel > 0 ? 'mod' : 'add'
      if (pendingDel > 0) pendingDel -= 1
      newLine += 1; continue
    }
    if (pendingDel > 0 && newLine > 1) marks[newLine - 1] = marks[newLine - 1] || 'del-after'
    pendingDel = 0
    newLine += 1
  }
  return marks
}

// Unified diff -> rows with old/new line numbers, for a GitHub-style view.
export function diffRows(udiff) {
  const rows = []
  let o = 0, n = 0
  for (const l of (udiff || '').split('\n')) {
    if (l.startsWith('---') || l.startsWith('+++')) continue
    const h = l.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)/)
    if (h) { o = +h[1]; n = +h[2]; rows.push({ kind: 'hunk', text: l }); continue }
    if (l.startsWith('+')) rows.push({ kind: 'add', o: null, n: n++, text: l.slice(1) })
    else if (l.startsWith('-')) rows.push({ kind: 'del', o: o++, n: null, text: l.slice(1) })
    else if (l.length || rows.length) rows.push({ kind: 'ctx', o: o++, n: n++, text: l.slice(1) })
  }
  return rows
}

export function diffStats(udiff) {
  let add = 0, del = 0
  for (const l of (udiff || '').split('\n')) {
    if (l.startsWith('+') && !l.startsWith('+++')) add++
    else if (l.startsWith('-') && !l.startsWith('---')) del++
  }
  return { add, del }
}
