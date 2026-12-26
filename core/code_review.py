"""Static code review + stack-trace analysis. NEVER executes the code it inspects.

* Python: real `ast` analysis (security, performance, quality).
* JavaScript/TypeScript, Java, Kotlin, C, C++, SQL: lightweight pattern rules (heuristic, expect false positives/negatives).
* Output states plainly that this is static analysis, not a complete audit.
"""
from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEV = {"high": 0, "medium": 1, "low": 2}
MAX_CODE_CHARS = 60_000


@dataclass
class Finding:
    severity: str
    line: int
    rule: str
    message: str
    fix: str = ""


# ------------------------------------------------------------------ language detection
def detect_language(code: str, hint: str = "") -> str:
    h = (hint or "").lower().strip()
    alias = {"py": "python", "js": "javascript", "ts": "typescript", "node": "javascript", "kt": "kotlin", "c++": "cpp", "cc": "cpp"}
    h = alias.get(h, h)
    if h in ("python", "javascript", "typescript", "java", "kotlin", "c", "cpp", "sql"):
        return h
    if re.search(r"^\s*(def |import \w+|from \w+ import|class \w+\(?.*\)?:)", code, re.M) and "{" not in code[:200]:
        return "python"
    if re.search(r"\b(SELECT|INSERT INTO|UPDATE|DELETE FROM|CREATE TABLE)\b", code, re.I) and ";" in code:
        return "sql"
    if re.search(r"#include\s*<", code):
        return "cpp" if re.search(r"\b(std::|cout|class |template)\b", code) else "c"
    if re.search(r"\bfun \w+\(|\bval \w+|\bvar \w+: ", code):
        return "kotlin"
    if re.search(r"\b(public|private) (static )?(class|void|int|String)\b", code):
        return "java"
    if re.search(r"\b(const|let|var|function)\b|=>|console\.log", code):
        return "typescript" if re.search(r":\s*(string|number|boolean)\b|interface \w+", code) else "javascript"
    return "unknown"


# ------------------------------------------------------------------ Python (ast)
_SECRET_NAME = re.compile(r"(password|passwd|secret|token|api[_-]?key|private[_-]?key)", re.I)


