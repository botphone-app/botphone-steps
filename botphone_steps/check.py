"""Static gate for generated (self-serve) steps.py.

A steps.py passes only if every node of its syntax tree is on an allowlist. What the allowlist permits is exactly the
shape the converter writes, plus a little room for hand edits:

- top level: a docstring, one `from botphone_task import <helpers>` line, constant assignments, and one `def run(ctx):`;
- inside run: assignments to plain names, expression calls, `if`, `for _ in range(<= 50)`, `raise Stuck(...)`,
  `return`, `pass`, `break`, `continue`; no while, try, with, lambda, class, comprehension, f-string, global, import;
- calls only to: the botphone_task helpers, ctx.phone.<driver call> (DRIVER_CALLS), ctx.<check|warn|count>, and a
  few pure builtins (SAFE_BUILTINS);
- attributes only from a small allowlist (ctx.phone, ctx.S, ctx.inputs, node fields); no name or attribute starting
  with "_" (no dunder escapes); no eval, exec, open, getattr, ...;
- no delete or uninstall anywhere (the driver has no such call; the words are refused too), no typing into a field
  whose id looks like a password, PIN or code field, keys only from BOT_KEYS, app starts only within the task's package;
- limits: file size, node count, string length, loop bounds, and the run-wide time backstop (limits.max_runtime_min,
  1 min-4 h; default 1 h). There is no action cap; the static count of driver calls
  is still reported (actions_bound) for the plan.

The sandbox (child.py) runs the same check again before it executes anything, and the host re-checks a
published version on every run (fail closed).
"""
from __future__ import annotations

import ast
import re

from . import policy as POLICY

MAX_BYTES = 64 * 1024
MAX_NODES = 20000
MAX_STR = 300
MAX_RANGE = 1000
INPUT_NAME = re.compile(r"[a-z][a-z0-9_]{0,30}")
RESERVED_INPUTS = {"max_items", "since", "child", "dry_run", "mode"}

MAX_SWIPES_BOUND = 30  # next_item's scroll budget (steplist.MAX_SWIPES)
MAX_RUNTIME_MIN_CAP = 240   # the run-wide backstop: at most 4 h
RUNTIME_DEFAULT_MIN = 60    # 1 h unless the owner sets another at publish
PUBLISH_RUNTIME_MIN = (5, 240)  # what the owner may choose
HELPERS = {"Stuck", "wait_focus", "start_app", "tap_id", "tap_text", "tap_desc", "tap_xy", "type_input", "login_fill", "press",
           "go_back", "scroll", "snapshot", "pull_new", "tap_input", "on_screen", "pause", "item_count", "read_number",
           "require", "scroll_to", "dismiss", "next_item", "tap_row", "next_match", "tap_match", "read_text", "time_of", "judge",
           "ask_bot", "date_of", "next_day", "next_page", "wait_any", "script"}
MAX_SCRIPT_STEPS = 5           # script steps in one list
MAX_SCRIPT_BYTES = 64 * 1024   # one script (the same as try_script)
SCRIPT_TIMEOUT_MAX = 1800      # one script step's own time limit, s (the run's limit still bounds it)
NO_SCRIPT_IMPORTS = ("socket", "subprocess", "ctypes", "multiprocessing", "urllib", "http", "ssl", "ftplib", "smtplib")


SCRIPT_CONTROL = r"[\x00-\x08\x0b-\x1f\x7f]"  # after normalize_script: \n and \t only


def normalize_script(src: str) -> str:
    """Windows line ends become \n, so a script reads the same everywhere it is stored."""
    return src.replace("\r\n", "\n") if isinstance(src, str) else src


