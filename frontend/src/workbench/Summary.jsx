import React from 'react'
import { fmtNum, fmtSeconds, geminiIssues, plural } from '../lib/run.js'

function Metric({ label, value, sub, tone }) {
  return (
    <div className={`metric ${tone || ''}`}>
      <dt>{label}</dt>
      <dd>{value}{sub && <small>{sub}</small>}</dd>
    </div>
  )
}

// Identical vs differing records as one proportional bar (real counts, no decoration).
export function SplitBar({ identical, total, label }) {
  const pct = total > 0 ? (100 * identical) / total : 0
  return (
    <span className="splitbar" role="img" aria-label={label || `${identical} of ${total} identical`}>
      <span className="sb-ok" style={{ width: `${pct}%` }} />
      <span className="sb-bad" style={{ width: `${100 - pct}%` }} />
    </span>
  )
}

export function Verdict({ result, attempt }) {
  if (result?.error && !attempt) {
    return (
      <div className="verdict failed" role="status">
        <span className="v-icon" aria-hidden="true">✕</span>
        <div><b>Run failed at stage “{result.error.stage}”</b><span>{result.error.message}</span></div>
      </div>
    )
  }
  if (!attempt) return null
  const full = result.status === 'parity'
  const diff = attempt.total - attempt.identical
  return (
    <div className={`verdict ${full ? 'pass' : 'partial'}`} role="status">
      <span className="v-icon" aria-hidden="true">{full ? '✓' : '!'}</span>
      <div>
        <b>{full ? 'Behavioral parity on all tested records' : `Partial parity: ${plural(diff, 'record')} still differ${diff === 1 ? 's' : ''}`}</b>
        <span>{attempt.identical} of {attempt.total} records identical ({attempt.parity_pct}%) in attempt #{attempt.n} of {result.attempts.length}.
          {' '}Parity holds only for these inputs; generated code is a proposal.</span>
      </div>
    </div>
  )
}