class _PyVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.f: list[Finding] = []
        self.loop_depth = 0
        self.imports: dict[str, int] = {}
        self.used: set[str] = set()

    def add(self, sev, node, rule, msg, fix=""):
        self.f.append(Finding(sev, getattr(node, "lineno", 0), rule, msg, fix))

    def visit_Import(self, n):
        for a in n.names:
            self.imports[(a.asname or a.name).split(".")[0]] = n.lineno

    def visit_ImportFrom(self, n):
        for a in n.names:
            self.imports[a.asname or a.name] = n.lineno

    def visit_Name(self, n):
        self.used.add(n.id)

    def visit_Attribute(self, n):
        self.generic_visit(n)

    def _name(self, func) -> str:
        parts = []
        while isinstance(func, ast.Attribute):
            parts.append(func.attr)
            func = func.value
        if isinstance(func, ast.Name):
            parts.append(func.id)
        return ".".join(reversed(parts))

    def visit_Call(self, n):
        name = self._name(n.func)
        kw = {k.arg: k.value for k in n.keywords if k.arg}
        if name in ("eval", "exec"):
            self.add("high", n, "PY-EVAL", f"{name}() runs arbitrary code.", "Parse data with json/ast.literal_eval, or use a lookup table.")
        if name in ("os.system", "os.popen") or (name.startswith("subprocess.") and isinstance(kw.get("shell"), ast.Constant) and kw["shell"].value is True):
            self.add("high", n, "PY-SHELL", "Shell execution with a command string can be injected.", "Pass an argument list without shell=True and validate inputs.")
        if name in ("pickle.loads", "pickle.load", "marshal.loads", "shelve.open"):
            self.add("high", n, "PY-PICKLE", "Unpickling untrusted data can execute code.", "Use JSON or another safe format for untrusted input.")
        if name == "yaml.load" and "Loader" not in kw:
            self.add("high", n, "PY-YAML", "yaml.load without a safe Loader can execute code.", "Use yaml.safe_load.")
        if name.endswith((".get", ".post", ".put", ".delete", ".request")) and isinstance(kw.get("verify"), ast.Constant) and kw["verify"].value is False:
            self.add("high", n, "PY-TLS", "TLS certificate verification is disabled.", "Remove verify=False; fix the certificate chain instead.")
        if name in ("hashlib.md5", "hashlib.sha1"):
            self.add("medium", n, "PY-WEAKHASH", f"{name} is weak for passwords or signatures.", "Use hashlib.sha256+ or bcrypt/argon2 for passwords.")
        if name == "tempfile.mktemp":
            self.add("medium", n, "PY-TEMP", "tempfile.mktemp is racy.", "Use tempfile.NamedTemporaryFile or mkstemp.")
        if name.endswith(".execute") and n.args:
            a = n.args[0]
            if isinstance(a, (ast.JoinedStr, ast.BinOp)) or (isinstance(a, ast.Call) and self._name(a.func).endswith(".format")):
                self.add("high", n, "PY-SQLI", "SQL built by string formatting is injectable.", "Use parameters: cursor.execute('... WHERE id = ?', (value,)).")
        if name in ("random.random", "random.randint", "random.choice") and self.loop_depth >= 0:
            pass
        if name.endswith(".run") and name == "app.run" and isinstance(kw.get("debug"), ast.Constant) and kw["debug"].value is True:
            self.add("medium", n, "PY-DEBUG", "Debug mode exposes an interactive console.", "Disable debug in production.")
        self.generic_visit(n)

    def visit_Assign(self, n):
        for t in n.targets:
            nm = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else ""
            if nm and _SECRET_NAME.search(nm) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str) and len(n.value.value) >= 6:
                self.add("high", n, "PY-SECRET", f"Possible hard-coded secret in “{nm}”.", "Read it from an environment variable or a secret store.")
        # string concatenation inside loops
        self.generic_visit(n)

    def visit_AugAssign(self, n):
        if self.loop_depth and isinstance(n.op, ast.Add) and isinstance(n.target, ast.Name) and isinstance(n.value, (ast.Constant, ast.JoinedStr)) \
                and (isinstance(n.value, ast.JoinedStr) or isinstance(getattr(n.value, "value", None), str)):
            self.add("low", n, "PY-STRCAT", "String concatenation in a loop is quadratic.", "Collect parts in a list and ''.join(parts).")
        self.generic_visit(n)

    def _loop(self, n):
        self.loop_depth += 1
        if self.loop_depth >= 3:
            self.add("medium", n, "PY-NESTED", "Three or more nested loops: likely O(n^3) or worse.", "Precompute with dicts/sets, or restructure.")
        if isinstance(n, ast.For) and isinstance(n.iter, ast.Call) and self._name(n.iter.func) == "range" and n.iter.args \
                and isinstance(n.iter.args[0], ast.Call) and self._name(n.iter.args[0].func) == "len":
            self.add("low", n, "PY-RANGELEN", "range(len(x)) is usually better as enumerate(x).", "Use `for i, item in enumerate(x)`.")
        self.generic_visit(n)
        self.loop_depth -= 1

    visit_For = visit_While = _loop

    def visit_Compare(self, n):
        if self.loop_depth and any(isinstance(op, (ast.In, ast.NotIn)) for op in n.ops) and any(isinstance(c, ast.List) for c in n.comparators):
            self.add("low", n, "PY-LISTIN", "Membership test against a list literal inside a loop.", "Use a set for O(1) lookups.")
        self.generic_visit(n)

    def visit_ExceptHandler(self, n):
        if n.type is None:
            self.add("medium", n, "PY-BAREEXCEPT", "Bare `except:` hides real errors (including Ctrl+C).", "Catch specific exceptions and log them.")
        elif isinstance(n.type, ast.Name) and n.type.id == "Exception" and all(isinstance(b, ast.Pass) for b in n.body):
            self.add("medium", n, "PY-SWALLOW", "Exception swallowed with `pass`.", "Log the error or handle it explicitly.")
        self.generic_visit(n)

    def visit_FunctionDef(self, n):
        for d in n.args.defaults + [x for x in n.args.kw_defaults if x]:
            if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                self.add("medium", n, "PY-MUTDEFAULT", f"Mutable default argument in {n.name}().", "Use None and create the object inside the function.")
        length = (getattr(n, "end_lineno", n.lineno) or n.lineno) - n.lineno + 1
        branches = sum(isinstance(x, (ast.If, ast.For, ast.While, ast.Try, ast.BoolOp, ast.ExceptHandler, ast.comprehension)) for x in ast.walk(n))
        if length > 60:
            self.add("low", n, "PY-LONGFUNC", f"{n.name}() is {length} lines long.", "Split it into smaller functions.")
        if branches > 12:
            self.add("low", n, "PY-COMPLEX", f"{n.name}() has about {branches} branches (high complexity).", "Extract helpers or simplify conditions.")
        self.generic_visit(n)

    visit_AsyncFunctionDef = visit_FunctionDef


