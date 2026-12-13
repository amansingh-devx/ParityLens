import React, { useEffect, useState } from 'react'
import { diffRows, diffStats, fmtRanges, fmtSeconds } from './lib/run.js'

const STATUS_LABEL = { pass: 'pass', fail: 'fail', unverified: 'unverified' }

/** Evidence for one function: what the executed check proves, open uncertainty, and the review decision. */
export function Evidence({ fn, code, decision, onDecide, jobId, api, accessCode, canReverify }) {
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
      <div className="ev-head">
        <h3 className="mono">{fn.name}()</h3>
        <span className={`lbl ${fn.status}`}>{STATUS_LABEL[fn.status] || fn.status}</span>
        {fn.needs_review ? <span className="lbl review">needs human review</span> : <span className="lbl neutral">no risk flags</span>}
        <span className="spacer" />
        <span className="dim small">function parity (records not implicated) <b className="fg">{fn.parity_pct}%</b></span>
      </div>
      {fn.summary && <p className="ev-summary">{fn.summary}</p>}
      <dl className="kv">
        <dt>COBOL lines</dt><dd className="mono">{fn.cobol_lines.length ? fmtRanges(fn.cobol_lines) : 'none mapped'}</dd>
        <dt>Python lines</dt><dd className="mono">{fn.python_lines ? fmtRanges([fn.python_lines]) : 'not found'}</dd>
        <dt>Output fields</dt><dd className="mono">{fn.output_fields.join(', ') || 'none'}</dd>
      </dl>
      <div className="ev-grid">
        <div className="ev-box proves"><h4>What the executed check proves</h4><p>{fn.proves}</p></div>
        <div className="ev-box uncertain"><h4>Where uncertainty remains</h4><ul>{fn.uncertainty.map((u, i) => <li key={i}>{u}</li>)}</ul></div>
      </div>
      {fn.reasons.length > 0 && <div className="ev-box flags"><h4>Flag reasons</h4><ul>{fn.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul></div>}
      <div className="decide-row">
        <span className="dim small">Review decision</span>
        <div className="seg" role="group" aria-label={`Decision for ${fn.name}`}>
          <button className={`accept ${decision?.decision === 'accept' ? 'on' : ''}`} aria-pressed={decision?.decision === 'accept'} aria-label={`Accept ${fn.name}`} onClick={() => onDecide(fn.name, 'accept')}>Accept</button>
          <button className={`edit ${decision?.decision === 'edit' ? 'on' : ''}`} aria-pressed={decision?.decision === 'edit'} aria-label={`Edit ${fn.name}`} onClick={() => setEditing(true)} disabled={!fn.python_lines}>Edit</button>
          <button className={`reject ${decision?.decision === 'reject' ? 'on' : ''}`} aria-pressed={decision?.decision === 'reject'} aria-label={`Reject ${fn.name}`} onClick={() => onDecide(fn.name, 'reject')}>Reject</button>
        </div>
      </div>
      {editing && (
        <div className="ev-edit">
          <textarea value={draft} onChange={e => setDraft(e.target.value)} rows={Math.min(24, draft.split('\n').length + 2)} spellCheck={false}
            aria-label={`Edit the Python code of ${fn.name}`} />
          <div className="btnrow">
            <button className="btn primary" onClick={() => { onDecide(fn.name, 'edit', draft); setEditing(false) }}>Save edit (marks as unverified)</button>
            <button className="btn" onClick={reverify} disabled={!canReverify} title={canReverify ? '' : 'Re-running parity is only available for live runs, not saved ones.'}
              aria-label={`Re-run parity with the edited ${fn.name}`}>Re-run parity with this edit</button>
            <button className="btn ghost" onClick={() => setEditing(false)} aria-label="Cancel editing">Cancel</button>
          </div>
          {!canReverify && <p className="dim small">Re-running parity needs the live run's inputs, so it is only available for live runs.</p>}
          {verify?.loading && <p className="dim"><span className="spin" aria-hidden="true" /> Running Python on the same inputs…</p>}
          {verify?.error && <div className="msg bad">{verify.error}</div>}
          {verify?.total != null && (
            <div className={`msg ${verify.parity_pct === 100 ? 'ok' : 'warn'}`}>Re-check on the same inputs: <b>{verify.identical}/{verify.total} ({verify.parity_pct}%)</b>
              {verify.stderr && <pre className="console">{verify.stderr}</pre>}</div>
          )}
        </div>
      )}
    </div>
  )
}

/** One attempt's code changes as a GitHub-style unified diff with old/new line numbers. */
function DiffView({ diff, from, to }) {
  const rows = diffRows(diff)
  return (
    <div className="gdiff" role="table" aria-label={`Changes from attempt ${from} to attempt ${to}`}>
      <div className="gdiff-file">attempt_{from}.py → attempt_{to}.py</div>
      {rows.map((r, i) => r.kind === 'hunk'
        ? <div key={i} className="gd-row hunk"><span className="gd-n" /><span className="gd-n" /><span className="gd-code">{r.text}</span></div>
        : (
          <div key={i} className={`gd-row ${r.kind}`}>
            <span className="gd-n">{r.o ?? ''}</span><span className="gd-n">{r.n ?? ''}</span>
            <span className="gd-code"><span className="gd-sign">{r.kind === 'add' ? '+' : r.kind === 'del' ? '−' : ' '}</span>{r.text || ' '}</span>
          </div>
        ))}
    </div>
  )
}

export function Attempts({ attempts, selected, onShowCode }) {
  const [open, setOpen] = useState(() => attempts.find(a => a.code_diff)?.n ?? null)
  return (
    <div className="attempt-list">
      {attempts.map((a, i) => {
        const st = diffStats(a.code_diff)
        const tone = a.parity_pct === 100 ? 'pass' : 'partial'
        return (
          <div key={a.n} className={`att ${open === a.n ? 'open' : ''}`}>
            <div className="att-row">
              <button className="att-toggle" onClick={() => setOpen(open === a.n ? null : a.n)} aria-expanded={open === a.n}
                aria-label={`Attempt ${a.n}: ${a.identical} of ${a.total} identical. ${open === a.n ? 'Hide' : 'Show'} code changes`}>
                <span className="caret" aria-hidden="true">{open === a.n ? '▾' : '▸'}</span>
                <span className={`sdot ${tone}`} aria-hidden="true" />
                <b>#{a.n}</b><span className="lbl neutral">{a.kind}</span>
                <span className="mono">{a.identical}/{a.total}</span><span className={tone === 'pass' ? 'ok' : 'warn-t'}>{a.parity_pct}%</span>
                {a.code_diff ? <span className="mono small"><span className="ok">+{st.add}</span> <span className="bad">−{st.del}</span></span> : <span className="dim small">initial translation</span>}
                <span className="dim small">at {fmtSeconds(a.t)}</span>
                {a.n === selected && <span className="lbl accent">selected result</span>}
              </button>
              <span className="spacer" />
              <button className="btn small" onClick={() => onShowCode(a.n)}>Open in editor</button>
            </div>
            {a.change_summary && <p className="att-note"><span className="dim">Gemini's change note:</span> {a.change_summary}</p>}
            {open === a.n && (a.code_diff ? <DiffView diff={a.code_diff} from={attempts[i - 1]?.n ?? a.n - 1} to={a.n} />
              : <p className="dim att-note">Initial translation (no previous attempt to diff against).</p>)}
          </div>
        )
      })}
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
    <div className="exportbar">
      <b>Export</b>
      <span className="dim">{nAccepted} of {result.functions.length} functions accepted or edited; only those are exported.</span>
      {flagged.length > 0 && (
        <label className="optrow inline warnbox">
          <input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} />
          <span>Confirm exporting flagged/unverified code: {flagged.map(f => f.name).join(', ')}</span>
        </label>
      )}
      <span className="spacer" />
      {msg && <span className="small">{msg}</span>}
      <button className="btn primary" disabled={nAccepted === 0 || (flagged.length > 0 && !confirm)} onClick={doExport}>Export accepted code</button>
    </div>
  )
}
