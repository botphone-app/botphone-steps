"""The sandbox a self-serve steps.py runs in. Started by the host as
`python -I -S botphone_steps/child.py` with an empty environment, its own session, no inherited file descriptors except
stdin / stdout pipes (stderr to /dev/null).

1. Reads one JSON line: {"code": steps.py, "S": screens.json, "T": shortcut.json, "cpu_s": n}.
2. Locks itself down before touching the code: RLIMIT_NOFILE 3 (it cannot open any file or socket: only stdin,
   stdout, stderr exist), RLIMIT_NPROC 0 (no fork / exec), RLIMIT_FSIZE 0 (no writes to files), RLIMIT_AS 512 MB,
   RLIMIT_CPU. Everything it needs is imported before this.
3. Runs the static gate (check.py) again; any problem ends it.
4. Compiles the code with the helper import removed and executes it with a builtins table holding only
   check.SAFE_BUILTINS, the helpers below and Stuck. No __import__, open, getattr, eval, exec.
5. ctx.phone is a proxy: every driver call is one JSON line to the parent and one line back. The parent checks every
   call again (allowlist, arguments, the task's package and folders, take-over, cancel, action and time limits,
   password fields) and runs it through the host's PhoneDriver. File bytes never enter this process.
The process prints only protocol lines.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ast  # noqa: E402
import resource  # noqa: E402

from botphone_steps import botphone_task as BT  # noqa: E402
from botphone_steps import check as CHECK  # noqa: E402

_out = sys.stdout
_in = sys.stdin


def _send(obj):
    _out.write(json.dumps(obj, ensure_ascii=True) + "\n")
    _out.flush()


def _recv():
    line = _in.readline(1 << 22)
    if not line:
        raise SystemExit(3)
    return json.loads(line)


Stuck = BT.Stuck


class _Refused(Exception):
    pass


def _rpc(name, *args):
    _send({"call": name, "args": list(args)})
    r = _recv()
    if "error" in r:
        if r.get("stop"):
            raise SystemExit(4)  # the parent ended the run (take-over, cancel, limits); nothing more to do
        raise _Refused(str(r["error"])[:300])
    return r.get("ok")


class _Node:
    __slots__ = ("resource_id", "text", "desc", "clickable", "bounds", "center")

    def __init__(self, d):
        self.resource_id = str(d.get("id") or "")
        self.text = str(d.get("text") or "")
        self.desc = str(d.get("desc") or "")
        self.clickable = bool(d.get("clickable"))
        b = d.get("bounds") or [0, 0, 0, 0]
        self.bounds = tuple(int(x) for x in b[:4])
        self.center = ((self.bounds[0] + self.bounds[2]) // 2, (self.bounds[1] + self.bounds[3]) // 2)


class _File:
    __slots__ = ("path", "size", "mtime", "mtime_ns")

    def __init__(self, d):
        self.path, self.size, self.mtime = str(d.get("path") or ""), d.get("size"), d.get("mtime")
        self.mtime_ns = d.get("mtime_ns")


class _Phone:
    __slots__ = ()

    def nodes(self):
        return [_Node(d) for d in _rpc("nodes")]

    def focus(self):
        return str(_rpc("focus") or "")

    def screen_sig(self):
        """A small grey picture of the screen without the status bar, or None (read by the parent)."""
        v = _rpc("screen_sig")
        return str(v) if v else None

    def time_left(self):
        """Seconds until the run's time limit (the parent's clock; the viewer loop's waits are wall time)."""
        v = _rpc("time_left")
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0

    def turn(self, kind, first=False):
        """Before a loop's next turn: True when the run's time limit is near and the loop must end now (the parent
        decides, from the turns' times and the reserve the run needs to finish)."""
        return bool(_rpc("turn", str(kind), "first" if first else ""))

    def tap(self, x, y):
        _rpc("tap", int(x), int(y))

    def swipe(self, x1, y1, x2, y2, ms=400):
        _rpc("swipe", int(x1), int(y1), int(x2), int(y2), int(ms))

    def back(self):
        _rpc("back")

    def key(self, k):
        _rpc("key", str(k))

    def start(self, component):
        return _rpc("start", str(component))

    def stop(self, package):
        return _rpc("stop", str(package))

    def files(self, folder):
        return [_File(d) for d in _rpc("files", str(folder))]

    def sleep(self, s):
        _rpc("sleep", float(s))

    def type_input(self, name, field):
        _rpc("type", str(name), str(field))

    def login(self, label):
        _rpc("login", str(label))

    def tap_input(self, name, rid):
        return _rpc("tap_input", str(name), str(rid))

    def pull(self, path, tag=None, dups=None):
        """-> the parent's answer ({bytes, duplicate: True} for a file not kept). dups "same_bytes": only exact copies
        count as duplicates (the pull's duplicates option)."""
        name = "pull_sb" if dups == "same_bytes" else "pull"
        if tag:
            return _rpc(name, str(path), *[str(x) for x in list(tag)[:6]])
        return _rpc(name, str(path))

    def hold(self, path, day="", dups=None):
        """pull hold: the parent copies the file into the run's held files, unnamed, for a later script step.
        -> {bytes, held: True} or {bytes, duplicate: True}."""
        return _rpc("hold_sb" if dups == "same_bytes" else "hold", str(path), str(day))

    def script(self, key, vars):
        """A script step: the parent runs the saved script in the scripts sandbox; -> {ok, result | message}."""
        return _rpc("script", str(key), json.dumps(vars, default=str)[:20000])

    def day(self, text, year, fmt, since, loop="", peek=""):
        """A row's date text -> [YYYY-MM-DD or None, on or after the since input, done by an earlier run (skip),
        stop now (time)]; read by the parent."""
        return _rpc("day", str(text), str(year), str(fmt), str(since), str(loop), str(peek))

    def deny_dialog(self):
        """Android's permission dialog in front: the parent closes it with Back (never Allow) and records it."""
        return bool(_rpc("deny_dialog"))

    def judge(self, key):
        """A judge step: the parent asks the AI and answers with one of the step's allowed answers."""
        return _rpc("judge", str(key))

    def ask_bot(self, key, vars=None):
        """An ask_bot step: the parent asks the account's bot and answers with one of the
        step's answers (choose / verify) or "done" (act). The child only names the step; it cannot write one."""
        return _rpc("ask_bot", str(key), json.dumps(vars or {}, default=str)[:20000])

    def viewer_report(self, diag):
        """A viewer loop ended: expected vs pages, how each change was confirmed, tries, why it stopped (the run's
        per-post report)."""
        return _rpc("viewer_report", json.dumps(diag, default=str)[:8000])

    def loop_end(self, loop, why):
        """A dated loop ran out of rows: why = end (the list stopped moving), scroll (swipe budget) or time."""
        return _rpc("loop_end", str(loop), str(why))


