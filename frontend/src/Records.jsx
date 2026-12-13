import React, { useEffect, useMemo, useState } from 'react'

// Field spans of one output line, using the layout the backend compares with (diff.output_layout).
// Detail lines have fixed columns; trailer fields are located with the backend's regex.
// Same rule as backend diff.pick_record: the record whose literal labels all match, most matched first.
function pickRecord(line, records) {
  let best = null, bestScore = -1
  for (const rec of records) {
    const lits = rec.literals || []
    if (lits.every(l => line.slice(l.start, l.start + l.text.length).trimEnd() === l.text.trimEnd())) {
      const score = lits.reduce((n, l) => n + l.text.trim().length, 0)
      if (score > bestScore) { best = rec; bestScore = score }
    }
  }
  return best
}

export function fieldSpans(line, layout) {
  if (line == null || !layout) return []
  if (layout.kind === 'records') {
    const rec = pickRecord(line, layout.records || [])
    return rec ? rec.fields.map(f => ({ name: f.name, start: f.start, end: f.end, value: line.slice(f.start, f.end) })) : []
  }
  const t = layout.trailer
  if (t && line.startsWith(t.prefix)) {
    return [...line.matchAll(new RegExp(t.pattern, 'g'))].map(m => ({
      name: t.names[m[1]] || m[1], start: m.index, end: m.index + m[0].length, value: m[2],
    }))
  }
  return layout.detail.map(f => ({ name: f.name, start: f.start, end: f.end, value: line.slice(f.start, f.end) }))
}

const SPECIAL = { missing_record: 'missing record', extra_record: 'extra record', layout: 'layout (spacing/width)' }
const fieldLabel = f => SPECIAL[f] || f
const showSpaces = s => s.replace(/ /g, '·')

// Render a line as text, marking the spans of `marked` field names (or single characters).
function Line({ line, spans, marked, charDiff, cls }) {
  if (line == null) return <span className="muted">∅ no record</span>
  const parts = []
  let pos = 0
  const sorted = [...spans].sort((a, b) => a.start - b.start)
  const push = (text, hit, key) => text && parts.push(hit ? <mark key={key} className={cls}>{text}</mark> : <span key={key}>{text}</span>)
  if (charDiff) {
    // "layout" differences: same field values, different bytes. Mark the differing characters.
    for (let i = 0; i < line.length; i++) push(line[i], line[i] !== charDiff[i], i)
    return <>{parts}</>
  }
  sorted.forEach((s, i) => {
    if (s.start > pos) push(line.slice(pos, s.start), false, `g${i}`)
    push(line.slice(Math.max(s.start, pos), s.end), marked.has(s.name), `f${i}`)
    pos = Math.max(pos, s.end)
  })
  push(line.slice(pos), false, 'tail')
  return <>{parts}</>
}

// Monospace ruler: one labelled block per field, aligned with the line below it.
function Ruler({ spans, marked }) {
  const out = []
  let pos = 0
  ;[...spans].sort((a, b) => a.start - b.start).forEach((s, i) => {
    if (s.start > pos) out.push(<span key={`g${i}`}>{' '.repeat(s.start - pos)}</span>)
    const w = s.end - Math.max(s.start, pos)
    out.push(<span key={i} className={`rf ${marked.has(s.name) ? 'hit' : ''}`} style={{ width: `${w}ch` }}
      title={`${s.name}: columns ${s.start + 1}–${s.end}`}>{s.name.slice(0, w)}</span>)
    pos = Math.max(pos, s.end)
  })
  return <>{out}</>
}

