import React, { useEffect, useRef, useState } from 'react'

const inRanges = (n, ranges) => ranges.some(([a, b]) => n >= a && n <= b)

// Scroll the pane so the first highlighted line is visible, unless part of the highlight already is.
function scrollToHighlight(pre, highlight) {
  if (!pre || !highlight.length) return
  const top = pre.scrollTop, bottom = top + pre.clientHeight
  const visible = highlight.some(([a, b]) => {
    const first = pre.querySelector(`[data-line="${a}"]`), last = pre.querySelector(`[data-line="${b}"]`)
    return first && last && first.offsetTop < bottom && last.offsetTop + last.offsetHeight > top
  })
  if (visible) return
  const el = pre.querySelector(`[data-line="${highlight[0][0]}"]`)
  if (el) pre.scrollTop = el.offsetTop - 40
}

export function CodePane({ title, hint, code, highlight, onLineClick, label }) {
  const ref = useRef(null)
  useEffect(() => scrollToHighlight(ref.current, highlight), [highlight])
  return (
    <div className="card code">
      <div className="code-head">
        <h2>{title}</h2>
        {hint && <span className="muted small">{hint}</span>}
      </div>
      <div className={`rangelabel ${label ? '' : 'none'}`}>{label || 'Nothing selected'}</div>
      <pre ref={ref}>
        {(code || '').split('\n').map((ln, i) => (
          <div key={i} data-line={i + 1} className={`ln ${inRanges(i + 1, highlight) ? 'hl' : ''} ${onLineClick ? 'click' : ''}`}
            onClick={onLineClick ? () => onLineClick(i + 1) : undefined}>
            <span className="no">{i + 1}</span>{ln || ' '}
          </div>
        ))}
      </pre>
    </div>
  )
}

export function Evidence({ fn, code, decision, onDecide, jobId, api, accessCode }) {
  const src = fn.python_lines ? code.split('\n').slice(fn.python_lines[0] - 1, fn.python_lines[1]).join('\n') : ''
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(src)
  const [verify, setVerify] = useState(null)
  useEffect(() => { setEditing(false); setDraft(decision?.code || src); setVerify(null) }, [fn.name])

  const reverify = async () => {
    const lines = code.split('\n')
    const full = [...lines.slice(0, fn.python_lines[0] - 1), draft, ...lines.slice(fn.python_lines[1])].join('\n')
    setVerify({ loading: true })
    try { setVerify(await api(`/api/jobs/${jobId}/verify`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ code: full, access_code: accessCode }) })) }
    catch (e) { setVerify({ error: e.message }) }
  }

  return (
    <div className="evidence">
      <div className="evidence-head">
        <h3>{fn.name}</h3>
        <span className={`badge big ${fn.status}`}>{fn.status.toUpperCase()}</span>
        {fn.needs_review ? <span className="badge big review">NEEDS HUMAN REVIEW</span> : <span className="badge neutral">no risk flags</span>}
        <span className="evidence-pct">function parity (records not implicated): <b>{fn.parity_pct}%</b></span>
      </div>
      {fn.summary && <p className="evidence-summary">{fn.summary}</p>}
      <dl className="evidence-facts">
        <div><dt>COBOL lines</dt><dd>{fn.cobol_lines.map(r => `${r[0]}–${r[1]}`).join(', ') || 'none mapped'}</dd></div>
        <div><dt>Python lines</dt><dd>{fn.python_lines ? `${fn.python_lines[0]}–${fn.python_lines[1]}` : 'not found'}</dd></div>
        <div><dt>Output fields</dt><dd>{fn.output_fields.join(', ') || 'none'}</dd></div>
      </dl>
      <div className="grid2">
        <div className="panel proves"><h4>What the check proves</h4><p>{fn.proves}</p></div>
        <div className="panel uncertain"><h4>Where uncertainty remains</h4><ul>{fn.uncertainty.map((u, i) => <li key={i}>{u}</li>)}</ul></div>
      </div>
      {fn.reasons.length > 0 && <div className="panel flags"><h4>Flag reasons</h4><ul>{fn.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul></div>}
      <div className="decide-row">
        <span className="decide-label">Your decision</span>
        <button className={`decide accept ${decision?.decision === 'accept' ? 'on' : ''}`} aria-pressed={decision?.decision === 'accept'} aria-label={`Accept ${fn.name}`} onClick={() => onDecide(fn.name, 'accept')}>✓ Accept</button>
        <button className={`decide edit ${decision?.decision === 'edit' ? 'on' : ''}`} aria-pressed={decision?.decision === 'edit'} aria-label={`Edit ${fn.name}`} onClick={() => setEditing(true)} disabled={!fn.python_lines}>✎ Edit</button>
        <button className={`decide reject ${decision?.decision === 'reject' ? 'on' : ''}`} aria-pressed={decision?.decision === 'reject'} aria-label={`Reject ${fn.name}`} onClick={() => onDecide(fn.name, 'reject')}>✕ Reject</button>
        {decision && <span className="muted">decision: <b>{decision.decision}</b></span>}
      </div>
      {editing && (
        <div className="editor">
          <textarea value={draft} onChange={e => setDraft(e.target.value)} rows={Math.min(30, draft.split('\n').length + 2)} spellCheck={false} />
          <div className="row">
            <button className="primary" onClick={() => { onDecide(fn.name, 'edit', draft); setEditing(false) }}>Save edit (marks as unverified)</button>
            <button onClick={reverify} aria-label={`Re-run parity with the edited ${fn.name}`}>Re-run parity with this edit</button>
            <button onClick={() => setEditing(false)} aria-label="Cancel editing">Cancel</button>
          </div>
          {verify?.loading && <p className="muted">running…</p>}
          {verify?.error && <p className="error">{verify.error}</p>}
          {verify?.total != null && <p>Re-check on the same inputs: <b>{verify.identical}/{verify.total} ({verify.parity_pct}%)</b>{verify.stderr && <pre className="small">{verify.stderr}</pre>}</p>}
        </div>
      )}
    </div>
  )
}

