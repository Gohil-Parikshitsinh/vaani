"""Spoken maths -> safe arithmetic. Handles "1+2+5", "5 plus 3", "twenty one times two",
"100 divided by 4", "add 1 2 5 8 9". Never uses eval(): the expression is parsed with ast and only
numbers and + - * / % ** are allowed."""
import ast
import operator
import re

UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * (i + 2) for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split())}
SCALES = {"thousand": 1_000, "lakh": 100_000, "lakhs": 100_000, "million": 1_000_000,
          "crore": 10_000_000, "crores": 10_000_000}

_PHRASES = [
    (r"\bto the power of\b|\braised to\b|\bpower\b|\^", " ** "),
    (r"\bmultiplied by\b|\bmultiply by\b|\btimes\b|\binto\b|×|गुणा|ગુણા", " * "),
    (r"(?<=\d)\s*x\s*(?=\d)", " * "),
    (r"\bdivided by\b|\bdivide by\b|\bover\b|÷|भाग|ભાગ", " / "),
    (r"\bplus\b|प्लस|પ્લસ", " + "),
    (r"\bminus\b|\bsubtract\b|\bless\b|माइनस|માઇનસ", " - "),
    (r"\bmodulo\b|\bmod\b", " % "),
]
_OPS = {"+", "-", "*", "/", "**", "%"}
_NUM = re.compile(r"\d+(?:\.\d+)?")

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UN = {ast.USub: operator.neg, ast.UAdd: operator.pos}


def _kind(w):
    if w in UNITS:
        return "U"
    if w in TENS:
        return "T"
    if w == "hundred":
        return "H"
    if w in SCALES:
        return "S"
    return None


def _merge_number_words(tokens):
    """['twenty','one','plus','three'] -> ['21','plus','3']  ('five six' stays two numbers)."""
    out, i, n = [], 0, len(tokens)
    while i < n:
        if _kind(tokens[i]) is None:
            out.append(tokens[i])
            i += 1
            continue
        total = cur = 0
        last, j = None, i
        while j < n:
            w, k = tokens[j], _kind(tokens[j])
            if k is None:  # "one hundred and five"
                if w == "and" and last in ("H", "S") and j + 1 < n and _kind(tokens[j + 1]) in ("U", "T"):
                    j += 1
                    continue
                break
            if (k == "U" and last == "U") or (k == "T" and last in ("U", "T")):
                break  # start of a new number
            if k in ("U", "T"):
                cur += UNITS.get(w, 0) + TENS.get(w, 0)
            elif k == "H":
                cur = max(cur, 1) * 100
            else:
                total += max(cur, 1) * SCALES[w]
                cur = 0
            last = k
            j += 1
        out.append(str(total + cur))
        i = j
    return out


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UN:
        return _UN[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 64:
            raise ValueError("exponent too large")
        return _BIN[type(node.op)](left, right)
    raise ValueError("not arithmetic")


def _fmt(v):
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return f"{v:.10g}" if isinstance(v, float) else str(v)


_SAY = {"+": "plus", "-": "minus", "*": "times", "/": "divided by", "**": "to the power of",
        "%": "mod", "=": "equals"}


def try_calculate(text):
    """Return (display, spoken) such as ('1 + 2 = 3', '1 plus 2 equals 3'), or None if not maths."""
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.lower())  # 1,000 -> 1000
    for pat, rep in _PHRASES:
        s = re.sub(pat, rep, s)
    tokens = _merge_number_words(re.findall(r"\*\*|\d+(?:\.\d+)?|[a-z]+|[+\-*/%()]", s))
    nums = [t for t in tokens if _NUM.fullmatch(t)]
    if len(nums) < 2:
        return None
    words = {t for t in tokens if t.isalpha()}
    expr_tokens = [t for t in tokens if t in _OPS or t in "()" or _NUM.fullmatch(t)]
    if not any(t in _OPS for t in expr_tokens):  # "add 1 2 5 8 9", "multiply 3 4"
        if words & {"add", "sum", "total", "addition"}:
            expr_tokens = [x for n in nums for x in (n, "+")][:-1]
        elif "multiply" in words:
            expr_tokens = [x for n in nums for x in (n, "*")][:-1]
        else:
            return None
    expr = " ".join(expr_tokens)
    try:
        result = _fmt(_eval(ast.parse(expr, mode="eval")))
    except ZeroDivisionError:
        result = "undefined"
    except (SyntaxError, ValueError, OverflowError):
        return None
    display = f"{expr} = {result}"
    spoken = " ".join(_SAY.get(t, t) for t in display.split())
    return display, spoken
