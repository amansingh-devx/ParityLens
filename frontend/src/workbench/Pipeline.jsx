import React from 'react'
import { fmtSeconds } from '../lib/run.js'

const ICON = { done: '✓', pass: '✓', running: '', failed: '✕', partial: '!', skipped: '–', pending: '', 'not-run': '' }
const STATE_LABEL = { done: 'passed', pass: 'full parity', partial: 'partial parity', running: 'running', failed: 'failed',
  skipped: 'skipped', pending: 'pending', 'not-run': 'not run' }

function Status({ state }) {
  return <span className={`st st-${state}`} aria-hidden="true">{state === 'running' ? <span className="st-spin" /> : ICON[state]}</span>
}

// GitLab-style pipeline built from the job's recorded events only. Before a run, every stage is pending.
export function Pipeline({ pipe, onPickAttempt, selectedAttempt, maxRepairs }) {
  const { stages, attempts } = pipe
  const verifyState = attempts.length === 0 ? (stages.some(s => s.state === 'failed') ? 'not-run' : 'pending')
    : attempts.some(a => a.state === 'running' || a.repair?.state === 'running') && pipe.running ? 'running'
    : attempts.some(a => a.state === 'pass') ? 'pass' : 'partial'
  return (
    <nav className="pipeline" aria-label="Pipeline">
      <ol className="pl-stages">
        {stages.map(s => (
          <li key={s.id} className={`pl-stage ${s.state}`} title={s.note ? `${s.label}: ${s.note}` : `${s.label}: ${STATE_LABEL[s.state]}`}>
            <Status state={s.state} />
            <span className="pl-name">{s.label}</span>
            <span className="pl-dur">{s.state === 'done' || s.state === 'failed' ? fmtSeconds(s.dur) : s.state === 'skipped' ? 'skipped' : ''}</span>
            <span className="visually-hidden">{STATE_LABEL[s.state]}</span>
          </li>
        ))}
        <li className={`pl-stage verify ${verifyState}`}>
          <Status state={verifyState} />
          <span className="pl-name">Verify parity</span>
          {attempts.length === 0 && <span className="pl-dur">{maxRepairs != null ? `up to ${maxRepairs + 1} attempts` : ''}</span>}
          <span className="pl-jobs">
            {attempts.map(a => (
              <React.Fragment key={a.n}>
                <button className={`pl-job ${a.state} ${selectedAttempt === a.n ? 'sel' : ''}`} onClick={() => onPickAttempt?.(a.n)}
                  disabled={!onPickAttempt || a.pct == null}
                  title={a.pct != null ? `Attempt ${a.n}: ${a.identical}/${a.total} identical (${a.pct}%)` : `Attempt ${a.n}: running`}>
                  #{a.n} <b>{a.pct != null ? `${a.pct}%` : '…'}</b>
                </button>
                {a.repair && <span className={`pl-arrow ${a.repair.state}`} title={a.repair.message}>{a.repair.state === 'failed' ? '✕ repair' : a.repair.state === 'running' ? 'repairing…' : '→ repair'}</span>}
              </React.Fragment>
            ))}
          </span>
        </li>
      </ol>
    </nav>
  )
}