def script_problems(src) -> list:
    """A bot's script (try_script or a script step): clear errors before anything runs. Not a security boundary: the
    container is. The same rules for both."""
    import sys as _sys
    probs = []
    if not isinstance(src, str) or not src.strip():
        return ["the script is empty"]
    src = normalize_script(src)
    if len(src.encode()) > MAX_SCRIPT_BYTES:
        return ["the script is larger than 64 KB"]
    bad = re.search(SCRIPT_CONTROL, src)
    if bad:  # the one rule for draft, check, publish and try_script (newlines and tabs are fine)
        return ["line %d: control character %r (only newlines and tabs)" % (src.count("\n", 0, bad.start()) + 1,
                                                                            bad.group())]
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return ["syntax error on line %s: %s" % (e.lineno, e.msg)]
    if not any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body):
        probs.append("define run(bp, inputs) at the top level")
    std = set(getattr(_sys, "stdlib_module_names", ())) or {"re", "json", "datetime", "math", "time", "collections"}
    for n in ast.walk(tree):
        mods = []
        if isinstance(n, ast.Import):
            mods = [a.name.split(".")[0] for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            mods = [(n.module or "").split(".")[0]]
        for m in mods:
            if m != "botphone" and m not in std:
                probs.append("line %d: import %s: only the standard library and botphone (no pip packages)" % (n.lineno, m))
            if m in NO_SCRIPT_IMPORTS:
                probs.append("line %d: import %s: a script has no network or processes; use bp" % (n.lineno, m))
    return probs


DRIVER_CALLS = {"nodes", "focus", "tap", "swipe", "back", "key", "start", "files", "sleep"}
CTX_CALLS = {"check", "warn", "count", "step", "keep", "kept",  # step/keep/kept: resume from a step
             "side_effect", "input_is", "expect_text"}  # draft checks skip side effects; if_input; expect_text_input
CTX_ATTRS = {"phone", "S", "inputs"}
NODE_ATTRS = {"resource_id", "text", "desc", "center", "bounds", "clickable"}
SAFE_BUILTINS = {"len", "range", "min", "max", "int", "str", "abs", "bool", "sorted", "enumerate", "any", "all",
                 "list", "dict", "tuple", "set", "zip"}
FORBIDDEN_NAMES = {"eval", "exec", "compile", "open", "__import__", "getattr", "setattr", "delattr", "globals",
                   "locals", "vars", "type", "super", "object", "input", "breakpoint", "help", "dir", "id", "exit",
                   "quit", "memoryview", "bytearray", "bytes", "classmethod", "staticmethod", "property", "print",
                   "format", "hasattr", "isinstance", "issubclass", "iter", "next", "callable", "frozenset", "ctx_",
                   "os", "sys", "subprocess", "socket", "importlib", "builtins"}
DESTRUCTIVE = re.compile(r"(?i)\b(delete|remove|uninstall|unlink|rmtree|wipe|factory|reset|pm\s+clear|rm\s+-)")
# Commit-class buttons: a bot's answer to an ask_bot step may not tap one unless the step
# names exactly that button (allow {commit: ...}). English and Chinese for now. Text and
# descriptions count when short (a post's body that mentions "send" is not a button); ids only in button-like forms.
COMMIT_EN, _COMMIT_ZH_SRC = POLICY.commit_vocabulary()
COMMIT_TEXT = re.compile(r"(?i)(?<![a-z])(%s)(?![a-z])" % COMMIT_EN)
COMMIT_ZH = re.compile(_COMMIT_ZH_SRC)
COMMIT_ID = re.compile(r"(?i)(^|[_/.:-])((btn|button|iv|ib|fab)_?)?(%s)(_?(btn|button|icon|fab))?$|"
                       r"(^|[_/.:-])(btn|button|fab)_?(%s)" % (COMMIT_EN.replace(" ", "_"), COMMIT_EN.replace(" ", "_")))


def commit_like(rid: str = "", text: str = "", desc: str = "") -> bool:
    """Is this element a Send / Post / Pay / Delete-like button? (refuse when it is)."""
    for t in (text or "", desc or ""):
        t = " ".join(t.split())
        if t and len(t) <= 40 and (COMMIT_TEXT.search(t) or COMMIT_ZH.search(t)):
            return True
    r = (rid or "").split(":id/")[-1]
    return bool(r and COMMIT_ID.search(r))


# Input names a script never gets and a script-step list may not declare (bots never type passwords).
# Whole words for the short ones (pin, otp, pass, pwd: "shopping", "footprint", "passenger" are fine); anywhere for
# the long ones (password, passcode, secret, token, cvv, cvc).
SECRET_INPUT = re.compile(r"(?i)(password|passwd|passcode|secret|token|cvv|cvc|security_code|verification_code|"
                          r"(^|_)(pin|otp|pass|pwd)(\d*)(_|$))")


def secret_input(name: str) -> bool:
    return bool(SECRET_INPUT.search(name or ""))


def secret_input_why(name: str) -> str:
    return ("input %s: the name looks like a password, PIN, one-time code or token; bots never type those and "
            "scripts never get them. If it is not one, pick another name (e.g. %s_text)" % (name, name.split("_")[0]))


PASSWORDISH = re.compile(r"(?i)(pass(word|wd|code)?|pwd|\bpin\b|pin_|_pin|otp|cvv|cvc|secret|security_code|verif)")
# keys a bot may send (botapi.BOT_KEYS), minus HOME (a saved task stays in its app)
BOT_KEYS = {"KEYCODE_BACK", "KEYCODE_APP_SWITCH", "KEYCODE_MENU", "KEYCODE_ENTER", "KEYCODE_TAB", "KEYCODE_SPACE",
            "KEYCODE_DEL", "KEYCODE_FORWARD_DEL", "KEYCODE_ESCAPE", "KEYCODE_SEARCH", "KEYCODE_DPAD_UP",
            "KEYCODE_DPAD_DOWN", "KEYCODE_DPAD_LEFT", "KEYCODE_DPAD_RIGHT", "KEYCODE_DPAD_CENTER", "KEYCODE_MOVE_HOME",
            "KEYCODE_MOVE_END", "KEYCODE_PAGE_UP", "KEYCODE_PAGE_DOWN"}
ACTION_CALLS = {"tap", "swipe", "back", "key", "start"}  # driver calls that act on the phone (counted)
HELPER_ACTIONS = {"start_app": 8, "tap_id": 1, "tap_text": 1, "tap_desc": 1, "tap_xy": 1, "type_input": 1, "login_fill": 1, "press": 1,
                  "go_back": 1, "scroll": 1, "pull_new": 0, "tap_input": 3, "dismiss": 2, "tap_row": 1, "tap_match": 1,
                  "next_day": 1, "next_page": 1}
# pull_new acts on nothing (pulls are capped by max_items and the file limits, not counted as actions); next_item's
# swipes are a budget for its whole loop (its 4th argument), counted once per run of that loop in _bound

ALLOWED_NODES = (
    ast.Module, ast.Expr, ast.Constant, ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Assign, ast.AugAssign,
    ast.Name, ast.Load, ast.Store, ast.Attribute, ast.Call, ast.keyword, ast.If, ast.For, ast.Compare, ast.Eq,
    ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot, ast.BoolOp, ast.And, ast.Or,
    ast.UnaryOp, ast.Not, ast.USub, ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Subscript, ast.List, ast.Tuple,
    ast.Dict, ast.Raise, ast.Pass, ast.Break, ast.Continue, ast.ImportFrom, ast.alias,
)


def reserved_why(k: str) -> str:
    """The error for an input named like one the run itself uses."""
    return ("input %s: %s is a reserved name (the run itself uses it); pick another, e.g. %s_date or from_date. "
            "Reserved names: %s" % (k, k, k, ", ".join(sorted(RESERVED_INPUTS))))



def _sec_ok(v) -> bool:
    """sec=[S["sel"][name], the row's id or None, its text or None] (a step's `in`, as compile_list writes it)."""
    return isinstance(v, ast.List) and len(v.elts) == 3 and _is_sel(v.elts[0])


def _is_sel(v) -> bool:
    """S["sel"]["name"]: a section or for_each spec in screens.json."""
    return isinstance(v, ast.Subscript) and isinstance(v.value, ast.Subscript) and \
        isinstance(v.value.value, ast.Name) and v.value.value.id == "S" and \
        isinstance(v.value.slice, ast.Constant) and v.value.slice.value == "sel" and isinstance(v.slice, ast.Constant)


class Problem(dict):
    def __init__(self, check: str, msg: str, line: int = 0):
        super().__init__(check=check, msg=msg, line=line)


def _dotted(n) -> str:
    parts = []
    while isinstance(n, ast.Attribute):
        parts.append(n.attr)
        n = n.value
    if isinstance(n, ast.Name):
        parts.append(n.id)
        return ".".join(reversed(parts))
    return ""


def _const_str(n, S):
    """A literal string, or S["a"]["b"] looked up in screens.json; else None."""
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    keys = []
    while isinstance(n, ast.Subscript):
        k = n.slice
        if not (isinstance(k, ast.Constant) and isinstance(k.value, str)):
            return None
        keys.append(k.value)
        n = n.value
    if isinstance(n, ast.Name) and n.id == "S" or _dotted(n) == "ctx.S":
        v = S
        for k in reversed(keys):
            if not isinstance(v, dict) or k not in v:
                return None
            v = v[k]
        return v if isinstance(v, str) else None
    return None


def check_steps(code: str, S: dict, T: dict) -> dict:
    """-> {"ok": bool, "problems": [...], "actions_bound": int, "calls": {name: n}}"""
    probs: list = []
    if not isinstance(code, str):
        return {"ok": False, "problems": [Problem("syntax", "steps.py must be text")], "actions_bound": 0, "calls": {}}
    if len(code.encode("utf-8")) > MAX_BYTES:
        probs.append(Problem("limits", "steps.py is larger than %d KB" % (MAX_BYTES // 1024)))
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", code):
        probs.append(Problem("syntax", "steps.py has control characters"))
    try:
        tree = ast.parse(code, "steps.py")
    except (SyntaxError, ValueError) as e:
        return {"ok": False, "problems": probs + [Problem("syntax", "steps.py does not parse: %s" % e.__class__.__name__,
                                                          getattr(e, "lineno", 0) or 0)],
                "actions_bound": 0, "calls": {}}
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_NODES:
        probs.append(Problem("limits", "steps.py is too long (%d syntax nodes)" % len(nodes)))
    package = (S or {}).get("package") or ((T or {}).get("app") or {}).get("package") or ""
    imported = set()
    calls: dict = {}
    # top level
    runs = 0
    for i, st in enumerate(tree.body):
        ln = getattr(st, "lineno", 0)
        if isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str) and i == 0:
            continue
        if isinstance(st, ast.ImportFrom):
            if st.module != "botphone_task" or st.level != 0:
                probs.append(Problem("imports", "only `from botphone_task import ...` is allowed", ln))
            for a in st.names:
                if a.name not in HELPERS or a.asname:
                    probs.append(Problem("imports", "botphone_task has no helper %s" % a.name[:40], ln))
                imported.add(a.name)
            continue
        if isinstance(st, ast.Assign) and all(isinstance(t, ast.Name) for t in st.targets) and \
                all(isinstance(x, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Load)) for x in ast.walk(st.value)):
            continue
        if isinstance(st, ast.FunctionDef) and st.name == "run":
            runs += 1
            a = st.args
            if [x.arg for x in a.args] != ["ctx"] or a.vararg or a.kwarg or a.kwonlyargs or a.defaults or \
                    a.posonlyargs or st.decorator_list or st.returns:
                probs.append(Problem("structure", "run must be `def run(ctx):`", ln))
            for x in a.args:
                if x.annotation is not None:
                    probs.append(Problem("structure", "no annotations", ln))
            continue
        probs.append(Problem("structure", "top level may only have the docstring, the helper import, constants and "
                                          "def run(ctx)", ln))
    if runs != 1:
        probs.append(Problem("structure", "steps.py must define run(ctx) exactly once"))
    defined = {"ctx", "S"}
    doc = tree.body[0].value if tree.body and isinstance(tree.body[0], ast.Expr) and \
        isinstance(tree.body[0].value, ast.Constant) and isinstance(tree.body[0].value.value, str) else None
    if doc is not None and len(doc.value) > 4000:
        probs.append(Problem("limits", "the docstring is at most 4000 characters"))
    for n in nodes:
        ln = getattr(n, "lineno", 0)
        if not isinstance(n, ALLOWED_NODES):
            probs.append(Problem("syntax_allowlist", "%s is not allowed in saved-task code" % type(n).__name__, ln))
            continue
        if isinstance(n, ast.FunctionDef) and n.name != "run":
            probs.append(Problem("structure", "only run(ctx) may be defined", ln))
        if isinstance(n, ast.Name):
            if n.id.startswith("_") or n.id in FORBIDDEN_NAMES:
                probs.append(Problem("names", "the name %s is not allowed" % n.id[:40], ln))
            if isinstance(n.ctx, ast.Store):
                if n.id in HELPERS or n.id in SAFE_BUILTINS or n.id in ("ctx", "run"):
                    probs.append(Problem("names", "%s may not be reassigned" % n.id, ln))
                defined.add(n.id)
        if isinstance(n, ast.Attribute):
            if n.attr.startswith("_"):
                probs.append(Problem("names", "attributes starting with _ are not allowed", ln))
            elif n.attr not in DRIVER_CALLS | CTX_CALLS | CTX_ATTRS | NODE_ATTRS:
                probs.append(Problem("names", "the attribute .%s is not allowed" % n.attr[:40], ln))
            d = _dotted(n)
            if n.attr in CTX_ATTRS and d and d != "ctx." + n.attr:
                probs.append(Problem("names", ".%s is only allowed as ctx.%s" % (n.attr, n.attr), ln))
            if n.attr in DRIVER_CALLS and d and d != "ctx.phone." + n.attr:
                probs.append(Problem("driver_allowlist", "%s: driver calls are ctx.phone.<call>" % d[:60], ln))
        if isinstance(n, ast.Constant):
            v = n.value
            if isinstance(v, str) and n is not doc:
                if len(v) > MAX_STR:
                    probs.append(Problem("limits", "strings are at most %d characters" % MAX_STR, ln))
                if DESTRUCTIVE.search(v):
                    probs.append(Problem("no_delete", "no delete, uninstall or reset in saved tasks (%r)" % v[:40], ln))
            elif isinstance(v, (bytes, complex)) or v is Ellipsis:
                probs.append(Problem("syntax_allowlist", "only str, int, float, bool and None literals", ln))
            elif isinstance(v, int) and not isinstance(v, bool) and abs(v) > 100000:
                probs.append(Problem("limits", "numbers are at most 100000", ln))
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mult) and not all(
                isinstance(x, ast.Constant) and isinstance(x.value, (int, float)) and abs(x.value) <= 1000
                for x in (n.left, n.right)):
            probs.append(Problem("syntax_allowlist", "multiplication only of two small number literals", ln))
        if isinstance(n, ast.For):
            it = n.iter
            ok = isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "range" and \
                len(it.args) == 1 and isinstance(it.args[0], ast.Constant) and isinstance(it.args[0].value, int) and \
                0 <= it.args[0].value <= MAX_RANGE and not it.keywords and isinstance(n.target, ast.Name)
            if not ok:
                probs.append(Problem("loops", "loops are only `for i in range(N)` with N <= %d" % MAX_RANGE, ln))
            if n.orelse:
                probs.append(Problem("loops", "no for/else", ln))
        if isinstance(n, ast.Raise):
            e = n.exc
            if n.cause is not None or not (isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id == "Stuck"):
                probs.append(Problem("structure", "only `raise Stuck(...)`", ln))
        if isinstance(n, ast.Call):
            f = n.func
            name = f.id if isinstance(f, ast.Name) else _dotted(f)
            calls[name] = calls.get(name, 0) + 1
            if isinstance(f, ast.Name):
                if f.id in HELPERS:
                    if f.id not in imported:
                        probs.append(Problem("imports", "%s is used but not imported from botphone_task" % f.id, ln))
                elif f.id not in SAFE_BUILTINS:
                    probs.append(Problem("call_allowlist", "calling %s is not allowed" % f.id[:40], ln))
            elif isinstance(f, ast.Attribute):
                if name.startswith("ctx.phone.") and name[10:] in DRIVER_CALLS and name.count(".") == 2:
                    pass
                elif name.startswith("ctx.") and name[4:] in CTX_CALLS and name.count(".") == 1:
                    pass
                else:
                    probs.append(Problem("driver_allowlist", "calling %s is not allowed (driver calls: ctx.phone.%s)"
                                         % (name[:60] or "an expression", ", ctx.phone.".join(sorted(DRIVER_CALLS))), ln))
            else:
                probs.append(Problem("call_allowlist", "only named calls", ln))
            if any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None for k in n.keywords):
                probs.append(Problem("call_allowlist", "no *args or **kwargs", ln))
            # content rules
            if name in ("ctx.phone.key", "press"):
                arg = n.args[1] if name == "press" and len(n.args) > 1 else (n.args[0] if name == "ctx.phone.key" and n.args else None)
                k = _const_str(arg, S) if arg is not None else None
                if k not in BOT_KEYS:
                    probs.append(Problem("keys", "keys must be literal names from: %s" % ", ".join(sorted(BOT_KEYS)), ln))
            if name in ("ctx.phone.start", "start_app"):
                arg = n.args[0] if name == "ctx.phone.start" and n.args else (n.args[1] if len(n.args) > 1 else None)
                comp = _const_str(arg, S) if arg is not None else None
                if not comp or not package or not comp.startswith(package + "/"):
                    probs.append(Problem("app_scope", "apps may only be started within the task's package %s"
                                         % (package or "(none)"), ln))
            if name == "tap_input":
                if len(n.args) < 2 or not (isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, str)
                                           and n.args[1].value in ((T or {}).get("inputs") or {})):
                    probs.append(Problem("names", "tap_input(ctx, \"<input>\") names a declared input", ln))
            if name == "scroll_to":
                c = lambda i: n.args[i] if len(n.args) > i else None  # noqa: E731
                ok = len(n.args) == 5 and isinstance(c(3), ast.Constant) and isinstance(c(3).value, int) and \
                    not isinstance(c(3).value, bool) and 1 <= c(3).value <= 30 and \
                    isinstance(c(4), ast.Constant) and c(4).value in ("down", "up") and \
                    all((k.arg == "contains" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, bool))
                        or (k.arg == "sec" and _sec_ok(k.value)) for k in n.keywords) and not (isinstance(c(1), ast.Constant) and c(1).value is None and
                                                      isinstance(c(2), ast.Constant) and c(2).value is None)
                if not ok:
                    probs.append(Problem("limits", "scroll_to(ctx, id or None, text or None, max_swipes 1-30, "
                                                   "\"down\"|\"up\", contains=False)", ln))
            if name == "next_item":
                v = n.args[3] if len(n.args) == 4 else None
                if not (isinstance(v, ast.Constant) and isinstance(v.value, int) and not isinstance(v.value, bool) and
                        0 <= v.value <= MAX_SWIPES_BOUND) or any(k.arg not in ("date", "peek", "rows") for k in n.keywords) or \
                        any(k.arg == "rows" and not _is_sel(k.value) for k in n.keywords) or \
                        any(k.arg == "peek" and not (isinstance(k.value, ast.Constant) and k.value.value is True)
                            for k in n.keywords):
                    probs.append(Problem("limits", "next_item(ctx, id, done, swipes 0-%d, date=[...])" % MAX_SWIPES_BOUND,
                                         ln))
            if name == "judge" and not (len(n.args) == 2 and not n.keywords and isinstance(n.args[1], ast.Constant)
                                        and isinstance(n.args[1].value, str)
                                        and n.args[1].value in (S.get("judge") or {})):
                probs.append(Problem("structure", "judge(ctx, \"jN\") names a question in screens.json judge", ln))
            if name == "ask_bot" and not (len(n.args) == 2 and all(isinstance(k.value, ast.Name) and k.arg == k.value.id
                                                                   for k in n.keywords)
                                          and isinstance(n.args[1], ast.Constant)
                                          and isinstance(n.args[1].value, str)
                                          and n.args[1].value in (S.get("ask_bot") or {})):
                probs.append(Problem("structure", "ask_bot(ctx, \"aN\") names a step in screens.json ask_bot", ln))
            if name == "script" and not (len(n.args) == 2 and isinstance(n.args[1], ast.Constant)
                                         and isinstance(n.args[1].value, str)
                                         and n.args[1].value in (S.get("scripts") or {})
                                         and all(k.arg and isinstance(k.value, ast.Name) for k in n.keywords)):
                probs.append(Problem("structure", "script(ctx, \"pN\", name=value, ...) names a script in screens.json "
                                                  "scripts and passes loop values by name", ln))
            if name == "tap_id" and any(k.arg == "sec" and not _sec_ok(k.value) for k in n.keywords):
                probs.append(Problem("structure", "sec=[S[\"sel\"][name], row id or None, row text or None]", ln))
            if name == "next_day" and not (len(n.args) == 5 and _is_sel(n.args[2]) and
                                           all(k.arg == "peek" and isinstance(k.value, ast.Constant) and
                                               k.value.value is True for k in n.keywords)):
                probs.append(Problem("structure", "next_day(ctx, id, S[\"sel\"][name], done, [format, None, since, "
                                                  "loop], peek=True)", ln))
            if name == "wait_any" and not (len(n.args) == 3 and _is_sel(n.args[1]) and isinstance(n.args[2], ast.Constant)
                                           and isinstance(n.args[2].value, int) and 1 <= n.args[2].value <= 60
                                           and not n.keywords):
                probs.append(Problem("structure", "wait_any(ctx, S[\"sel\"][name], timeout 1-60)", ln))
            if name == "next_page" and not (len(n.args) == 4 and _is_sel(n.args[2]) and not n.keywords):
                probs.append(Problem("structure", "next_page(ctx, id, S[\"sel\"][name], done)", ln))
            if name in ("next_match", "tap_match") and not (len(n.args) in (4, 5) and _is_sel(n.args[1]) and
                                                            not n.keywords):
                probs.append(Problem("structure", "%s(ctx, S[\"sel\"][name], done, ...)" % name, ln))
            if name == "require":
                if len(n.args) != 3 or not (isinstance(n.args[2], ast.Constant) and isinstance(n.args[2].value, str)):
                    probs.append(Problem("structure", "require(ctx, condition, \"what\")", ln))
            if name == "start_app" and any(k.arg == "fresh" and not (isinstance(k.value, ast.Constant) and
                                                                     isinstance(k.value.value, bool)) for k in n.keywords):
                probs.append(Problem("structure", "start_app fresh is True or False", ln))
            if name == "pause":
                if len(n.args) != 2 or not (isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, (int, float))
                                            and not isinstance(n.args[1].value, bool) and 0 < n.args[1].value <= 30):
                    probs.append(Problem("limits", "pause(ctx, seconds) with 0 < seconds <= 30", ln))
            if name == "login_fill":
                if len(n.args) != 2 or n.keywords or not (isinstance(n.args[1], ast.Constant) and
                                                           isinstance(n.args[1].value, str) and
                                                           re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", n.args[1].value)):
                    probs.append(Problem("passwords", "login_fill(ctx, \"<label>\") fills a saved login by label", ln))
            if name == "type_input":
                if len(n.args) < 2 or not (isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, str)
                                           and INPUT_NAME.fullmatch(n.args[1].value)):
                    probs.append(Problem("passwords", "type_input(ctx, \"<input>\", field) types a run input by name", ln))
                elif n.args[1].value not in ((T or {}).get("inputs") or {}):
                    probs.append(Problem("passwords", "type_input uses %s, which shortcut.json does not declare" % n.args[1].value, ln))
                fld = None
                if len(n.args) > 2:
                    fld = _const_str(n.args[2], S)
                for k in n.keywords:
                    if k.arg == "field":
                        fld = _const_str(k.value, S)
                if not fld:
                    probs.append(Problem("passwords", "type_input must name the field it types into", ln))
                elif PASSWORDISH.search(fld):
                    probs.append(Problem("passwords", "no typing into password, PIN or code fields (%s)" % fld[:40], ln))
            if name in ("snapshot", "pull_new"):
                d = _const_str(n.args[1], S) if len(n.args) > 1 else None
                allowed = [x for x in ((S or {}).get("files") or {}).values() if isinstance(x, str)]
                if d not in allowed:
                    probs.append(Problem("files", "files may only be read from the folders in screens.json files", ln))
    if isinstance(T, dict) and (T.get("generated") or {}).get("from_steps"):
        have = {x.get("step") for x in (T.get("intents") or []) if isinstance(x, dict)}
        for n in nodes:
            if isinstance(n, ast.Call) and _dotted(n.func) == "ctx.step":
                v = n.args[0].value if n.args and isinstance(n.args[0], ast.Constant) else None
                if not isinstance(v, int) or v not in have:
                    probs.append(Problem("intent", "step %s has no intent" % v, getattr(n, "lineno", 0)))
    # a fixed start and a success check (self-serve rule): run begins with start_app, ends with wait_focus / require
    for st in tree.body:
        if isinstance(st, ast.FunctionDef) and st.name == "run":
            # the first statement that acts is start_app; plain assignments (S = ctx.S, x = ctx.kept(...)) may come
            # first. Generated code wraps each top-level step in `if ctx.step(N):`; step 0 must be the fixed start.
            first = None
            for x in st.body:
                if isinstance(x, ast.Assign) and (_dotted(x.value) == "ctx.S" or (
                        isinstance(x.value, ast.Call) and _dotted(x.value.func) == "ctx.kept")):
                    continue
                if isinstance(x, ast.If):
                    t = x.test
                    if isinstance(t, ast.Call) and _dotted(t.func) == "ctx.step" and t.args and \
                            isinstance(t.args[0], ast.Constant) and t.args[0].value == 0 and x.body and \
                            isinstance(x.body[0], ast.Expr) and isinstance(x.body[0].value, ast.Call):
                        first = x.body[0].value
                elif isinstance(x, ast.Expr) and isinstance(x.value, ast.Call):
                    first = x.value
                break
            if not (isinstance(first, ast.Call) and isinstance(first.func, ast.Name) and first.func.id == "start_app"):
                probs.append(Problem("start", "run must start with start_app(...): the fixed starting point",
                                     getattr(st, "lineno", 0)))
            last = st.body[-1] if st.body else None
            if not (isinstance(last, ast.Expr) and isinstance(last.value, ast.Call) and
                    isinstance(last.value.func, ast.Name) and last.value.func.id in ("wait_focus", "require")):
                probs.append(Problem("success", "run must end with its success check (wait_focus on the end screen, "
                                                "or require(...))", getattr(last, "lineno", 0) if last else 0))
    # names used must be defined somewhere (helpers, builtins, assigned names, ctx/S)
    for n in nodes:
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in defined | HELPERS | SAFE_BUILTINS:
            probs.append(Problem("names", "unknown name %s" % n.id[:40], getattr(n, "lineno", 0)))
    # static bound of phone actions: call sites x enclosing loop bounds
    bound = _bound(tree, bool((S or {}).get("dismiss")))
    lim = ((T or {}).get("limits") or {})
    rt = lim.get("max_runtime_min", MAX_RUNTIME_MIN_CAP)
    if not isinstance(rt, int) or not 1 <= rt <= MAX_RUNTIME_MIN_CAP:
        probs.append(Problem("limits", "limits.max_runtime_min must be 1-%d" % MAX_RUNTIME_MIN_CAP))
    # dedupe, stable order
    seen, out = set(), []
    for p in probs:
        k = (p["check"], p["msg"], p["line"])
        if k not in seen:
            seen.add(k)
            out.append(p)
    return {"ok": not out, "problems": out, "actions_bound": bound, "calls": dict(sorted(calls.items()))}


