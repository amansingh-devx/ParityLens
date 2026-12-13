// Small, dependency-free syntax highlighters for the two editor panes.
// Each returns one array of tokens per source line: [{ t: text, c: className | '' }].

const PY_KEYWORDS = new Set(('False None True and as assert async await break class continue def del elif else except finally for from ' +
  'global if import in is lambda nonlocal not or pass raise return try while with yield match case').split(' '))
const PY_BUILTINS = new Set(('print len range int str float bool list dict set tuple open isinstance enumerate zip min max abs round sum ' +
  'sorted reversed any all map filter repr getattr setattr hasattr super object type Exception ValueError TypeError KeyError ' +
  'IndexError OSError IOError StopIteration NotImplementedError SystemExit RuntimeError bytes bytearray divmod self cls').split(' '))

// Python: tracks triple-quoted strings across lines.
export function highlightPython(code) {
  const lines = (code || '').split('\n')
  let triple = null // the open triple quote, if inside one
  return lines.map(line => {
    const out = []
    let i = 0
    const push = (t, c = '') => t && out.push({ t, c })
    if (triple) {
      const end = line.indexOf(triple)
      if (end === -1) { push(line, 'str'); return out }
      push(line.slice(0, end + 3), 'str'); i = end + 3; triple = null
    }
    let prevWord = ''
    while (i < line.length) {
      const rest = line.slice(i)
      let m
      if (rest[0] === '#') { push(rest, 'com'); break }
      if ((m = rest.match(/^[rRbBuUfF]{0,2}("""|''')/))) {
        const q = m[1], end = line.indexOf(q, i + m[0].length)
        if (end === -1) { push(rest, 'str'); triple = q; break }
        push(line.slice(i, end + 3), 'str'); i = end + 3; continue
      }
      if ((m = rest.match(/^[rRbBuUfF]{0,2}("(?:[^"\\]|\\.)*"?|'(?:[^'\\]|\\.)*'?)/))) { push(m[0], 'str'); i += m[0].length; continue }
      if ((m = rest.match(/^@[A-Za-z_][\w.]*/))) { push(m[0], 'dec'); i += m[0].length; continue }
      if ((m = rest.match(/^(0[xX][\da-fA-F_]+|\d[\d_]*\.?\d*(?:[eE][+-]?\d+)?j?|\.\d+)/))) { push(m[0], 'num'); i += m[0].length; continue }
      if ((m = rest.match(/^[A-Za-z_]\w*/))) {
        const w = m[0]
        const c = prevWord === 'def' ? 'fn' : prevWord === 'class' ? 'cls' : PY_KEYWORDS.has(w) ? 'kw' : PY_BUILTINS.has(w) ? 'bi' : ''
        push(w, c); prevWord = w; i += w.length; continue
      }
      if ((m = rest.match(/^\s+/))) { push(m[0]); i += m[0].length; continue }
      push(rest[0], /[=+\-*/%<>!&|^~]/.test(rest[0]) ? 'op' : ''); prevWord = ''; i += 1
    }
    return out
  })
}

const COBOL_DIVISION = /^(IDENTIFICATION|ID|ENVIRONMENT|DATA|PROCEDURE)$/
const COBOL_KEYWORDS = new Set(('ACCEPT ADD ADVANCING AFTER ALL ALSO AND ASSIGN AT BEFORE BY CALL CANCEL CLOSE COMPUTE CONFIGURATION CONTINUE ' +
  'CORRESPONDING DELETE DISPLAY DIVIDE DIVISION ELSE END END-COMPUTE END-EVALUATE END-IF END-PERFORM END-READ END-WRITE ENTRY ' +
  'EQUAL EVALUATE EXIT EXTEND FD FILE FILE-CONTROL FROM GIVING GO GOBACK GREATER IF IN INITIALIZE INPUT INPUT-OUTPUT INSPECT INTO INVALID IS ' +
  'KEY LESS LINE LINKAGE MOVE MULTIPLY NEXT NOT OF OFF ON OPEN OR ORGANIZATION OTHER OUTPUT PERFORM PROGRAM-ID READ RECORD REDEFINES ' +
  'RELEASE REMAINDER REPLACING RETURN REWRITE ROUNDED RUN SECTION SELECT SEQUENTIAL SET SIGN LEADING TRAILING SEPARATE SIZE STATUS STOP STRING ' +
  'SUBTRACT TALLYING THAN THEN THRU THROUGH TIMES TO UNSTRING UNTIL UP USING VALUE VALUES VARYING WHEN WITH WORKING-STORAGE WRITE ' +
  'ZERO ZEROS ZEROES SPACE SPACES HIGH-VALUES LOW-VALUES TRUE FALSE FUNCTION OCCURS DEPENDING INDEXED ASCENDING DESCENDING COMP COMP-3 ' +
  'BINARY PACKED-DECIMAL USAGE RETURN-CODE OPTIONAL ACCESS MODE SOURCE-COMPUTER OBJECT-COMPUTER SPECIAL-NAMES DECIMAL-POINT COMMA').split(' '))

function cobolCode(text, out) {
  let i = 0, afterPic = false
  const push = (t, c = '') => t && out.push({ t, c })
  while (i < text.length) {
    const rest = text.slice(i)
    let m
    if (rest.startsWith('*>')) { push(rest, 'com'); return }
    if ((m = rest.match(/^\s+/))) { push(m[0]); i += m[0].length; continue }
    if (afterPic && (m = rest.match(/^[^\s.]+(?:\.[^\s.]+)*/))) { push(m[0], 'pic'); i += m[0].length; afterPic = false; continue }
    if ((m = rest.match(/^("[^"]*"?|'[^']*'?)/))) { push(m[0], 'str'); i += m[0].length; continue }
    if ((m = rest.match(/^[A-Za-z0-9][A-Za-z0-9-]*/))) {
      const w = m[0], W = w.toUpperCase()
      let c = ''
      if (/^\d+$/.test(w)) c = out.every(t => !t.t.trim()) && /^(0?[1-9]|[1-4]\d|66|77|88)$/.test(w) ? 'lvl' : 'num'
      else if (W === 'PIC' || W === 'PICTURE') { c = 'kw'; afterPic = true }
      else if (COBOL_DIVISION.test(W) || W === 'DIVISION' || W === 'SECTION') c = 'div'
      else if (COBOL_KEYWORDS.has(W)) c = 'kw'
      else c = 'id'
      push(w, c); i += w.length; continue
    }
    if ((m = rest.match(/^[+-]?\d*\.\d+/))) { push(m[0], 'num'); i += m[0].length; continue }
    push(rest[0], rest[0] === '.' ? 'punc' : /[=+\-*/<>()]/.test(rest[0]) ? 'op' : ''); i += 1
  }
}

// COBOL: fixed format (sequence area 1-6, indicator 7, code 8-72, identification 73+) when the
// file looks fixed-format, otherwise free format with *> comments.
export function highlightCobol(code) {
  const lines = (code || '').split('\n')
  const nonblank = lines.filter(l => l.trim())
  const fixed = nonblank.length > 0 && nonblank.filter(l => l.length >= 7 && /^[ \d]{6}[ *\/D-]/.test(l)).length / nonblank.length > 0.8
  return lines.map(line => {
    const out = []
    if (!fixed || line.length < 7) { cobolCode(line, out); return out }
    const seq = line.slice(0, 6), ind = line[6], body = line.slice(7, 72), idArea = line.slice(72)
    if (seq) out.push({ t: seq, c: seq.trim() ? 'seq' : '' })
    if (ind === '*' || ind === '/') { out.push({ t: line.slice(6), c: 'com' }); return out }
    out.push({ t: ind, c: ind === ' ' ? '' : 'ind' })
    cobolCode(body, out)
    if (idArea) out.push({ t: idArea, c: 'seq' })
    return out
  })
}

export function highlight(code, lang) {
  if (lang === 'python') return highlightPython(code)
  if (lang === 'cobol') return highlightCobol(code)
  return (code || '').split('\n').map(l => [{ t: l, c: '' }])
}
