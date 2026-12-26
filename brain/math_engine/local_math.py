"""Deterministic math/logic for JARVIS. No eval/exec of user text, no LLM.

User text is tokenised and parsed by a small recursive-descent parser that builds sympy
objects directly; matrices come from json.loads of numeric literals only. Every
operation is size-limited so hostile input (2**99999999, factorial(10**9)) is refused,
not executed.

Public API: ``solve_text(text) -> str | None``
  * None  -> the text is not a math request (caller should try other handlers)
  * str   -> the answer, or a gentle explanation when the request is math but unusable
"""
from __future__ import annotations

import itertools
import json
import math
import re
import statistics
from fractions import Fraction

import sympy as sp

MAX_INPUT_CHARS = 400
MAX_EXPONENT = 10_000
MAX_RESULT_BITS = 200_000
MAX_FACTORIAL = 5_000
MAX_MATRIX = 10
MAX_TRUTH_VARS = 6


class MathError(Exception):
    """User-facing, safe-to-show explanation."""


# --------------------------------------------------------------------------- parser
_TOKEN = re.compile(r"\s*(\d+\.\d*|\.\d+|\d+|[A-Za-z_][A-Za-z_0-9]*|\*\*|[-+*/^%(),!]|\S)")
_FUNCS = {
    "sqrt": sp.sqrt, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "asin": sp.asin,
    "acos": sp.acos, "atan": sp.atan, "exp": sp.exp, "abs": sp.Abs, "ln": sp.log,
    "floor": sp.floor, "ceil": sp.ceiling, "log10": lambda a: sp.log(a, 10),
    "log2": lambda a: sp.log(a, 2),
}
_NAMES = set(_FUNCS) | {"log", "factorial", "gcd", "lcm", "pi", "e", "root"}


def _tokens(text: str) -> list[str]:
    out, pos = [], 0
    text = text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            break
        tok = m.group(1)
        if not re.fullmatch(r"\d+\.\d*|\.\d+|\d+|[A-Za-z_][A-Za-z_0-9]*|\*\*|[-+*/^%(),!]", tok):
            raise MathError(f"I can't use the character {tok!r} in a calculation.")
        out.append(tok)
        pos = m.end()
    return out


def _check_pow(base, exp):
    if base.is_Integer and exp.is_Integer:
        if abs(int(exp)) > MAX_EXPONENT:
            raise MathError("That exponent is too large for me to compute safely.")
        if abs(int(base)) > 1 and abs(int(exp)) * math.log2(abs(int(base))) > MAX_RESULT_BITS:
            raise MathError("That result would be astronomically large; I won't compute it.")