def _review_python(code: str) -> list[Finding]:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [Finding("high", exc.lineno or 0, "PY-SYNTAX", f"Syntax error: {exc.msg}", "Fix the syntax before reviewing further.")]
    v = _PyVisitor()
    v.visit(tree)
    for name, line in v.imports.items():
        if name not in v.used and name != "*":
            v.f.append(Finding("low", line, "PY-UNUSED", f"Import “{name}” is never used.", "Remove it."))
    return v.f


# ------------------------------------------------------------------ pattern rules for other languages
_RX = {
    "javascript": [
        ("high", r"\beval\s*\(|new Function\s*\(", "JS-EVAL", "eval/new Function executes strings as code.", "Avoid dynamic code; parse JSON or use a lookup."),
        ("high", r"\.innerHTML\s*=|document\.write\s*\(", "JS-XSS", "Writing HTML from strings can cause XSS.", "Use textContent or sanitize with a vetted library."),
        ("high", r"child_process.*exec(Sync)?\s*\(\s*[`'\"].*\$\{|exec\s*\(\s*`", "JS-CMDI", "Command built from a template string.", "Use execFile with an argument array."),
        ("medium", r"Math\.random\s*\(\)[^;\n]*(token|secret|password|id)\b|(token|secret|password)[^;\n]*Math\.random", "JS-WEAKRNG", "Math.random is not cryptographically secure.", "Use crypto.randomBytes / crypto.getRandomValues."),
        ("medium", r"(password|secret|api[_-]?key|token)\s*[:=]\s*['\"][^'\"]{6,}['\"]", "JS-SECRET", "Possible hard-coded secret.", "Load it from environment variables."),
        ("low", r"[^=!]==[^=]|!=[^=]", "JS-LOOSEEQ", "Loose equality can coerce types.", "Prefer === and !==."),
        ("low", r"\bvar\s+\w+", "JS-VAR", "`var` is function-scoped.", "Use const or let."),
    ],
    "java": [
        ("high", r"Runtime\.getRuntime\(\)\.exec|new ProcessBuilder\([^)]*\+", "JAVA-EXEC", "Command execution with concatenated input.", "Validate input and pass arguments separately."),
        ("high", r"(createStatement|executeQuery|executeUpdate)\s*\([^)]*\+", "JAVA-SQLI", "SQL built by concatenation is injectable.", "Use PreparedStatement with parameters."),
        ("medium", r"MessageDigest\.getInstance\(\s*\"(MD5|SHA-?1)\"", "JAVA-WEAKHASH", "MD5/SHA-1 are weak.", "Use SHA-256+ (or bcrypt/Argon2 for passwords)."),
        ("medium", r"(password|secret|apiKey|token)\s*=\s*\"[^\"]{6,}\"", "JAVA-SECRET", "Possible hard-coded secret.", "Use configuration or a secret store."),
        ("low", r"printStackTrace\s*\(\)", "JAVA-STACKTRACE", "printStackTrace leaks details and skips logging.", "Use a logger."),
        ("low", r"catch\s*\(\s*(Exception|Throwable)\s+\w+\s*\)\s*\{\s*\}", "JAVA-SWALLOW", "Empty catch block swallows errors.", "Log or rethrow."),
    ],
    "c": [
        ("high", r"\bgets\s*\(", "C-GETS", "gets() cannot be used safely.", "Use fgets with a size."),
        ("high", r"\b(strcpy|strcat|sprintf|vsprintf)\s*\(", "C-OVERFLOW", "Unbounded copy can overflow the buffer.", "Use strncpy/strlcpy/snprintf with sizes."),
        ("high", r"scanf\s*\(\s*\"[^\"]*%s", "C-SCANF", "scanf(\"%s\") has no length limit.", "Use a width (%63s) or fgets."),
        ("medium", r"\bsystem\s*\(", "C-SYSTEM", "system() runs a shell command.", "Use execve with validated arguments."),
        ("medium", r"\bmalloc\s*\([^)]*\)\s*;(?![^\n]*\n[^\n]*if)", "C-MALLOC", "malloc result may be unchecked.", "Check for NULL before use."),
        ("low", r"\brand\s*\(\)", "C-RAND", "rand() is predictable.", "Use a CSPRNG for security uses."),
    ],
    "sql": [
        ("high", r"\b(UPDATE|DELETE)\b(?![^;]*\bWHERE\b)[^;]*;", "SQL-NOWHERE", "UPDATE/DELETE without WHERE affects every row.", "Add a WHERE clause (and try it in a transaction)."),
        ("high", r"'\s*\+\s*\w+|\|\|\s*'?\$?\w+|'\s*\|\|", "SQL-CONCAT", "String concatenation in SQL suggests injection risk.", "Use parameterized queries."),
        ("medium", r"\bDROP\s+(TABLE|DATABASE)\b", "SQL-DROP", "Destructive statement.", "Make sure this is intended and backed up."),
        ("low", r"SELECT\s+\*", "SQL-STAR", "SELECT * fetches unneeded columns.", "List the columns you need."),
    ],
}
_RX["typescript"] = _RX["javascript"]
_RX["kotlin"] = _RX["java"]
_RX["cpp"] = _RX["c"] + [("low", r"\bnew\s+\w+(\[[^\]]*\])?\s*;", "CPP-RAWNEW", "Raw new needs a matching delete.", "Prefer smart pointers / containers.")]


