import React from 'react'
import { fmtSeconds } from '../lib/run.js'

const lineTone = m => (/^FAILED:/.test(m) ? 'bad' : /^skipped:|Repair limit/.test(m) ? 'warn' : /identical \(100(\.0)?%\)/.test(m) ? 'ok' : '')

/** Execution log: the job's recorded events, the Gemini call log and Python stderr per attempt. */
export function Logs({ job, result, running }) {
  const events = job?.events || []
  const glog = result?.gemini_log || []
  const stderr = (result?.attempts || []).filter(a => a.stderr)
  return (
    <div className="logs">
      <section>
        <h3>Pipeline events {result?.saved_run && <span className="h-note">timings recorded by the saved run</span>}</h3>
        {events.length === 0 ? <p className="dim">No events yet.</p> : (
          <pre className="console" aria-live={running ? 'polite' : 'off'}>
            {events.map((e, i) => (
              <div key={i} className={`cline ${lineTone(e.message)}`}>
                <span className="c-t">{String(e.t.toFixed(2)).padStart(8)}s</span>
                <span className="c-stage">{e.stage.padEnd(10)}</span>
                <span className="c-msg">{e.message}</span>
              </div>
            ))}
            {running && <div className="cline dim"><span className="c-t" /> <span className="cursor">▍</span></div>}
          </pre>
        )}
      </section>

      {result?.error && (
        <section>
          <h3>Error</h3>
          <pre className="console"><div className="cline bad">[{result.error.kind}] stage={result.error.stage}{result.error.status ? ` status=${result.error.status}` : ''}</div>
            <div className="cline bad">{result.error.message}</div></pre>
        </section>
      )}

      {glog.length > 0 && (
        <section>
          <h3>Gemini calls <span className="h-note">{glog.length} recorded</span></h3>
          <table className="dtable">
            <thead><tr><th>stage</th><th>model</th><th className="num">try</th><th>status</th><th className="num">duration</th><th>error</th></tr></thead>
            <tbody>{glog.map((g, i) => (
              <tr key={i}>
                <td className="mono">{g.stage}</td><td className="mono dim">{g.model || 'not recorded'}</td><td className="num">{g.attempt}</td>
                <td><span className={`code-badge ${g.status === 200 ? 'ok' : 'bad'}`}>{g.status ?? 'none'}</span></td>
                <td className="num">{fmtSeconds(g.seconds)}</td><td className={g.error ? 'bad' : 'dim'}>{g.error || '–'}</td>
              </tr>
            ))}</tbody>
          </table>
        </section>
      )}

      {stderr.map(a => (
        <section key={a.n}>
          <h3>Python stderr <span className="h-note">attempt #{a.n}</span></h3>
          <pre className="console">{a.stderr}</pre>
        </section>
      ))}
    </div>
  )
}
