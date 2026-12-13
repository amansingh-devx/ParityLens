"""Static facts about an uploaded COBOL program that the harness needs to run and compare it.

Two things are read from the source, without executing it:

1. File wiring: which SELECTs are opened for INPUT and for OUTPUT and what they are ASSIGNed to
   (a literal like "CUSTIN", or a data-name like WS-IN-NAME with a VALUE default). The runner uses
   this to hand the test input to the program however it expects to receive it.
2. Output record layouts: the 01-level records the program WRITEs (directly or via WRITE ... FROM),
   with each named field's columns, computed from its PIC. The diff uses these to say which output
   fields differ, and the UI uses them to label columns.

This is a pragmatic reader for fixed/free-format batch programs, not a full COBOL parser. When it
cannot work something out it returns less information (never wrong columns on purpose), and the
harness falls back to whole-line comparison.
"""
import re
from dataclasses import dataclass, field

_WORD = r"[A-Za-z0-9][A-Za-z0-9-]*"


# ---------------------------------------------------------------- source normalisation
def code_text(source: str) -> str:
    """Program text with comments and sequence/identification areas removed, one line per line."""
    lines = source.splitlines()
    fixed = sum(1 for ln in lines if len(ln) > 6 and (ln[:6].strip() == "" or ln[:6].isdigit())) >= len(lines) * 0.6
    out = []
    for ln in lines:
        if fixed:
            if len(ln) > 6 and ln[6] in "*/":
                out.append("")
                continue
            ln = ln[7:72] if len(ln) > 7 else ""
        elif ln.lstrip().startswith("*>"):
            out.append("")
            continue
        out.append(_strip_inline_comment(ln))
    return "\n".join(out)


def _strip_inline_comment(line: str) -> str:
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif line.startswith("*>", i):
            return line[:i]
    return line


def without_literals(text: str) -> str:
    """Code text with string literals blanked, for keyword scans that must ignore quoted text."""
    return re.sub(r"\"[^\"\n]*\"|'[^'\n]*'", '""', text)


def _division(text: str, name: str, upto: tuple[str, ...]) -> str:
    m = re.search(rf"\b{name}\s+DIVISION\b", text, re.I)
    if not m:
        return ""
    rest = text[m.end():]
    ends = [mm.start() for u in upto for mm in [re.search(rf"\b{u}\s+DIVISION\b", rest, re.I)] if mm]
    return rest[:min(ends)] if ends else rest


def _entries(text: str) -> list[str]:
    """Split on periods that end a sentence (outside quotes, followed by whitespace or end)."""
    out, cur, q = [], [], None
    for i, ch in enumerate(text):
        cur.append(ch)
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == "." and (i + 1 == len(text) or text[i + 1].isspace()):
            out.append("".join(cur[:-1]).strip())
            cur = []
    if "".join(cur).strip():
        out.append("".join(cur).strip())
    return [" ".join(e.split()) for e in out if e.strip()]


# ---------------------------------------------------------------- PIC sizes
def pic_size(pic: str) -> int | None:
    """Display width of a PICTURE string. None if it is not understood."""
    p = pic.upper()
    size, i = 0, 0
    while i < len(p):
        if p.startswith(("CR", "DB"), i):
            size, i = size + 2, i + 2
            continue
        ch = p[i]
        n = 1
        if i + 1 < len(p) and p[i + 1] == "(":
            j = p.find(")", i)
            if j < 0 or not p[i + 2:j].isdigit():
                return None
            n, i = int(p[i + 2:j]), j + 1
        else:
            i += 1
        if ch in "VSP":
            continue  # implied decimal point, embedded sign, scaling: no display position
        if ch in "X9AZ*+-.,B0/$E":
            size += n
        else:
            return None
    return size


@dataclass
class Item:
    level: int
    name: str
    pic: str | None = None
    value: str | None = None
    occurs: int = 1
    redefines: str | None = None
    usage: str = "DISPLAY"
    sign_separate: bool = False  # SIGN ... SEPARATE: the sign takes its own position
    children: list = field(default_factory=list)


_CLAUSE = re.compile(
    rf"^(?P<level>\d{{1,2}})(?:\s+(?P<name>{_WORD}))?(?P<rest>.*)$", re.S)