class _Parser:
    def __init__(self, text: str):
        self.t = _tokens(text)
        self.i = 0
        self.depth = 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def take(self, expected=None):
        tok = self.peek()
        if tok is None or (expected and tok != expected):
            raise MathError("That expression looks incomplete or unbalanced.")
        self.i += 1
        return tok

    def parse(self):
        if not self.t:
            raise MathError("Nothing to calculate.")
        v = self.expr()
        if self.peek() is not None:
            raise MathError("I couldn't read the whole expression.")
        return v

    def expr(self):
        v = self.term()
        while self.peek() in ("+", "-"):
            v = v + self.term() if self.take() == "+" else v - self.term()
        return v

    def _starts_factor(self, tok):
        return tok is not None and (tok[0].isdigit() or tok[0] == "." or tok == "(" or
                                    (tok[0].isalpha() or tok[0] == "_"))

    def term(self):
        v = self.unary()
        while True:
            tok = self.peek()
            if tok in ("*", "/"):
                self.take()
                r = self.unary()
                if tok == "/":
                    if r == 0:
                        raise MathError("Division by zero is undefined.")
                    v = v / r
                else:
                    v = v * r
            elif self._starts_factor(tok):  # implicit multiplication: 2x, 3(x+1)
                v = v * self.unary()
            else:
                return v

    def unary(self):
        if self.peek() in ("-", "+"):
            return -self.unary() if self.take() == "-" else self.unary()
        return self.power()

    def power(self):
        base = self.postfix()
        if self.peek() in ("^", "**"):
            self.take()
            exp = self.unary()  # right associative
            _check_pow(sp.sympify(base), sp.sympify(exp))
            return sp.Pow(base, exp)
        return base

    def postfix(self):
        v = self.primary()
        while self.peek() in ("!", "%"):
            if self.take() == "!":
                if not (v.is_Integer and 0 <= int(v) <= MAX_FACTORIAL):
                    raise MathError(f"Factorial needs a whole number from 0 to {MAX_FACTORIAL}.")
                v = sp.factorial(v)
            else:
                v = v / 100
        return v

    def primary(self):
        self.depth += 1
        if self.depth > 60:
            raise MathError("That expression is nested too deeply.")
        try:
            tok = self.take()
            if tok == "(":
                v = self.expr()
                self.take(")")
                return v
            if tok[0].isdigit() or tok[0] == ".":
                return sp.Rational(tok)
            low = tok.lower()
            if low == "pi":
                return sp.pi
            if low == "e":
                return sp.E
            if low in _NAMES and self.peek() == "(":
                self.take("(")
                args = [self.expr()]
                while self.peek() == ",":
                    self.take()
                    args.append(self.expr())
                self.take(")")
                return self._call(low, args)
            if len(tok) == 1 and tok.isalpha():
                return sp.Symbol(low)
            raise MathError(f"I don't know what {tok!r} means in a calculation.")
        finally:
            self.depth -= 1

    def _call(self, name, args):
        try:
            if name == "log":
                return sp.log(args[0]) if len(args) == 1 else sp.log(args[0], args[1])
            if name == "root":
                return sp.root(args[0], args[1])
            if name == "factorial":
                if not (args[0].is_Integer and 0 <= int(args[0]) <= MAX_FACTORIAL):
                    raise MathError(f"Factorial needs a whole number from 0 to {MAX_FACTORIAL}.")
                return sp.factorial(args[0])
            if name in ("gcd", "lcm"):
                f = sp.gcd if name == "gcd" else sp.lcm
                out = args[0]
                for a in args[1:]:
                    out = f(out, a)
                return out
            return _FUNCS[name](*args)
        except (TypeError, ValueError) as exc:
            raise MathError(f"{name} can't take those arguments.") from exc


def parse_expression(text: str):
    return _Parser(text).parse()


# ------------------------------------------------------------------- formatting
def _fmt_num(v) -> str:
    v = sp.nsimplify(v) if isinstance(v, float) else sp.sympify(v)
    exact = sp.sstr(v).replace("**", "^")
    if v.free_symbols or v.is_Integer:
        return exact
    try:
        approx = sp.N(v, 10)
        if v.is_Rational or v.is_number:
            return f"{exact} ≈ {sp.sstr(approx)}" if str(approx) != exact else exact
    except Exception:
        pass
    return exact


def _fmt_matrix(m: sp.Matrix) -> str:
    return "\n".join("[" + ", ".join(sp.sstr(x) for x in m.row(r)) + "]" for r in range(m.rows))


# ------------------------------------------------------------------- handlers
_NUM = r"-?\d+(?:\.\d+)?"
_MAT = r"\[\s*\[.*?\]\s*\]"


def _matrix(text: str) -> sp.Matrix:
    try:
        rows = json.loads(re.sub(r"\s+", " ", text))
    except ValueError as exc:
        raise MathError("I couldn't read that matrix. Use a form like [[1,2],[3,4]].") from exc
    if (not isinstance(rows, list) or not rows or len(rows) > MAX_MATRIX or
            not all(isinstance(r, list) and r and len(r) == len(rows[0]) and len(r) <= MAX_MATRIX
                    for r in rows)):
        raise MathError(f"Matrices must be rectangular, at most {MAX_MATRIX}x{MAX_MATRIX}.")
    for r in rows:
        for x in r:
            if isinstance(x, bool) or not isinstance(x, (int, float)):
                raise MathError("Matrix entries must be plain numbers.")
    return sp.Matrix([[sp.Rational(str(x)) for x in r] for r in rows])