class _Ctx:
    __slots__ = ("phone", "S", "inputs", "_start", "_kept")

    def __init__(self, S, inputs, start=0, kept=None):
        self.phone, self.S, self.inputs = _Phone(), S, inputs
        self._start, self._kept = start, dict(kept or {})

    def step(self, n):
        """Top-level step n begins (the parent knows where a run is, for failure reports); False = skipped because the
        run resumes from a later step."""
        _rpc("step", int(n))
        return int(n) >= self._start

    def keep(self, name, v):
        """A value a resumed run needs (a number read from the screen, a folder snapshot): the parent keeps it."""
        _rpc("keep", str(name), v)
        return v

    def kept(self, name, default=None):
        v = self._kept.get(str(name))
        return default if v is None else v

    def check(self):
        _rpc("check")

    def warn(self, msg):
        _rpc("warn", str(msg)[:300])

    def count(self, k, n=1):
        _rpc("count", str(k)[:30], int(n))

    def side_effect(self, what):
        """A step that sends, posts, pays or deletes: True = do it. A draft check answers False (the parent records
        it as skipped: side_effect) unless the check was asked with side_effects: true."""
        return bool(_rpc("side_effect", str(what)[:80]))

    def input_is(self, name, value):
        """if_input: does the run input `name` equal `value`? The value stays in the parent; the child learns yes/no."""
        return bool(_rpc("input_is", str(name)[:40], value if isinstance(value, int) else str(value)[:200]))

    def expect_text(self, name, field=""):
        """expect_text_input: the parent checks the text box shows exactly the input `name` (or stops the run)."""
        _rpc("expect_text", str(name)[:40], str(field or "")[:200])




HELPERS = BT.HELPERS
assert set(HELPERS) == CHECK.HELPERS


def _lockdown(cpu_s):
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 2))
    resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (3, 3))


def main():
    job = _recv()
    code, S, T = job.get("code"), job.get("S") or {}, job.get("T") or {}
    cpu = int(job.get("cpu_s") or 60)
    try:
        _lockdown(max(5, min(cpu, 900)))
    except (ValueError, OSError) as e:
        _send({"end": "error", "type": "Sandbox", "msg": "could not lock the sandbox down: %s" % e})
        return
    res = CHECK.check_steps(code, S, T)
    if not res["ok"]:
        _send({"end": "refused", "problems": res["problems"][:20]})
        return
    tree = ast.parse(code, "steps.py")
    tree.body = [st for st in tree.body if not isinstance(st, ast.ImportFrom)]
    safe = {k: __builtins__[k] if isinstance(__builtins__, dict) else getattr(__builtins__, k) for k in CHECK.SAFE_BUILTINS}
    g = {"__builtins__": dict(safe, **HELPERS)}
    g.update(HELPERS)
    BT.PIXEL_JUDGE = lambda a, b: bool(_rpc("pix_same", str(a)[:12000], str(b)[:12000]))  # SSIM, in the parent
    BT.PIXEL_STRICT = lambda a, b: bool(_rpc("pix_strict", str(a)[:12000], str(b)[:12000]))
    try:
        exec(compile(tree, "steps.py", "exec"), g)  # noqa: S102 - checked code, restricted builtins, locked process
        ctx = _Ctx(S, {k: "(given)" for k in (job.get("inputs") or [])}, int(job.get("start") or 0), job.get("kept"))
        g["run"](ctx)
    except Stuck as e:
        _send({"end": "stuck", "msg": str(e)[:300]})
        return
    except _Refused as e:
        _send({"end": "refused_call", "msg": str(e)[:300]})
        return
    except RecursionError:
        _send({"end": "error", "type": "RecursionError", "msg": "too deep"})
        return
    except MemoryError:
        _send({"end": "error", "type": "MemoryError", "msg": "the sandbox ran out of memory"})
        return
    except Exception as e:  # noqa: BLE001
        _send({"end": "error", "type": type(e).__name__[:40], "msg": str(e)[:300]})
        return
    _send({"end": "ok"})


if __name__ == "__main__":
    main()
