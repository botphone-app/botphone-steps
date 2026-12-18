"""The platform-neutral phone vocabulary (see the tool surface in mcp-tools.json).

One set of names for the MCP tools and for a shortcut's steps: a tool call {"phone": ..., **params} and a step
{"do": tool, **params} take the same parameters. Names are noun_verb and carry no Android words: `app` (not package),
`label` (not content description), `button` (back, home, enter, ...; not KEYCODE_*). Android-only parameters are
marked as such (`screen`, an activity name).

The step engine keeps its compiled (normalized) form unchanged: stored drafts, published versions and their generated
steps.py run byte-identically. This module only translates at the edges: a submitted step list is translated to the
engine's input form before validation (to_engine), and a normalized list is shown back in the neutral names
(to_neutral, used by steplist.public). Old names are refused with the new one named (no aliases: "we don't need to
consider backward compatibility").
"""
from __future__ import annotations
import re

# ---- the 19 core phone tools ----------------------------------------------------------------------------
CORE_TOOLS = ("screen_capture", "screen_read", "screen_tap", "screen_swipe", "screen_scroll", "screen_type",
              "screen_wait", "device_press", "app_open", "app_close", "app_list", "app_install", "app_uninstall",
              "file_list", "file_get", "file_put", "file_rename", "file_set_date", "file_delete")
# phone data tools: live only, not steps (NOT_STEPS)
DATA_TOOLS = ("notification_list", "app_logs", "clipboard_get", "clipboard_set")
# future, gated opt-ins (not built)
FUTURE_TOOLS = ("permission_set",)

# old MCP tool name -> what to call instead (said in the unknown-tool error; no aliases)
OLD_TOOLS = {
    "screenshot": "screen_capture",
    "read_ui": "screen_read {target, in, order, raw}",
    "current_app": "screen_read {only: \"app\"}",
    "tap": "screen_tap {target: {x, y}}",
    "tap_element": "screen_tap {target: {id | text | label | id_re | text_re | label_re, nth, in, order}}",
    "tap_id": "screen_tap {target: {id, text (fallback), nth, in}}",
    "swipe": "screen_swipe {from: [x, y], to: [x, y], ms, hold_ms}",
    "scroll_until": "screen_scroll {until: {id | text}, contains, max_swipes, direction, in}",
    "wait_for_screen": "screen_wait {screen | target: {id, text}, timeout_s}",
    "dismiss_popup": "screen_wait {dismiss: true, rules}",
    "type_text": "screen_type {text}",
    "press_key": "device_press {button}",
    "launch_app": "app_open {app} (or {link})",
    "stop_app": "app_close {app}",
    "list_apps": "app_list {source: \"library\"}",
    "install_app": "app_install {app | store_id | name}",
    "uninstall_app": "app_uninstall {app}",
    "list_files": "file_list",
    "view_file": "file_get {path, as: \"preview\"}",
    "download_file": "file_get {path | files, as: \"link\"}",
    "pull_file": "file_get {path, as: \"preview\"} (to look) or file_get {as: \"link\"} (to keep)",
    "delete_file": "file_delete",
    "rename_files": "file_rename",
    "set_file_date": "file_set_date",
}

# old step name -> its neutral form (said when a submitted list still uses it)
OLD_STEPS = {
    "wait": "screen_wait {screen | target: {id, text}, timeout_s}",
    "wait_for_screen": "screen_wait {screen | target: {id, text}, timeout_s}",
    "pause": "screen_wait {s}",
    "dismiss": "screen_wait {dismiss: true}",
    "tap": "screen_tap {target: {id | text | label | text_input | x, y | item: true}}",
    "tap_id": "screen_tap {target: {id, text (fallback), nth, in}}",
    "swipe": "screen_swipe {from: [x, y], to: [x, y], ms}",
    "scroll_until": "screen_scroll {until: {id | text}, contains, max_swipes, direction, in}",
    "key": "device_press {button}",
    "type": "screen_type {input, target: {id}}",
    "read_number": "screen_read {target: {id}, as}",
    "read_text": "screen_read {read: \"text\", target: {id} | a selector, in, pattern, as}",
    "rename_files": "file_rename",
    "set_file_date": "file_set_date",
    "launch": "start",
}