def _h_matrix(t: str):
    m = re.search(rf"\b(determinant|det|inverse|transpose|rank|trace)\b\s*(?:of\s*)?({_MAT})", t)
    if m:
        op, mat = m.group(1), _matrix(m.group(2))
        if op in ("determinant", "det", "inverse", "trace") and mat.rows != mat.cols:
            raise MathError(f"The {op} needs a square matrix.")
        if op in ("determinant", "det"):
            return f"det = {sp.sstr(mat.det())}"
        if op == "trace":
            return f"trace = {sp.sstr(mat.trace())}"
        if op == "rank":
            return f"rank = {mat.rank()}"
        if op == "transpose":
            return "Transpose:\n" + _fmt_matrix(mat.T)
        if mat.det() == 0:
            return "That matrix is singular (determinant 0), so it has no inverse."
        return "Inverse:\n" + _fmt_matrix(mat.inv())
    m = re.search(rf"({_MAT})\s*(?:\*|x|times|multiplied by|by)\s*({_MAT})", t)
    if m:
        a, b = _matrix(m.group(1)), _matrix(m.group(2))
        if a.cols != b.rows:
            raise MathError("Those shapes can't be multiplied (columns of the first must equal rows of the second).")
        return "Product:\n" + _fmt_matrix(a * b)
    m = re.search(rf"({_MAT})\s*\+\s*({_MAT})", t)
    if m:
        a, b = _matrix(m.group(1)), _matrix(m.group(2))
        if a.shape != b.shape:
            raise MathError("Matrices must have the same shape to be added.")
        return "Sum:\n" + _fmt_matrix(a + b)
    return None


def _h_stats(t: str):
    m = re.search(r"\b(mean|average|median|mode|variance|standard deviation|std dev|std|sum|minimum|maximum|min|max|range)\b"
                  r"\s*(?:of\s*)?((?:\[?\s*" + _NUM + r"\s*[,;\s]\s*)+" + _NUM + r"\s*\]?)", t)
    if not m:
        return None
    op = m.group(1)
    nums = [float(x) for x in re.findall(_NUM, m.group(2))]
    if len(nums) < 2 or len(nums) > 10_000:
        return None
    fr = [Fraction(str(x)) for x in nums]

    def show(x):
        return sp.sstr(sp.nsimplify(float(x))) if float(x) != int(x) else str(int(x))
    if op in ("mean", "average"):
        return f"mean = {show(sum(fr) / len(fr))}"
    if op == "median":
        return f"median = {show(statistics.median(nums))}"
    if op == "mode":
        modes = statistics.multimode(nums)
        return "mode = " + ", ".join(show(x) for x in modes)
    if op == "variance":
        return f"sample variance = {show(statistics.variance(nums))}, population variance = {show(statistics.pvariance(nums))}"
    if op in ("standard deviation", "std dev", "std"):
        return f"sample std dev = {statistics.stdev(nums):.6g}, population std dev = {statistics.pstdev(nums):.6g}"
    if op == "sum":
        return f"sum = {show(sum(fr))}"
    if op in ("min", "minimum"):
        return f"min = {show(min(nums))}"
    if op in ("max", "maximum"):
        return f"max = {show(max(nums))}"
    return f"range = {show(max(nums) - min(nums))}"