export function Summary({ result, attempt, onShowDiffs, onShowAttempt, onShowFunctions }) {
  const gem = geminiIssues(result)
  const u = result.usage || {}
  const fnCounts = (result.functions || []).reduce((m, f) => ({ ...m, [f.status]: (m[f.status] || 0) + 1 }), {})
  const review = (result.functions || []).filter(f => f.needs_review).length
  const diff = attempt ? attempt.total - attempt.identical : 0
  return (
    <div className="summary">
      <Verdict result={result} attempt={attempt} />

      {result.error && attempt && (
        <div className="msg bad">Run stopped at stage “{result.error.stage}”: {result.error.message}
          {result.error.kind === 'gemini' && ' No result was invented; the attempts shown are what actually ran.'}</div>
      )}
      {(result.warnings || []).map((w, i) => <div key={i} className="msg warn">{w}</div>)}
      {(gem.fallbacks.length > 0 || gem.nFallbacks > 0 || gem.retries > 0 || gem.failed.length > 0) && (
        <div className="msg warn">
          {gem.fallbacks.map((f, i) => <div key={i}>Gemini fell back during {f.stage}: {f.from} failed{f.status ? ` (HTTP ${f.status})` : ''}, continued on {f.to}.</div>)}
          {gem.nFallbacks > 0 && gem.fallbacks.length === 0 && <div>Gemini fell back to another model {gem.nFallbacks} time(s).</div>}
          {gem.retries > 0 && <div>Gemini retried {gem.retries} transient error(s).</div>}
          {gem.failed.length > 0 && <div>{gem.failed.length} Gemini call(s) failed. See the Log tab.</div>}
        </div>
      )}

      {attempt && (
        <dl className="metrics">
          <Metric label="Records tested" value={fmtNum(attempt.total)} />
          <Metric label="Identical" value={fmtNum(attempt.identical)} tone="pass" />
          <Metric label="Differing" value={fmtNum(diff)} tone={diff ? 'failed' : ''} />
          <Metric label="Parity" value={`${attempt.parity_pct}%`} tone={attempt.parity_pct === 100 ? 'pass' : 'failed'} />
          <Metric label="Attempts" value={result.attempts.length} sub={`showing #${attempt.n}`} />
          <Metric label="Time to parity" value={result.time_to_parity_s != null ? fmtSeconds(result.time_to_parity_s) : 'not reached'}
            tone={result.time_to_parity_s == null ? 'failed' : ''} />
          <Metric label="Tokens in / out" value={`${fmtNum(u.input_tokens)} / ${fmtNum(u.output_tokens)}`} sub={u.calls != null ? `${u.calls} Gemini calls` : null} />
          <Metric label="Est. cost" value={u.est_cost_usd != null ? `$${u.est_cost_usd}` : '–'} />
        </dl>
      )}

      {attempt && (
        <div className="sum-grid">
          <section className="sum-block">
            <h3>Per input file <span className="h-note">attempt #{attempt.n}</span></h3>
            <table className="dtable">
              <thead><tr><th>file</th><th className="num">records</th><th className="num">identical</th><th className="num">differing</th><th className="barcol">result</th></tr></thead>
              <tbody>{Object.entries(attempt.reports).map(([f, rep]) => {
                const d = rep.total - rep.identical
                return (
                  <tr key={f}>
                    <td className="mono">{f}</td><td className="num">{rep.total}</td>
                    <td className="num ok">{rep.identical}</td>
                    <td className={`num ${d ? 'bad' : 'dim'}`}>{d ? <button className="linkbtn bad" onClick={() => onShowDiffs(f)}>{d}</button> : 0}</td>
                    <td className="barcol"><SplitBar identical={rep.identical} total={rep.total} label={`${f}: ${rep.identical} of ${rep.total} identical`} /></td>
                  </tr>
                )
              })}</tbody>
            </table>
          </section>

          <section className="sum-block">
            <h3>Attempt history <span className="h-note">translate, then repair until parity or limit</span></h3>
            <table className="dtable attempts-mini">
              <thead><tr><th>#</th><th>kind</th><th className="num">identical</th><th className="barcol">parity</th><th className="num">at</th></tr></thead>
              <tbody>{result.attempts.map((a, i) => {
                const prev = result.attempts[i - 1]
                const delta = prev ? a.identical - prev.identical : null
                return (
                  <tr key={a.n} className={a.n === attempt.n ? 'sel' : ''}>
                    <td><button className="linkbtn" onClick={() => onShowAttempt(a.n)} title="Show this attempt's code">#{a.n}</button></td>
                    <td className="dim">{a.kind}</td>
                    <td className="num">{a.identical}/{a.total}
                      {delta != null && delta !== 0 && <span className={`delta ${delta > 0 ? 'up' : 'down'}`}>{delta > 0 ? `+${delta}` : delta}</span>}</td>
                    <td className="barcol"><SplitBar identical={a.identical} total={a.total} /><span className="pct">{a.parity_pct}%</span></td>
                    <td className="num dim">{a.t != null ? fmtSeconds(a.t) : '–'}</td>
                  </tr>
                )
              })}</tbody>
            </table>
          </section>

          <section className="sum-block">
            <h3>Function coverage <span className="h-note">from Gemini's line mapping</span></h3>
            <ul className="fn-counts">
              <li><span className="sdot pass" />{fnCounts.pass || 0} pass</li>
              <li><span className="sdot failed" />{fnCounts.fail || 0} fail</li>
              <li><span className="sdot partial" />{fnCounts.unverified || 0} unverified</li>
              <li><span className="sdot review" />{review} need human review</li>
            </ul>
            <p className="dim small">Unverified functions write no compared output field, so no executed check covers them.</p>
            <button className="btn" onClick={onShowFunctions}>Review functions</button>
          </section>
        </div>
      )}
    </div>
  )
}
