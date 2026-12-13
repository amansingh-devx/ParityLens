import React from 'react'

function Indicator({ ok, label, value, title }) {
  return (
    <span className={`ind ${ok === false ? 'bad' : ok ? 'ok' : ''}`} title={title}>
      <span className="ind-dot" aria-hidden="true" />{label}{value && <b>{value}</b>}
    </span>
  )
}

export function Header({ health, healthError, view, onView }) {
  const fallbacks = health?.fallback_models || []
  return (
    <header className="appbar">
      <div className="brand">
        <svg className="logo" viewBox="0 0 20 20" aria-hidden="true">
          <rect x="1.5" y="3" width="7" height="14" rx="1" />
          <rect x="11.5" y="3" width="7" height="14" rx="1" />
          <path d="M3.5 7h3M3.5 10h3M3.5 13h2M13.5 7h3M13.5 10h3M13.5 13h2" />
        </svg>
        <span className="brand-name">ParityLens</span>
        <span className="brand-desc">Legacy Code Modernization &amp; Verification</span>
      </div>
      <nav className="appnav" aria-label="Views">
        {[['workbench', 'Workbench'], ['evaluation', 'Evaluation']].map(([id, label]) => (
          <button key={id} className={view === id ? 'on' : ''} aria-current={view === id ? 'page' : undefined} onClick={() => onView(id)}>{label}</button>
        ))}
      </nav>
      <div className="sysstatus" aria-label="System status">
        {healthError ? <Indicator ok={false} label="API unreachable" title={healthError} /> : !health ? <Indicator label="Connecting…" /> : (
          <>
            <Indicator ok label="API" />
            <Indicator ok={health.gemini_key_configured} label="Gemini" value={health.model}
              title={health.gemini_key_configured ? `Fallbacks: ${fallbacks.join(', ') || 'none'}` : 'GEMINI_API_KEY is not set: live runs will fail, saved runs still work.'} />
            <Indicator ok={health.cobc} label={health.cobc ? 'GnuCOBOL' : 'cobc missing'}
              title={health.cobc ? 'cobc found on the server' : 'cobc is not on the server PATH: live runs cannot compile COBOL.'} />
            {health.access_code_required && <Indicator label="Live runs need an access code" />}
          </>
        )}
      </div>
    </header>
  )
}

export function StatusBar({ left, right }) {
  return (
    <footer className="statusbar">
      <span className="sb-left">{left}</span>
      <span className="sb-right">{right}</span>
    </footer>
  )
}