_LEN = {"mm": 0.001, "cm": 0.01, "m": 1, "km": 1000, "in": 0.0254, "ft": 0.3048, "yd": 0.9144, "mi": 1609.344}
_MASS = {"mg": 1e-6, "g": 0.001, "kg": 1, "oz": 0.028349523125, "lb": 0.45359237}
_VOL = {"ml": 0.001, "l": 1, "gal": 3.785411784, "cup": 0.2365882365}
_TIME = {"s": 1, "min": 60, "h": 3600, "day": 86400, "week": 604800}
_ALIAS = {"millimeter": "mm", "millimeters": "mm", "centimeter": "cm", "centimeters": "cm", "meter": "m",
          "meters": "m", "metre": "m", "metres": "m", "kilometer": "km", "kilometers": "km",
          "kilometre": "km", "kilometres": "km", "inch": "in", "inches": "in", "foot": "ft", "feet": "ft",
          "yard": "yd", "yards": "yd", "mile": "mi", "miles": "mi", "milligram": "mg", "milligrams": "mg",
          "gram": "g", "grams": "g", "kilogram": "kg", "kilograms": "kg", "kgs": "kg", "ounce": "oz",
          "ounces": "oz", "pound": "lb", "pounds": "lb", "lbs": "lb", "milliliter": "ml", "milliliters": "ml",
          "liter": "l", "liters": "l", "litre": "l", "litres": "l", "gallon": "gal", "gallons": "gal",
          "cups": "cup", "second": "s", "seconds": "s", "sec": "s", "minute": "min", "minutes": "min",
          "hour": "h", "hours": "h", "hr": "h", "hrs": "h", "days": "day", "weeks": "week",
          "celsius": "c", "fahrenheit": "f", "kelvin": "k", "°c": "c", "°f": "f", "c": "c", "f": "f", "k": "k"}
_TABLES = (_LEN, _MASS, _VOL, _TIME)


def _unit(u: str) -> str:
    u = u.strip().lower().rstrip(".")
    return _ALIAS.get(u, u)


def _h_convert(t: str):
    m = re.search(rf"(?:convert\s+)?({_NUM})\s*([a-z°]+)\s+(?:to|in|into)\s+([a-z°]+)\b", t)
    if not m:
        return None
    val, a, b = float(m.group(1)), _unit(m.group(2)), _unit(m.group(3))
    if a in "cfk" and b in "cfk" and len(a) == len(b) == 1:
        kelvin = {"c": val + 273.15, "f": (val - 32) * 5 / 9 + 273.15, "k": val}[a]
        res = {"c": kelvin - 273.15, "f": (kelvin - 273.15) * 9 / 5 + 32, "k": kelvin}[b]
        return f"{val:g} °{a.upper()} = {res:.4g} {'K' if b == 'k' else '°' + b.upper()}"
    for table in _TABLES:
        if a in table and b in table:
            res = val * table[a] / table[b]
            return f"{val:g} {a} = {res:.6g} {b}"
    return None


def _h_numbertheory(t: str):
    m = re.search(r"\bis\s+(\d{1,15})\s+(?:a\s+)?prime\b", t)
    if m:
        n = int(m.group(1))
        return f"{n} is {'' if sp.isprime(n) else 'not '}prime."
    m = re.search(r"\bprime factors?(?:ization)?\s+(?:of\s+)?(\d{1,15})\b|\bfactori[sz]e\s+(\d{1,15})\b", t)
    if m:
        n = int(m.group(1) or m.group(2))
        if n < 2:
            return "Prime factorisation needs a whole number of 2 or more."
        f = sp.factorint(n)
        return f"{n} = " + " × ".join(f"{p}^{e}" if e > 1 else str(p) for p, e in sorted(f.items()))
    m = re.search(r"\b(gcd|hcf|lcm)\s*(?:of\s*)?\(?\s*(\d{1,15}(?:\s*(?:,|and)\s*\d{1,15})+)\s*\)?", t)
    if m:
        nums = [int(x) for x in re.findall(r"\d+", m.group(2))]
        f = sp.gcd if m.group(1) in ("gcd", "hcf") else sp.lcm
        out = nums[0]
        for n in nums[1:]:
            out = f(out, n)
        return f"{m.group(1).upper()}({', '.join(map(str, nums))}) = {out}"
    m = re.fullmatch(r"\s*(?:what is\s+)?(\d{1,15})\s*(?:mod|%)\s*(\d{1,15})\s*\??\s*", t)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if b == 0:
            raise MathError("Modulo by zero is undefined.")
        return f"{a} mod {b} = {a % b}"
    return None


def _s(e) -> str:
    return sp.sstr(e).replace("**", "^")


def _symbolic(text: str):
    expr = parse_expression(text)
    return expr