def _review_patterns(code: str, lang: str) -> list[Finding]:
    out = []
    for sev, rx, rule, msg, fix in _RX.get(lang, []):
        for m in re.finditer(rx, code, re.I | re.S if lang == "sql" else re.I):
            out.append(Finding(sev, code.count("\n", 0, m.start()) + 1, rule, msg, fix))
    return out


def review(code: str, hint: str = "") -> dict:
    code = (code or "")[:MAX_CODE_CHARS]
    lang = detect_language(code, hint)
    findings = _review_python(code) if lang == "python" else _review_patterns(code, lang)
    seen, uniq = set(), []
    for f in sorted(findings, key=lambda x: (SEV[x.severity], x.line)):
        if (f.rule, f.line) not in seen:
            seen.add((f.rule, f.line))
            uniq.append(f)
    return {"language": lang, "findings": uniq, "lines": code.count("\n") + 1}


def render_review(r: dict, limit: int = 12) -> str:
    if r["language"] == "unknown":
        return "I couldn't tell which language that is. Put it in a fenced block with the language, like ```python ... ```."
    fs = r["findings"]
    counts = {s: sum(1 for f in fs if f.severity == s) for s in SEV}
    head = f"Static review of {r['lines']} lines of {r['language']}: {counts['high']} high, {counts['medium']} medium, {counts['low']} low."
    if not fs:
        return head + "\nNothing flagged by my rules. That is not proof the code is safe or fast: this is a lightweight check."
    body = "\n".join(f"[{f.severity.upper()}] line {f.line} {f.rule}: {f.message}" + (f"\n   Fix: {f.fix}" if f.fix else "") for f in fs[:limit])
    more = f"\n…and {len(fs) - limit} more." if len(fs) > limit else ""
    return f"{head}\n{body}{more}\n\nStatic rules only (code was not run): treat this as a starting point, not a complete audit."


# ------------------------------------------------------------------ stack traces / logs
def _kb() -> list[dict]:
    p = ROOT / "data" / "error_knowledge.json"
    return json.loads(p.read_text(encoding="utf-8"))["errors"] if p.is_file() else []


