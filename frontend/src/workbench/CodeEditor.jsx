import React, { useEffect, useMemo, useRef } from 'react'
import { highlight } from '../lib/highlight.js'

const inRanges = (n, ranges) => ranges.some(([a, b]) => n >= a && n <= b)

// Scroll so the first highlighted line is visible, unless part of the highlight already is.
function scrollToHighlight(el, ranges) {
  if (!el || !ranges.length) return
  const top = el.scrollTop, bottom = top + el.clientHeight
  const visible = ranges.some(([a, b]) => {
    const first = el.querySelector(`[data-line="${a}"]`), last = el.querySelector(`[data-line="${b}"]`)
    return first && last && first.offsetTop < bottom && last.offsetTop + last.offsetHeight > top
  })
  if (visible) return
  const line = el.querySelector(`[data-line="${ranges[0][0]}"]`)
  if (line) el.scrollTop = line.offsetTop - 48
}

const MARK_TITLE = { add: 'Added in this attempt', mod: 'Changed in this attempt', 'del-after': 'Lines removed below this line' }

/**
 * Read-only code editor: tabs, a header slot, line numbers, a change gutter and syntax highlighting.
 * - tabs: [{ id, label, lang, title }] ; activeTab / onTab select one
 * - marks: { [line]: 'add' | 'mod' | 'del-after' } change markers (from a real attempt diff)
 * - fnMarks: { [line]: { name, status } } function start markers
 */
export function CodeEditor({ side, tabs, activeTab, onTab, toolbar, info, code, lang, highlight: hl = [], onLineClick,
  marks = {}, fnMarks = {}, empty, ariaLabel }) {
  const ref = useRef(null)
  const lines = useMemo(() => (code == null ? null : highlight(code, lang)), [code, lang])
  useEffect(() => scrollToHighlight(ref.current, hl), [hl])
  useEffect(() => { if (ref.current && !hl.length) ref.current.scrollTop = 0 }, [code])
  const width = String(lines?.length || 1).length

  return (
    <section className={`editor editor-${side}`} aria-label={ariaLabel}>
      <div className="editor-tabs" role="tablist" aria-label={`${ariaLabel} files`}>
        {tabs.map(t => (
          <span key={t.id} className={`etab ${t.id === activeTab ? 'on' : ''}`}>
            <button role="tab" aria-selected={t.id === activeTab} title={t.title || t.label} onClick={() => onTab?.(t.id)}>
              <span className={`ficon ${t.lang}`} aria-hidden="true" />{t.label}
            </button>
            {t.onClose && <button className="etab-x" onClick={t.onClose} aria-label={`Close ${t.label}`} title="Close">×</button>}
          </span>
        ))}
        <div className="etab-fill" />
      </div>
      {toolbar && <div className="editor-toolbar">{toolbar}</div>}
      {info && <div className="editor-info">{info}</div>}
      {lines == null ? <div className="editor-empty">{empty}</div> : (
        <div className="code-scroll" ref={ref} tabIndex={0} aria-label={`${ariaLabel} code`}>
          <div className="code" style={{ '--gw': `${width + 1}ch` }}>
            {lines.map((toks, i) => {
              const n = i + 1, mk = marks[n], fm = fnMarks[n]
              return (
                <div key={i} data-line={n} className={`cl ${inRanges(n, hl) ? 'hl' : ''} ${onLineClick ? 'click' : ''}`}
                  onClick={onLineClick ? () => onLineClick(n) : undefined}>
                  <span className="gut-n">{n}</span>
                  <span className={`gut-m ${mk || ''}`} title={MARK_TITLE[mk]} />
                  <span className="gut-f">{fm && <i className={`fdot ${fm.status}`} title={`${fm.name}: ${fm.status}`} />}</span>
                  <span className="src">{toks.length ? toks.map((t, j) => t.c ? <span key={j} className={`tk-${t.c}`}>{t.t}</span> : t.t) : ' '}</span>
                </div>
              )
            })}
          </div>
        </div>
      )}
    </section>
  )
}