def _h_calculus(t: str):
    m = re.search(r"\b(?:derivative|differentiate|d/dx)\s*(?:of\s*)?(.+)$", t)
    if m:
        e = _symbolic(m.group(1).strip())
        v = sorted(e.free_symbols, key=str) or [sp.Symbol("x")]
        d = sp.diff(e, v[0])
        return f"d/d{v[0]} [{_s(e)}] = {_s(sp.simplify(d))}"
    m = re.search(r"\b(?:integral|integrate|antiderivative)\s*(?:of\s*)?(.+?)(?:\s+from\s+(-?[\d.]+)\s+to\s+(-?[\d.]+))?$", t)
    if m:
        e = _symbolic(re.sub(r"\s*d[xyz]\s*$", "", m.group(1).strip()))
        v = sorted(e.free_symbols, key=str) or [sp.Symbol("x")]
        if m.group(2) is not None:
            val = sp.integrate(e, (v[0], sp.Rational(m.group(2)), sp.Rational(m.group(3))))
            return f"∫ {_s(e)} d{v[0]} from {m.group(2)} to {m.group(3)} = {_fmt_num(sp.simplify(val))}"
        return f"∫ {_s(e)} d{v[0]} = {_s(sp.integrate(e, v[0]))} + C"
    m = re.search(r"\blimit\s+of\s+(.+?)\s+as\s+([a-z])\s*(?:->|→|approaches|tends to|to)\s*(-?[\d.]+|oo|infinity)", t)
    if m:
        e = _symbolic(m.group(1))
        to = sp.oo if m.group(3) in ("oo", "infinity") else sp.Rational(m.group(3))
        return f"limit = {sp.sstr(sp.limit(e, sp.Symbol(m.group(2)), to))}"
    return None


def _h_solve(t: str):
    m = re.search(r"\bsolve\s*(?:for\s+[a-z]\s*)?:?\s*(.+)$", t)
    body = m.group(1) if m else (t if "=" in t and re.search(r"[a-z]", t) else None)
    if not body or "=" not in body or body.count("=") > 1:
        return None
    left, right = body.split("=")
    eq = parse_expression(left) - parse_expression(right)
    syms = sorted(eq.free_symbols, key=str)
    if not syms:
        raise MathError("There's no unknown to solve for.")
    if len(syms) > 1:
        raise MathError("I can solve one unknown at a time; please give a single-variable equation.")
    sol = sp.solve(eq, syms[0])
    if not sol:
        return f"No solution found for {syms[0]}."
    return "Solutions: " + ", ".join(f"{syms[0]} = {_fmt_num(s)}" for s in sol)


_BOOL_TOK = re.compile(r"\s*(<->|->|&&|\|\||[A-Za-z_][A-Za-z_0-9]*|[()&|~!^])")