# flow steps: no phone tool of their own, unchanged
FLOW_STEPS = ("start", "for_each", "repeat", "if_screen", "pull", "judge", "script", "ask_bot")  # judge: the AI picks an answer

# tools that are not saved steps, and why (a step list naming one is told this)
NOT_STEPS = {
    "screen_capture": "a shortcut runs unattended and has no one to look at a picture; check the screen with "
                      "screen_wait or screen_read",
    "file_list": "a shortcut collects files with pull (the files that appeared during the run)",
    "file_get": "a shortcut collects files with pull; they are handed off with run_result",
    "file_put": "putting files onto a phone is live only (a run has no files to upload)",
    "file_delete": "deleting needs the owner's approval each time; never part of a shortcut",
    "app_install": "installing is done live, once, before the shortcut runs",
    "app_uninstall": "uninstalling needs the owner's approval each time; never part of a shortcut",
    "app_list": "nothing to do unattended: look at the apps live",
    "app_open": "a shortcut opens its app with its first step, start (close + open + wait for the first screen); "
                "opening another app, a link or a file mid-shortcut is not a saved step yet",
    "app_close": "a shortcut closes and reopens its app with its first step, start",
    "notification_list": "reading notifications is live only (a run has no one to read them; codes are hidden anyway)",
    "app_logs": "reading an app's logs is live only (a run has no one to read them)",
    "clipboard_get": "the clipboard is live only, and only when the owner turned it on for the bot",
    "clipboard_set": "the clipboard is live only, and only when the owner turned it on for the bot",
}

# device_press buttons by meaning -> the Android key (bots never press POWER or SLEEP; lock is a linked phone only)
BUTTONS = {"back": "KEYCODE_BACK", "home": "KEYCODE_HOME", "recents": "KEYCODE_APP_SWITCH", "enter": "KEYCODE_ENTER",
           "tab": "KEYCODE_TAB", "delete": "KEYCODE_DEL", "forward_delete": "KEYCODE_FORWARD_DEL",
           "escape": "KEYCODE_ESCAPE", "search": "KEYCODE_SEARCH", "space": "KEYCODE_SPACE", "menu": "KEYCODE_MENU",
           "page_up": "KEYCODE_PAGE_UP", "page_down": "KEYCODE_PAGE_DOWN", "move_home": "KEYCODE_MOVE_HOME",
           "move_end": "KEYCODE_MOVE_END",
           # Android-only (a D-pad; iOS has none)
           "dpad_up": "KEYCODE_DPAD_UP", "dpad_down": "KEYCODE_DPAD_DOWN", "dpad_left": "KEYCODE_DPAD_LEFT",
           "dpad_right": "KEYCODE_DPAD_RIGHT", "dpad_center": "KEYCODE_DPAD_CENTER",
           # turns the screen on (never POWER or SLEEP; an unlock only via the opt-in unlock below); a linked phone answers screen_on and locked
           "wake": "KEYCODE_WAKEUP",
           # a linked phone only, and only when the person turned it on in the Companion: types their stored PIN after a wake
           "unlock": "KEYCODE_BOTPHONE_UNLOCK",
           # a linked phone only: the Companion turns the screen off and shows the lock screen (never a power-off)
           "lock": "KEYCODE_BOTPHONE_LOCK"}
KEY_BUTTON = {v: k for k, v in BUTTONS.items()}

# selector keys: neutral (label) <-> the engine's (desc)
SEL_NEUTRAL = ("id", "id_re", "text", "text_re", "label", "label_re")
_SEL_TO_ENGINE = {"label": "desc", "label_re": "desc_re"}
_SEL_TO_NEUTRAL = {"desc": "label", "desc_re": "label_re"}

STEP_TARGET_KEYS = {"x", "y", "id", "text", "label", "text_input", "nth", "in", "item"}
LIVE_TARGET_KEYS = {"x", "y", "id", "text", "label", "id_re", "text_re", "label_re", "nth", "in", "order"}
# keys every step may carry (on_fail, top-level steps; side_effect, if_input,
# expect_text_input)
STEP_COMMON = ("intent", "note", "on_fail", "side_effect", "if_input", "expect_text_input")
COMMON = {"do", *STEP_COMMON}

