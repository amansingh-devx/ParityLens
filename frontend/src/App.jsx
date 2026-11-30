import React, { useEffect, useMemo, useState } from 'react'
import { CodePane, Evidence, Records, Attempts, Rules, EdgeCases, ExportBar } from './components.jsx'

async function api(path, opts) {
  const r = await fetch(path, opts)
  const isJson = (r.headers.get('content-type') || '').includes('json')
  const body = isJson ? await r.json() : await r.text()
  if (!r.ok) throw new Error((isJson && body.detail) || body || `HTTP ${r.status}`)
  return body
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

  useEffect(() => {
    api('/api/health').then(setHealth).catch(e => setFormError('Backend unreachable: ' + e.message))
    api('/api/samples').then(setSamples).catch(() => {})
    api('/api/runs').then(r => { setSavedRuns(r); if (r.length) setSavedPick(r[0].id) }).catch(() => {})
  }, [])

  useEffect(() => {
    if (!jobId) return
    let stop = false
    const tick = async () => {
      try {
        const j = await api(`/api/jobs/${jobId}`)
        if (stop) return
        setJob(j)
        if (j.state !== 'done') setTimeout(tick, 1000)
      } catch (e) { if (!stop) setFormError('Lost contact with the job: ' + e.message) }
    }
    tick()
    return () => { stop = true }
  }, [jobId])

  const start = async () => {
    setFormError(''); setJob(null); setSelected(null); setDecisions({})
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

  const openSaved = async () => {
    setFormError(''); setJob(null); setSelected(null); setDecisions({})
    try {
      const { job_id } = await api(`/api/runs/${savedPick}/open`, { method: 'POST' })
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

  const pickPythonLine = (line) => {
    const hit = result?.functions?.find(f => f.python_lines && line >= f.python_lines[0] && line <= f.python_lines[1])
    if (hit) setSelected(hit.name)
  }

  return (
    <div className="app">
      <header>
        <h1>ParityLens</h1>
        <span className="muted">COBOL → Python with executable parity checks</span>
        <span className="spacer" />
        {health && <span className="pill" title={`fallbacks: ${(health.fallback_models || []).join(', ')}`}>model: {health.model} (+{(health.fallback_models || []).length} fallbacks)</span>}
        {health && !health.gemini_key_configured && <span className="pill bad">GEMINI_API_KEY not set</span>}
        {health && !health.cobc && <span className="pill bad">cobc missing</span>}
      </header>

      <div className="banner">Generated code is a proposal. Parity holds only for tested inputs.</div>

      <section className="card setup">
        <div>
          <label>COBOL module</label>
          <select value={cobolSample} disabled={!!cobolFile} onChange={e => setCobolSample(e.target.value)}>
            {samples.cobol.map(s => <option key={s}>{s}</option>)}
          </select>
          <span className="muted"> or upload </span>
          <input type="file" accept=".cbl,.cob,.cpy,.txt" onChange={e => setCobolFile(e.target.files[0] || null)} />
        </div>
        <div>
          <label>Input files</label>
          {samples.inputs.map(s => (
            <label key={s} className="check">
              <input type="checkbox" checked={inputSamples.includes(s)}
                onChange={e => setInputSamples(v => e.target.checked ? [...v, s] : v.filter(x => x !== s))} /> {s}
            </label>
          ))}
          <span className="muted"> and/or upload </span>
          <input type="file" multiple onChange={e => setInputFiles([...e.target.files])} />
        </div>
        <div>
          <label className="check">
            <input type="checkbox" checked={useEdge} onChange={e => setUseEdge(e.target.checked)} />
            add Gemini-generated edge-case records
          </label>
          {health?.access_code_required && (
            <input type="password" placeholder="access code for live runs" value={accessCode}
              onChange={e => setAccessCode(e.target.value)} style={{ marginRight: 8 }} />
          )}
          <button className="primary" onClick={start} disabled={running}>{running ? 'Running…' : 'Translate & verify'}</button>
        </div>
        {savedRuns.length > 0 && (
          <div>
            <label>Saved run</label>
            <select value={savedPick} onChange={e => setSavedPick(e.target.value)}>
              {savedRuns.map(r => <option key={r.id} value={r.id}>
                {r.saved_at} · {r.source} · {r.model} · {r.parity} identical · {r.attempts} attempt(s)</option>)}
            </select>{' '}
            <button onClick={openSaved} disabled={running}>Open saved run</button>
            <span className="muted"> real results from an earlier run, shown without calling Gemini again</span>
          </div>
        )}
        {formError && <div className="error">{formError}</div>}
      </section>

      {job && (
        <section className="card">
          <h3>Progress {running && <span className="spinner" />}
            {result?.saved_run && <span className="pill saved">Saved run from {result.saved_run.saved_at} · timings are from that run</span>}</h3>
          <ol className="events">
            {job.events.map((e, i) => <li key={i}><code>{e.t}s</code> <b>{e.stage}</b> {e.message}</li>)}
          </ol>
        </section>
      )}

      {result?.error && (
        <section className="card error">
          <h3>Run failed at stage “{result.error.stage}”</h3>
          <p>{result.error.message}</p>
          {result.error.kind === 'gemini' && <p className="muted">Gemini/API failure after bounded retries. No result was invented; any attempts below are what actually ran.</p>}
        </section>
      )}
      {result?.warnings?.length > 0 && (
        <section className="card warn">{result.warnings.map((w, i) => <div key={i}>⚠ {w}</div>)}</section>
      )}

      {attempt && (
        <>
          <section className="card summary">
            <Stat label="status" value={result.status === 'parity' ? 'parity on tested inputs' : result.status} bad={result.status !== 'parity'} />
            <Stat label="identical records" value={`${attempt.identical} / ${attempt.total}`} />
            <Stat label="parity" value={`${attempt.parity_pct}%`} bad={attempt.parity_pct < 100} />
            <Stat label="attempts" value={`${result.attempts.length} (showing #${attempt.n})`} />
            <Stat label="time to parity" value={result.time_to_parity_s != null ? `${result.time_to_parity_s}s` : 'not reached'} bad={result.time_to_parity_s == null} />
            <Stat label="tokens in/out" value={`${result.usage.input_tokens} / ${result.usage.output_tokens}`} />
            <Stat label="est. cost" value={`$${result.usage.est_cost_usd}`} />
            <Stat label="models used" value={(result.usage.models_used || [result.model]).join(' + ')} bad={(result.usage.fallbacks || 0) > 0} />
          </section>

          <section className="sidebyside">
            <CodePane title="COBOL (original)" code={result.cobol_source} highlight={cobolHighlight} />
            <CodePane title={`Python (attempt #${attempt.n}) — click a function`} code={result.code}
              highlight={pyHighlight} onLineClick={pickPythonLine} />
          </section>

          <section className="card">
            <h3>Functions</h3>
            <div className="fnlist">
              {result.functions.map(f => (
                <button key={f.name} className={`fn ${f.status} ${selected === f.name ? 'sel' : ''}`} onClick={() => setSelected(f.name)}>
                  {f.name} <span className="tag">{f.status}</span>
                  {f.needs_review && <span className="tag bad">review</span>}
                  {decisions[f.name] && <span className="tag">{decisions[f.name].decision}</span>}
                </button>
              ))}
            </div>
            {fn ? <Evidence fn={fn} code={result.code} decision={decisions[fn.name]} onDecide={decide} jobId={jobId} api={api} accessCode={accessCode} />
              : <p className="muted">Select a function to see its evidence and COBOL lines.</p>}
          </section>

          <ExportBar result={result} decisions={decisions} api={api} />

          <section className="card">
            <div className="tabs">
              {['records', 'attempts', 'rules', 'edge cases'].map(t => (
                <button key={t} className={tab === t ? 'sel' : ''} onClick={() => setTab(t)}>{t}</button>
              ))}
            </div>
            {tab === 'records' && <Records attempt={attempt} />}
            {tab === 'attempts' && <Attempts attempts={result.attempts} selected={result.selected_attempt} />}
            {tab === 'rules' && <Rules rules={result.rules} />}
            {tab === 'edge cases' && <EdgeCases cases={result.edge_cases} />}
          </section>
        </>
      )}
    </div>
  )
}

function Stat({ label, value, bad }) {
  return <div className={`stat ${bad ? 'bad' : ''}`}><div className="muted">{label}</div><div className="v">{value}</div></div>
}