// Per-attempt parity as columns (one series, 0–100%). Hover or focus a column for its numbers;
// the attempt list below is the table view.
export function AttemptsChart({ attempts, selected }) {
  const [hover, setHover] = useState(null)
  const slot = 96, padL = 48, padR = 12, padT = 26, plotH = 170, padB = 30, barW = 24
  const W = padL + padR + slot * attempts.length, H = padT + plotH + padB
  const y = pct => padT + plotH - (plotH * pct) / 100
  const best = Math.max(...attempts.map(a => a.parity_pct))
  const active = attempts.find(a => a.n === hover)
  const describe = a => `Attempt #${a.n} (${a.kind}): ${a.identical}/${a.total} identical (${a.parity_pct}%) at ${a.t}s`
  return (
    <figure className="chart">
      <figcaption className="chart-title">Parity per attempt <span className="muted">(% of output records identical to COBOL)</span></figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={attempts.map(describe).join('. ')}>
        {[0, 50, 100].map(t => (
          <g key={t}>
            <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} className="grid" />
            <text x={padL - 8} y={y(t)} className="tick" textAnchor="end" dominantBaseline="middle">{t}%</text>
          </g>
        ))}
        {attempts.map((a, i) => {
          const cx = padL + slot * i + slot / 2, top = y(a.parity_pct), h = padT + plotH - top
          const r = Math.min(4, h)
          // column with a 4px rounded top, square at the baseline
          const d = h > 0 ? `M${cx - barW / 2},${padT + plotH} V${top + r} q0,-${r} ${r},-${r} H${cx + barW / 2 - r} q${r},0 ${r},${r} V${padT + plotH} Z` : ''
          const label = a.n === selected || (a.parity_pct === best && !attempts.some(b => b.n === selected))
          return (
            <g key={a.n} className={`col ${hover === a.n ? 'on' : ''}`} tabIndex={0} aria-label={describe(a)}
              onMouseEnter={() => setHover(a.n)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(a.n)} onBlur={() => setHover(null)}>
              <rect x={cx - slot / 2} y={padT} width={slot} height={plotH} className="hit" />
              {d && <path d={d} className="bar" />}
              {label && <text x={cx} y={top - 6} className="vlabel" textAnchor="middle">{a.parity_pct}%</text>}
              <text x={cx} y={padT + plotH + 20} className="tick" textAnchor="middle">#{a.n}{a.n === selected ? ' shown' : ''}</text>
            </g>
          )
        })}
        <line x1={padL} x2={W - padR} y1={padT + plotH} y2={padT + plotH} className="axis" />
      </svg>
      <div className="chart-readout" aria-live="polite">{active ? describe(active) : <span className="muted">Hover or focus a column for details.</span>}</div>
    </figure>
  )
}