function RecordDiff({ r, layout }) {
  const fields = new Set(r.fields)
  const cobolSpans = fieldSpans(r.cobol, layout)
  const pySpans = fieldSpans(r.python, layout)
  const isLayout = r.fields.length === 1 && r.fields[0] === 'layout'
  const byName = spans => Object.fromEntries(spans.map(s => [s.name, s.value]))
  const cv = byName(cobolSpans), pv = byName(pySpans)
  const changes = r.fields.filter(f => !SPECIAL[f])
  return (
    <div className="rdiff">
      {r.python == null && <div className="rnote bad">Missing: COBOL wrote record #{r.index}, Python wrote nothing.</div>}
      {r.cobol == null && <div className="rnote bad">Extra: Python wrote record #{r.index}, COBOL wrote nothing.</div>}
      {isLayout && <div className="rnote">Same field values but different bytes (spacing or width); differing characters are marked.</div>}
      <div className="rgrid">
        <span className="rlab muted">fields</span>
        <code className="rline ruler"><Ruler spans={cobolSpans.length ? cobolSpans : pySpans} marked={fields} /></code>
        <span className="rlab">COBOL</span>
        <code className="rline"><Line line={r.cobol} spans={cobolSpans} marked={fields} cls="del"
          charDiff={isLayout ? r.python : null} /></code>
        <span className="rlab">Python</span>
        <code className="rline"><Line line={r.python} spans={pySpans} marked={fields} cls="add"
          charDiff={isLayout ? r.cobol : null} /></code>
      </div>
      {r.cobol != null && r.python != null && changes.length > 0 && (
        <ul className="rchanges">
          {changes.map(f => {
            const a = cv[f] ?? '', b = pv[f] ?? ''
            const same = a.trim() === b.trim()
            return (
              <li key={f}><b>{f}</b>: <code className="del">{same ? showSpaces(a) : a.trim() || '(blank)'}</code>
                {' → '}<code className="add">{same ? showSpaces(b) : b.trim() || '(blank)'}</code></li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

export function Records({ attempts, selected, layout, initialFile }) {
  const [n, setN] = useState(selected)
  const [file, setFile] = useState(initialFile?.name || 'all')
  useEffect(() => { if (initialFile) setFile(initialFile.name) }, [initialFile])
  const [field, setField] = useState('all')
  const [sort, setSort] = useState('file') // file order | asc | desc by record index
  useEffect(() => setN(selected), [selected])

  const attempt = attempts.find(a => a.n === n) || attempts.find(a => a.n === selected)
  const files = Object.keys(attempt.reports)

  const implicatedBy = useMemo(() => {
    const m = {}
    Object.entries(attempt.implicated || {}).forEach(([name, idx]) => idx.forEach(i => (m[i] = [...(m[i] || []), name])))
    return m
  }, [attempt])

  const allRows = useMemo(() => files.flatMap(f => attempt.reports[f].differing.map(r => ({ ...r, file: f }))), [attempt])
  const fieldOptions = useMemo(() => [...new Set(allRows.flatMap(r => r.fields))].sort(), [allRows])
  const fileSel = files.includes(file) ? file : 'all'
  const fieldSel = fieldOptions.includes(field) ? field : 'all'

  let rows = allRows.filter(r => (fileSel === 'all' || r.file === fileSel) && (fieldSel === 'all' || r.fields.includes(fieldSel)))
  if (sort !== 'file') rows = [...rows].sort((a, b) => (sort === 'asc' ? 1 : -1) * (a.index - b.index) || files.indexOf(a.file) - files.indexOf(b.file))
  const nextSort = { file: 'asc', asc: 'desc', desc: 'file' }[sort]

  return (
    <div>
      <div className="row filters">
        <label>Attempt{' '}
          <select value={attempt.n} onChange={e => setN(Number(e.target.value))}>
            {attempts.map(a => <option key={a.n} value={a.n}>
              #{a.n} · {a.identical}/{a.total} identical{a.n === selected ? ' (selected result)' : ''}</option>)}
          </select>
        </label>
        <label>File{' '}
          <select value={fileSel} onChange={e => setFile(e.target.value)}>
            <option value="all">all files</option>
            {files.map(f => <option key={f}>{f}</option>)}
          </select>
        </label>
        <label>Field{' '}
          <select value={fieldSel} onChange={e => setField(e.target.value)} disabled={!fieldOptions.length}>
            <option value="all">any field</option>
            {fieldOptions.map(f => <option key={f} value={f}>{fieldLabel(f)}</option>)}
          </select>
        </label>
      </div>

      <table className="counts">
        <thead><tr><th>file</th><th>total</th><th>identical</th><th>differing</th></tr></thead>
        <tbody>{files.map(f => {
          const rep = attempt.reports[f]
          return (
            <tr key={f} className={`clickrow ${fileSel === f ? 'sel' : ''}`} onClick={() => setFile(fileSel === f ? 'all' : f)}
              title="Click to filter by this file">
              <td>{f}</td><td>{rep.total}</td><td className="ok">{rep.identical}</td>
              <td className={rep.total - rep.identical ? 'bad' : ''}>{rep.total - rep.identical}</td>
            </tr>
          )
        })}</tbody>
      </table>

      {allRows.length === 0 ? <p className="ok">All compared records are identical for the tested inputs in attempt #{attempt.n}.</p>
        : rows.length === 0 ? <p className="muted">No differing records match these filters.</p>
        : !layout ? <RawTable rows={rows} implicatedBy={implicatedBy} />
        : (
          <div className="tablewrap"><table className="records">
            <thead><tr>
              <th>file</th>
              <th><button className="linkish" onClick={() => setSort(nextSort)} aria-label="Sort by record index">
                # {sort === 'asc' ? '▲' : sort === 'desc' ? '▼' : '↕'}</button></th>
              <th>differing fields: COBOL → Python</th><th>implicated functions</th>
            </tr></thead>
            <tbody>{rows.map(r => (
              <tr key={`${r.file}#${r.index}`}>
                <td>{r.file}</td><td>{r.index}</td>
                <td><RecordDiff r={r} layout={layout} /></td>
                <td className="muted">{(implicatedBy[`${r.file}#${r.index}`] || []).join(', ')}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      {allRows.length > 0 && <p className="muted small">Showing {rows.length} of {allRows.length} differing record(s).</p>}
      {attempt.stderr && <><h4>Python stderr</h4><pre className="console">{attempt.stderr}</pre></>}
    </div>
  )
}

// Fallback when the result carries no output layout: the raw lines, as before.
function RawTable({ rows, implicatedBy }) {
  return (
    <>
      <p className="muted">This result has no output field layout, so records are shown as raw lines.</p>
      <div className="tablewrap"><table>
        <thead><tr><th>file</th><th>#</th><th>fields</th><th>COBOL</th><th>Python</th><th>implicated functions</th></tr></thead>
        <tbody>{rows.map(r => (
          <tr key={`${r.file}#${r.index}`}><td>{r.file}</td><td>{r.index}</td><td>{r.fields.map(fieldLabel).join(', ')}</td>
            <td><code>{r.cobol ?? '∅ missing'}</code></td><td><code>{r.python ?? '∅ missing'}</code></td>
            <td className="muted">{(implicatedBy[`${r.file}#${r.index}`] || []).join(', ')}</td></tr>
        ))}</tbody>
      </table></div>
    </>
  )
}
