import React, { useEffect, useMemo, useState } from 'react'
import { CodePane, Evidence, Attempts, Rules, EdgeCases, ExportBar, Evaluation } from './components.jsx'
import { Records } from './Records.jsx'
import { api, checkCobolFile, checkInputFile, COBOL_EXTENSIONS, MAX_COBOL_BYTES, MAX_INPUT_BYTES } from './api.js'

const TABS = ['records', 'attempts', 'rules', 'edge cases', 'evaluation']
const tabId = t => t.replace(/\s+/g, '-')

const MAX_POLL_FAILURES = 3 // consecutive failed polls tolerated (with backoff) before reporting lost contact

// A saved run's real time (from /api/runs run_time), shown in UTC; null when nothing recorded it.
const fmtRunTime = rt => {
  const d = rt?.at ? new Date(rt.at) : null
  return d && !isNaN(d) ? `${d.toISOString().slice(0, 16).replace('T', ' ')} UTC` : null
}

const fmtRanges = rs => rs.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(', ')

// The narrowest [start, end] range among functions whose `key` ranges contain `line`.
function narrowestFunction(functions, key, line) {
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
function geminiIssues(result) {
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

export default function App() {
  const [health, setHealth] = useState(null)
  const [samples, setSamples] = useState({ cobol: [], inputs: [] })
  const [cobolSample, setCobolSample] = useState('INTCALC.cbl')
  const [cobolFile, setCobolFile] = useState(null)
  const [inputSamples, setInputSamples] = useState(['normal.dat', 'edge_cases.dat'])
  const [inputFiles, setInputFiles] = useState([])
  const [useEdge, setUseEdge] = useState(true)
  const [formError, setFormError] = useState('')
  const [jobId, setJobId] = useState(null)
  const [job, setJob] = useState(null)
  const [selected, setSelected] = useState(null)
  const [decisions, setDecisions] = useState({})
  const [tab, setTab] = useState('records')
  const [savedRuns, setSavedRuns] = useState([])
  const [savedPick, setSavedPick] = useState('')
  const [accessCode, setAccessCode] = useState('')
  const [cobolError, setCobolError] = useState('')
  const [inputError, setInputError] = useState('')
  const [poll, setPoll] = useState({ state: 'idle', failures: 0, error: '' }) // idle | ok | reconnecting | lost
  const [pollNonce, setPollNonce] = useState(0)
  const [linkNote, setLinkNote] = useState('')

  useEffect(() => {
    api('/api/health').then(setHealth).catch(e => setFormError('Backend unreachable: ' + e.message))
    api('/api/samples').then(setSamples).catch(() => {})
    api('/api/runs').then(r => { setSavedRuns(r); if (r.length) setSavedPick(r[0].id) }).catch(() => {})
  }, [])

  useEffect(() => {
    if (!jobId) return
    let stop = false, timer = null, failures = 0
    const tick = async () => {
      try {
        const j = await api(`/api/jobs/${jobId}`)
        if (stop) return
        failures = 0
        setPoll({ state: 'ok', failures: 0, error: '' })
        setJob(j)
        if (j.state !== 'done') timer = setTimeout(tick, 1000)
      } catch (e) {
        if (stop) return
        failures += 1
        if (failures > MAX_POLL_FAILURES) { setPoll({ state: 'lost', failures, error: e.message }); return }
        setPoll({ state: 'reconnecting', failures, error: e.message })
        timer = setTimeout(tick, 1000 * 2 ** (failures - 1)) // 1s, 2s, 4s
      }
    }
    tick()
    return () => { stop = true; clearTimeout(timer) }
  }, [jobId, pollNonce])

  const resetRun = () => {
    setFormError(''); setJob(null); setSelected(null); setDecisions({}); setLinkNote('')
    setPoll({ state: 'idle', failures: 0, error: '' })
  }

  const onCobolFile = e => {
    const f = e.target.files[0] || null
    const err = f ? checkCobolFile(f) : ''
    setCobolError(err)
    if (err) e.target.value = ''
    setCobolFile(err ? null : f)
  }

  const onInputFiles = e => {
    const files = [...e.target.files]
    const err = files.map(checkInputFile).filter(Boolean).join(' ')
    setInputError(err)
    if (err) e.target.value = ''
    setInputFiles(err ? [] : files)
  }

  const start = async () => {
    resetRun()
    const fd = new FormData()
    if (cobolFile) fd.append('cobol_file', cobolFile)
    else fd.append('cobol_sample', cobolSample)
    inputFiles.forEach(f => fd.append('input_files', f))
    fd.append('input_samples', inputSamples.join(','))
    fd.append('use_edge_cases', useEdge ? 'true' : 'false')
    fd.append('access_code', accessCode)
    try {
      const { job_id } = await api('/api/jobs', { method: 'POST', body: fd })
      setJobId(job_id)
    } catch (e) { setFormError(e.message); setJobId(null) }
  }

  const openSaved = async (id = savedPick) => {
    resetRun()
    setSavedPick(id)
    try {
      const { job_id } = await api(`/api/runs/${id}/open`, { method: 'POST' })
      setJobId(job_id)
    } catch (e) { setFormError(e.message) }
  }

  const result = job?.result
  const attempt = result?.attempts?.find(a => a.n === result.selected_attempt)
  const fn = result?.functions?.find(f => f.name === selected)
  const running = job && job.state !== 'done'

  const decide = (name, decision, code) => setDecisions(d => ({ ...d, [name]: { decision, code } }))

  const cobolHighlight = useMemo(() => fn?.cobol_lines || [], [fn])
  const pyHighlight = useMemo(() => (fn?.python_lines ? [fn.python_lines] : []), [fn])

  const pickLine = (key, label) => line => {
    const name = narrowestFunction(result?.functions, key, line)
    if (name) { setSelected(name); setLinkNote('') }
    else setLinkNote(`No function is mapped to ${label} line ${line}.`)
  }
  const pickPythonLine = pickLine('python_lines', 'Python')
  const pickCobolLine = pickLine('cobol_lines', 'COBOL')
  const selectFn = name => { setSelected(name); setLinkNote('') }

  const cobolLabel = fn && (fn.cobol_lines.length ? `${fn.name}: COBOL lines ${fmtRanges(fn.cobol_lines)}` : `${fn.name}: no COBOL lines mapped`)
  const pyLabel = fn && (fn.python_lines ? `${fn.name}: Python lines ${fmtRanges([fn.python_lines])}` : `${fn.name}: not found in the Python code`)

  const gem = geminiIssues(result)
  const failEvents = (job?.events || []).filter(e => /^(FAILED|skipped):/.test(e.message))
  const lastEvent = job?.events?.[job.events.length - 1]
  const waitingOnGemini = running && lastEvent && /^Gemini:/.test(lastEvent.message)
  const liveNeedsCode = !!health?.access_code_required

  const loading = !!jobId && !job && poll.state !== 'lost' && !formError
  const fmtNum = n => (n ?? 0).toLocaleString('en-US')

  // WAI-ARIA tabs: arrow keys move between tabs, Home/End jump to the ends.
  const onTabKey = e => {
    const i = TABS.indexOf(tab)
    const next = { ArrowRight: (i + 1) % TABS.length, ArrowLeft: (i - 1 + TABS.length) % TABS.length, Home: 0, End: TABS.length - 1 }[e.key]
    if (next === undefined) return
    e.preventDefault()
    setTab(TABS[next])
    document.getElementById(`tab-${tabId(TABS[next])}`)?.focus()
  }

  const savedCard = savedRuns.length > 0 && (
    <section className="card">
      <div className="card-head">
        <h2>Saved runs</h2>
        <span className="muted">Real results from earlier runs, shown without calling Gemini again.</span>
      </div>
      {liveNeedsCode && <p className="intro">Live runs need an access code. Saved runs below are real results and open for everyone.</p>}
      <div className="runcards">
        {savedRuns.map(r => {
          const [ok, total] = String(r.parity).split('/').map(Number)
          const pct = total > 0 ? (100 * ok) / total : null
          return (
            <div key={r.id} className={`runcard ${savedPick === r.id && result?.saved_run?.id === r.id ? 'sel' : ''}`}>
              <div className="runcard-head">
                <h3 className="runcard-source">{r.source}</h3>
                <span className={`badge ${r.status === 'parity' ? 'pass' : 'fail'}`}>{r.status || 'unknown'}</span>
              </div>
              <div className="runcard-parity">
                <span className="big-num">{r.parity}</span><span className="muted"> identical records</span>
              </div>
              {pct != null && <div className="bar" role="img" aria-label={`${r.parity} records identical`}><span style={{ width: `${pct}%` }} className={pct === 100 ? 'full' : ''} /></div>}
              <div className="runcard-meta">
                <span>{r.model || 'model not recorded'}</span><span>·</span><span>{r.attempts} attempt{r.attempts === 1 ? '' : 's'}</span>
              </div>
              <div className="runcard-foot">
                {fmtRunTime(r.run_time)
                  ? <span className="muted small" title={`Run time: ${r.run_time.source}`}>{fmtRunTime(r.run_time)}</span>
                  : <span className="muted small" title="This saved run does not record when it ran">committed run</span>}
                <button className="primary" onClick={() => openSaved(r.id)} disabled={running}
                  aria-label={`Open saved run ${r.source}, ${fmtRunTime(r.run_time) || 'committed run'}`}>Open saved run</button>
              </div>
            </div>
          )
        })}
      </div>
    </section>
  )

  return (
    <div className="app">
      <header className="appheader">
        <div className="brand">
          <span className="logo" aria-hidden="true">PL</span>
          <div>
            <h1>ParityLens</h1>
            <p className="tagline">COBOL → Python with executable parity checks</p>
          </div>
        </div>
        <div className="pills">
          {health && <span className="pill" title={`fallbacks: ${(health.fallback_models || []).join(', ')}`}>model: <b>{health.model}</b> (+{(health.fallback_models || []).length} fallbacks)</span>}
          {health && !health.gemini_key_configured && <span className="pill bad">GEMINI_API_KEY not set</span>}
          {health && !health.cobc && <span className="pill bad">cobc missing</span>}
        </div>
      </header>

      <div className="banner" role="note"><span className="banner-icon" aria-hidden="true">!</span>Generated code is a proposal. Parity holds only for tested inputs.</div>

      {liveNeedsCode && savedCard}

      <section className="card setup">
        <div className="card-head"><h2>New live run</h2></div>
        <ol className="steps">
          <li className="step">
            <div className="step-head"><span className="step-num" aria-hidden="true">1</span><h3>COBOL module</h3></div>
            <label className="field-label" htmlFor="cobol-sample">Sample</label>
            <select id="cobol-sample" value={cobolSample} disabled={!!cobolFile} onChange={e => setCobolSample(e.target.value)}>
              {samples.cobol.map(s => <option key={s}>{s}</option>)}
            </select>
            {cobolFile && <span className="muted small">Sample not used: an uploaded file is selected.</span>}
            <div className="or">or upload</div>
            <label className="filepick">
              <input type="file" className="visually-hidden" accept={COBOL_EXTENSIONS.join(',')} onChange={onCobolFile} aria-label="Upload a COBOL module" />
              <span className="filepick-btn">Choose file…</span>
              <span className={`filepick-name ${cobolFile ? '' : 'muted'}`}>{cobolFile ? cobolFile.name : 'No file chosen'}</span>
            </label>
            <span className="muted small">{COBOL_EXTENSIONS.join(' ')} · max {MAX_COBOL_BYTES.toLocaleString('en-US')} bytes</span>
            {cobolError && <div className="error inline" role="alert">{cobolError}</div>}
          </li>
          <li className="step">
            <div className="step-head"><span className="step-num" aria-hidden="true">2</span><h3>Input files</h3></div>
            <div className="checks">
              {samples.inputs.map(s => (
                <label key={s} className="check">
                  <input type="checkbox" checked={inputSamples.includes(s)}
                    onChange={e => setInputSamples(v => e.target.checked ? [...v, s] : v.filter(x => x !== s))} /> {s}
                </label>
              ))}
            </div>
            <div className="or">and/or upload</div>
            <label className="filepick">
              <input type="file" className="visually-hidden" multiple onChange={onInputFiles} aria-label="Upload input files" />
              <span className="filepick-btn">Choose files…</span>
              <span className={`filepick-name ${inputFiles.length ? '' : 'muted'}`}>{inputFiles.length ? inputFiles.map(f => f.name).join(', ') : 'No files chosen'}</span>
            </label>
            <span className="muted small">text · max {MAX_INPUT_BYTES.toLocaleString('en-US')} bytes each</span>
            {inputError && <div className="error inline" role="alert">{inputError}</div>}
          </li>
          <li className="step">
            <div className="step-head"><span className="step-num" aria-hidden="true">3</span><h3>Run</h3></div>
            <label className="check">
              <input type="checkbox" checked={useEdge} onChange={e => setUseEdge(e.target.checked)} />
              add Gemini-generated edge-case records
            </label>
            {health?.access_code_required && (
              <input type="password" placeholder="access code for live runs" value={accessCode} aria-label="Access code for live runs"
                onChange={e => setAccessCode(e.target.value)} />
            )}
            <button className="primary big" onClick={start} disabled={running || !!cobolError || !!inputError}>
              {running ? <><span className="spinner light" /> Running…</> : 'Translate & verify'}</button>
          </li>
        </ol>
        {formError && <div className="error" role="alert">{formError}</div>}
      </section>

      {!liveNeedsCode && savedCard}

      {poll.state === 'reconnecting' && (
        <div className="card warn" role="status"><span className="spinner" /> Reconnecting… (attempt {poll.failures} of {MAX_POLL_FAILURES}: {poll.error})</div>
      )}
      {poll.state === 'lost' && (
        <div className="card error row" role="alert">
          <span>Lost contact with the job after {MAX_POLL_FAILURES + 1} failed requests: {poll.error}</span>
          <button onClick={() => { setPoll({ state: 'reconnecting', failures: 0, error: '' }); setPollNonce(n => n + 1) }} aria-label="Retry contacting the job">Retry</button>
        </div>
      )}

      {!job && !loading && poll.state !== 'lost' && (
        <section className="card empty">
          <div className="empty-icon" aria-hidden="true">⇄</div>
          <h2>Nothing open yet</h2>
          <p className="muted">Pick a module and run it, or open a saved run{savedRuns.length ? (liveNeedsCode ? ' above' : ' below the run form') : ''}.</p>
        </section>
      )}
      {loading && (
        <section className="card skeleton" aria-busy="true" aria-label="Loading run">
          <div className="sk sk-title" /><div className="sk-row"><div className="sk sk-kpi" /><div className="sk sk-kpi" /><div className="sk sk-kpi" /><div className="sk sk-kpi" /></div>
          <div className="sk sk-block" />
        </section>
      )}

      {(waitingOnGemini || failEvents.length > 0 || gem.failed.length > 0 || gem.nFallbacks > 0 || gem.retries > 0) && (
        <section className={`card gemstate ${failEvents.length || gem.fallbacks.length || gem.nFallbacks ? 'warn' : ''}`} role="status">
          {waitingOnGemini && <div><span className="spinner" /> Waiting on Gemini ({lastEvent.stage}). Retries and model fallbacks are listed here when the run finishes.</div>}
          {gem.fallbacks.map((f, i) => (
            <div key={i}><b>Gemini fell back</b> during {f.stage}: {f.from} failed{f.status ? ` (HTTP ${f.status})` : ''}, continued on <b>{f.to}</b>.</div>
          ))}
          {gem.nFallbacks > 0 && gem.fallbacks.length === 0 && <div><b>Gemini fell back</b> to another model {gem.nFallbacks} time(s).</div>}
          {gem.retries > 0 && <div><b>Gemini retried</b> {gem.retries} transient error(s) before succeeding or falling back.</div>}
          {gem.failed.length > 0 && (
            <details><summary>{gem.failed.length} failed Gemini call(s)</summary>
              <ul>{gem.failed.map((e, i) => <li key={i}>{e.stage} · {e.model || 'model not recorded'} · try {e.attempt} · {e.status ? `HTTP ${e.status}` : 'no status'}{e.error ? ` · ${e.error}` : ''}</li>)}</ul>
            </details>
          )}
          {failEvents.map((e, i) => <div key={i}><b>{e.stage}</b>: {e.message}</div>)}
        </section>
      )}

      {job && (
        <section className="card">
          <div className="card-head">
            <h2>Progress {running && <><span className="spinner" aria-hidden="true" /><span className="visually-hidden">running</span></>}</h2>
            {result?.saved_run && <span className="pill saved">
              {fmtRunTime(result.saved_run.run_time) ? `Saved run from ${fmtRunTime(result.saved_run.run_time)}` : 'Committed saved run'} · timings are from that run</span>}
          </div>
          <ol className="events">
            {job.events.map((e, i) => <li key={i}><code>{e.t}s</code> <b>{e.stage}</b> {e.message}</li>)}
          </ol>
        </section>
      )}

      {result?.error && (
        <section className="card error">
          <h2>Run failed at stage “{result.error.stage}”</h2>
          <p>{result.error.message}</p>
          {result.error.kind === 'gemini' && <p className="muted">Gemini/API failure after bounded retries. No result was invented; any attempts below are what actually ran.</p>}
        </section>
      )}
      {result?.warnings?.length > 0 && (
        <section className="card warn">{result.warnings.map((w, i) => <div key={i}>⚠ {w}</div>)}</section>
      )}

      {attempt && (
        <>
          <section className="kpis" aria-label="Run summary">
            <Stat label="status" value={result.status === 'parity' ? 'parity on tested inputs' : result.status} tone={result.status === 'parity' ? 'good' : 'bad'} />
            <Stat label="parity" value={`${attempt.parity_pct}%`} sub={`${attempt.identical} / ${attempt.total} identical records`} tone={attempt.parity_pct < 100 ? 'bad' : 'good'}
              bar={attempt.parity_pct} />
            <Stat label="attempts" value={result.attempts.length} sub={`showing #${attempt.n}`} />
            <Stat label="time to parity" value={result.time_to_parity_s != null ? `${result.time_to_parity_s}s` : 'not reached'} tone={result.time_to_parity_s == null ? 'bad' : ''} />
            <Stat label="tokens in / out" value={`${fmtNum(result.usage.input_tokens)} / ${fmtNum(result.usage.output_tokens)}`} />
            <Stat label="est. cost" value={`$${result.usage.est_cost_usd}`} />
            <Stat label="models used" value={(result.usage.models_used || [result.model]).join(' + ')} tone={(result.usage.fallbacks || 0) > 0 ? 'bad' : ''}
              sub={(result.usage.fallbacks || 0) > 0 ? `fallback used ${result.usage.fallbacks}×` : null} />
          </section>

          <section className="sidebyside">
            <CodePane title="COBOL (original)" hint="click a line" code={result.cobol_source} highlight={cobolHighlight}
              onLineClick={pickCobolLine} label={cobolLabel} />
            <CodePane title={`Python (attempt #${attempt.n})`} hint="click a line" code={result.code}
              highlight={pyHighlight} onLineClick={pickPythonLine} label={pyLabel} />
          </section>
          {linkNote && <p className="muted linknote" role="status">{linkNote}</p>}

          <section className="card">
            <div className="card-head"><h2>Functions</h2><span className="muted">Select a function to review its evidence.</span></div>
            <div className="fnlist">
              {result.functions.map(f => (
                <button key={f.name} className={`fn ${f.status} ${selected === f.name ? 'sel' : ''}`} onClick={() => selectFn(f.name)}
                  aria-pressed={selected === f.name}>
                  <span className="dot" aria-hidden="true" />{f.name} <span className={`tag ${f.status}`}>{f.status}</span>
                  {f.needs_review && <span className="tag review">needs review</span>}
                  {decisions[f.name] && <span className={`tag decided ${decisions[f.name].decision}`}>{decisions[f.name].decision}</span>}
                </button>
              ))}
            </div>
            {fn ? <Evidence fn={fn} code={result.code} decision={decisions[fn.name]} onDecide={decide} jobId={jobId} api={api} accessCode={accessCode} />
              : <p className="muted empty-inline">Select a function above, or click a line in either code pane, to see its evidence and linked lines.</p>}
          </section>

          <ExportBar result={result} decisions={decisions} api={api} />

          <section className="card">
            <h2 className="visually-hidden">Details</h2>
            <div className="tabs" role="tablist" aria-label="Run details" onKeyDown={onTabKey}>
              {TABS.map(t => (
                <button key={t} id={`tab-${tabId(t)}`} role="tab" aria-selected={tab === t} aria-controls={`panel-${tabId(t)}`}
                  tabIndex={tab === t ? 0 : -1} className={tab === t ? 'sel' : ''} onClick={() => setTab(t)}>{t}</button>
              ))}
            </div>
            <div role="tabpanel" id={`panel-${tabId(tab)}`} aria-labelledby={`tab-${tabId(tab)}`} tabIndex={0} className="tabpanel">
              {tab === 'records' && <Records attempts={result.attempts} selected={result.selected_attempt} layout={result.output_layout} />}
              {tab === 'attempts' && <Attempts attempts={result.attempts} selected={result.selected_attempt} />}
              {tab === 'rules' && <Rules rules={result.rules} />}
              {tab === 'edge cases' && <EdgeCases cases={result.edge_cases} />}
              {tab === 'evaluation' && <Evaluation api={api} />}
            </div>
          </section>
        </>
      )}
    </div>
  )
}

function Stat({ label, value, sub, tone, bar }) {
  return (
    <div className={`stat ${tone || ''}`}>
      <div className="stat-label">{label}</div>
      <div className="v">{value}</div>
      {bar != null && <div className="bar" role="img" aria-label={`${bar}% parity`}><span style={{ width: `${bar}%` }} className={bar === 100 ? 'full' : ''} /></div>}
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  )
}