export function Attempts({ attempts, selected }) {
  const [open, setOpen] = useState(null)
  return (
    <div>
      <AttemptsChart attempts={attempts} selected={selected} />
      {attempts.map(a => (
        <div key={a.n} className="attempt">
          <button className="row attempt-row" onClick={() => setOpen(open === a.n ? null : a.n)} aria-expanded={open === a.n}
            aria-label={`Attempt ${a.n}: ${a.identical} of ${a.total} identical. ${open === a.n ? 'Hide' : 'Show'} code changes`}>
            <b>#{a.n}</b> <span className="tag">{a.kind}</span>
            <span>{a.identical}/{a.total} identical ({a.parity_pct}%)</span>
            <span className="muted">at {a.t}s</span>
            {a.n === selected && <span className="tag">shown</span>}
            <span className="muted" aria-hidden="true">{open === a.n ? '▾' : '▸'}</span>
          </button>
          {a.change_summary && <p className="muted">Gemini’s change note: {a.change_summary}</p>}
          {open === a.n && (
            a.code_diff ? <pre className="diff">{a.code_diff.split('\n').map((l, i) =>
              <div key={i} className={l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : ''}>{l}</div>)}</pre>
              : <p className="muted">Initial translation (no previous attempt to diff against).</p>
          )}
        </div>
      ))}
    </div>
  )
}

// Rows of eval/results.csv, exactly as recorded (failures included).
export function Evaluation({ api }) {
  const [state, setState] = useState({ loading: true })
  useEffect(() => {
    api('/api/eval').then(rows => setState({ rows })).catch(e => setState({ error: e.message }))
  }, [])
  if (state.loading) return <p className="muted"><span className="spinner" aria-hidden="true" /> Loading evaluation results…</p>
  if (state.error) return <div className="error" role="alert">Could not load evaluation results: {state.error}</div>
  if (!state.rows.length) return (
    <div className="empty-inline">
      <b>No evaluation results yet.</b><br />
      <span className="muted">eval/results.csv is missing or empty. Run <code>make eval</code> to compare the baseline with ParityLens on the same inputs.</span>
    </div>
  )
  const num = v => (v === '' || v == null ? null : Number(v))
  const fmt = v => (num(v) == null ? '–' : num(v).toLocaleString('en-US'))
  return (
    <>
      <p className="muted">Every row of <code>eval/results.csv</code>: one-shot baseline vs the ParityLens loop on the same module and inputs. Failed runs are kept.</p>
      <div className="tablewrap">
        <table className="evaltable">
          <thead><tr>
            <th>when (UTC)</th><th>method</th><th>model</th><th>status</th><th>parity</th><th>attempts</th>
            <th>time</th><th>tokens in / out</th><th>est. cost</th><th>error</th>
          </tr></thead>
          <tbody>{state.rows.map((r, i) => {
            const pct = num(r.parity_pct)
            return (
              <tr key={r.run_id || i}>
                <td className="nowrap">{r.timestamp_utc ? r.timestamp_utc.replace('T', ' ').replace(/\+00:00$/, '') : '–'}</td>
                <td><span className={`badge ${r.method === 'paritylens' ? 'method-pl' : 'neutral'}`}>{r.method || '–'}</span></td>
                <td>{r.model || '–'}</td>
                <td><span className={`badge ${r.status === 'parity' ? 'pass' : r.status === 'failed' ? 'fail' : 'unverified'}`}>{r.status || '–'}</span></td>
                <td className="nowrap">
                  {pct == null ? '–' : <>
                    <b>{pct}%</b> <span className="muted">({fmt(r.identical_records)}/{fmt(r.total_records)})</span>
                    <div className="bar slim" role="img" aria-label={`${pct}% parity`}><span style={{ width: `${pct}%` }} className={pct === 100 ? 'full' : ''} /></div>
                  </>}
                </td>
                <td>{fmt(r.attempts)}</td>
                <td className="nowrap">{num(r.wall_time_s) == null ? '–' : `${r.wall_time_s}s`}</td>
                <td className="nowrap">{fmt(r.input_tokens)} / {fmt(r.output_tokens)}</td>
                <td>{num(r.est_cost_usd) == null ? '–' : `$${r.est_cost_usd}`}</td>
                <td className={r.error ? 'bad' : 'muted'}>{r.error || '–'}</td>
              </tr>
            )
          })}</tbody>
        </table>
      </div>
    </>
  )
}