# per neutral step: the keys it takes
STEP_PARAMS = {
    "screen_wait": {"screen", "target", "timeout_s", "s", "dismiss", "any", "as"},
    "screen_tap": {"target", "count", "hold_ms", "label", "raw"},
    "screen_swipe": {"from", "to", "ms", "hold_ms"},
    "screen_scroll": {"until", "contains", "max_swipes", "direction", "in"},
    "screen_type": {"input", "target", "text"},
    "device_press": {"button"},
    "fill_login": {"login"},
    "screen_read": {"target", "as", "read", "in", "pattern", "date", "optional"},
    "file_rename": {"files", "date", "name", "pattern"},
    "file_set_date": {"files", "from_name", "time"},
}


def sel_to_engine(sel):
    """A neutral selector / section ({label, label_re, ...}; nested container / heading / until) -> the engine's."""
    if not isinstance(sel, dict):
        return sel
    out = {}
    for k, v in sel.items():
        k2 = _SEL_TO_ENGINE.get(k, k)
        out[k2] = sel_to_engine(v) if isinstance(v, dict) else v
    return out


def sel_to_neutral(sel):
    if not isinstance(sel, dict):
        return sel
    out = {}
    for k, v in sel.items():
        k2 = _SEL_TO_NEUTRAL.get(k, k)
        out[k2] = sel_to_neutral(v) if isinstance(v, dict) else v
    return out


def _old_sel_keys(sel) -> list:
    """desc / desc_re used anywhere in a selector (the old word): listed so the problem says label."""
    found = []
    if isinstance(sel, dict):
        for k, v in sel.items():
            if k in _SEL_TO_NEUTRAL:
                found.append(k)
            if isinstance(v, dict):
                found += _old_sel_keys(v)
    return found


def renamed_step(do) -> str:
    """'' or the problem for a step that still uses an old name."""
    if do in OLD_STEPS and do not in FLOW_STEPS:
        return "%s was renamed: use %s (the step names are the tools' names; step_list_reference)" % (do, OLD_STEPS[do])
    return ""