def _parse_value(rest: str) -> str | None:
    m = re.search(r"\bVALUES?\s+(?:IS\s+|ARE\s+)?(\"[^\"]*\"|'[^']*'|[A-Za-z0-9+.\-]+)", rest, re.I)
    if not m:
        return None
    v = m.group(1)
    if v[0] in "\"'":
        return v[1:-1]
    u = v.upper()
    if u in ("SPACE", "SPACES"):
        return " "
    if u in ("ZERO", "ZEROS", "ZEROES"):
        return "0"
    return v


def _parse_items(section: str) -> list[Item]:
    """01-level records (with children) found in a DATA DIVISION section."""
    roots, stack = [], []
    for e in _entries(section):
        if not re.match(r"^\d{1,2}\s", e + " "):
            continue
        m = _CLAUSE.match(e)
        level = int(m.group("level"))
        if level in (66, 88):
            continue
        name = (m.group("name") or "FILLER").upper()
        rest = m.group("rest") or ""
        if name in ("PIC", "PICTURE", "VALUE", "REDEFINES", "OCCURS", "USAGE", "COMP", "COMP-3"):
            rest, name = f" {name}{rest}", "FILLER"
        pm = re.search(r"\bPIC(?:TURE)?\s+(?:IS\s+)?(\S+)", rest, re.I)
        om = re.search(r"\bOCCURS\s+(\d+)", rest, re.I)
        rm = re.search(rf"\bREDEFINES\s+({_WORD})", rest, re.I)
        um = re.search(r"\b(COMP(?:UTATIONAL)?(?:-\d)?|BINARY|PACKED-DECIMAL|INDEX|POINTER)\b", rest, re.I)
        item = Item(level=level if level != 77 else 1, name=name,
                    pic=pm.group(1).rstrip(".") if pm else None, value=_parse_value(rest),
                    occurs=int(om.group(1)) if om else 1, redefines=rm.group(1).upper() if rm else None,
                    usage=um.group(1).upper() if um else "DISPLAY",
                    sign_separate=bool(re.search(r"\bSEPARATE\b", rest, re.I)))
        while stack and stack[-1].level >= item.level:
            stack.pop()
        if stack:
            stack[-1].children.append(item)
        else:
            roots.append(item)
        stack.append(item)
    return roots


def _size(item: Item) -> int | None:
    if item.children:
        total = 0
        for c in item.children:
            if c.redefines:
                continue
            s = _size(c)
            if s is None:
                return None
            total += s * c.occurs
        return total
    if item.pic is None or item.usage != "DISPLAY":
        return None
    n = pic_size(item.pic)
    if n is not None and item.sign_separate and "S" in item.pic.upper():
        n += 1
    return n


def _flatten(item: Item, start: int, fields: list, literals: list) -> int | None:
    """Assign columns to elementary items. Returns the end column, or None if a size is unknown."""
    if item.children:
        pos = start
        for c in item.children:
            if c.redefines:
                continue
            for _ in range(c.occurs):
                end = _flatten(c, pos, fields, literals) if c.occurs == 1 else None
                if end is None:
                    s = _size(c)
                    if s is None:
                        return None
                    end = pos + s
                pos = end
        return pos
    s = _size(item)
    if s is None:
        return None
    if item.name == "FILLER":
        if item.value is not None and item.value.strip():
            literals.append({"start": start, "text": item.value[:s].ljust(min(s, len(item.value)))})
    else:
        numeric_edited = bool(item.pic and re.search(r"[9Z*]", item.pic, re.I) and "." in item.pic)
        fields.append({"name": item.name.lower().replace("-", "_"), "start": start, "end": start + s,
                       "money": numeric_edited})
    return start + s


# ---------------------------------------------------------------- program facts
@dataclass
class FileSpec:
    select: str
    assign: str            # literal file name, or the data-name holding it
    literal: bool
    default: str | None    # the file name the program uses when nothing overrides it
    mode: str | None = None  # INPUT / OUTPUT / I-O / EXTEND


@dataclass
class ProgramFacts:
    program_id: str | None
    files: list[FileSpec]
    records: list[dict]     # output record layouts: {name, fields, literals, width}
    uses_arguments: bool
    input_width: int | None  # record length of the file opened INPUT, from its FD record
    unsupported: list[str]  # statements we refuse for safety, with line numbers

    @property
    def inputs(self):
        return [f for f in self.files if f.mode == "INPUT"]

    @property
    def outputs(self):
        return [f for f in self.files if f.mode in ("OUTPUT", "EXTEND")]