def _h_truth(t: str):
    m = re.search(r"\btruth table\s*(?:for|of)?\s*(.+)$", t)
    if not m:
        return None
    src, toks, pos = m.group(1).strip(), [], 0
    while pos < len(src):
        mm = _BOOL_TOK.match(src, pos)
        if not mm:
            raise MathError("I couldn't read that logic expression. Use and, or, not, xor, ->, parentheses.")
        toks.append(mm.group(1))
        pos = mm.end()
    ops = {"and": "&", "&&": "&", "or": "|", "||": "|", "not": "~", "!": "~", "xor": "^", "implies": "->",
           "iff": "<->"}
    toks = [ops.get(x.lower(), x) for x in toks]
    names = sorted({x for x in toks if re.fullmatch(r"[A-Za-z_]\w*", x) and x.lower() not in ("true", "false")})
    if not names or len(names) > MAX_TRUTH_VARS:
        raise MathError(f"I can make truth tables for 1 to {MAX_TRUTH_VARS} variables.")
    pos_ = [0]

    def peek():
        return toks[pos_[0]] if pos_[0] < len(toks) else None

    def nxt():
        v = peek()
        if v is None:
            raise MathError("That logic expression looks incomplete.")
        pos_[0] += 1
        return v

    def p_iff(env):
        v = p_imp(env)
        while peek() == "<->":
            nxt(); v = (v == p_imp(env))
        return v

    def p_imp(env):
        v = p_or(env)
        if peek() == "->":
            nxt(); r = p_imp(env); v = (not v) or r
        return v

    def p_or(env):
        v = p_xor(env)
        while peek() == "|":
            nxt(); r = p_xor(env); v = v or r
        return v

    def p_xor(env):
        v = p_and(env)
        while peek() == "^":
            nxt(); r = p_and(env); v = v != r
        return v

    def p_and(env):
        v = p_not(env)
        while peek() == "&":
            nxt(); r = p_not(env); v = v and r
        return v

    def p_not(env):
        if peek() == "~":
            nxt(); return not p_not(env)
        return p_atom(env)

    def p_atom(env):
        tok = nxt()
        if tok == "(":
            v = p_iff(env)
            if nxt() != ")":
                raise MathError("Unbalanced parentheses.")
            return v
        if tok.lower() in ("true", "false"):
            return tok.lower() == "true"
        if tok in env:
            return env[tok]
        raise MathError(f"Unexpected {tok!r} in the logic expression.")

    rows = []
    for vals in itertools.product([True, False], repeat=len(names)):
        env = dict(zip(names, vals))
        pos_[0] = 0
        res = p_iff(env)
        if pos_[0] != len(toks):
            raise MathError("I couldn't read the whole logic expression.")
        rows.append(vals + (res,))
    head = " | ".join(names + ["result"])
    body = "\n".join(" | ".join("T" if x else "F" for x in r) for r in rows)
    kind = "tautology" if all(r[-1] for r in rows) else "contradiction" if not any(r[-1] for r in rows) else "contingent"
    return f"{head}\n{body}\n({kind})"


def _h_percent(t: str):
    m = re.fullmatch(rf"\s*(?:what is\s+)?({_NUM})\s*%\s*of\s*({_NUM})\s*\??\s*", t)
    if m:
        v = sp.Rational(m.group(1)) * sp.Rational(m.group(2)) / 100
        return f"{m.group(1)}% of {m.group(2)} = {_fmt_num(v)}"
    return None


_LEAD = re.compile(r"^\s*(?:jarvis[, ]+)?(?:what(?:'s| is)|calculate|compute|evaluate|find|simplify|eval)\s+", re.I)


def _h_expression(t: str):
    body = _LEAD.sub("", t).strip().rstrip("?.= ").strip()
    if not body or not re.search(r"\d|[()]", body):
        return None
    if re.search(r"[a-z]{2,}", re.sub(r"\b(?:sqrt|sin|cos|tan|asin|acos|atan|exp|abs|ln|log10|log2|log|"
                                      r"factorial|gcd|lcm|pi|floor|ceil|root)\b", "", body)):
        return None  # plain words: not an arithmetic request
    if not re.search(r"[-+*/^%!()]|\d\s*[a-z]|\b(?:sqrt|sin|cos|tan|log|ln|exp|abs|factorial)\b", body) and \
            not re.search(r"\d", body):
        return None
    if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", body):
        return None  # a bare number is not a question
    v = parse_expression(body)
    if v.free_symbols:
        return "Simplified: " + sp.sstr(sp.simplify(v)).replace("**", "^")
    return f"{_fmt_num(sp.simplify(v))}"


_HANDLERS = (_h_matrix, _h_truth, _h_calculus, _h_stats, _h_numbertheory, _h_convert,
             _h_percent, _h_solve, _h_expression)


def solve_text(text: str) -> str | None:
    if not text or len(text) > MAX_INPUT_CHARS:
        return None
    t = text.strip().lower()
    try:
        for handler in _HANDLERS:
            out = handler(t)
            if out is not None:
                return out
    except MathError as exc:
        return str(exc)
    except (sp.SympifyError, ZeroDivisionError, OverflowError, ValueError, RecursionError, TypeError):
        return "I couldn't work that out. Please check the expression and try again."
    return None