def to_engine(step: dict, at: str) -> tuple:
    """One neutral step (not its nested steps) -> (the engine's input form, problems). Flow steps pass through with
    their selectors translated; nested lists are translated by translate_steps."""
    probs = []
    if not isinstance(step, dict):
        return step, probs
    do = step.get("do")
    why = renamed_step(do)
    if why:
        return None, ["%s: %s" % (at, why)]
    if do in NOT_STEPS:
        return None, ["%s: %s is not a shortcut step: %s" % (at, do, NOT_STEPS[do])]
    old = _old_sel_keys({k: v for k, v in step.items() if k in ("match", "in", "target", "until")})
    if old:
        return None, ["%s: %s was renamed: selectors say label / label_re (the element's accessibility label)"
                      % (at, ", ".join(sorted(set(old))))]
    if do in FLOW_STEPS:
        s = dict(step)
        for k in ("match", "in", "stop_before", "next", "skip_if", "only_if"):
            if isinstance(s.get(k), dict):
                s[k] = sel_to_engine(s[k])
        return s, probs
    if do not in STEP_PARAMS:
        return step, probs  # unknown: the engine's validation names every step it knows
    extra = set(step) - STEP_PARAMS[do] - COMMON
    if extra:
        return None, ["%s: %s takes %s (not %s)" % (at, do, ", ".join(sorted(STEP_PARAMS[do])),
                                                    ", ".join(sorted(str(x)[:20] for x in extra)))]
    base = {k: step[k] for k in STEP_COMMON if k in step}
    t = step.get("target")
    if t is not None and not isinstance(t, dict):
        return None, ["%s: target is an object: {x, y} or a selector {id | text | label, nth, in}" % at]
    t = t or {}
    if do == "screen_wait":
        if step.get("dismiss") is not None:
            if step["dismiss"] is not True or set(step) - {"dismiss"} - COMMON:
                return None, ["%s: screen_wait {dismiss: true} looks once for a known popup (the list's on_unexpected "
                              "rules) and takes nothing else" % at]
            return dict(base, do="dismiss"), probs
        if step.get("s") is not None:
            if set(step) - {"s"} - COMMON:
                return None, ["%s: screen_wait {s} is a plain pause and takes nothing else" % at]
            return dict(base, do="pause", s=step["s"]), probs
        if step.get("any") is not None:  # wait until one of several elements shows (which one: as)
            if set(step) - {"any", "timeout_s", "as"} - COMMON:
                return None, ["%s: screen_wait {any} takes any (2-8 selectors), timeout_s and as" % at]
            out = dict(base, do="wait_any", any=[sel_to_engine(a) for a in step["any"]]
                       if isinstance(step["any"], list) else step["any"])
            for k in ("timeout_s", "as"):
                if k in step:
                    out[k] = step[k]
            return out, probs
        if step.get("as") is not None:
            return None, ["%s: screen_wait as goes with any (it holds which one showed)" % at]
        bad = set(t) - {"id", "text"}
        if bad:
            return None, ["%s: screen_wait target is {id, text} (an element that must show)" % at]
        out = dict(base, do="wait")
        for k in ("screen", "timeout_s"):
            if k in step:
                out[k] = step[k]
        out.update({k: t[k] for k in ("id", "text") if k in t})
        return out, probs
    if do == "screen_tap":
        if step.get("count") not in (None, 1) or step.get("hold_ms") is not None:
            return None, ["%s: count (double tap) and hold_ms (long press) are live screen_tap options; a saved step "
                          "taps once (not in saved steps yet)" % at]
        bad = set(t) - STEP_TARGET_KEYS
        if bad:
            return None, ["%s: a step's target is {x, y} or {id | text | label | text_input, nth, in} or {item: true} "
                          "(not %s; regular expressions are for for_each match and live taps)"
                          % (at, ", ".join(sorted(bad)))]
        lab = {k: step[k] for k in ("label", "raw") if k in step}  # the step's display label (plans); raw: flagged
        if "x" in t or "y" in t:
            return dict(base, do="tap", **{k: t[k] for k in ("x", "y") if k in t}, **lab), probs
        if t.get("item") is not None:
            return dict(base, do="tap", item=t["item"], **{k: t[k] for k in ("id",) if k in t}), probs
        if "id" in t and not ({"label", "text_input"} & set(t)):
            out = dict(base, do="tap_id", id=t["id"], **{k: t[k] for k in ("text", "nth") if k in t}, **lab)
            if "in" in t:
                out["in"] = sel_to_engine(t["in"])
            return out, probs
        out = dict(base, do="tap", **lab)
        for k in ("id", "text", "text_input", "nth"):
            if k in t:
                out[k] = t[k]
        if "label" in t:
            out["desc"] = t["label"]
        if "in" in t:
            out["in"] = sel_to_engine(t["in"])
        return out, probs
    if do == "screen_swipe":
        if step.get("hold_ms") is not None:
            return None, ["%s: hold_ms (drag) is a live screen_swipe option; not in saved steps yet" % at]
        return dict(base, do="swipe", **{k: step[k] for k in ("from", "to", "ms") if k in step}), probs
    if do == "screen_scroll":
        u = step.get("until")
        if u is not None and (not isinstance(u, dict) or set(u) - {"id", "text"}):
            return None, ["%s: screen_scroll until is {id, text} (what to scroll to)" % at]
        out = dict(base, do="scroll_until", **{k: step[k] for k in ("contains", "max_swipes", "direction") if k in step})
        out.update(u or {})
        if "in" in step:
            out["in"] = sel_to_engine(step["in"])
        return out, probs
    if do == "screen_type":
        if "text" in step:
            return None, ["%s: a saved step types a per-run input (screen_type {input, target: {id}}), not fixed "
                          "text" % at]
        if set(t) - {"id"}:
            return None, ["%s: screen_type target is {id} (the field)" % at]
        out = dict(base, do="type")
        if "input" in step:
            out["input"] = step["input"]
        if "id" in t:
            out["field"] = t["id"]
        return out, probs
    if do == "fill_login":
        lab = step.get("login")
        if not isinstance(lab, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", lab):
            return None, ["%s: fill_login login is the label of a saved login (list_logins), 1-40 letters, digits, _ . -" % at]
        return dict(base, do="login", login=lab), probs
    if do == "device_press":
        b = step.get("button")
        from . import check as CHECK
        k = BUTTONS.get(b) if isinstance(b, str) else None
        if not k or k not in CHECK.BOT_KEYS:
            return None, ["%s: button is one of %s (not home: a shortcut never leaves its app; never power)"
                          % (at, ", ".join(n for n, kc in BUTTONS.items() if kc in CHECK.BOT_KEYS))]
        return dict(base, do="key", key=k), probs
    if do == "screen_read":
        rd = step.get("read")
        if rd not in (None, "number", "text"):
            return None, ["%s: screen_read read is number (the first whole number, the default) or text" % at]
        bad = set(t) - set(SEL_NEUTRAL)
        if bad:
            return None, ["%s: in a step, screen_read target is {id} or a selector {id | text | label (+ _re)}; the "
                          "section goes in in (not %s)" % (at, ", ".join(sorted(bad)))]
        texty = rd == "text" or bool({"pattern", "in", "date", "optional"} & set(step)) or bool(set(t) - {"id"})
        if not texty:
            out = dict(base, do="read_number")
            if "id" in t:
                out["id"] = t["id"]
            if "as" in step:
                out["as"] = step["as"]
            return out, probs
        if rd == "number":
            return None, ["%s: a number is read from target {id} alone; pattern and in go with read: \"text\"" % at]
        out = dict(base, do="read_text")
        if set(t) == {"id"}:
            out["id"] = t["id"]
        elif t:
            out["match"] = sel_to_engine(t)
        for k in ("in", "pattern", "as", "date", "optional"):
            if k in step:
                out[k] = sel_to_engine(step[k]) if k == "in" else step[k]
        return out, probs
    if do == "file_rename":
        return dict(step, do="rename_files"), probs
    if do == "file_set_date":
        return dict(step, do="set_file_date"), probs
    return step, probs


def translate_steps(steps, at: str = "steps") -> tuple:
    """A submitted (neutral) list of steps, nested ones too -> (the engine's input form, problems)."""
    if not isinstance(steps, list):
        return steps, []
    out, probs = [], []
    for i, s in enumerate(steps):
        where = "%s[%d]" % (at, i)
        e, p = to_engine(s, where)
        probs += p
        if e is None:
            continue
        if isinstance(e, dict):
            for k in ("steps", "then", "else"):
                if isinstance(e.get(k), list):
                    e = dict(e)
                    e[k], p2 = translate_steps(e[k], "%s.%s" % (where, k))
                    probs += p2
        if isinstance(e, dict) and e.get("do") in ("judge", "ask_bot") and "cases" in e:
            # judge {question, answers, cases: {answer: [steps]}} -> the engine's form: steps of {"do": "case"}
            e = dict(e)
            cs = e.pop("cases")
            if not isinstance(cs, dict) or not all(isinstance(k, str) and isinstance(v, list) for k, v in cs.items()):
                probs.append("%s: %s cases is {answer: [steps]} (the steps to do for that answer)" % (where, e.get("do")))
                continue
            e["steps"] = []
            for a, sub in cs.items():
                t, p3 = translate_steps(sub, "%s.cases.%s" % (where, a))
                probs += p3
                e["steps"].append({"do": "case", "answer": a, "steps": t})
        out.append(e)
    return out, probs


def to_neutral(s: dict) -> dict:
    """One step in the engine's public form (steplist.public before translation) -> the neutral form."""
    do = s.get("do")
    keep = {k: s[k] for k in STEP_COMMON if k in s}
    if do in ("wait", "wait_for_screen"):
        out = dict(keep, do="screen_wait", **{k: s[k] for k in ("screen", "timeout_s") if k in s})
        t = {k: s[k] for k in ("id", "text") if k in s}
        if t:
            out["target"] = t
        return out
    if do == "wait_any":
        out = dict(keep, do="screen_wait", any=[sel_to_neutral(a) for a in s.get("any") or []])
        for k in ("timeout_s", "as"):
            if k in s:
                out[k] = s[k]
        return out
    if do == "pause":
        return dict(keep, do="screen_wait", s=s["s"])
    if do == "dismiss":
        return dict(keep, do="screen_wait", dismiss=True)
    if do in ("tap", "tap_id"):
        t = {}
        for k in ("x", "y", "id", "text", "text_input", "nth", "item"):
            if k in s:
                t[k] = s[k]
        if "desc" in s:
            t["label"] = s["desc"]
        if "in" in s:
            t["in"] = sel_to_neutral(s["in"])
        out = dict(keep, do="screen_tap", target=t)
        for k in ("label", "raw"):
            if k in s:
                out[k] = s[k]
        return out
    if do == "swipe":
        return dict(keep, do="screen_swipe", **{k: s[k] for k in ("from", "to", "ms") if k in s})
    if do == "scroll_until":
        out = dict(keep, do="screen_scroll", **{k: s[k] for k in ("contains", "max_swipes", "direction") if k in s})
        u = {k: s[k] for k in ("id", "text") if k in s}
        if u:
            out["until"] = u
        if "in" in s:
            out["in"] = sel_to_neutral(s["in"])
        return out
    if do == "login":
        return dict(keep, do="fill_login", login=s.get("login"))
    if do == "key":
        k = str(s.get("key", ""))
        return dict(keep, do="device_press", button=KEY_BUTTON.get(k) or KEY_BUTTON.get("KEYCODE_" + k.upper(), k.lower()))
    if do == "type":
        out = dict(keep, do="screen_type", input=s.get("input"))
        if s.get("field"):
            out["target"] = {"id": s["field"]}
        return out
    if do == "read_number":
        return dict(keep, do="screen_read", target={"id": s.get("id")}, **({"as": s["as"]} if "as" in s else {}))
    if do == "read_text":
        out = dict(keep, do="screen_read", read="text",
                   target={"id": s["id"]} if "id" in s else sel_to_neutral(s.get("match") or {}))
        if "in" in s:
            out["in"] = sel_to_neutral(s["in"])
        for k in ("pattern", "as", "date", "optional"):
            if k in s:
                out[k] = s[k]
        return out
    if do == "rename_files":
        return dict(s, do="file_rename")
    if do == "set_file_date":
        return dict(s, do="file_set_date")
    out = dict(s)
    for k in ("match", "in", "stop_before", "next", "skip_if", "only_if"):
        if isinstance(out.get(k), dict):
            out[k] = sel_to_neutral(out[k])
    return out


def neutral_steps(steps) -> list:
    out = []
    for s in steps or []:
        if not isinstance(s, dict):
            out.append(s)
            continue
        if s.get("do") in ("judge", "ask_bot"):  # back to cases: {answer: [steps]}
            n = {k: v for k, v in s.items() if k != "steps"}
            cs = {c["answer"]: neutral_steps(c.get("steps")) for c in s.get("steps") or []
                  if isinstance(c, dict) and c.get("do") == "case"}
            if cs:
                n["cases"] = cs
            out.append(n)
            continue
        n = to_neutral(s)
        for k in ("steps", "then", "else"):
            if isinstance(n.get(k), list):
                n[k] = neutral_steps(n[k])
        out.append(n)
    return out


_WORDS = (("wait_for_screen", "screen_wait"), ("scroll_until", "screen_scroll"), ("tap_id", "screen_tap"),
          ("read_number", "screen_read"), ("read_text", "screen_read {read: text}"), ("dismiss_popup", "screen_wait {dismiss}"), ("rename_files", "file_rename"),
          ("set_file_date", "file_set_date"), ("read_ui", "screen_read"), ("tap_element", "screen_tap"),
          ("type_text", "screen_type"), ("press_key", "device_press"), ("launch_app", "app_open"),
          ("stop_app", "app_close"), ("view_file", "file_get"), ("download_file", "file_get"),
          ("list_files", "file_list"), ("delete_file", "file_delete"))


_PHRASES = (("tap needs an id, text, text_input, desc or x and y",
             "screen_tap target needs an id, text, text_input, label or x and y"),
            ("pause s is 0.1-30", "screen_wait s is 0.1-30"))


def words(msg: str) -> str:
    """An engine message in neutral words (old tool / step names replaced)."""
    import re
    for a, b in _PHRASES:
        msg = msg.replace(a, b)
    for a, b in _WORDS:
        msg = re.sub(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % a, b, msg)
    return msg


_MCP_WORDS = _WORDS + (("current_app", "screen_read {only: app}"), ("list_apps", "app_list"),
                       ("install_app", "app_install"), ("uninstall_app", "app_uninstall"),
                       ("screenshot", "screen_capture"))


def mcp_words(msg: str) -> str:
    """A tool description / instruction in the neutral tool names (the MCP's own texts)."""
    import re
    for a, b in _MCP_WORDS:
        msg = re.sub(r"(?<![A-Za-z0-9_ ])%s(?![A-Za-z0-9_])" % a if a == "screenshot" else
                     r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % a, b, msg)
    return msg