def _bound(tree, dismiss: bool = False) -> int:
    def walk(node, mult, inner=1):
        total = 0
        for ch in ast.iter_child_nodes(node):
            m, inn = mult, inner
            if isinstance(ch, ast.For):
                try:
                    inn = max(1, int(ch.iter.args[0].value))
                except Exception:  # noqa: BLE001 - a bad loop is already a problem
                    inn = MAX_RANGE
                m = mult * inn
            if isinstance(ch, ast.Call):
                name = ch.func.id if isinstance(ch.func, ast.Name) else _dotted(ch.func)
                if name.startswith("ctx.phone.") and name[10:] in ACTION_CALLS:
                    total += mult
                elif name == "scroll_to":
                    try:
                        total += mult * (int(ch.args[3].value) + 1)
                    except Exception:  # noqa: BLE001 - a bad call is already a problem
                        total += mult * 31
                elif name == "wait_focus" and dismiss:
                    total += mult * 3
                elif name == "next_item" and any(k.arg == "peek" for k in ch.keywords):
                    pass  # the look after a loop shares that loop's swipe budget (done[0]): counted once already
                elif name == "next_item":
                    try:
                        total += (mult // max(1, inner)) * max(0, int(ch.args[3].value))
                    except Exception:  # noqa: BLE001 - a bad call is refused below
                        total += mult * MAX_SWIPES_BOUND
                elif name == "start_app":
                    total += mult * (HELPER_ACTIONS[name] + 1 + (3 if dismiss else 0))
                elif name in HELPER_ACTIONS:
                    total += mult * HELPER_ACTIONS[name]
            total += walk(ch, m, inn)
        return total
    return walk(tree, 1)


TASK_KEYS = {"name", "version", "title", "engine", "generated", "app", "phone", "grants_hint", "inputs", "outputs",
             "questions", "steps", "limits", "expected", "notify", "checkpoints", "intents", "time_zone", "intent",
             "ask_bot"}


def ask_spec_ok(v) -> bool:
    """One screens.json ask_bot entry, as steplist compiles it (the parent trusts only what passes this)."""
    from . import steplist as SL
    if not isinstance(v, dict) or set(v) - {"kind", "question", "answers", "default", "check", "context", "allow",
                                            "wait_min", "max_per_run", "intent", "cases", "exact_from_screen"}:
        return False
    if v.get("exact_from_screen") is not None:  # the answer is a label on the screen: no answers, default or cases
        if v["exact_from_screen"] is not True or v.get("kind") != "choose" or \
                any(v.get(k) is not None for k in ("answers", "default", "cases")):
            return False
        v = dict(v, answers=["label", "other"])  # the rest of the checks as for a choose
    if v.get("cases") is not None and not (isinstance(v["cases"], list) and v.get("answers") and
                                           all(c in v["answers"] for c in v["cases"])):
        return False
    k = v.get("kind")
    if k not in SL.ASK_KINDS or not isinstance(v.get("question"), str) or not SL.QUESTION_RE.match(v["question"]):
        return False
    ans = v.get("answers")
    if k == "choose" and not (isinstance(ans, list) and 2 <= len(ans) <= SL.MAX_ANSWERS and len(set(ans)) == len(ans)
                              and all(isinstance(a, str) and SL.ANSWER_RE.match(a) for a in ans)):
        return False
    if k == "verify" and ans != SL.ASK_VERIFY_ANSWERS:
        return False
    if k == "act" and ans is not None:
        return False
    if v.get("default") is not None and (k != "choose" or v["default"] not in ans):
        return False
    al = v.get("allow")
    if k == "act":
        if not isinstance(al, list) or not al or not all(
                (isinstance(e, str) and e in SL.ASK_ALLOW) or (isinstance(e, dict) and set(e) == {"commit"} and
                                                             isinstance(e["commit"], dict) and len(e["commit"]) == 1)
                for e in al):
            return False
        if not isinstance(v.get("check"), dict):
            return False
    elif al:
        return False
    for f, lo, hi in (("wait_min", 1, SL.ASK_WAIT_MAX_MIN), ("max_per_run", 1, SL.ASK_PER_STEP_MAX)):
        x = v.get(f)
        if x is not None and (not isinstance(x, int) or isinstance(x, bool) or not lo <= x <= hi):
            return False
    if v.get("intent") is not None and (not isinstance(v["intent"], str) or len(v["intent"]) > 120):
        return False
    return True


def check_task_json(T: dict, S: dict, name: str) -> list:
    """The data files of a self-serve task: shape and scope (no wider than what the step list uses)."""
    probs = []
    if not isinstance(T, dict) or not isinstance(S, dict):
        return [Problem("files", "shortcut.json and screens.json must be objects")]
    if T.get("name") != name:
        probs.append(Problem("files", "shortcut.json name must be %s" % name))
    if T.get("engine") != "selfserve":
        probs.append(Problem("files", "shortcut.json engine must be selfserve"))
    extra = set(T) - TASK_KEYS
    if extra:
        probs.append(Problem("files", "shortcut.json has unknown keys: %s" % ", ".join(sorted(extra))[:200]))
    it = T.get("intent")
    if it is not None and (not isinstance(it, dict) or set(it) - {"goal", "success", "steps", "notes", "constraints", "judgment", "after_handoff", "consumer"}  # stored versions may carry these (data, not input)
                           or not isinstance(it.get("goal"), str) or not isinstance(it.get("steps"), list)):
        probs.append(Problem("files", "shortcut.json intent must be {goal, success, steps, notes, constraints}"))
    ab = T.get("ask_bot")
    from . import steplist as SL
    if ab is not None and (not isinstance(ab, dict) or set(ab) - {"recover", "wait_min"} or
                           not isinstance(ab.get("recover", False), bool) or
                           (ab.get("wait_min") is not None and (not isinstance(ab["wait_min"], int) or
                                                                isinstance(ab["wait_min"], bool) or
                                                                not 1 <= ab["wait_min"] <= SL.ASK_WAIT_MAX_MIN))):
        probs.append(Problem("files", "shortcut.json ask_bot is {recover, wait_min}"))
    tz = T.get("time_zone")
    if tz is not None and (not isinstance(tz, str) or not re.fullmatch(r"[A-Za-z_]+(/[A-Za-z0-9_+-]+){0,2}", tz)):
        probs.append(Problem("files", "shortcut.json time_zone must be an IANA zone name"))
    if (T.get("generated") or {}).get("from_steps"):  # a submitted list: every step says what it is for
        its = T.get("intents")
        if not isinstance(its, list) or not its or not all(
                isinstance(x, dict) and isinstance(x.get("step"), int) and isinstance(x.get("intent"), str)
                and 3 <= len(x["intent"]) <= 120 for x in its):
            probs.append(Problem("intent", "every step of a submitted list needs an intent (shortcut.json intents)"))
    elif "intents" in T and not isinstance(T["intents"], list):
        probs.append(Problem("intent", "shortcut.json intents is a list"))
    pkg = (T.get("app") or {}).get("package")
    if not isinstance(pkg, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+", pkg or ""):
        probs.append(Problem("files", "shortcut.json app.package must be an Android package"))
    if S.get("package") != pkg:
        probs.append(Problem("files", "screens.json package must equal shortcut.json app.package"))
    gh = T.get("grants_hint") or {}
    if set(gh.get("actions") or []) - {"screen", "input", "apps", "files.read"}:
        probs.append(Problem("no_delete", "self-serve tasks may only use screen, input, apps and files.read"))
    if set(gh.get("packages") or []) - {pkg}:
        probs.append(Problem("app_scope", "grants_hint.packages may only list the task's own app"))
    inputs = T.get("inputs") or {}
    if not isinstance(inputs, dict):
        probs.append(Problem("files", "shortcut.json inputs must be an object"))
        inputs = {}
    from . import steplist as SL
    for k, v in inputs.items():
        if isinstance(k, str) and k in RESERVED_INPUTS:
            probs.append(Problem("files", reserved_why(k)))
            continue
        if not isinstance(k, str) or not INPUT_NAME.fullmatch(k) or k in RESERVED_INPUTS or not isinstance(v, dict) \
                or set(v) - {"type", "note", "format", "default", "window"} or v.get("type") not in SL.INPUT_TYPES:
            probs.append(Problem("files", "self-serve inputs are lower_case names of type text, date or number (%s)"
                                 % str(k)[:30]))
            continue
        if v["type"] == "date" and v.get("format", "YYYY-MM-DD") not in SL.DATE_FORMATS:
            probs.append(Problem("files", "input %s: unknown date format" % k))
        if v["type"] != "date" and "format" in v:
            probs.append(Problem("files", "input %s: only dates have a format" % k))
        if "default" in v and not SL.valid_input(v, v["default"]):
            probs.append(Problem("files", "input %s: the default is not a valid %s" % (k, v["type"])))
        if "note" in v and (not isinstance(v["note"], str) or len(v["note"]) > 300):
            probs.append(Problem("files", "input %s: note is short text" % k))
        if "window" in v and not isinstance(v["window"], bool):  # a settings key of the host
            probs.append(Problem("files", "input %s: window is true or false" % k))
    if T.get("steps") != ["extract", "handoff"]:
        probs.append(Problem("files", "shortcut.json steps must be [\"extract\", \"handoff\"]"))
    for k, v in ((S.get("files") or {}).items() if isinstance(S.get("files"), dict) else []):
        if not isinstance(v, str) or not v.startswith("/sdcard/") or ".." in v.split("/"):
            probs.append(Problem("files", "screens.json files.%s must be a folder under /sdcard" % str(k)[:30]))
    dz = S.get("dismiss", [])
    if not isinstance(dz, list) or len(dz) > 10 or not all(
            isinstance(r, list) and len(r) == 2 and r[0] in ("id", "text", "desc", "back_on") and isinstance(r[1], str)
            and 0 < len(r[1]) <= 160 and not DESTRUCTIVE.search(r[1]) for r in dz):
        probs.append(Problem("files", "screens.json dismiss is up to 10 [id|text|desc|back_on, value] popups, none a "
                                      "delete or reset button"))
    jd = S.get("judge", {})
    if not isinstance(jd, dict) or len(jd) > SL.MAX_JUDGES or not all(
            isinstance(k, str) and re.fullmatch(r"j\d{1,2}", k) and isinstance(v, dict)
            and set(v) <= {"question", "answers", "intent"} and isinstance(v.get("question"), str)
            and SL.QUESTION_RE.match(v["question"]) and isinstance(v.get("answers"), list)
            and 2 <= len(v["answers"]) <= SL.MAX_ANSWERS and len(set(v["answers"])) == len(v["answers"])
            and all(isinstance(x, str) and SL.ANSWER_RE.match(x) for x in v["answers"])
            and (v.get("intent") is None or (isinstance(v["intent"], str) and len(v["intent"]) <= 120))
            for k, v in jd.items()):
        probs.append(Problem("files", "screens.json judge is up to %d questions {question, answers, intent}"
                             % SL.MAX_JUDGES))
    ab = S.get("ask_bot", {})
    if not isinstance(ab, dict) or len(ab) > SL.MAX_ASKS or not all(
            isinstance(k, str) and re.fullmatch(r"a\d{1,2}", k) and ask_spec_ok(v) for k, v in ab.items()):
        probs.append(Problem("files", "screens.json ask_bot is up to %d ask_bot steps {kind, question, answers, default, "
                                      "check, context, allow, wait_min, max_per_run, intent}" % SL.MAX_ASKS))
    sc = S.get("scripts", {})
    if not isinstance(sc, dict) or len(sc) > MAX_SCRIPT_STEPS or not all(
            isinstance(k, str) and re.fullmatch(r"p\d{1,2}", k) and isinstance(v, dict)
            and set(v) <= {"code", "as", "intent", "timeout_s", "duplicates"} and isinstance(v.get("code"), str)
            and v.get("duplicates", "look_alike") in ("look_alike", "same_bytes")
            and not script_problems(v["code"])
            and (v.get("as") is None or (isinstance(v["as"], str) and re.fullmatch(r"[a-z][a-z0-9_]{0,30}", v["as"])))
            and (v.get("intent") is None or (isinstance(v["intent"], str) and len(v["intent"]) <= 300))
            and (v.get("timeout_s") is None or (isinstance(v["timeout_s"], int) and not isinstance(v["timeout_s"], bool)
                                                 and 5 <= v["timeout_s"] <= SCRIPT_TIMEOUT_MAX))
            for k, v in sc.items()):
        probs.append(Problem("files", "screens.json scripts is up to %d scripts {code, as, intent, timeout_s, duplicates}, each a "
                                      "valid script" % MAX_SCRIPT_STEPS))
    if S.get("system_dialogs", False) is not False:
        probs.append(Problem("files", "screens.json system_dialogs is false or left out (Android's permission dialogs "
                                      "are closed with Back unless it is false)"))
    from . import uisel as U
    sels = S.get("sel", {})
    for k, v in sels.items() if isinstance(sels, dict) else [("(not an object)", None)]:
        bad = not isinstance(v, dict)
        if not bad and "confirm" in v:  # a viewer loop's next: a look-alike page confirmed by the saved file's bytes
            bad = v["confirm"] != "saved_file" or not ("swipe" in v or "match" in v)
            v = {k: x for k, x in v.items() if k != "confirm"}
        if not bad and ("retries" in v or "retry_wait_s" in v):  # a viewer loop's next: page turns tried again
            rw = v.get("retry_wait_s", 1.5)
            bad = not (("swipe" in v or "match" in v) and
                       isinstance(v.get("retries", 2), int) and not isinstance(v.get("retries", 2), bool) and
                       0 <= v.get("retries", 2) <= 5 and isinstance(rw, (int, float)) and not isinstance(rw, bool)
                       and 0.5 <= rw <= 5)
            v = {k: x for k, x in v.items() if k not in ("retries", "retry_wait_s")}
        if not bad and "any" in v:  # screen_wait {any}: 2-8 selectors
            bad = bool(set(v) - {"any"} or not isinstance(v["any"], list) or not 2 <= len(v["any"]) <= 8 or
                       any(U.selector_problem(a) for a in v["any"]))
        elif not bad and "swipe" in v:  # a viewer loop's swipe (next: {swipe})
            sw = v["swipe"]
            num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= 10000  # noqa: E731
            bad = bool(set(v) - {"swipe", "in", "ms"} or ("in" in v and U.section_problem(v["in"], False)) or
                       ("ms" in v and not (isinstance(v["ms"], int) and not isinstance(v["ms"], bool) and
                                           100 <= v["ms"] <= 2000)) or not (
                sw in ("left", "right", "up", "down") or isinstance(sw, dict) and set(sw) == {"from", "to"} and
                all(isinstance(sw[k], list) and len(sw[k]) == 2 and all(num(x) for x in sw[k]) for k in ("from", "to"))))
        elif not bad and "match" in v:  # a for_each spec
            bad = bool(set(v) - {"match", "in", "order", "dedupe", "scroll", "stop_before"} or
                       U.selector_problem(v["match"]) or ("in" in v and U.section_problem(v["in"], True)) or
                       v.get("order", "screen") not in ("screen", "reverse") or
                       v.get("dedupe", "position") not in ("position", "bounds", "text") or
                       not (isinstance(v.get("scroll", 0), int) and 0 <= v.get("scroll", 0) <= MAX_SWIPES_BOUND) or
                       ("stop_before" in v and U.selector_problem(v["stop_before"])))
        elif not bad and v and set(v) <= {"dedupe", "skip_if", "only_if"}:  # a row loop's options (for_each id + as)
            bad = bool(v.get("dedupe", "position") not in ("position", "text") or
                       any(k in v and U.selector_problem(v[k]) for k in ("skip_if", "only_if")))
        elif not bad:  # a section
            bad = bool(U.section_problem(v, True))
        if bad:
            probs.append(Problem("files", "screens.json sel.%s is not a valid section or for_each spec" % str(k)[:30]))
    rd = S.get("relative_days", {})
    if not isinstance(rd, dict) or len(rd) > 20 or not all(
            isinstance(k, str) and len(k) <= 40 and v in ("skip", "newer", "older") for k, v in rd.items()):
        probs.append(Problem("files", "screens.json relative_days maps a dated loop's as to skip, newer or older"))
    if set(S) - {"_note", "package", "launch", "screens", "ids", "files", "dismiss", "system_dialogs", "sel", "judge",
                 "scripts", "ask_bot", "relative_days"}:
        probs.append(Problem("files", "screens.json has unknown keys"))
    for sect in ("screens", "ids", "files"):
        v = S.get(sect, {})
        if not isinstance(v, dict) or not all(isinstance(x, str) and 0 < len(x) <= 200 for x in v.values()):
            probs.append(Problem("files", "screens.json %s must map names to short strings" % sect))
    lim = T.get("limits") or {}
    if lim.get("max_runs_per_day", 6) not in range(1, 7):
        probs.append(Problem("limits", "limits.max_runs_per_day must be 1-6"))
    if lim.get("one_run_per_phone", True) is not True:
        probs.append(Problem("limits", "limits.one_run_per_phone must stay true"))
    return probs
