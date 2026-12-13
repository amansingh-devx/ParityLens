import React from 'react'
import { MAX_INPUT_BYTES } from '../api.js'
import { fmtRunTime, plural } from '../lib/run.js'

function Section({ title, count, actions, children }) {
  return (
    <section className="side-sec">
      <header className="side-head">
        <h2>{title}</h2>{count != null && <span className="side-count">{count}</span>}
        <span className="spacer" />{actions}
      </header>
      {children}
    </section>
  )
}

const fmtBytes = b => (b < 1024 ? `${b} B` : `${(b / 1024).toFixed(1)} KB`)

/** Test input files the user added: bundled samples and uploads (both removable). Starts empty. Click a name to preview it. */
export function InputsPanel({ samples, selected, onToggle, uploads, onUpload, onRemove, onPreview, previewing, info, useEdge, onUseEdge, error, disabled }) {
  const total = selected.length + uploads.length
  return (
    <Section title="Test inputs" count={`${total} selected`} actions={
      <label className={`iconbtn ${disabled ? 'disabled' : ''}`} title={`Add input files (text, max ${MAX_INPUT_BYTES.toLocaleString('en-US')} bytes each)`}>
        <input type="file" multiple className="visually-hidden" onChange={onUpload} disabled={disabled} aria-label="Upload custom test input files" />
        <span aria-hidden="true">+</span> Add
      </label>}>
      <ul className="filelist" aria-label="Test input files">
        {selected.map(s => (
          <li key={s} className={previewing === `sample:${s}` ? 'on' : ''}>
            <input type="checkbox" checked readOnly disabled aria-label={`${s} (bundled sample, included)`} />
            <button className="fname" onClick={() => onPreview(`sample:${s}`)} title={`Preview ${s}`}>
              <span className="ficon data" aria-hidden="true" />{s}
            </button>
            <span className="fmeta">{info[`sample:${s}`] != null ? plural(info[`sample:${s}`], 'record') : 'sample'}</span>
            <button className="xbtn" onClick={() => onToggle(s, false)} disabled={disabled} aria-label={`Remove ${s}`} title="Remove">×</button>
          </li>
        ))}
        {uploads.map((f, i) => (
          <li key={`${f.name}-${i}`} className={previewing === `upload:${i}` ? 'on' : ''}>
            <input type="checkbox" checked readOnly disabled aria-label={`${f.name} (uploaded, always included)`} />
            <button className="fname" onClick={() => onPreview(`upload:${i}`)} title={`Preview ${f.name}`}>
              <span className="ficon data" aria-hidden="true" />{f.name}
            </button>
            <span className="fmeta">{fmtBytes(f.size)}</span>
            <button className="xbtn" onClick={() => onRemove(i)} disabled={disabled} aria-label={`Remove ${f.name}`} title="Remove">×</button>
          </li>
        ))}
      </ul>
      {total === 0 && <p className="side-note">No test inputs yet. Use <b>+ Add</b> to upload input files{samples.length ? ', or add a bundled sample below' : ''}.</p>}
      {samples.some(x => !selected.includes(x)) && (
        <label className="tb-field side-pick">
          <span className="visually-hidden">Add a bundled sample input</span>
          <select value="" onChange={e => e.target.value && onToggle(e.target.value, true)} disabled={disabled}>
            <option value="">Add a bundled sample…</option>
            {samples.filter(x => !selected.includes(x)).map(x => <option key={x} value={x}>{x}</option>)}
          </select>
        </label>
      )}
      {error && <div className="msg bad" role="alert">{error}</div>}
      <label className="optrow">
        <input type="checkbox" checked={useEdge} onChange={e => onUseEdge(e.target.checked)} disabled={disabled} />
        <span>Add Gemini-generated edge-case records<small>Extra records that target rounding, truncation and date pitfalls.</small></span>
      </label>
    </Section>
  )
}

/** Saved runs: real results stored on the server. Opening one never calls Gemini. */
export function SavedRuns({ runs, openId, onOpen, disabled, loadError }) {
  return (
    <Section title="Saved runs" count={runs.length}>
      <p className="side-note">Stored results. Opening a run replays it without calling Gemini.</p>
      {loadError && <div className="msg bad">{loadError}</div>}
      {runs.length === 0 && !loadError && <p className="side-note">No saved runs on this server.</p>}
      <ul className="runlist">
        {runs.map(r => {
          const [ok, total] = String(r.parity).split('/').map(Number)
          const pct = total > 0 ? Math.round((1000 * ok) / total) / 10 : null
          const tone = r.status === 'parity' ? 'pass' : r.status === 'partial' ? 'partial' : 'failed'
          const when = fmtRunTime(r.run_time)
          return (
            <li key={r.id}>
              <button className={`run ${openId === r.id ? 'on' : ''}`} onClick={() => onOpen(r.id)} disabled={disabled}
                aria-label={`Open saved run ${r.id}: ${r.status || 'unknown'}, ${r.parity} identical, ${plural(r.attempts, 'attempt')}`}>
                <span className="run-l1">
                  <span className={`sdot ${tone}`} aria-hidden="true" />
                  <span className="run-id" title={r.id}>{r.id}</span>
                  <span className={`run-parity ${tone}`}>{r.parity}</span>
                </span>
                <span className="run-l2">
                  <span>{r.source}</span><span>{plural(r.attempts, 'attempt')}</span>{pct != null && <span>{pct}%</span>}
                </span>
                <span className="run-l3" title={r.run_time ? `Time source: ${r.run_time.source}` : 'This run does not record when it ran'}>
                  {when || 'run time not recorded'} · {r.model || 'model not recorded'}
                </span>
              </button>
            </li>
          )
        })}
      </ul>
    </Section>
  )
}
