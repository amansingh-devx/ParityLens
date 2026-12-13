import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Evidence, Attempts, Rules, EdgeCases, ExportBar, Evaluation } from './components.jsx'
import { Records } from './Records.jsx'
import { api, checkCobolFile, checkInputFile, COBOL_EXTENSIONS, MAX_COBOL_BYTES } from './api.js'
import { CodeEditor } from './workbench/CodeEditor.jsx'
import { Pipeline } from './workbench/Pipeline.jsx'
import { InputsPanel, SavedRuns } from './workbench/Sidebar.jsx'
import { Summary, SplitBar } from './workbench/Summary.jsx'
import { Logs } from './workbench/Logs.jsx'
import { Header, StatusBar } from './workbench/Frame.jsx'
import { diffMarkers, fmtRanges, fmtRunTime, narrowestFunction, pipelineFromJob, plural, programId } from './lib/run.js'

const MAX_POLL_FAILURES = 3 // consecutive failed polls tolerated (with backoff) before reporting lost contact
const countRecords = text => text.split('\n').filter(l => l.trim()).length

export default function App() {
  const [view, setView] = useState('workbench')
  const [health, setHealth] = useState(null)
  const [healthError, setHealthError] = useState('')
  const [samples, setSamples] = useState({ cobol: [], inputs: [] })
  const [savedRuns, setSavedRuns] = useState([])
  const [runsError, setRunsError] = useState('')

  // Next-run configuration
  const [cobolSample, setCobolSample] = useState('')
  const [cobolFile, setCobolFile] = useState(null)
  const [cobolText, setCobolText] = useState(null)
  const [cobolError, setCobolError] = useState('')
  const [inputSamples, setInputSamples] = useState([])
  const [inputFiles, setInputFiles] = useState([])
  const [inputError, setInputError] = useState('')
  const [inputInfo, setInputInfo] = useState({})
  const [useEdge, setUseEdge] = useState(true)
  const [accessCode, setAccessCode] = useState('')
  const [formError, setFormError] = useState('')

  // Open run
  const [jobId, setJobId] = useState(null)
  const [job, setJob] = useState(null)
  const [runMeta, setRunMeta] = useState(null) // { kind: 'live' | 'saved', cobolName?, savedId? }
  const [poll, setPoll] = useState({ state: 'idle', failures: 0, error: '' })
  const [pollNonce, setPollNonce] = useState(0)

  // Workbench view state
  const [leftTab, setLeftTab] = useState('cobol')
  const [preview, setPreview] = useState(null) // 'sample:<name>' | 'upload:<i>'
  const [previewText, setPreviewText] = useState(null)
  const [viewAttempt, setViewAttempt] = useState(null)
  const [showChanges, setShowChanges] = useState(true)
  const [selected, setSelected] = useState(null)
  const [decisions, setDecisions] = useState({})
  const [linkNote, setLinkNote] = useState('')
  const [tab, setTab] = useState('summary')
  const [recordsFile, setRecordsFile] = useState(null)
  const [panelH, setPanelH] = useState(() => Math.round(window.innerHeight * 0.38))

  useEffect(() => {
    api('/api/health').then(setHealth).catch(e => setHealthError(e.message))
    api('/api/samples').then(setSamples).catch(() => {})
    api('/api/runs').then(setSavedRuns).catch(e => setRunsError('Could not load saved runs: ' + e.message))
  }, [])

  // Record counts of the bundled input samples (real file contents).
  useEffect(() => {
    samples.inputs.forEach(s => api(`/api/samples/${encodeURIComponent(s)}`)
      .then(t => setInputInfo(m => ({ ...m, [`sample:${s}`]: countRecords(t) }))).catch(() => {}))
  }, [samples.inputs])

  // Source text of the COBOL selected for the next run.
  useEffect(() => {
    let live = true
    setCobolText(null)
    const p = cobolFile ? cobolFile.text() : cobolSample ? api(`/api/samples/${encodeURIComponent(cobolSample)}`) : Promise.resolve(null)
    p.then(t => live && setCobolText(t)).catch(e => live && setCobolText(`*> Could not load source: ${e.message}`))
    return () => { live = false }
  }, [cobolFile, cobolSample])

  // Preview of a test input file in the left editor.
  useEffect(() => {
    if (!preview) { setPreviewText(null); return }
    let live = true
    const i = preview.indexOf(':'), kind = preview.slice(0, i), key = preview.slice(i + 1)
    const p = kind === 'sample' ? api(`/api/samples/${encodeURIComponent(key)}`) : inputFiles[+key]?.text() ?? Promise.resolve('')
    p.then(t => live && setPreviewText(t)).catch(e => live && setPreviewText(`Could not load file: ${e.message}`))
    return () => { live = false }
  }, [preview, inputFiles])

  // Poll the open job until it is done.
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

  const result = job?.result
  const running = !!job && job.state !== 'done'
  const busy = running || (!!jobId && !job && poll.state !== 'lost')
  const done = job?.state === 'done'

  // When a live job finishes, move from the log to its summary.
  useEffect(() => { if (done) setTab(t => (t === 'log' && result?.attempts?.length ? 'summary' : t)) }, [done])

  const resetRun = () => {
    setFormError(''); setJob(null); setJobId(null); setSelected(null); setDecisions({}); setLinkNote('')
    setViewAttempt(null); setRecordsFile(null); setPoll({ state: 'idle', failures: 0, error: '' }); setLeftTab('cobol')
  }

  const onCobolFile = e => {
    const f = e.target.files[0] || null
    const err = f ? checkCobolFile(f) : ''
    setCobolError(err)
    e.target.value = ''
    if (!err && f) setCobolFile(f)
  }

  const onInputFiles = e => {
    const files = [...e.target.files]
    e.target.value = ''
    setInputError(files.map(checkInputFile).filter(Boolean).join(' '))
    const ok = files.filter(f => !checkInputFile(f))
    setInputFiles(cur => [...cur.filter(c => !ok.some(f => f.name === c.name)), ...ok])
  }
  const removeInput = i => {
    setInputFiles(cur => cur.filter((_, j) => j !== i))
    if (preview?.startsWith('upload:')) { setPreview(null); setLeftTab('cobol') }
  }

  const start = useCallback(async () => {
    if (busy) return
    resetRun()
    const fd = new FormData()
    if (cobolFile) fd.append('cobol_file', cobolFile)
    else fd.append('cobol_sample', cobolSample)
    inputFiles.forEach(f => fd.append('input_files', f))
    fd.append('input_samples', inputSamples.join(','))
    fd.append('use_edge_cases', useEdge ? 'true' : 'false')
    fd.append('access_code', accessCode)
    setRunMeta({ kind: 'live', cobolName: cobolFile ? cobolFile.name : cobolSample })
    setTab('log')
    try {
      const { job_id } = await api('/api/jobs', { method: 'POST', body: fd })
      setJobId(job_id)
    } catch (e) { setFormError(e.message); setRunMeta(null); setTab('summary') }
  }, [busy, cobolFile, cobolSample, inputFiles, inputSamples, useEdge, accessCode])

  const openSaved = async id => {
    resetRun()
    setRunMeta({ kind: 'saved', savedId: id })
    setTab('summary')
    try {
      const { job_id } = await api(`/api/runs/${encodeURIComponent(id)}/open`, { method: 'POST' })
      setJobId(job_id)
    } catch (e) { setFormError(e.message); setRunMeta(null) }
  }

  const closeRun = () => { resetRun(); setRunMeta(null); setTab('summary') }

  // Ctrl/Cmd + Enter runs Translate & Verify.
  useEffect(() => {
    const onKey = e => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && view === 'workbench') { e.preventDefault(); start() } }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [start, view])

  // ----- derived view data -----
  const attempt = result?.attempts?.find(a => a.n === result.selected_attempt)
  const shownN = viewAttempt ?? attempt?.n
  const shown = result?.attempts?.find(a => a.n === shownN)
  const shownIsSelected = !!shown && shown.n === attempt?.n
  const shownCode = shownIsSelected ? result.code : shown?.code
  const fn = result?.functions?.find(f => f.name === selected)
  const pipe = useMemo(() => pipelineFromJob(job), [job])

  const cobolHighlight = useMemo(() => fn?.cobol_lines || [], [fn])
  const pyHighlight = useMemo(() => (shownIsSelected && fn?.python_lines ? [fn.python_lines] : []), [fn, shownIsSelected])
  const pyMarks = useMemo(() => (showChanges && shown?.code_diff ? diffMarkers(shown.code_diff) : {}), [showChanges, shown])
  const pyFnMarks = useMemo(() => {
    if (!shownIsSelected) return {}
    const m = {}
    for (const f of result?.functions || []) if (f.python_lines) m[f.python_lines[0]] = { name: f.name, status: f.status }
    return m
  }, [result, shownIsSelected])
  const cobolFnMarks = useMemo(() => {
    const m = {}
    for (const f of result?.functions || []) for (const [a] of f.cobol_lines || []) if (!m[a]) m[a] = { name: f.name, status: f.status }
    return m
  }, [result])

  const pickLine = (key, label) => line => {
    const name = narrowestFunction(result?.functions, key, line)
    if (name) { setSelected(name); setLinkNote(''); setTab('functions') }
    else setLinkNote(`No function is mapped to ${label} line ${line}.`)
  }
  const decide = (name, decision, code) => setDecisions(d => ({ ...d, [name]: { decision, code } }))
  const showAttemptCode = n => setViewAttempt(n === attempt?.n ? null : n)
  const showDiffs = file => { setRecordsFile({ name: file }); setTab('differences') }

  // ----- left editor -----
  const runSource = result?.cobol_source
  const runProgram = programId(runSource)
  const cobolTabLabel = runSource
    ? (runMeta?.kind === 'live' ? runMeta.cobolName : runProgram ? `${runProgram} (PROGRAM-ID)` : 'COBOL source')
    : cobolFile ? cobolFile.name : cobolSample || 'No source'
  const previewName = preview ? (preview.startsWith('sample:') ? preview.slice(7) : inputFiles[+preview.slice(7)]?.name) : null
  const hasSource = !!(runSource || cobolFile || cobolSample)
  const leftTabs = [{ id: 'cobol', label: cobolTabLabel, lang: 'cobol' }]
  if (preview && previewName) leftTabs.push({ id: 'preview', label: previewName, lang: 'data', onClose: () => { setPreview(null); setLeftTab('cobol') } })
  const onLeft = leftTab === 'preview' && !!preview
  const leftCode = onLeft ? previewText : runSource ?? cobolText

  const sourceToolbar = (
    <>
      <span className="lang-chip cobol">COBOL</span>
      <label className="tb-field">
        <span className="visually-hidden">COBOL source for the next run</span>
        <select value={cobolFile ? '' : cobolSample} onChange={e => { setCobolFile(null); setCobolError(''); setCobolSample(e.target.value) }} disabled={busy}>
          {cobolFile ? <option value="">{cobolFile.name} (uploaded)</option> : <option value="">No source selected</option>}
          {samples.cobol.map(s => <option key={s} value={s}>{s}</option>)}
        </select>
      </label>
      <label className={`btn small ${busy ? 'disabled' : ''}`} title={`${COBOL_EXTENSIONS.join(' ')} · max ${MAX_COBOL_BYTES.toLocaleString('en-US')} bytes`}>
        <input type="file" className="visually-hidden" accept={COBOL_EXTENSIONS.join(',')} onChange={onCobolFile} disabled={busy} aria-label="Upload a COBOL module" />
        Upload…
      </label>
      {cobolFile && <button className="btn small ghost" onClick={() => setCobolFile(null)} disabled={busy}>Clear</button>}
      <span className="spacer" />
      {leftCode != null && !onLeft && <span className="dim small">{plural(leftCode.split('\n').length, 'line')}</span>}
      {onLeft && previewText != null && <span className="dim small">{plural(countRecords(previewText), 'record')}</span>}
    </>
  )
  const cobolEmpty = (
    <div className="empty-state">
      <b>No COBOL source yet</b>
      <span>Upload a COBOL module to open it here, or pick a bundled sample from the list above.</span>
      <label className={`btn primary ${busy ? 'disabled' : ''}`}>
        <input type="file" className="visually-hidden" accept={COBOL_EXTENSIONS.join(',')} onChange={onCobolFile} disabled={busy} aria-label="Upload a COBOL module" />
        Upload COBOL…
      </label>
      <span className="dim">{COBOL_EXTENSIONS.join(' ')} · max {MAX_COBOL_BYTES.toLocaleString('en-US')} bytes</span>
    </div>
  )
  const leftInfo = cobolError ? <span className="bad">{cobolError}</span>
    : onLeft ? <span>Test input preview (read-only). Each line is one input record.</span>
    : runSource ? <span>Source of the open {runMeta?.kind === 'saved' ? 'saved' : 'live'} run. The picker above sets the source for the next run.</span>
    : null

  // ----- right editor -----
  const pyTabs = [{ id: 'py', label: 'translation.py', lang: 'python', title: shown ? `Attempt #${shown.n}` : 'Not generated yet' }]
  const pyToolbar = (
    <>
      <span className="lang-chip python">Python 3</span>
      {result?.attempts?.length > 0 && (
        <label className="tb-field">
          <span className="dim small">Attempt</span>
          <select value={shownN} onChange={e => showAttemptCode(+e.target.value)}>
            {result.attempts.map(a => <option key={a.n} value={a.n}>#{a.n} · {a.identical}/{a.total}{a.n === attempt?.n ? ' (selected result)' : ''}</option>)}
          </select>
        </label>
      )}
      {shown?.code_diff && (
        <label className="tb-check"><input type="checkbox" checked={showChanges} onChange={e => setShowChanges(e.target.checked)} />
          Changes vs previous attempt</label>
      )}
      <span className="spacer" />
      {shownCode != null && <span className="dim small">{plural(shownCode.split('\n').length, 'line')}</span>}
      {shownCode != null && <button className="btn small ghost" onClick={() => navigator.clipboard?.writeText(shownCode)} title="Copy this attempt's code">Copy</button>}
    </>
  )
  const currentStage = running && job?.events?.length ? job.events[job.events.length - 1] : null
  const pyEmpty = busy ? (
    <div className="empty-state">
      <span className="spin" aria-hidden="true" />
      <b>{runMeta?.kind === 'saved' ? 'Opening saved run' : 'Translation in progress'}</b>
      <span>{currentStage ? `${currentStage.stage}: ${currentStage.message}` : 'Starting the job…'}</span>
      {runMeta?.kind === 'live' && <span className="dim">The Python code appears here when the job finishes. Live events are in the Log tab.</span>}
    </div>
  ) : result?.error ? (
    <div className="empty-state">
      <b className="bad">No translation was produced</b>
      <span>The run failed at stage “{result.error.stage}”. Details are in the Log tab.</span>
    </div>
  ) : (
    <div className="empty-state">
      <b>No translation yet</b>
      <span>Upload a COBOL source and add test inputs, then run <kbd>Translate &amp; Verify</kbd>.</span>
      <span className="dim">Or open a saved run from the sidebar to see its stored results without calling Gemini.</span>
    </div>
  )
  const pyInfo = shown && !shownIsSelected ? <span className="warn-t">Viewing attempt #{shown.n}. The run's selected result is #{attempt?.n}; function links apply to that attempt only.</span>
    : fn && shownIsSelected ? <span>{fn.name}: {fn.python_lines ? `Python lines ${fmtRanges([fn.python_lines])}` : 'not found in the Python code'}</span>
    : null

  // ----- bottom panel -----
  const nDiff = attempt ? attempt.total - attempt.identical : 0
  const TABS = [
    { id: 'summary', label: 'Summary', needsResult: true },
    { id: 'differences', label: 'Differences', count: attempt ? nDiff : null, tone: nDiff ? 'bad' : '', needsResult: true },
    { id: 'functions', label: 'Functions', count: result?.functions?.length, needsResult: true },
    { id: 'attempts', label: 'Attempts', count: result?.attempts?.length, needsResult: true },
    { id: 'log', label: 'Log', count: job?.events?.length || null },
    { id: 'rules', label: 'Rules', count: result?.rules?.length, needsResult: true },
    { id: 'edge', label: 'Edge cases', count: result?.edge_cases?.length, needsResult: true },
  ]
  const onTabKey = e => {
    const ids = TABS.filter(t => !t.needsResult || result).map(t => t.id), i = ids.indexOf(tab)
    const next = { ArrowRight: (i + 1) % ids.length, ArrowLeft: (i - 1 + ids.length) % ids.length, Home: 0, End: ids.length - 1 }[e.key]
    if (next === undefined) return
    e.preventDefault(); setTab(ids[next]); document.getElementById(`ptab-${ids[next]}`)?.focus()
  }

  // Resizable split between the editors and the results panel.
  const dragRef = useRef(null)
  const clampH = h => Math.max(120, Math.min(window.innerHeight - 260, h))
  const onSplitDown = e => {
    e.preventDefault()
    dragRef.current = { y: e.clientY, h: panelH }
    const move = ev => setPanelH(clampH(dragRef.current.h - (ev.clientY - dragRef.current.y)))
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up)
  }
  const onSplitKey = e => {
    const d = { ArrowUp: 40, ArrowDown: -40 }[e.key]
    if (d) { e.preventDefault(); setPanelH(h => clampH(h + d)) }
  }

  const runLabel = runMeta?.kind === 'saved' ? `Saved run · ${runMeta.savedId}` : runMeta?.kind === 'live' ? `Live run · ${runMeta.cobolName}` : 'Next run'
  const savedWhen = result?.saved_run ? fmtRunTime(result.saved_run.run_time) : null
  const liveNeedsCode = !!health?.access_code_required
  const models = (result?.usage?.models_used?.length ? result.usage.models_used : [result?.model]).filter(Boolean).join(' + ')
  const summary = a => <Summary result={result} attempt={a} onShowDiffs={showDiffs} onShowAttempt={showAttemptCode} onShowFunctions={() => setTab('functions')} />

  const panelBody = () => {
    if (tab === 'log') return <div className="panel-pad"><Logs job={job} result={result} running={running} /></div>
    if (!result) {
      return (
        <div className="panel-empty">
          {busy ? <><span className="spin" aria-hidden="true" /> Waiting for the job to finish. Live events are in the Log tab.</>
            : <>Verification results appear here after a run. Run <kbd>Translate &amp; Verify</kbd>, or open a saved run.</>}
        </div>
      )
    }
    if (!attempt && tab !== 'rules' && tab !== 'edge') return <div className="panel-pad">{summary(null)}</div>
    switch (tab) {
      case 'summary': return <div className="panel-pad">{summary(attempt)}</div>
      case 'differences': return <div className="panel-pad"><Records attempts={result.attempts} selected={result.selected_attempt} layout={result.output_layout} initialFile={recordsFile} /></div>
      case 'functions': return (
        <div className="fn-view">
          <div className="fn-table-wrap">
            <table className="dtable fn-table">
              <thead><tr><th>function</th><th>status</th><th>COBOL</th><th>Python</th><th className="num">parity</th><th>decision</th></tr></thead>
              <tbody>{result.functions.map(f => (
                <tr key={f.name} className={`clickrow ${selected === f.name ? 'sel' : ''}`} onClick={() => { setSelected(f.name); setLinkNote('') }}>
                  <td><button className="linkbtn mono" aria-pressed={selected === f.name}>{f.name}</button>{f.needs_review && <span className="sdot review" title="needs human review" />}</td>
                  <td><span className={`lbl ${f.status}`}>{f.status}</span></td>
                  <td className="mono dim">{f.cobol_lines.length ? fmtRanges(f.cobol_lines) : '–'}</td>
                  <td className="mono dim">{f.python_lines ? fmtRanges([f.python_lines]) : '–'}</td>
                  <td className="num">{f.parity_pct}%</td>
                  <td>{decisions[f.name] ? <span className={`lbl decided ${decisions[f.name].decision}`}>{decisions[f.name].decision}</span> : <span className="dim">–</span>}</td>
                </tr>
              ))}</tbody>
            </table>
            <ExportBar result={result} decisions={decisions} api={api} />
          </div>
          <div className="fn-detail">
            {linkNote && <p className="msg warn" role="status">{linkNote}</p>}
            {fn ? <Evidence fn={fn} code={result.code} decision={decisions[fn.name]} onDecide={decide} jobId={jobId} api={api} accessCode={accessCode}
              canReverify={runMeta?.kind === 'live'} />
              : <p className="dim">Select a function, or click a line in either editor, to see its evidence and linked lines.</p>}
          </div>
        </div>
      )
      case 'attempts': return <div className="panel-pad"><Attempts attempts={result.attempts} selected={result.selected_attempt} onShowCode={showAttemptCode} /></div>
      case 'rules': return <div className="panel-pad"><Rules rules={result.rules} /></div>
      case 'edge': return <div className="panel-pad"><EdgeCases cases={result.edge_cases} /></div>
      default: return null
    }
  }

  return (
    <div className="app">
      <Header health={health} healthError={healthError} view={view} onView={setView} />

      {view === 'evaluation' ? (
        <main className="evalview">
          <div className="evalview-head"><h1>Evaluation</h1></div>
          <Evaluation api={api} />
        </main>
      ) : (
        <div className="workbench">
          <aside className="sidebar" aria-label="Run configuration and history">
            <InputsPanel samples={samples.inputs} selected={inputSamples}
              onToggle={(s, on) => {
                setInputSamples(v => on ? [...v, s] : v.filter(x => x !== s))
                if (!on && preview === `sample:${s}`) { setPreview(null); setLeftTab('cobol') }
              }}
              uploads={inputFiles} onUpload={onInputFiles} onRemove={removeInput} info={inputInfo}
              previewing={onLeft ? preview : null}
              onPreview={key => { setPreview(key); setLeftTab('preview') }}
              useEdge={useEdge} onUseEdge={setUseEdge} error={inputError} disabled={busy} />
            <SavedRuns runs={savedRuns} openId={runMeta?.kind === 'saved' ? runMeta.savedId : null} onOpen={openSaved} disabled={busy} loadError={runsError} />
          </aside>

          <main className="main">
            <div className="runbar">
              <div className="runbar-l">
                <span className="conv" aria-label="COBOL to Python 3"><span className="lang-chip cobol">COBOL</span><span className="conv-arrow" aria-hidden="true">→</span><span className="lang-chip python">Python 3</span></span>
                <span className="runctx">
                  <b>{runLabel}</b>
                  {runMeta?.kind === 'saved' && <span className="dim">{savedWhen ? `ran ${savedWhen}` : 'run time not recorded'} · stored result, no Gemini call</span>}
                  {!runMeta && <span className="dim">{cobolFile ? cobolFile.name : cobolSample || 'No COBOL source'} · {plural(inputSamples.length + inputFiles.length, 'input file')}{useEdge ? ' + Gemini edge cases' : ''}</span>}
                </span>
              </div>
              <div className="runbar-r">
                {busy && <span className="runstate"><span className="spin" aria-hidden="true" />{runMeta?.kind === 'saved' ? 'Opening saved run…' : currentStage ? `Running · ${currentStage.stage}` : 'Starting…'}</span>}
                {liveNeedsCode && (
                  <input type="password" className="tb-input" placeholder="Access code" value={accessCode} aria-label="Access code for live runs"
                    onChange={e => setAccessCode(e.target.value)} />
                )}
                {runMeta && !busy && <button className="btn" onClick={closeRun} title="Close the open run and return to the next-run setup">Close run</button>}
                <button className="btn primary" onClick={start} disabled={busy || !!cobolError || (!cobolFile && !cobolSample) || (!inputSamples.length && !inputFiles.length)}
                  title="Translate with Gemini, then run COBOL and Python on the test inputs and compare (Ctrl+Enter)">
                  {running && runMeta?.kind === 'live' ? 'Running…' : 'Translate & Verify'}
                </button>
              </div>
            </div>

            {formError && <div className="msg bad banner" role="alert">{formError}</div>}
            {poll.state === 'reconnecting' && <div className="msg warn banner" role="status"><span className="spin" aria-hidden="true" /> Reconnecting… (attempt {poll.failures} of {MAX_POLL_FAILURES}: {poll.error})</div>}
            {poll.state === 'lost' && (
              <div className="msg bad banner" role="alert">
                Lost contact with the job after {MAX_POLL_FAILURES + 1} failed requests: {poll.error}
                <button className="btn small" onClick={() => { setPoll({ state: 'reconnecting', failures: 0, error: '' }); setPollNonce(n => n + 1) }} aria-label="Retry contacting the job">Retry</button>
              </div>
            )}

            <Pipeline pipe={pipe} selectedAttempt={shownN} onPickAttempt={result?.attempts?.length ? showAttemptCode : null}
              maxRepairs={health?.max_repair_attempts} />

            <div className="editors">
              <CodeEditor side="left" ariaLabel="Source COBOL" tabs={leftTabs} activeTab={onLeft ? 'preview' : 'cobol'} onTab={setLeftTab}
                toolbar={sourceToolbar} info={leftInfo} code={leftCode} lang={onLeft ? 'data' : 'cobol'}
                highlight={onLeft ? [] : cobolHighlight} fnMarks={onLeft || !runSource ? {} : cobolFnMarks}
                onLineClick={!onLeft && result?.functions?.length ? pickLine('cobol_lines', 'COBOL') : undefined}
                empty={hasSource || onLeft ? <div className="empty-state"><span className="spin" aria-hidden="true" /><span>Loading…</span></div> : cobolEmpty} />
              <CodeEditor side="right" ariaLabel="Translated Python" tabs={pyTabs} activeTab="py"
                toolbar={pyToolbar} info={pyInfo} code={shownCode ?? null} lang="python"
                highlight={pyHighlight} marks={pyMarks} fnMarks={pyFnMarks}
                onLineClick={shownIsSelected && result?.functions?.length ? pickLine('python_lines', 'Python') : undefined}
                empty={pyEmpty} />
            </div>

            <div className="splitter" role="separator" aria-orientation="horizontal" aria-label="Resize results panel" tabIndex={0}
              onPointerDown={onSplitDown} onKeyDown={onSplitKey} />

            <section className="panel" style={{ '--panel-h': `${panelH}px` }} aria-label="Verification results">
              <div className="panel-tabs" role="tablist" aria-label="Verification results" onKeyDown={onTabKey}>
                {TABS.map(t => (
                  <button key={t.id} id={`ptab-${t.id}`} role="tab" aria-selected={tab === t.id} aria-controls="ppanel" tabIndex={tab === t.id ? 0 : -1}
                    className={tab === t.id && !(t.needsResult && !result) ? 'on' : ''} onClick={() => setTab(t.id)} disabled={t.needsResult && !result}>
                    {t.label}{t.count != null && <span className={`tcount ${t.tone || ''}`}>{t.count}</span>}
                  </button>
                ))}
                <span className="spacer" />
                {attempt && (
                  <span className={`panel-verdict ${result.status === 'parity' ? 'pass' : 'partial'}`}>
                    <SplitBar identical={attempt.identical} total={attempt.total} />
                    {attempt.identical}/{attempt.total} identical · {attempt.parity_pct}%
                  </span>
                )}
              </div>
              <div id="ppanel" role="tabpanel" aria-labelledby={`ptab-${tab}`} className="panel-body" tabIndex={0}>{panelBody()}</div>
            </section>
          </main>
        </div>
      )}

      <StatusBar
        left={<>
          <span className={`sb-state ${result?.status || ''}`}>{busy ? (runMeta?.kind === 'saved' ? 'Opening saved run' : 'Job running') : result ? (result.status === 'parity' ? 'Parity on tested inputs' : result.status === 'partial' ? 'Partial parity' : 'Run failed') : 'Idle'}</span>
          {models && <span>{models}</span>}
          {result?.wall_time_s != null && <span>wall time {Math.round(result.wall_time_s)}s</span>}
          {result?.inputs && <span>inputs: {result.inputs.join(', ')}</span>}
        </>}
        right="Generated code is a proposal. Parity holds only for the tested inputs." />
    </div>
  )
}