def parse_trace(text: str) -> dict:
    t = text.strip()
    info = {"language": "unknown", "error": "", "message": "", "frames": []}
    m = re.search(r"Traceback \(most recent call last\):", t)
    if m or re.search(r'File "[^"]+", line \d+', t):
        info["language"] = "python"
        info["frames"] = [{"file": f, "line": int(l), "func": fn} for f, l, fn in re.findall(r'File "([^"]+)", line (\d+), in (\S+)', t)]
        last = [ln for ln in t.splitlines() if re.match(r"^[A-Za-z_][\w.]*(Error|Exception|Warning|Interrupt|Exit|Iteration)\b.*", ln.strip())]
        if last:
            e, _, msg = last[-1].strip().partition(":")
            info["error"], info["message"] = e.strip(), msg.strip()
        return info
    m = re.search(r"Exception in thread \"[^\"]+\"\s+([\w.$]+)(?::\s*(.*))?|^([\w.$]+(?:Exception|Error))(?::\s*(.*))?", t, re.M)
    if m and re.search(r"\sat [\w.$<>]+\(", t):
        info["language"] = "java"
        info["error"] = (m.group(1) or m.group(3) or "").split(".")[-1]
        info["message"] = (m.group(2) or m.group(4) or "").strip()
        info["frames"] = [{"file": f, "line": int(l), "func": fn} for fn, f, l in re.findall(r"at ([\w.$<>]+)\(([\w.]+\.(?:java|kt)):(\d+)\)", t)]
        return info
    m = re.search(r"^(?:Uncaught )?((?:Type|Reference|Syntax|Range)Error|Error): (.+)$", t, re.M)
    if m or re.search(r"\n\s+at .*\(.*:\d+:\d+\)", t):
        info["language"] = "javascript"
        if m:
            info["error"], info["message"] = m.group(1), m.group(2).strip()
        else:
            m2 = re.search(r"\b(E[A-Z]{3,}|[A-Za-z]+Error)\b", t)
            info["error"] = m2.group(1) if m2 else ""
        info["frames"] = [{"file": f, "line": int(l), "func": fn or "<anonymous>"} for fn, f, l in re.findall(r"at (?:(\S+) )?\(?([^\s()]+):(\d+):\d+\)?", t)]
        return info
    if re.search(r"segmentation fault|SIGSEGV", t, re.I):
        info.update(language="c", error="Segmentation fault", message="")
        return info
    m = re.search(r"\b([A-Z][A-Za-z]+(?:Error|Exception)|E[A-Z]{4,})\b[: ]*(.*)", t)
    if m:
        info.update(error=m.group(1), message=m.group(2)[:200])
    return info


def explain_trace(text: str, pack=None) -> str:
    info = parse_trace(text)
    if not info["error"]:
        return ("I couldn't find an error type in that. Paste the full stack trace, including the last line "
                "(for example “KeyError: 'id'”).")
    kb = _kb()
    entry = next((e for e in kb if re.search(e["match"], f"{info['error']}: {info['message']}", re.I)), None)
    lines = [f"{info['language'].title() if info['language'] != 'unknown' else 'Error'}: {info['error']}" + (f": {info['message'][:160]}" if info["message"] else "")]
    if info["frames"]:
        f = info["frames"][-1] if info["language"] == "python" else info["frames"][0]
        lines.append(f"Where: {f['file']} line {f['line']}" + (f" in {f['func']}" if f.get("func") else "") + " (the failing line is usually here or just before it)")
    if entry:
        lines.append("Likely causes:\n" + "\n".join(f"• {c}" for c in entry["causes"]))
        lines.append("What to try:\n" + "\n".join(f"• {c}" for c in entry["fixes"]))
        src = "Source: JARVIS error knowledge (original text, CC0)"
    else:
        lines.append("I don't have a specific entry for this error type, so I won't guess a cause. Search the exact message and read the line shown above.")
        src = ""
    if pack is not None and getattr(pack, "available", False):
        ans = pack.structured(info["error"], None)
        if ans:
            lines.append(f"From the knowledge base ({ans['title']}): {ans['definition'][:200]}")
    if src:
        lines.append(src)
    return "\n".join(lines)