def analyse(source: str) -> ProgramFacts:
    text = code_text(source)
    plain = without_literals(text)
    pid = re.search(rf"\bPROGRAM-ID\s*\.?\s*({_WORD})", text, re.I)

    data_div = _division(text, "DATA", ("PROCEDURE",))
    items = _parse_items(data_div)
    by_name = {}

    def index(it):
        by_name.setdefault(it.name, it)
        for c in it.children:
            index(c)
    for it in items:
        index(it)

    env = _division(text, "ENVIRONMENT", ("DATA", "PROCEDURE"))
    files = []
    for e in _entries(env):
        m = re.search(rf"\bSELECT\s+(?:OPTIONAL\s+)?({_WORD})\s+ASSIGN\s+(?:TO\s+)?(?:(?:DISK|EXTERNAL|DYNAMIC)\s+)?"
                      rf"(\"[^\"]*\"|'[^']*'|{_WORD})", e, re.I)
        if not m:
            continue
        target = m.group(2)
        if target[0] in "\"'":
            files.append(FileSpec(m.group(1).upper(), target[1:-1], True, target[1:-1]))
        else:
            holder = by_name.get(target.upper())
            default = holder.value.strip() if holder and holder.value and holder.value.strip() else None
            files.append(FileSpec(m.group(1).upper(), target.upper(), False, default))

    proc = _division(plain, "PROCEDURE", ())
    selects = {f.select: f for f in files}
    for om in re.finditer(r"(?<![\w-])OPEN(?![\w-])", proc, re.I):
        mode = None
        for tok in proc[om.end():om.end() + 400].replace(".", " ").split():
            t = tok.upper()
            if t in ("INPUT", "OUTPUT", "I-O", "EXTEND"):
                mode = t
            elif t in selects and mode:
                selects[t].mode = selects[t].mode or mode
            else:
                break

    # FD record names per file, to resolve WRITE <record> without FROM.
    fd_records = {}
    for m in re.finditer(rf"\bFD\s+({_WORD})[^.]*\.\s*0?1\s+({_WORD})", data_div, re.I):
        fd_records[m.group(2).upper()] = m.group(1).upper()
    out_selects = {f.select for f in files if f.mode in ("OUTPUT", "EXTEND")}

    written = []
    for m in re.finditer(rf"\bWRITE\s+({_WORD})(?:\s+FROM\s+({_WORD}))?", proc, re.I):
        rec, src = m.group(1).upper(), (m.group(2) or "").upper()
        if fd_records.get(rec) and out_selects and fd_records[rec] not in out_selects:
            continue  # a write to some other file (e.g. an I-O master), not the report
        name = src or rec
        if name not in written:
            written.append(name)

    records = []
    for name in written:
        it = by_name.get(name)
        if not it:
            continue
        fields, literals = [], []
        end = _flatten(it, 0, fields, literals)
        if end is None:
            continue
        if not fields and not literals:
            continue
        records.append({"name": name.lower().replace("-", "_"), "fields": fields,
                        "literals": literals, "width": end})

    unsupported = []
    for i, ln in enumerate(without_literals(text).splitlines(), 1):
        for kw, why in ((r"(?<![\w-])CALL(?![\w-])", "CALL (runs external programs)"),
                        (r"(?<![\w-])EXEC\s+(SQL|CICS|DLI)(?![\w-])", "EXEC SQL/CICS"),
                        (r"(?<![\w-])COPY(?![\w-])", "COPY (copybooks are not supported; inline them)"),
                        (r"(?<![\w-])REPLACE(?![\w-])", "REPLACE"),
                        (r">>\s*(?!SOURCE\b)[A-Z]", "compiler directives other than >>SOURCE")):
            if re.search(kw, ln, re.I):
                unsupported.append(f"line {i}: {why}")
    in_selects = {f.select for f in files if f.mode == "INPUT"}
    widths = [_size(by_name[rec]) for rec, sel in fd_records.items() if sel in in_selects and rec in by_name]
    widths = [w for w in widths if w]
    return ProgramFacts(program_id=pid.group(1).upper() if pid else None, files=files, records=records,
                        input_width=max(widths) if widths else None,
                        uses_arguments=bool(re.search(r"\bARGUMENT-(VALUE|NUMBER)\b", proc, re.I)),
                        unsupported=unsupported)