export function Rules({ rules }) {
  if (!rules?.length) return <p className="muted">No rules returned.</p>
  return <div className="tablewrap"><table><thead><tr><th>id</th><th>category</th><th>rule</th><th>COBOL lines</th></tr></thead><tbody>
    {rules.map((r, i) => <tr key={i}><td>{r.id}</td><td>{r.category}</td><td><b>{r.title}</b><br />{r.description}</td>
      <td>{(r.cobol_lines || []).map(x => Array.isArray(x) ? x.join('–') : x).join(', ')}</td></tr>)}</tbody></table></div>
}

export function EdgeCases({ cases }) {
  if (!cases?.length) return <p className="muted">No Gemini edge cases in this run.</p>
  return <div className="tablewrap"><table><thead><tr><th>record</th><th>targets</th><th>why</th></tr></thead><tbody>
    {cases.map((c, i) => <tr key={i}><td><code>{c.record}</code></td><td>{c.targets}</td><td>{c.why}</td></tr>)}</tbody></table></div>
}

export function ExportBar({ result, decisions, api }) {
  const [confirm, setConfirm] = useState(false)
  const [msg, setMsg] = useState('')
  const flagged = result.functions.filter(f => {
    const d = decisions[f.name]?.decision
    return (d === 'accept' && (f.needs_review || f.status !== 'pass')) || d === 'edit'
  })
  const nAccepted = Object.values(decisions).filter(d => d.decision !== 'reject').length

  const doExport = async () => {
    setMsg('')
    const body = {
      code: result.code, confirm_flagged: confirm,
      decisions: result.functions.map(f => ({ name: f.name, decision: decisions[f.name]?.decision || 'undecided',
        code: decisions[f.name]?.code || null, flagged: f.needs_review || f.status !== 'pass' })),
    }
    try {
      const text = await api('/api/export', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
      const a = document.createElement('a')
      a.href = URL.createObjectURL(new Blob([text], { type: 'text/x-python' }))
      a.download = 'translation_accepted.py'
      a.click()
      setMsg('Exported. Rejected/undecided functions were replaced with stubs that raise NotImplementedError.')
    } catch (e) { setMsg(e.message) }
  }

  return (
    <section className="card exportbar">
      <h2>Export</h2>
      <span className="muted">{nAccepted} accepted/edited of {result.functions.length} functions; only those are exported.</span>
      {flagged.length > 0 && (
        <label className="check warnbox">
          <input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} />
          I confirm exporting flagged/unverified code: {flagged.map(f => f.name).join(', ')}
        </label>
      )}
      <button className="primary" disabled={nAccepted === 0 || (flagged.length > 0 && !confirm)} onClick={doExport}>Export accepted code</button>
      {msg && <span>{msg}</span>}
    </section>
  )
}
