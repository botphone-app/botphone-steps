"""Step lists: the only input of a self-serve draft.

A bot submits the connector commands that worked as a step list (there is no recording). It is compiled
here into shortcut.json, screens.json and steps.py, then goes through the gates and a clean replay.

A step list (JSON):
    {"app": "com.example.snapbook", "launch": "com.example.snapbook/.ui.MainActivity", "first_screen": "MainActivity",
     "goal": "...", "inputs": {"album": {"type": "text"}, "day": {"type": "date", "format": "D MMM YYYY",
                                                                  "default": "today"}},
     "steps": [{"do": "wait", "screen": "MainActivity"},
               {"do": "tap", "text": "Albums"}, {"do": "tap", "id": "album_row", "text_input": "album"},
               {"do": "repeat", "times": 5, "until_screen": "AlbumActivity", "steps": [{"do": "swipe", ...}]},
               {"do": "if_screen", "screen": "LoginActivity", "then": [...], "else": [...]},
               {"do": "pull", "dir": "/sdcard/Pictures", "ext": ".jpg", "expect": 3}],
     "success": {"end_screen": "AlbumActivity", "files": 3}}
Step kinds: wait, tap (id / text / text_input / desc / x,y), swipe, key, type (an input into a field), pause, pull,
repeat (bounded loop, optional until_screen), if_screen (then / else). Anything else is refused.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from zoneinfo import ZoneInfo

from . import filedates as FD

from . import check as CHECK
from . import uisel as U
from . import vocab as V

MAX_STEPS = 200
MAX_DEPTH = 3
MAX_TIMES = CHECK.MAX_RANGE  # an optional max / times is 1..this (bots do not size loops)
ITEMS_DEFAULT = 500          # for_each without max: every item (a dated walk also ends at since, the list's end or its swipes)
PAGES_DEFAULT = 366          # a paged for_each (next) without max: at most a year of days (it also ends at since)
PAGES_UNDATED = 100          # a paged for_each (next) without date (e.g. a photo viewer) and without max
PULL_WAIT_DEFAULT = 30       # pull: how long it waits for its expect files (s), unless wait_s says otherwise
PULL_WAIT_MAX = 120
NN_MAX = 99                  # pull nn: the fixed number a pull's first file gets
TIMES_DEFAULT = 100          # repeat with until_screen and without times
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
RESERVED_INPUTS = CHECK.RESERVED_INPUTS  # names the run itself uses: one set, the checker refuses the same
MAX_SWIPES = 30
MAX_DISMISS = 10
INPUT_TYPES = ("text", "date", "number")
DATE_FORMATS = ("YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY", "D MMM YYYY", "DD MMM YYYY", "MMM D, YYYY", "D/M/YYYY",
                "MMM D")  # MMM D: the app shows no year ("Mar 26"; a list reads it with for_each date + year_id)
ROW_DATE_FORMATS = DATE_FORMATS + ("D MMM",)  # for_each date: how a row shows its date
TIME_RE = FD.TIME_RE
SEC_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d:[0-5]\d$")  # an exact time: the pull's first file, +1 s each after
KIND_RE = FD.KIND_RE
# dated files: everything a list does not declare has a neutral default (nothing of
# one app is built into the server; a list declares its own name, time, file-name pattern and time zone)
PULL_NAME_DEFAULT = FD.NAME_DEFAULT
PULL_TIME_DEFAULT = FD.TIME_DEFAULT
PATTERN_DEFAULT = FD.PATTERN_DEFAULT  # rename + date: botphone_steps/filedates.py (shared)
PATTERN_RE = FD.PATTERN_RE
TZ_DEFAULT = "UTC"
# the task's intent: why, what success looks like and the plain step-by-step
# description the step list implements; required, stored with every version, the basis for a later rebuild
INTENT_KEYS = ("goal", "success", "steps", "notes", "constraints", "judgment")
# judge steps: a bot-written question, the allowed answers (short
# names) and optional steps per answer; the AI only picks one of the answers
ANSWER_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
QUESTION_RE = re.compile(r"^[^\x00-\x1f\x7f]{8,300}$")
MAX_ANSWERS = 8
MAX_JUDGES = 20
# ask_bot steps: a run hands one bounded step to the account's
# own bot. The limits are the owner's defaults (section 2.1); the parent enforces them again.
ASK_KINDS = ("choose", "verify", "act")
ASK_VERIFY_ANSWERS = ["matches", "differs"]
MAX_ASKS = 10            # ask_bot steps in one list
ASK_WAIT_MAX_MIN = 60
ASK_PER_STEP_MAX = 20    # max_per_run a step may set (default 10; a run asks at most 20 times)
# what an act step may allow the bot to do (live names); never typing, never another app, never files
# screen_tap is by id, text or label only: taps by position are never allowed in an ask (an icon-only Send button
# could slip past the commit-word check), so there is no screen_tap:raw
ASK_ALLOW = ("screen_tap", "screen_swipe", "screen_scroll", "screen_wait", "device_press:back",
             "device_press:enter", "device_press:escape")
ASK_CONTEXT = {"steps_back", "vars", "rows", "files"}
# a choose step never picks who a message goes to (lint)
RECIPIENT_RE = re.compile(r"(?i)(contact|recipient|conversation|chat_?list|to_field|address_?book|people_?picker|"
                          r"\u6536\u4ef6\u4eba|\u8054\u7cfb\u4eba|\u806f\u7d61\u4eba|\u4f1a\u8bdd|\u6703\u8a71)")
# A shortcut only says what Bot Phone does on the phone:
# after_handoff / consumer are gone: they are refused like any unknown key.
PLACEHOLDERS = {"todo", "tbd", "n/a", "na", "none", "-", "...", "x", "test", "goal", "success", "steps", "same"}


def _words(s) -> int:
    return len(re.findall(r"[^\W_]{2,}", s or "", re.UNICODE))


def check_intent(raw) -> tuple:
    """-> (normalized intent or None, problems). goal >= 4 words, success >= 3 words, steps >= 2 plain steps."""
    probs = []
    if raw is None:
        return None, ["intent is required: {goal: why this task exists (at least 4 words), success: what a good run "
                      "ends with, in plain words, steps: the plain step-by-step description the list implements (at "
                      "least 2), notes and constraints optional}. It is kept with every version as the source of truth "
                      "(see step_list_reference)"]
    if not isinstance(raw, dict):
        return None, ["intent is an object {goal, success, steps, notes, constraints}"]
    bad = set(raw) - set(INTENT_KEYS)
    if bad:
        probs.append("intent: unknown keys %s (it has %s)" % (", ".join(sorted(str(k)[:20] for k in bad)),
                                                              ", ".join(INTENT_KEYS)))
    out = {}

    def text(k, lo_words, hi, need=True):
        v = raw.get(k)
        if isinstance(v, list) and k == "success" and all(isinstance(x, str) for x in v):
            v = "; ".join(x.strip() for x in v if x.strip())
        if v is None or (isinstance(v, str) and not v.strip()):
            if need:
                probs.append("intent.%s is required" % k)
            return
        if not isinstance(v, str) or len(v) > hi:
            probs.append("intent.%s is text, at most %d characters" % (k, hi))
            return
        v = " ".join(v.split())
        if v.lower().strip(" .") in PLACEHOLDERS or _words(v) < lo_words:
            probs.append("intent.%s is too short to say anything: at least %d words in plain language" % (k, lo_words))
            return
        out[k] = v
    text("goal", 4, 500)
    text("success", 3, 600)
    st = raw.get("steps")
    if isinstance(st, str):
        st = [x.strip(" -*\t") for x in re.split(r"\n|(?:^|\s)\d+[.)]\s", st) if x.strip(" -*\t")]
    if not isinstance(st, list) or not st:
        probs.append("intent.steps is required: the plain step-by-step description (a list of short sentences)")
    elif len(st) > 60 or not all(isinstance(x, str) and 0 < len(x) <= 300 for x in st):
        probs.append("intent.steps is a list of at most 60 sentences of at most 300 characters")
    else:
        st = [" ".join(x.split()) for x in st]
        if len(st) < 2 or sum(_words(x) for x in st) < 6 or any(x.lower().strip(" .") in PLACEHOLDERS for x in st):
            probs.append("intent.steps is too short: at least 2 plain steps that say what is done (6+ words in all)")
        else:
            out["steps"] = st
    text("notes", 1, 1000, need=False)
    cs = raw.get("constraints")
    if cs is not None:
        if isinstance(cs, str):
            cs = [cs]
        if not isinstance(cs, list) or len(cs) > 20 or not all(isinstance(x, str) and 0 < len(x) <= 300 for x in cs):
            probs.append("intent.constraints is a list of at most 20 short sentences")
        elif cs:
            out["constraints"] = [" ".join(x.split()) for x in cs]
    jd = raw.get("judgment")
    if jd is not None:  # what the AI decides in this shortcut, in the bot's words
        if isinstance(jd, str):
            jd = [jd]
        if not isinstance(jd, list) or len(jd) > 20 or not all(isinstance(x, str) and 0 < len(x) <= 300 for x in jd):
            probs.append("intent.judgment is a list of at most 20 short sentences (what the AI decides in a judge step)")
        elif jd:
            out["judgment"] = [" ".join(x.split()) for x in jd]
    return (out if not probs else None), probs
MAX_SUMS = 10
# names the generated code uses itself: a step list may not name a value like this
CODE_NAMES = {"S", "ctx", "pulled", "run", "got", "row", "done"}
CODE_PREFIX = re.compile(r"^(seen_|sum_|done_|row_|[irj]\d+$)")
SCREEN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,100}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,160}$")
PKG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
EXT_RE = re.compile(r"^(\.[a-z0-9]{1,8})?$")
PRINTABLE = re.compile(r"^[^\x00-\x1f\x7f]{1,120}$")
RELATIVE_DATE = re.compile(r"^today(-(\d{1,2}))?$")
# a pull's / script step's duplicates: look_alike (the
# default: the same bytes, or the same picture by pHash and dHash) or same_bytes (only exact copies are dropped)
DUPLICATES = ("look_alike", "same_bytes")
DUPLICATES_WHY = ("duplicates is \"look_alike\" (the default: a file with the same bytes as one this run kept, or the "
                  "same picture by its perceptual hashes, is dropped) or \"same_bytes\" (only exact copies are dropped: "
                  "two near-identical shots are both kept)")
MAX_SCRIPT_DIRS = 5
SINCE_OK = "since_last_ok"  # a date input: the day of the shortcut's last fully good run (resolved at run start)
SINCE_LAST = "since_last_run"  # a date input: the day the last run of this task looked at (14 days back the first time)
STEP_KEYS = {
    "wait": {"screen", "id", "text", "timeout_s"},
    "wait_for_screen": {"screen", "id", "text", "timeout_s"},  # the live command's name; same step as wait
    "tap_id": {"id", "text", "nth", "label", "raw", "in"},  # the live command's name; tap by id, falling back to text
    "dismiss": set(),  # one look for a known popup (the on_unexpected rules); live: POST /do {do: dismiss, rules}
    "start": {"fresh"},
    "tap": {"id", "text", "text_input", "desc", "nth", "x", "y", "label", "item", "raw", "in"},
    "for_each": {"id", "max", "steps", "as", "date", "year_id", "since", "scroll", "match", "in", "order", "dedupe",
                 "stop_before", "next", "skip_if", "only_if", "direction", "relative_days"},
    "read_number": {"id", "as"},
    "wait_any": {"any", "timeout_s", "as"},  # wait until one of 2-8 elements shows; as = which one (1, 2, ...)
    "read_text": {"id", "match", "in", "as", "pattern", "date", "optional"},
    "scroll_until": {"id", "text", "contains", "max_swipes", "direction", "in"},
    "swipe": {"from", "to", "ms", "raw"},
    "key": {"key"},
    "type": {"input", "field"},
    "login": {"login"},  # fill_login: a saved login by label (kept by the host); the value never enters the task
    "pause": {"s"},
    "pull": {"dir", "ext", "expect", "date", "name", "time", "pattern", "time_by", "nn", "time_default", "wait_s",
             "retry_tap", "hold", "duplicates"},
    # a bot-written script run in the scripts sandbox
    "script": {"code", "as", "timeout_s", "duplicates", "dirs"},
    "repeat": {"times", "until_screen", "steps"},
    "if_screen": {"screen", "then", "else"},
    # cases arrive as steps: [{"do": "case", "answer": a, "steps": [...]}] (vocab.translate_steps turns the submitted
    # cases: {answer: [steps]} into this, so every walk over nested steps sees them)
    "judge": {"question", "answers", "steps"},
    # ask the account's own bot; cases arrive as steps like judge
    "ask_bot": {"kind", "question", "answers", "default", "check", "context", "allow", "wait_min", "max_per_run",
                "exact_from_screen", "steps"},
    "launch": set(),
}
ACTION_KINDS = ("tap", "swipe", "key", "type", "login", "pull", "scroll_until")
BLOCKS = ("repeat", "if_screen", "for_each", "judge", "ask_bot")


RAW_TAP = " [flagged: raw tap; tap_id is steadier]"
RAW_TAP_IDS = " [flagged: done as a raw tap; drafted as a tap on its id]"
RAW_SWIPE = " [flagged: raw swipe; scroll_until is steadier]"


class StepListError(Exception):
    def __init__(self, problems: list):
        super().__init__("; ".join(problems[:5]))
        self.problems = problems


class RewriteNeeded(StepListError):
    """The list is valid but uses raw or polling patterns the high-level commands replace (lint.gate_list)."""


def _int(v, lo, hi):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def key_name(k) -> str:
    """'BACK' / 'KEYCODE_BACK' -> 'KEYCODE_BACK' ('' if not a key a saved task may press)."""
    if not isinstance(k, str):
        return ""
    k = k.strip().upper()
    k = k if k.startswith("KEYCODE_") else "KEYCODE_" + k
    return k if k in CHECK.BOT_KEYS else ""


# ---- 1. validate ---------------------------------------------------------------------------------------------------
def neutral_rules(rules, to_engine: bool):
    """on_unexpected dismiss rules / live rules: {id | text | label} | {screen, button: "back"} (neutral) <->
    {id | text | desc} | {screen, key: BACK} (the engine's)."""
    if not isinstance(rules, list):
        return rules
    out = []
    for r_ in rules:
        if not isinstance(r_, dict):
            out.append(r_)
            continue
        r2 = dict(r_)
        if to_engine:
            if "label" in r2:
                r2["desc"] = r2.pop("label")
            if "button" in r2:
                b = r2.pop("button")
                r2["key"] = "BACK" if b == "back" else b
        else:
            if "desc" in r2:
                r2["label"] = r2.pop("desc")
            if "key" in r2:
                k = r2.pop("key")
                r2["button"] = "back" if str(k).upper() in ("BACK", "KEYCODE_BACK") else k
        out.append(r2)
    return out


def to_engine_list(lst) -> dict:
    """A submitted list in the neutral names (botphone_steps/vocab.py) -> the engine's input form; StepListError names every
    old name or misplaced tool."""
    if not isinstance(lst, dict) or not isinstance(lst.get("steps"), list):
        return lst
    steps, probs = V.translate_steps(lst["steps"])
    ou = lst.get("on_unexpected")
    if isinstance(ou, dict) and isinstance(ou.get("dismiss"), list):
        for r_ in ou["dismiss"]:
            if isinstance(r_, dict) and ({"desc", "key"} & set(r_)):
                probs.append("on_unexpected.dismiss: rules are {id | text | label: what to tap} or {screen, button: "
                             "\"back\"} (desc and key were renamed)")
                break
        lst = dict(lst, on_unexpected=dict(ou, dismiss=neutral_rules(ou["dismiss"], True)))
    if probs:
        raise StepListError(probs)
    return dict(lst, steps=steps)


def validate(lst, require_intent: bool = True, require_launch: bool = True, engine: bool = False) -> dict:
    """A submitted (or derived) step list -> the normalized list. Raises StepListError with every problem found (a
    value of the wrong type is a problem too, never a server error). Submitted lists use the neutral names
    (botphone_steps/vocab.py; engine=True: the engine's own input form, for the live commands' internal calls)."""
    try:
        if not engine:
            lst = to_engine_list(lst)
        if isinstance(lst, dict) and isinstance(lst.get("steps"), list):
            steps, fprobs = fold_file_steps(lst["steps"])
            if fprobs:
                raise StepListError([V.words(p) for p in fprobs] if not engine else fprobs)
            lst = dict(lst, steps=steps)
        if engine:
            return _validate(lst, require_intent, require_launch)
        try:
            return _validate(lst, require_intent, require_launch)
        except StepListError as e:
            e.problems = [V.words(p) for p in e.problems]
            e.args = ("; ".join(e.problems[:5]),)
            raise
    except StepListError:
        raise
    except Exception as e:  # noqa: BLE001 - a malformed list is the bot's problem to fix, said as one
        raise StepListError(["the list has a value of the wrong type (%s); see the step-list reference (the MCP tool step_list_reference)" % type(e).__name__])


# ---- the fixed file tools as steps: rename_files + set_file_date --------------------
RENAME_KEYS = {"do", "files", "date", "name", "pattern", "intent", "note"}
SETDATE_KEYS = {"do", "files", "from_name", "time", "intent", "note"}
RUN_FILES = {"run": "this"}


def fold_file_steps(steps, at="steps") -> tuple:
    """The live tools rename_files and set_file_date as saved steps, on the files of the pull right before them
    (files: {run: this} or left out): pull, rename_files {date, name, pattern}, set_file_date {from_name, time}. They
    are compiled as that pull's date options (one checked code path, botphone_steps/filedates.py). Stored drafts and
    public keep the pull-with-date form (lint, plans and older drafts read it); unfold_file_steps gives the
    three-step view. In a saved list the two go together (the run names and dates a batch at once); the zone
    is the list's time_zone; NN continues after what the task already delivered (no start_nn). -> (steps, problems)."""
    out, probs = [], []
    if not isinstance(steps, list):
        return steps, probs
    i = 0
    while i < len(steps):
        s = steps[i]
        where = "%s[%d]" % (at, i)
        if isinstance(s, dict):
            s = dict(s)
            for k in ("steps", "then", "else"):
                if isinstance(s.get(k), list):
                    s[k], p2 = fold_file_steps(s[k], "%s.%s" % (where, k))
                    probs += p2
        do = s.get("do") if isinstance(s, dict) else None
        if do == "set_file_date":
            probs.append("%s: set_file_date goes right after rename_files (a pull, then rename_files, then "
                         "set_file_date: the files get their name and date together)" % where)
        elif do == "rename_files":
            nxt = steps[i + 1] if i + 1 < len(steps) and isinstance(steps[i + 1], dict) else {}
            prev = out[-1] if out and isinstance(out[-1], dict) else {}
            bad = (set(s) - RENAME_KEYS) | (set(nxt) - SETDATE_KEYS if nxt.get("do") == "set_file_date" else set())
            if bad:
                probs.append("%s: unknown keys %s (rename_files takes date, name, pattern; set_file_date from_name, "
                             "time; the zone is the list's time_zone)" % (where, ", ".join(sorted(str(k)[:20] for k in bad))))
            elif prev.get("do") != "pull" or {"date", "name", "pattern", "time"} & set(prev):
                probs.append("%s: rename_files works on the files of the pull right before it (a pull without date)" % where)
            elif s.get("files", RUN_FILES) != RUN_FILES or nxt.get("files", RUN_FILES) != RUN_FILES:
                probs.append("%s: in a step list files is {run: \"this\"} (the pull's files) or left out" % where)
            elif nxt.get("do") != "set_file_date":
                probs.append("%s: rename_files needs set_file_date right after it in a step list (renaming alone is "
                             "not a saved step yet)" % where)
            elif nxt.get("from_name") not in (None, s.get("pattern", PATTERN_DEFAULT)):
                probs.append("%s: set_file_date from_name must be the pattern rename_files used (or left out)" % where)
            else:
                merged = dict(prev, date=s.get("date"), name=s.get("name", PULL_NAME_DEFAULT))
                if "pattern" in s:
                    merged["pattern"] = s["pattern"]
                if "time" in nxt:
                    merged["time"] = nxt["time"]
                out[-1] = merged
                i += 2
                continue
        else:
            out.append(s)
        i += 1
    return out, probs


def unfold_file_steps(s: dict) -> list:
    """A pull with date options -> [pull, file_rename, file_set_date] (the live tools' names and parameters)."""
    if s.get("do") != "pull" or not s.get("date"):
        return [s]
    pull = {k: v for k, v in s.items() if k not in ("date", "name", "pattern", "time")}
    ren = {"do": "file_rename", "files": dict(RUN_FILES), "date": s["date"], "name": s.get("name", PULL_NAME_DEFAULT),
           "intent": "name the pulled files by their date"}
    if s.get("pattern"):
        ren["pattern"] = s["pattern"]
    sd = {"do": "file_set_date", "files": dict(RUN_FILES), "from_name": s.get("pattern") or PATTERN_DEFAULT,
          "time": s.get("time", PULL_TIME_DEFAULT), "intent": "write each file's date into it"}
    return [pull, ren, sd]


def _var_ok(v, inputs) -> bool:
    """A name the list gives a value (read_number as, for_each as): new, lower_case, not one the code uses."""
    return isinstance(v, str) and bool(NAME_RE.match(v)) and v not in inputs and v not in RESERVED_INPUTS and \
        v not in CODE_NAMES and not CODE_PREFIX.match(v) and v not in CHECK.FORBIDDEN_NAMES and \
        v not in CHECK.HELPERS and v not in CHECK.SAFE_BUILTINS


def _validate(lst, require_intent: bool, require_launch: bool) -> dict:
    probs: list = []
    if not isinstance(lst, dict):
        raise StepListError(["a step list is a JSON object with app, steps and success"])
    unknown = set(lst) - {"app", "launch", "first_screen", "goal", "inputs", "steps", "success", "version",
                          "on_unexpected", "time_zone", "intent", "ask_bot"}
    if unknown:
        probs.append("unknown keys: %s" % ", ".join(sorted(str(k)[:30] for k in unknown)))
    app = lst.get("app")
    if not isinstance(app, str) or not PKG_RE.match(app) or len(app) > 120:
        probs.append("app must be the Android package name (e.g. com.example.app)")
        app = ""
    launch = lst.get("launch") or ""
    if require_launch and not launch:
        probs.append("launch is required: the app's start activity (package/.Activity, e.g. %s/.MainActivity); "
                     "current_app shows it while the app is open" % (app or "com.example.app"))
    if launch and (not isinstance(launch, str) or not launch.startswith(app + "/") or len(launch) > 200 or
                   not re.match(r"^[\w.]+/[\w.$]+$", launch)):
        probs.append("launch must be an activity of %s (package/.Activity)" % (app or "the app"))
        launch = ""
    first = lst.get("first_screen") or ""
    if first and (not isinstance(first, str) or not SCREEN_RE.match(first)):
        probs.append("first_screen must be an activity name (e.g. MainActivity)")
        first = ""
    tzn = lst.get("time_zone")
    if tzn is not None:
        ok = isinstance(tzn, str) and len(tzn) <= 60 and re.fullmatch(r"[A-Za-z_]+(/[A-Za-z0-9_+-]+){0,2}", tzn)
        try:
            ok = ok and bool(dt.datetime.now(ZoneInfo(tzn)))
        except Exception:  # noqa: BLE001 - not a zone
            ok = False
        if not ok:
            probs.append("time_zone is an IANA zone like Europe/Berlin (dated files get their time in it, and \"today\" "
                         "is that zone's day); without it: %s" % TZ_DEFAULT)
            tzn = None
    ask_cfg = None  # list-level ask_bot settings: off unless the list says so
    if lst.get("ask_bot") is not None:
        ab = lst["ask_bot"]
        if not isinstance(ab, dict) or set(ab) - {"recover", "wait_min"} or \
                not isinstance(ab.get("recover", False), bool) or \
                (ab.get("wait_min") is not None and not _int(ab.get("wait_min"), 1, ASK_WAIT_MAX_MIN)):
            probs.append("ask_bot is {recover: true | false, wait_min: 1-%d}: recover asks your bot when a step fails "
                         "(off by default)" % ASK_WAIT_MAX_MIN)
        else:
            ask_cfg = {k: ab[k] for k in ("recover", "wait_min") if ab.get(k) is not None}
    intent = None
    if require_intent or lst.get("intent") is not None:
        intent, iprobs = check_intent(lst.get("intent"))
        probs.extend(iprobs)
    goal = lst.get("goal") or ""
    if not goal and intent:
        goal = intent["goal"][:300]
    if not isinstance(goal, str) or len(goal) > 300:
        probs.append("goal is text, at most 300 characters")
        goal = ""
    inputs = {}
    raw_inputs = lst.get("inputs") or {}
    if not isinstance(raw_inputs, dict) or len(raw_inputs) > 10:
        probs.append("inputs is an object of at most 10 inputs")
        raw_inputs = {}
    for k, v in raw_inputs.items():
        if isinstance(k, str) and k in RESERVED_INPUTS:
            probs.append(CHECK.reserved_why(k))
            continue
        if not isinstance(k, str) or not NAME_RE.match(k):
            probs.append("input %s: input names are lower_case words (a-z, 0-9, _; starting with a letter)" % str(k)[:30])
            continue
        if not isinstance(v, dict) or set(v) - {"type", "note", "format", "default", "window"} or \
                v.get("type", "text") not in INPUT_TYPES:
            probs.append("input %s: {type: text|date|number, note, format, default, window}" % k)
            continue
        spec = {"type": v.get("type", "text")}
        if "window" in v:  # true = only says WHEN (which days), not WHAT is read: not in the settings key
            if not isinstance(v["window"], bool):
                probs.append("input %s: window is true or false" % k)
            elif v["window"]:
                spec["window"] = True
        if v.get("note"):
            if not isinstance(v["note"], str) or len(v["note"]) > 200:
                probs.append("input %s: note is at most 200 characters" % k)
            else:
                spec["note"] = v["note"]
        if spec["type"] == "date":
            fmt = v.get("format", "YYYY-MM-DD")
            if fmt not in DATE_FORMATS:
                probs.append("input %s: format is one of %s" % (k, ", ".join(DATE_FORMATS)))
            spec["format"] = fmt
        elif "format" in v:
            probs.append("input %s: only dates have a format" % k)
        if "default" in v:
            if not valid_input(spec, v["default"]):
                probs.append("input %s: the default is not a valid %s" % (k, spec["type"]))
            else:
                spec["default"] = v["default"]
        inputs[k] = spec
    dismiss = []
    ou = lst.get("on_unexpected")
    if ou is not None:
        if not isinstance(ou, dict) or set(ou) - {"dismiss", "otherwise", "system_dialogs"} or \
                ou.get("otherwise", "stop") != "stop" or not isinstance(ou.get("dismiss", []), list) or \
                len(ou.get("dismiss", [])) > MAX_DISMISS or not isinstance(ou.get("system_dialogs", True), bool):
            probs.append("on_unexpected is {dismiss: [up to %d popups], otherwise: \"stop\", system_dialogs: true | "
                         "false}: known popups are dismissed, Android's permission dialogs are closed with Back "
                         "(system_dialogs, default true), any other unexpected screen stops the run and reports it"
                         % MAX_DISMISS)
        else:
            for i, r in enumerate(ou.get("dismiss", [])):
                at = "on_unexpected.dismiss[%d]" % i
                if isinstance(r, dict) and set(r) == {"screen", "key"} and key_name(r["key"]) == "KEYCODE_BACK" and \
                        isinstance(r["screen"], str) and SCREEN_RE.match(r["screen"]):
                    dismiss.append(["back_on", r["screen"]])
                elif isinstance(r, dict) and len(r) == 1 and next(iter(r)) in ("id", "text", "desc"):
                    k, v = next(iter(r.items()))
                    if not isinstance(v, str) or not (ID_RE if k == "id" else PRINTABLE).match(v):
                        probs.append("%s: %s is a short string" % (at, k))
                    elif CHECK.DESTRUCTIVE.search(v):
                        probs.append("%s: a popup is never dismissed with a delete or reset button" % at)
                    else:
                        dismiss.append([k, v])
                else:
                    probs.append("%s: a popup is {id | text | desc: what to tap} or {screen, key: BACK}" % at)
    numbers = {}  # read_number name -> the for_each loops it is inside (its value is per item there)
    texts = {}    # read_text name -> the for_each loops it is inside
    dated = {}    # read_text name with date (the text read as a date, YYYY-MM-DD) -> the for_each loops it is inside
    loops = {}    # for_each var -> {id, as, date, keyed}
    named = set()  # for_each as names
    count = [0]
    judges = [0]  # judge steps in the list (MAX_JUDGES)
    asks = [0]    # ask_bot steps in the list (MAX_ASKS)

    def ask_step(s, at, sub_steps):
        """An ask_bot step -> its normalized fields, or None (problems added)."""
        bad0 = len(probs)
        kind = s.get("kind", "choose")
        if kind not in ASK_KINDS:
            probs.append("%s: ask_bot kind is choose (pick one of answers), verify (matches / differs) or act (do "
                         "allowed actions, then done)" % at)
            return None
        q = s.get("question")
        if not isinstance(q, str) or not QUESTION_RE.match(" ".join(q.split()) or "") or _words(q) < 3:
            probs.append("%s: ask_bot needs a question: a plain question of 8-300 characters (at least 3 words) your "
                         "bot answers from the screen" % at)
            return None
        n = {"kind": kind, "question": " ".join(q.split())}
        ans = s.get("answers")
        exact = s.get("exact_from_screen")
        if exact is not None and not isinstance(exact, bool):
            probs.append("%s: exact_from_screen is true or false" % at)
            return None
        if exact and (kind != "choose" or ans is not None or "default" in s or s.get("steps")):
            probs.append("%s: exact_from_screen goes only with kind choose, without answers, default or cases: the "
                         "answer is one of the exact labels on the screen (else the step fails)" % at)
            return None
        if exact:
            n["exact_from_screen"] = True
        elif kind == "choose":
            if not isinstance(ans, list) or not 2 <= len(ans) <= MAX_ANSWERS or \
                    not all(isinstance(a, str) and ANSWER_RE.match(a) for a in ans) or len(set(ans)) != len(ans):
                probs.append("%s: ask_bot answers is a list of 2-%d different short lower_case names" % (at, MAX_ANSWERS))
                return None
            n["answers"] = list(ans)
        elif kind == "verify":
            if ans is not None and ans != ASK_VERIFY_ANSWERS:
                probs.append("%s: a verify step's answers are always [\"matches\", \"differs\"] (leave answers out)" % at)
                return None
            n["answers"] = list(ASK_VERIFY_ANSWERS)
        elif ans is not None:
            probs.append("%s: an act step has no answers: the bot does allowed actions, then done or give_up" % at)
            return None
        if "default" in s:
            if kind != "choose" or s["default"] not in n.get("answers", []):
                probs.append("%s: default goes only with kind choose and is one of its answers (used when the bot does "
                             "not answer in time)" % at)
                return None
            n["default"] = s["default"]
        chk = s.get("check")
        if chk is not None:
            ok = isinstance(chk, dict) and chk and set(chk) <= {"id", "text", "text_re", "screen"} and all(
                isinstance(v, str) and 0 < len(v) <= 160 for v in chk.values())
            if ok and "text_re" in chk:
                try:
                    re.compile(chk["text_re"])
                except re.error:
                    ok = False
            if ok and "screen" in chk and not SCREEN_RE.match(chk["screen"]):
                ok = False
            if not ok:
                probs.append("%s: check is what the bot confirms: {id, text | text_re} or {screen}" % at)
                return None
            n["check"] = dict(chk)
        elif kind in ("act", "verify"):
            probs.append("%s: an %s step needs check: what must be on the screen when it is done ({id, text} or "
                         "{screen})" % (at, kind))
            return None
        cx = s.get("context")
        if cx is not None:
            ok = isinstance(cx, dict) and not (set(cx) - ASK_CONTEXT) and \
                (cx.get("steps_back") is None or _int(cx.get("steps_back"), 0, 3)) and \
                all(isinstance(cx.get(k, False), bool) for k in ("rows", "files")) and \
                (cx.get("vars") is None or (isinstance(cx["vars"], list) and len(cx["vars"]) <= 10 and
                                            all(isinstance(v, str) and NAME_RE.match(v) for v in cx["vars"])))
            if not ok:
                probs.append("%s: context is {steps_back: 0-3, vars: [names], rows: true|false, files: true|false}" % at)
                return None
            n["context"] = {k: cx[k] for k in ("steps_back", "vars", "rows", "files") if cx.get(k) not in (None, False)}
        al = s.get("allow")
        if kind != "act":
            if al:
                probs.append("%s: allow goes only with kind act (choose and verify only answer)" % at)
                return None
        else:
            if not isinstance(al, list) or not al or len(al) > 12:
                probs.append("%s: an act step needs allow: what the bot may do, from %s (and {commit: {id}} for one "
                             "Send/Post-like button)" % (at, ", ".join(ASK_ALLOW)))
                return None
            out_al = []
            for e in al:
                if isinstance(e, str) and re.search(r"type|text_input|app_open|install|delete|file", e):
                    probs.append("%s: allow never includes typing, other apps or files (%s)" % (at, e[:30]))
                    return None
                if isinstance(e, str) and e in ASK_ALLOW:
                    out_al.append(e)
                elif isinstance(e, dict) and set(e) == {"commit"} and isinstance(e["commit"], dict) and \
                        len(e["commit"]) == 1 and next(iter(e["commit"])) in ("id", "text", "desc") and \
                        isinstance(next(iter(e["commit"].values())), str) and \
                        0 < len(next(iter(e["commit"].values()))) <= 160:
                    out_al.append({"commit": dict(e["commit"])})
                else:
                    probs.append("%s: allow entries are %s or {commit: {id | text | desc}}" % (at, ", ".join(ASK_ALLOW)))
                    return None
            n["allow"] = out_al
        for k, lo, hi in (("wait_min", 1, ASK_WAIT_MAX_MIN), ("max_per_run", 1, ASK_PER_STEP_MAX)):
            if s.get(k) is not None:
                if not _int(s.get(k), lo, hi):
                    probs.append("%s: %s is %d-%d" % (at, k, lo, hi))
                    return None
                n[k] = s[k]
        cs = s.get("steps") or []
        if kind == "act" and cs:
            probs.append("%s: an act step has no cases (the run goes on after it)" % at)
            return None
        if not isinstance(cs, list) or not all(isinstance(c, dict) and c.get("do") == "case" and
                                               set(c) <= {"do", "answer", "steps"} for c in cs):
            probs.append("%s: ask_bot cases is {answer: [steps]} (the steps to do for that answer)" % at)
            return None
        n["steps"] = []
        seen_a = set()
        for c in cs:
            a = c.get("answer")
            if a not in n.get("answers", []) or a in seen_a:
                probs.append("%s: ask_bot cases: %s is not one of its answers (or comes twice)" % (at, str(a)[:30]))
                continue
            seen_a.add(a)
            sub = sub_steps(c.get("steps"), "%s.cases.%s" % (at, a))
            if not sub:
                probs.append("%s: ask_bot cases.%s needs steps (or leave that answer out of cases)" % (at, a))
                continue
            flat = list(walk(sub))
            if any(x["do"] == "ask_bot" for x in flat):
                probs.append("%s: cases.%s: an ask_bot inside another's cases is not allowed" % (at, a))
                continue
            if kind == "choose" and any(x["do"] == "tap" and RECIPIENT_RE.search(
                    " ".join(str(x.get(k) or "") for k in ("id", "text", "desc", "label"))) for x in flat):
                probs.append("%s: cases.%s taps a contact, conversation or recipient: a bot's answer never chooses who "
                             "a message goes to" % (at, a))
                continue
            if a == n.get("default") and any(x["do"] in ("type", "pull") or (x["do"] == "tap" and CHECK.DESTRUCTIVE.search(
                    " ".join(str(x.get(k) or "") for k in ("id", "text", "desc", "label")))) or
                    (x["do"] == "tap" and CHECK.commit_like(str(x.get("id") or ""), str(x.get("text") or ""),
                                                            str(x.get("desc") or x.get("label") or "")))
                    for x in flat):
                probs.append("%s: the default answer %s is used when nobody answers, so its case may not type, pull, or "
                             "tap a Send/Post/Pay/Delete-like button" % (at, a))
                continue
            n["steps"].append({"do": "case", "answer": a, "steps": sub})
        return None if len(probs) > bad0 else n
    scripts = []  # script steps in walk order: (their as or None); and pulls with hold: walk order marks
    order = []    # ("hold" | "script", at) in walk order: a held pull needs a script step after it

    def in_of(s, at, items):
        """`in` (for_each, tap_id, scroll_until; botphone_steps/uisel.py): only the elements inside one section count.
        -> (normalized or None, problem or None). {heading: "row"} needs a for_each with as around it; the
        normalized form remembers which (row_of "<var>|<row id>", left out again by public)."""
        sec = s.get("in")
        if sec is None:
            return None, None
        keyed = [x for x in items if loops[x.split("|")[0]]["keyed"]]
        why = U.section_problem(sec, allow_row=bool(keyed))
        if why:
            return None, "%s: %s" % (at, why)
        out = {k: sec[k] for k in ("container", "heading", "until", "nth") if k in sec and not (k == "nth" and sec[k] == 1)}
        if sec.get("heading") == "row":
            out["row_of"] = keyed[-1]
        return out, None

    def generic_for_each(s, at, items, depth):
        """for_each over a selector: {match | id, in, order, dedupe, scroll, max, stop_before,
        as, steps}. Not with date / year_id / since (those walk dated rows by id)."""
        if {"date", "year_id", "since"} & set(s):
            probs.append("%s: date, year_id and since go with a for_each by id (dated rows), not with match / in" % at)
            return None
        if ("match" in s) == ("id" in s):
            probs.append("%s: a for_each with in / order / dedupe / stop_before takes match (a selector) or id, one "
                         "of them" % at)
            return None
        sel = s["match"] if "match" in s else {"id": s["id"]}
        why = U.selector_problem(sel, "match")
        if why:
            probs.append("%s: %s" % (at, why))
            return None
        n = {"do": "for_each", "var": "i%d" % (depth + 1), "match": sel}
        if "in" in s:
            sec, why = in_of(s, at, items)
            if why:
                probs.append(why)
                return None
            n["in"] = sec
        if s.get("order", "screen") not in ("screen", "reverse"):
            probs.append("%s: order is screen (rows top to bottom, each left to right) or reverse" % at)
            return None
        if s.get("order") == "reverse":
            n["order"] = "reverse"
        if s.get("direction", "down") not in ("down", "right"):
            probs.append("%s: direction is down (scroll the list or section up for more) or right (a sideways strip, "
                         "e.g. thumbnails: swipe it right to left for more)" % at)
            return None
        if s.get("direction") == "right":
            if not (s.get("in") or {}).get("container"):
                probs.append("%s: direction right goes with in: {container: ...} (the strip that scrolls sideways)" % at)
                return None
            n["direction"] = "right"
        if {"skip_if", "only_if"} & set(s):
            probs.append("%s: skip_if / only_if go with a for_each over rows by id with as (not with match / in)" % at)
            return None
        if s.get("dedupe", "position") not in ("position", "bounds", "text"):
            probs.append("%s: dedupe is position (its place in the content, steady while scrolling), bounds (its "
                         "place on the screen, no scrolling) or text" % at)
            return None
        if s.get("dedupe", "position") != "position":
            n["dedupe"] = s["dedupe"]
        if s.get("scroll") is not None:
            if not _int(s["scroll"], 1, MAX_SWIPES) or n.get("dedupe") == "bounds":
                probs.append("%s: scroll is 1-%d swipes in all inside the section (not with dedupe: bounds)"
                             % (at, MAX_SWIPES))
                return None
            n["scroll"] = s["scroll"]
        if s.get("stop_before") is not None:
            why = U.selector_problem(s["stop_before"], "stop_before")
            if why:
                probs.append("%s: %s" % (at, why))
                return None
            n["stop_before"] = s["stop_before"]
        if s.get("max") is not None:
            if not _int(s["max"], 1, MAX_TIMES):
                probs.append("%s: for_each max is optional; when given, 1-%d items" % (at, MAX_TIMES))
                return None
            n["max"] = s["max"]
        lp = {"id": None, "as": None, "date": None, "keyed": False, "generic": True}
        if s.get("as") is not None:
            if not _var_ok(s["as"], inputs) or s["as"] in numbers or s["as"] in named:
                probs.append("%s: for_each as is a new lower_case name for the item's text (not an input or another "
                             "value)" % at)
                return None
            n["as"] = lp["as"] = s["as"]
            named.add(s["as"])
        loops[n["var"]] = lp
        n["steps"] = steps_of(s.get("steps"), depth + 1, at + ".steps", items + (n["var"] + "|",))
        if not n["steps"]:
            probs.append("%s: for_each needs steps" % at)
        return n

    def next_of(nxt, at, with_in):
        """A viewer loop's next: a button (a selector, tapped) -> {match: sel}, or a swipe -> {swipe: left | right |
        up | down | {from: [x, y], to: [x, y]}}; either may add retries (0-5, default 2) and retry_wait_s (0.5-5 s,
        default 1.5): kept only when given. -> (normalized or None, problem or None)."""
        shape = ("%s: next is the button that turns the page (a selector, e.g. {\"id\": \"btn_next\"}) or a swipe: "
                 "{\"swipe\": \"left\" | \"right\" | \"up\" | \"down\"} (the way the finger moves, across the screen or "
                 "the loop's in container) or {\"swipe\": {\"from\": [x, y], \"to\": [x, y]}} (fractions 0-1 of the screen "
                 "or the in container, or pixels); either may add retries (0-5) and retry_wait_s (0.5-5)" % at)
        if not isinstance(nxt, dict):
            return None, shape
        opts = {}
        if "retries" in nxt:
            if not _int(nxt["retries"], 0, 5):
                return None, "%s: next retries is 0-5 (turns tried again when the page does not change; default 2)" % at
            opts["retries"] = nxt["retries"]
        if "retry_wait_s" in nxt:
            v = nxt["retry_wait_s"]
            if not (isinstance(v, (int, float)) and not isinstance(v, bool) and 0.5 <= v <= 5):
                return None, "%s: next retry_wait_s is 0.5-5 seconds (default 1.5)" % at
            opts["retry_wait_s"] = v
        if "confirm" in nxt:  # a look-alike page is confirmed by the saved file's bytes
            if nxt["confirm"] != "saved_file":
                return None, ("%s: next confirm is \"saved_file\": a turn the screen check calls 'no change' still counts "
                              "as a page when the file this loop's pull saves next has new bytes (a look-alike photo); "
                              "the same bytes as before end the loop" % at)
            opts["confirm"] = "saved_file"
        if "ms" in nxt:  # the first try's swipe speed (retries still try the other speeds)
            if "swipe" not in nxt or not _int(nxt["ms"], 100, 2000):
                return None, "%s: next ms is the swipe's speed, 100-2000 ms (only with a swipe; default 350)" % at
            opts["ms"] = nxt["ms"]
        nxt = {k: v for k, v in nxt.items() if k not in ("retries", "retry_wait_s", "ms", "confirm")}
        if "swipe" not in nxt:
            why = U.selector_problem(nxt, "next")
            if why:
                return None, "%s (%s)" % (shape, why)
            if with_in:
                return None, "%s: in goes with a swipe next (where to swipe), not a button" % at
            return dict(nxt, **opts), None
        if set(nxt) != {"swipe"}:
            return None, shape
        sw = nxt["swipe"]
        if sw in ("left", "right", "up", "down"):
            return dict({"swipe": sw}, **opts), None
        num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
        if not (isinstance(sw, dict) and set(sw) == {"from", "to"} and
                all(isinstance(sw[k], list) and len(sw[k]) == 2 and all(num(v) for v in sw[k]) for k in ("from", "to"))):
            return None, shape
        vs = sw["from"] + sw["to"]
        frac = all(0 <= v <= 1 for v in vs) and any(isinstance(v, float) for v in vs) or all(v in (0, 1) for v in vs)
        pix = all(isinstance(v, int) and 0 <= v <= 10000 for v in vs)
        if not (frac or pix):
            return None, "%s: swipe from / to are all fractions 0-1 (e.g. [0.9, 0.5]) or all whole pixels 0-10000" % at
        if vs[:2] == vs[2:]:
            return None, "%s: swipe from and to are the same point" % at
        return dict({"swipe": {"from": list(sw["from"]), "to": list(sw["to"])}}, **opts), None

    def viewer_for_each(s, at, items, depth):
        """for_each with next and no date: the pages of a viewer, turned by a button or a swipe. id (the
        element that tells the pages apart, e.g. a counter) is optional: without it the whole screen does (its
        elements and its pixels, not the status bar). {id?, as?, next, in?, max, steps}."""
        extra = set(s) - {"do", "id", "as", "next", "in", "max", "steps", "intent", "note"}
        if {"since", "year_id"} & extra:
            probs.append("%s: a paged for_each with since or year_id needs date (one day per page: its id is the date "
                         "heading); without date, next turns the pages of a viewer" % at)
            return None
        if extra:
            probs.append("%s: a viewer for_each (next without date) takes id, as, next, in, max and steps (not %s)"
                         % (at, ", ".join(sorted(extra))))
            return None
        n = {"do": "for_each", "var": "i%d" % (depth + 1)}
        if s.get("id") is not None:
            if not isinstance(s["id"], str) or not ID_RE.match(s["id"]):
                probs.append("%s: id is the resource id of the element that tells the pages apart (e.g. a 3 / 13 "
                             "counter); leave it out to tell them apart by the whole screen" % at)
                return None
            n["id"] = s["id"]
        if s.get("in") is not None:
            if not (isinstance(s["in"], dict) and "container" in s["in"]):
                probs.append("%s: a viewer for_each's in is {container: selector}: the swipe goes across it" % at)
                return None
            sec, why = in_of(s, at, items)
            if why:
                probs.append(why)
                return None
            n["in"] = sec
        nx, why = next_of(s.get("next"), at, "in" in n)
        if why:
            probs.append(why)
            return None
        n["next"] = nx
        if s.get("max") is not None:
            if not _int(s["max"], 1, MAX_TIMES):
                probs.append("%s: for_each max is optional; when given, 1-%d pages" % (at, MAX_TIMES))
                return None
            n["max"] = s["max"]
        lp = {"id": n.get("id"), "as": None, "date": None, "keyed": False, "paged": True}
        if s.get("as") is not None:
            if "id" not in n:
                probs.append("%s: as holds the text of the loop's id; without id the pages have no text" % at)
                return None
            if not _var_ok(s["as"], inputs) or s["as"] in numbers or s["as"] in named:
                probs.append("%s: for_each as is a new lower_case name (not an input or another value)" % at)
                return None
            n["as"] = lp["as"] = s["as"]
            named.add(s["as"])
        loops[n["var"]] = lp
        n["steps"] = steps_of(s.get("steps"), depth + 1, at + ".steps", items + (n["var"] + "|" + (n.get("id") or ""),))
        if not n["steps"]:
            probs.append("%s: for_each needs steps" % at)
        if nx.get("confirm") == "saved_file":
            if n.get("id"):
                probs.append("%s: next confirm: saved_file is for a viewer told apart by the whole screen (no id): with "
                             "an id its text tells the pages apart" % at)
                return None
            if not any(x.get("do") == "pull" and x.get("duplicates") == "same_bytes" for x in walk(n["steps"] or [])):
                probs.append("%s: next confirm: saved_file needs a pull in this loop's steps with duplicates: "
                             "\"same_bytes\" (a look-alike photo must be kept, or it would read as 'did not move')" % at)
                return None
        return n

    def common_extras(s, at):
        """side_effect: true (draft checks skip it unless asked), if_input {name, equals} (the step runs only when
        that input has that value), expect_text_input (a tap only: right before it, the text box must show exactly
        that input, or the run fails without tapping). -> (normalized, problems)."""
        ex, why = {}, []
        if "side_effect" in s:
            if s["side_effect"] is not True:
                why.append("%s: side_effect is true or left out (true: draft checks skip this step unless asked with "
                           "side_effects: true)" % at)
            else:
                ex["side_effect"] = True
        if "if_input" in s:
            c = s["if_input"]
            if not isinstance(c, dict) or set(c) != {"name", "equals"} or c.get("name") not in inputs or \
                    not ((isinstance(c["equals"], str) and PRINTABLE.match(c["equals"])) or
                         (isinstance(c["equals"], int) and not isinstance(c["equals"], bool))):
                why.append("%s: if_input is {name: one of this list's inputs, equals: the value (short text or a "
                           "whole number)}: the step runs only when that input equals it" % at)
            else:
                ex["if_input"] = {"name": c["name"], "equals": c["equals"]}
        if "expect_text_input" in s:
            c = s["expect_text_input"]
            nm, fid = (c, None) if isinstance(c, str) else ((c.get("input"), c.get("id")) if isinstance(c, dict) and
                                                            set(c) <= {"input", "id"} else (None, None))
            if s.get("do") not in ("tap", "tap_id", "screen_tap"):
                why.append("%s: expect_text_input goes on a tap (e.g. the Send button)" % at)
            elif not isinstance(nm, str) or (inputs.get(nm) or {}).get("type", "text") != "text" or nm not in inputs \
                    or (fid is not None and (not isinstance(fid, str) or not ID_RE.match(fid))):
                why.append("%s: expect_text_input is the name of a text input (or {input, id: the text box}): right "
                           "before the tap, the box must show exactly that input" % at)
            else:
                ex["expect_text_input"] = nm if fid is None else {"input": nm, "id": fid}
        return ex, why

    def steps_of(xs, depth, where, items=()):
        if not isinstance(xs, list):
            probs.append("%s must be a list of steps" % where)
            return []
        out = []
        pending = [None]
        extras = [None]  # (len(out) before the step, {side_effect, if_input, expect_text_input}) of the step being read

        def flush():  # the step's intent goes on what this step added (if it was valid)
            if pending[0] and len(out) > pending[0][0]:
                out[-1]["intent"] = pending[0][1]
            pending[0] = None
            if extras[0] and len(out) > extras[0][0]:
                out[-1].update(extras[0][1])
            extras[0] = None
        for i, s in enumerate(xs):
            flush()
            if isinstance(s, dict) and ({"side_effect", "if_input", "expect_text_input"} & set(s)):
                ex, why = common_extras(s, "%s[%d]" % (where, i))
                if why:
                    probs.extend(why)
                    count[0] += 1
                    continue
                extras[0] = (len(out), ex)
            if isinstance(s, dict):
                it = s.get("intent")
                if it is None:
                    if require_intent:
                        probs.append("%s[%d]: intent is required: a few plain words on what this step is for (e.g. "
                                     "\"open the Photos tab\")" % (where, i))
                elif not isinstance(it, str) or not PRINTABLE.match(it) or len(it.strip()) < 3:
                    probs.append("%s[%d]: intent is 3-120 printable characters" % (where, i))
                else:
                    pending[0] = (len(out), " ".join(it.split()))
            count[0] += 1
            at = "%s[%d]" % (where, i)
            if count[0] > MAX_STEPS:
                probs.append("at most %d steps" % MAX_STEPS)
                return out
            if not isinstance(s, dict) or s.get("do") not in STEP_KEYS:
                probs.append("%s: each step is {\"do\": %s, ...}" % (at, "|".join(sorted(STEP_KEYS))))
                continue
            do = s["do"]
            extra = set(s) - STEP_KEYS[do] - {"do", "note", "intent", "on_fail", "side_effect", "if_input", "expect_text_input"}
            if "on_fail" in s and (where != "steps" or s["on_fail"] not in ("ask_bot", "stop") or do == "start"):
                probs.append("%s: on_fail is \"ask_bot\" or \"stop\", on a top-level step (not start): what to do when "
                             "this step fails (docs: ask_bot steps)" % at)
                continue
            if extra:
                probs.append("%s: %s takes %s (not %s)" % (at, do, ", ".join(sorted(STEP_KEYS[do])) or "nothing",
                                                         ", ".join(sorted(str(x)[:20] for x in extra))))
                continue
            if do == "wait_for_screen":
                do = "wait"
            elif do == "tap_id":
                if not s.get("id"):
                    probs.append("%s: tap_id needs id (a resource id; text is the fallback)" % at)
                    continue
                do = "tap"
            n = {"do": do}
            if s.get("on_fail"):
                n["on_fail"] = s["on_fail"]
            if s.get("raw") is not None and s["raw"] is not True:
                probs.append("%s: raw is true or left out" % at)
                continue
            if do == "dismiss":
                out.append(n)
                continue
            if do in ("start", "launch"):
                if where != "steps" or i != 0:
                    probs.append("%s: start is only the first step" % at)
                    continue
                fresh = s.get("fresh", True)
                if not isinstance(fresh, bool):
                    probs.append("%s: fresh is true (force-stop the app first) or false" % at)
                    continue
                out.append({"do": "start", "fresh": fresh})
                continue
            if do == "wait":
                if s.get("screen") is None and s.get("id") is None and s.get("text") is None:
                    probs.append("%s: wait_for_screen needs a screen (activity name), an id that must be on it, a text "
                                 "(with id: what that element shows; alone: any element shows exactly it), or several"
                                 % at)
                    continue
                if s.get("screen") is not None:
                    if not isinstance(s["screen"], str) or not SCREEN_RE.match(s["screen"]):
                        probs.append("%s: screen is an activity name" % at)
                        continue
                    n["screen"] = s["screen"]
                if s.get("id") is not None:
                    if not isinstance(s["id"], str) or not ID_RE.match(s["id"]):
                        probs.append("%s: id is a resource id" % at)
                        continue
                    n["id"] = s["id"]
                if s.get("text") is not None:
                    if not isinstance(s["text"], str) or not PRINTABLE.match(s["text"]):
                        probs.append("%s: text is 1-120 printable characters (the element shows exactly this)" % at)
                        continue
                    n["text"] = s["text"]
                if "timeout_s" in s:
                    if not _int(s["timeout_s"], 1, 60):
                        probs.append("%s: timeout_s is 1-60" % at)
                    else:
                        n["timeout_s"] = s["timeout_s"]
            elif do == "tap":
                ways = [k for k in ("text", "text_input", "desc") if s.get(k) is not None]
                has_xy = s.get("x") is not None or s.get("y") is not None
                if s.get("id") is not None:
                    if not isinstance(s["id"], str) or not ID_RE.match(s["id"]):
                        probs.append("%s: id is a resource id" % at)
                        continue
                    n["id"] = s["id"]
                for k in ("text", "desc"):
                    if s.get(k) is not None:
                        if not isinstance(s[k], str) or not PRINTABLE.match(s[k]):
                            probs.append("%s: %s is 1-120 printable characters" % (at, k))
                            continue
                        n[k] = s[k]
                if s.get("text_input") is not None:
                    if s["text_input"] not in inputs:
                        probs.append("%s: text_input %s is not one of the inputs" % (at, str(s["text_input"])[:30]))
                        continue
                    n["text_input"] = s["text_input"]
                if "text" in n and "text_input" in n:
                    probs.append("%s: text or text_input, not both" % at)
                    continue
                if has_xy:
                    if not (_int(s.get("x"), 0, 10000) and _int(s.get("y"), 0, 10000)):
                        probs.append("%s: x and y are pixels (0-10000)" % at)
                        continue
                    n["x"], n["y"] = s["x"], s["y"]
                if "nth" in s:
                    if not _int(s["nth"], 1, 50):
                        probs.append("%s: nth is 1-50" % at)
                        continue
                    n["nth"] = s["nth"]
                if s.get("in") is not None:
                    w, why = in_of(s, at, items)
                    if why or "id" not in n or ways or has_xy or s.get("item") is not None:
                        probs.append(why or "%s: in goes with a tap by id (tap_id), not item, text, desc or x/y; "
                                     "a for_each's in already scopes its item taps" % at)
                        continue
                    n["in"] = w
                if s.get("item") is not None:
                    if s["item"] is not True or not items or ways or has_xy or "nth" in n:
                        probs.append("%s: {tap, item: true} taps the current item (with id: the element with that id in "
                                     "the item's row), only inside for_each" % at)
                        continue
                    if loops[items[-1].split("|")[0]].get("paged"):
                        probs.append("%s: {tap, item: true} has no item in a paged for_each (next): each turn is a "
                                     "whole page; tap its elements by id" % at)
                        continue
                    if "id" in n and loops[items[-1].split("|")[0]].get("generic"):
                        probs.append("%s: {tap, item: true} taps the item of a for_each with match; an element in its "
                                     "row is not supported there" % at)
                        continue
                    if "id" in n and not loops[items[-1].split("|")[0]]["keyed"]:
                        probs.append("%s: {tap, item: true, id} taps in the item's row: the for_each needs as (the row's "
                                     "text) so the row is found again after the screen moves" % at)
                        continue
                    n = dict({"do": "tap", "item": items[-1]}, **({"id": n["id"]} if "id" in n else {}))
                    out.append(n)
                    continue
                if not ways and "id" not in n and not has_xy:
                    probs.append("%s: tap needs an id, text, text_input, desc or x and y" % at)
                    continue
                if s.get("label"):
                    if isinstance(s["label"], str) and PRINTABLE.match(s["label"]):
                        n["label"] = s["label"][:60]
                if has_xy or s.get("raw"):
                    n["raw"] = True  # a raw tap: flagged in the plan
            elif do == "swipe":
                fr, to = s.get("from"), s.get("to")
                if not (isinstance(fr, list) and isinstance(to, list) and len(fr) == 2 and len(to) == 2 and
                        all(_int(v, 0, 10000) for v in fr + to)):
                    probs.append("%s: swipe needs from: [x, y] and to: [x, y] in pixels" % at)
                    continue
                n["from"], n["to"] = list(fr), list(to)
                ms = s.get("ms", 300)
                if not _int(ms, 50, 5000):
                    probs.append("%s: ms is 50-5000" % at)
                    continue
                n["ms"] = ms
                n["raw"] = True  # a raw swipe: flagged in the plan (scroll_until is the steady one)
            elif do == "key":
                k = key_name(s.get("key"))
                if not k:
                    probs.append("%s: key is one of %s" % (at, ", ".join(sorted(x[8:] for x in CHECK.BOT_KEYS))))
                    continue
                n["key"] = k
            elif do == "login":
                if not isinstance(s.get("login"), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", s["login"]):
                    probs.append("%s: fill_login needs login, the label of a saved login" % at)
                    continue
                n["login"] = s["login"]
            elif do == "type":
                if s.get("input") not in inputs:
                    probs.append("%s: type needs input, one of the declared inputs (values are given per run)" % at)
                    continue
                if not isinstance(s.get("field"), str) or not ID_RE.match(s["field"]):
                    probs.append("%s: type needs field, the resource id of the field it types into" % at)
                    continue
                if CHECK.PASSWORDISH.search(s["field"]):
                    probs.append("%s: no typing into password, PIN or code fields" % at)
                    continue
                n["input"], n["field"] = s["input"], s["field"]
            elif do == "pause":
                v = s.get("s")
                if not (isinstance(v, (int, float)) and not isinstance(v, bool) and 0.1 <= v <= 30):
                    probs.append("%s: pause s is 0.1-30 seconds" % at)
                    continue
                n["s"] = round(float(v), 1)
            elif do == "pull":
                d = s.get("dir")
                if not isinstance(d, str) or not d.startswith("/sdcard/") or ".." in d.split("/") or len(d) > 200 or \
                        not re.match(r"^[\w./ -]+$", d):
                    probs.append("%s: pull dir is a folder under /sdcard/" % at)
                    continue
                ext = s.get("ext") or ""
                if not isinstance(ext, str):
                    probs.append("%s: ext is one file ending as a string, like \".jpg\" (not a list); leave it out for "
                                 "every file" % at)
                    continue
                ext = ext.lower()
                if not EXT_RE.match(ext):
                    probs.append("%s: ext is like .jpg" % at)
                    continue
                n["dir"], n["ext"] = d.rstrip("/") or d, ext
                if "expect" in s:
                    e = s["expect"]
                    if isinstance(e, str):
                        if e not in numbers or tuple(items[:len(numbers[e])]) != numbers[e]:
                            probs.append("%s: expect %s names a number a read_number step read before this pull (in "
                                         "this for_each or outside it)" % (at, e[:30]))
                            continue
                    elif not _int(e, 1, 200):
                        probs.append("%s: expect is 1-200 files, or the name of a number read_number read" % at)
                        continue
                    n["expect"] = e
                if s.get("wait_s") is not None:
                    if not _int(s["wait_s"], 1, PULL_WAIT_MAX):
                        probs.append("%s: wait_s is 1-%d: how long this pull waits for its expect files (default %d)"
                                     % (at, PULL_WAIT_MAX, PULL_WAIT_DEFAULT))
                        continue
                    n["wait_s"] = s["wait_s"]
                if s.get("retry_tap") is not None:
                    rt = s["retry_tap"]
                    if "expect" not in n or not isinstance(rt, dict) or not rt or set(rt) - {"id", "text"} or \
                            not all(isinstance(v, str) and 0 < len(v) <= 160 and PRINTABLE.match(v) for v in rt.values()) \
                            or ("id" in rt and not ID_RE.match(rt["id"])) or CHECK.DESTRUCTIVE.search(" ".join(rt.values())):
                        probs.append("%s: retry_tap is {id} and/or {text}: the element tapped once more when fewer than "
                                     "expect files arrived in wait_s (it needs expect; never a delete or reset button)"
                                     % at)
                        continue
                    n["retry_tap"] = {k: rt[k] for k in ("id", "text") if k in rt}
                if s.get("hold") is not None:
                    if s["hold"] is not True or {"name", "time", "pattern", "nn", "time_by", "time_default"} & set(s):
                        probs.append("%s: hold: true keeps this pull's files unnamed for a script step after it (bp.save "
                                     "names and dates them there); it takes dir, ext, expect, date, wait_s, retry_tap, "
                                     "not name, time, pattern, nn, time_by or time_default" % at)
                        continue
                    n["hold"] = True
                    order.append(("hold", at))
                if s.get("duplicates") is not None:
                    if s["duplicates"] not in DUPLICATES:
                        probs.append("%s: %s" % (at, DUPLICATES_WHY))
                        continue
                    if s["duplicates"] == "same_bytes":
                        n["duplicates"] = "same_bytes"
                if s.get("date") is not None:
                    own = [loops[x.split("|")[0]] for x in items]
                    by_text = s["date"] in dated and tuple(items[:len(dated[s["date"]])]) == dated[s["date"]]
                    if not (by_text or any(lp["as"] == s["date"] and lp["date"] for lp in own)):
                        probs.append("%s: date names the as of a dated for_each around this pull (rows by id, or pages "
                                     "with next) or a date screen_read read before it ({read: \"text\", date: "
                                     "\"<format>\", as}, in this for_each or outside it): every file of this pull gets "
                                     "that date" % at)
                        continue
                    n["date"] = s["date"]
                    if s.get("nn") is not None:
                        if not _int(s["nn"], 1, NN_MAX):
                            probs.append("%s: nn is 1-%d: the number this pull's first file gets ({nn} in its name; the "
                                         "others count on from it), the same every run" % (at, NN_MAX))
                            continue
                        n["nn"] = s["nn"]
                    kind = s.get("name", PULL_NAME_DEFAULT)
                    if not isinstance(kind, str) or not KIND_RE.match(kind):
                        probs.append("%s: name is a lower-case word (files are named by pattern, default "
                                     "<date>_<name>_NN)" % at)
                        continue
                    pat = s.get("pattern")
                    if pat is not None:
                        if not isinstance(pat, str) or len(pat) > 60 or not PATTERN_RE.match(pat) or \
                                "{date}" not in pat:
                            probs.append("%s: pattern is the file name without extension, made of letters, digits, _ . - "
                                         "and {date} {name} {nn}; it needs {date} (default %s). Without {nn} it names one "
                                         "file per date (a second one stops the run)" % (at, PATTERN_DEFAULT))
                            continue
                        if "{nn}" not in pat and "nn" in n:
                            probs.append("%s: nn goes with a pattern that has {nn}" % at)
                            continue
                        if pat != PATTERN_DEFAULT:
                            n["pattern"] = pat
                    tm = s.get("time", PULL_TIME_DEFAULT)
                    tv = tm.partition("/")[0] if isinstance(tm, str) else None
                    if isinstance(tm, str) and tv in texts and tv not in dated:  # "<name>" or "<name>/HH:MM"
                        rest = tm.partition("/")[2]
                        if tuple(items[:len(texts[tv])]) != texts[tv] or (rest and not TIME_RE.match(rest)) or \
                                ("/" in tm and not rest):
                            probs.append("%s: time %s names a text read_text read before this pull (in this for_each or "
                                         "outside it), optionally /HH:MM for the files after the first" % (at, tm[:40]))
                            continue
                    elif not isinstance(tm, str) or not (TIME_RE.match(tm) or SEC_TIME_RE.match(tm)):
                        probs.append("%s: time is HH:MM (the files get HH:MM:01, :02, ...), HH:MM:SS (the first file "
                                     "at exactly that time, the others a second apart), HH:MM/HH:MM (the first file at "
                                     "the first time, the others at the second), or the name of a time screen_read read "
                                     "(\"<name>\" or \"<name>/HH:MM\"; time_default for an empty text)" % at)
                        continue
                    if s.get("time_default") is not None:
                        td = s["time_default"]
                        if not (isinstance(tm, str) and tv in texts) or not isinstance(td, str) or \
                                not (SEC_TIME_RE.match(td) or re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", td)):
                            probs.append("%s: time_default is HH:MM or HH:MM:SS: the time used when the text time "
                                         "names was empty (goes with time: \"<name>\")" % at)
                            continue
                        n["time_default"] = td
                    n["name"], n["time"] = kind, tm
                    tb = s.get("time_by")
                    if tb is not None:
                        if tb not in ("date", "row", "pull"):
                            probs.append("%s: time_by is date (default: the first file of each date and name gets the "
                                         "first time), row (the first of each row of the dated for_each) or pull (the "
                                         "first of each pull)" % at)
                            continue
                        if tb != "date":
                            n["time_by"] = tb
                elif s.get("name") is not None or s.get("time") is not None or s.get("pattern") is not None or \
                        s.get("time_by") is not None or s.get("nn") is not None:
                    probs.append("%s: name, time, time_by, pattern and nn go with date (the date the files get)" % at)
                    continue
                if n.get("hold"):
                    for k in ("name", "time"):
                        n.pop(k, None)
            elif do == "script":
                code = CHECK.normalize_script(s.get("code"))
                sp_ = CHECK.script_problems(code)
                if sp_:
                    probs.append("%s: script code: %s" % (at, "; ".join(sp_[:3])))
                    continue
                if len(scripts) >= CHECK.MAX_SCRIPT_STEPS:
                    probs.append("%s: at most %d script steps" % (at, CHECK.MAX_SCRIPT_STEPS))
                    continue
                n["code"] = code
                if s.get("as") is not None:
                    a_ = s["as"]
                    if not _var_ok(a_, inputs) or a_ in numbers or a_ in named or a_ in texts or a_ in scripts:
                        probs.append("%s: script as is a new lower_case name for the script's result (later script "
                                     "steps read it in bp.context[\"results\"])" % at)
                        continue
                    n["as"] = a_
                if s.get("timeout_s") is not None:
                    if not _int(s["timeout_s"], 5, CHECK.SCRIPT_TIMEOUT_MAX):
                        probs.append("%s: timeout_s is 5-%d seconds (the run's own time limit still bounds it)"
                                     % (at, CHECK.SCRIPT_TIMEOUT_MAX))
                        continue
                    n["timeout_s"] = s["timeout_s"]
                if s.get("duplicates") is not None:
                    if s["duplicates"] not in DUPLICATES:
                        probs.append("%s: %s (for this script's bp.collect)" % (at, DUPLICATES_WHY))
                        continue
                    if s["duplicates"] == "same_bytes":
                        n["duplicates"] = "same_bytes"
                if s.get("dirs") is not None:
                    ds = s["dirs"]
                    if not isinstance(ds, list) or not 1 <= len(ds) <= MAX_SCRIPT_DIRS or not all(
                            isinstance(d, str) and d.startswith("/sdcard/") and ".." not in d.split("/") and
                            len(d) <= 200 and re.match(r"^[\w./ -]+$", d) for d in ds) or len(set(ds)) != len(ds):
                        probs.append("%s: dirs is a list of 1-%d folders under /sdcard/ this script may list and collect "
                                     "from (bp.collect), like a pull step's dir; the list's pull folders count too"
                                     % (at, MAX_SCRIPT_DIRS))
                        continue
                    n["dirs"] = [d.rstrip("/") or d for d in ds]
                # the loop values in scope here (each for_each as around it, numbers and texts read before it)
                vs = [loops[x.split("|")[0]]["as"] for x in items if loops[x.split("|")[0]].get("as")]
                vs += [k for k, v in list(numbers.items()) + list(texts.items()) if tuple(items[:len(v)]) == v]
                n["vars"] = sorted(set(vs))
                scripts.append(n.get("as"))
                order.append(("script", at))
            elif do == "for_each":
                if depth >= MAX_DEPTH:
                    probs.append("%s: blocks nest at most %d deep" % (at, MAX_DEPTH))
                    continue
                if s.get("next") is not None and s.get("date") is None:  # a viewer: pages by a button or a swipe
                    g = viewer_for_each(s, at, items, depth)
                    if g is not None:
                        out.append(g)
                    continue
                if {"match", "in", "order", "stop_before", "direction"} & set(s) or ("dedupe" in s and "as" not in s):
                    g = generic_for_each(s, at, items, depth)
                    if g is not None:
                        out.append(g)
                    continue
                if not isinstance(s.get("id"), str) or not ID_RE.match(s["id"]):
                    probs.append("%s: for_each needs id, the resource id the items share (e.g. a list row), or match "
                                 "(a selector)" % at)
                    continue
                if s.get("max") is not None and not _int(s.get("max"), 1, MAX_TIMES):
                    probs.append("%s: for_each max is optional; when given, 1-%d items" % (at, MAX_TIMES))
                    continue
                n["id"], n["var"] = s["id"], "i%d" % (depth + 1)
                if s.get("max") is not None:
                    n["max"] = s["max"]
                lp = {"id": s["id"], "as": None, "date": None, "keyed": False}
                if s.get("as") is not None:
                    if not _var_ok(s["as"], inputs) or s["as"] in numbers or s["as"] in named:
                        probs.append("%s: for_each as is a new lower_case name for the item's text (not an input or "
                                     "another value)" % at)
                        continue
                    n["as"] = lp["as"] = s["as"]
                    named.add(s["as"])
                if s.get("date") is not None:
                    if s["date"] not in ROW_DATE_FORMATS or "as" not in n:
                        probs.append("%s: for_each date is how the rows show their date (one of %s) and goes with as"
                                     % (at, ", ".join(ROW_DATE_FORMATS)))
                        continue
                    n["date"] = lp["date"] = s["date"]
                if s.get("year_id") is not None:
                    if "date" not in n or not isinstance(s["year_id"], str) or not ID_RE.match(s["year_id"]):
                        probs.append("%s: year_id is the resource id of the year headings (goes with date)" % at)
                        continue
                    n["year_id"] = s["year_id"]
                if s.get("since") is not None:
                    if "date" not in n or s["since"] not in inputs or inputs[s["since"]]["type"] != "date":
                        probs.append("%s: since names a date input (e.g. default since_last_run); the rows are newest "
                                     "first and the loop stops at the first row before that date (needs date)" % at)
                        continue
                    n["since"] = s["since"]
                if s.get("relative_days") is not None:
                    if "date" not in n or s["relative_days"] not in RELATIVE_DAYS:
                        probs.append("%s: relative_days (goes with date) is how a row showing a relative time that can "
                                     "mean two dates is dated (the app floors the time: \"1 day ago\" is 24-48 hours "
                                     "ago): \"skip\" (the default: not walked, listed in the run, and the run does not "
                                     "count as fully synced until the app shows its date), \"newer\" (today - N: the old "
                                     "reading, may date a post a day too new) or \"older\" (today - N - 1)" % at)
                        continue
                    if s["relative_days"] != "skip":
                        n["relative_days"] = s["relative_days"]
                if s.get("scroll") is not None:
                    if not _int(s["scroll"], 1, MAX_SWIPES) or "as" not in n:
                        probs.append("%s: for_each scroll is 1-%d swipes in all (goes with as: rows are told apart by "
                                     "their text)" % (at, MAX_SWIPES))
                        continue
                    n["scroll"] = s["scroll"]
                for fk in ("skip_if", "only_if"):
                    if s.get(fk) is not None:
                        why = U.selector_problem(s[fk], fk)
                        if why or "as" not in n or s.get("next") is not None:
                            probs.append("%s: %s is a selector for an element in the row (from the row down to the next "
                                         "one), e.g. {\"id\": \"post_kind\", \"text\": \"Newsletter\"}; it goes "
                                         "with as, not next%s" % (at, fk, (" (%s)" % why) if why else ""))
                            break
                        n[fk] = s[fk]
                else:
                    fk = None
                if fk is not None:
                    continue
                if s.get("dedupe") is not None:
                    if s["dedupe"] not in ("text", "position") or s.get("next") is not None:
                        probs.append("%s: dedupe for rows by id is text (rows with the same text are one row) or "
                                     "position (told apart by their place in the list, steady while it scrolls: two "
                                     "rows with the same text are both walked)" % at)
                        continue
                    if s["dedupe"] == "position":
                        n["dedupe"] = "position"
                if s.get("next") is not None:  # a screen that shows one day at a time, paged by a button
                    why = U.selector_problem(s["next"], "next")
                    if why or "date" not in n or "scroll" in n or "year_id" in n:
                        probs.append("%s: next is the button that turns to the day before ({id} or a selector, e.g. "
                                     "{\"id\": \"prev_day\"}); a paged for_each reads its id (the date heading) as a "
                                     "date: it needs as and date, not scroll or year_id%s" % (at, (" (%s)" % why) if why else ""))
                        continue
                    if "since" not in n and "max" not in n:
                        probs.append("%s: a paged for_each needs since (it stops at the first day before that date "
                                     "input) or max (at most this many days)" % at)
                        continue
                    n["next"] = dict(s["next"])
                    lp["paged"] = True
                lp["keyed"] = "as" in n and not lp.get("paged")
                loops[n["var"]] = lp
                n["steps"] = steps_of(s.get("steps"), depth + 1, at + ".steps", items + (n["var"] + "|" + s["id"],))
                if not n["steps"]:
                    probs.append("%s: for_each needs steps" % at)
            elif do == "read_number":
                if not isinstance(s.get("id"), str) or not ID_RE.match(s["id"]):
                    probs.append("%s: read_number needs id, the element whose text has the number" % at)
                    continue
                v = s.get("as")
                if not _var_ok(v, inputs) or v in named or v in texts or (v in numbers and numbers[v] != tuple(items)):
                    probs.append("%s: read_number as is a new lower_case name (not an input, a for_each as, or a name "
                                 "read in another loop)" % at)
                    continue
                n["id"], n["as"] = s["id"], v
                numbers[v] = tuple(items)
            elif do == "read_text":
                if ("id" in s) == ("match" in s):
                    probs.append("%s: read_text takes id (the element) or match (a selector), one of them" % at)
                    continue
                if "id" in s:
                    if not isinstance(s["id"], str) or not ID_RE.match(s["id"]):
                        probs.append("%s: read_text id is the element's resource id" % at)
                        continue
                    n["id"] = s["id"]
                else:
                    why = U.selector_problem(s["match"], "%s: match" % at)
                    if why:
                        probs.append(why)
                        continue
                    n["match"] = dict(s["match"])
                if s.get("in") is not None:
                    w, why = in_of(s, at, items)
                    if why:
                        probs.append(why)
                        continue
                    n["in"] = w
                if s.get("pattern") is not None:
                    why = U.pattern_problem(s["pattern"])
                    if why:
                        probs.append("%s: %s" % (at, why))
                        continue
                    n["pattern"] = s["pattern"]
                if s.get("optional") is not None:
                    if s["optional"] is not True:
                        probs.append("%s: optional is true or left out (true: a missing or empty text reads as \"\" "
                                     "instead of stopping the run)" % at)
                        continue
                    n["optional"] = True
                if s.get("date") is not None:
                    if s["date"] not in ROW_DATE_FORMATS:
                        probs.append("%s: screen_read date is how the text shows a date (one of %s): the value is then "
                                     "that date (YYYY-MM-DD), e.g. for a pull's date" % (at, ", ".join(ROW_DATE_FORMATS)))
                        continue
                    n["date"] = s["date"]
                v = s.get("as")
                if not _var_ok(v, inputs) or v in named or v in numbers or (v in texts and texts[v] != tuple(items)) or \
                        (v in texts and (v in dated) != ("date" in n)):
                    probs.append("%s: read_text as is a new lower_case name (not an input, a for_each as, a number, or "
                                 "a name read in another loop)" % at)
                    continue
                n["as"] = v
                texts[v] = tuple(items)
                if "date" in n:
                    dated[v] = tuple(items)
            elif do == "wait_any":
                anys = s.get("any")
                if not isinstance(anys, list) or not 2 <= len(anys) <= 8:
                    probs.append("%s: screen_wait any is a list of 2-8 selectors ({id | text | label, ...}): it waits "
                                 "until one of them shows" % at)
                    continue
                why = next((U.selector_problem(a, "any[%d]" % (k + 1)) for k, a in enumerate(anys)
                            if U.selector_problem(a, "any[%d]" % (k + 1))), "")
                if why:
                    probs.append("%s: %s" % (at, why))
                    continue
                n["any"] = [dict(a) for a in anys]
                if "timeout_s" in s:
                    if not _int(s["timeout_s"], 1, 60):
                        probs.append("%s: timeout_s is 1-60 seconds (default 20)" % at)
                        continue
                    n["timeout_s"] = s["timeout_s"]
                if s.get("as") is not None:
                    v = s["as"]
                    if not _var_ok(v, inputs) or v in named or v in numbers or v in texts:
                        probs.append("%s: screen_wait as is a new lower_case name: it holds which one showed (1 for "
                                     "the first in any, 2 for the second, ...)" % at)
                        continue
                    n["as"] = v
                    texts[v] = tuple(items)
            elif do == "scroll_until":
                ways = [k for k in ("id", "text") if s.get(k) is not None]
                if not ways:
                    probs.append("%s: scroll_until needs id, text or both (what to scroll to)" % at)
                    continue
                if any(not isinstance(s[k], str) or not (ID_RE if k == "id" else PRINTABLE).match(s[k]) for k in ways):
                    probs.append("%s: id and text are short strings" % at)
                    continue
                if s.get("contains") is not None and (not isinstance(s["contains"], bool) or "text" not in ways):
                    probs.append("%s: contains (true: the text contains it) goes with text" % at)
                    continue
                if not _int(s.get("max_swipes"), 1, MAX_SWIPES):
                    probs.append("%s: max_swipes is 1-%d" % (at, MAX_SWIPES))
                    continue
                if s.get("direction", "down") not in ("down", "up"):
                    probs.append("%s: direction is down or up" % at)
                    continue
                n.update({k: s[k] for k in ways})
                if s.get("contains"):
                    n["contains"] = True
                n.update({"max_swipes": s["max_swipes"], "direction": s.get("direction", "down")})
                w, why = in_of(s, at, items)
                if why:
                    probs.append(why)
                    continue
                if w:
                    n["in"] = w
            elif do == "repeat":
                if depth >= MAX_DEPTH:
                    probs.append("%s: blocks nest at most %d deep" % (at, MAX_DEPTH))
                    continue
                if s.get("times") is None and s.get("until_screen") is None:
                    probs.append("%s: a repeat needs times (1-%d) or until_screen" % (at, MAX_TIMES))
                    continue
                if s.get("times") is not None and not _int(s.get("times"), 1, MAX_TIMES):
                    probs.append("%s: repeat times is 1-%d" % (at, MAX_TIMES))
                    continue
                if s.get("times") is not None:
                    n["times"] = s["times"]
                if s.get("until_screen") is not None:
                    if not isinstance(s["until_screen"], str) or not SCREEN_RE.match(s["until_screen"]):
                        probs.append("%s: until_screen is an activity name" % at)
                        continue
                    n["until_screen"] = s["until_screen"]
                n["steps"] = steps_of(s.get("steps"), depth + 1, at + ".steps", items)
                if not n["steps"]:
                    probs.append("%s: repeat needs steps" % at)
            elif do == "judge":
                if depth >= MAX_DEPTH:
                    probs.append("%s: blocks nest at most %d deep" % (at, MAX_DEPTH))
                    continue
                q, ans = s.get("question"), s.get("answers")
                if not isinstance(q, str) or not QUESTION_RE.match(" ".join(q.split()) or "") or _words(q) < 3:
                    probs.append("%s: judge needs a question: a plain question of 8-300 characters (at least 3 words) "
                                 "the AI answers from the screen" % at)
                    continue
                if not isinstance(ans, list) or not 2 <= len(ans) <= MAX_ANSWERS or \
                        not all(isinstance(a, str) and ANSWER_RE.match(a) for a in ans) or len(set(ans)) != len(ans):
                    probs.append("%s: judge answers is a list of 2-%d different short lower_case names (e.g. [\"yes\", "
                                 "\"no\"])" % (at, MAX_ANSWERS))
                    continue
                judges[0] += 1
                if judges[0] > MAX_JUDGES:
                    probs.append("%s: at most %d judge steps" % (at, MAX_JUDGES))
                    continue
                n.update({"question": " ".join(q.split()), "answers": list(ans), "steps": []})
                cs = s.get("steps") or []
                if not isinstance(cs, list) or not all(isinstance(c, dict) and c.get("do") == "case" and
                                                       set(c) <= {"do", "answer", "steps"} for c in cs):
                    probs.append("%s: judge cases is {answer: [steps]} (the steps to do for that answer)" % at)
                    continue
                seen_a = set()
                for c in cs:
                    a = c.get("answer")
                    if a not in ans or a in seen_a:
                        probs.append("%s: judge cases: %s is not one of its answers (or comes twice)" % (at, str(a)[:30]))
                        continue
                    seen_a.add(a)
                    sub = steps_of(c.get("steps"), depth + 1, "%s.cases.%s" % (at, a), items)
                    if not sub:
                        probs.append("%s: judge cases.%s needs steps (or leave that answer out of cases)" % (at, a))
                        continue
                    n["steps"].append({"do": "case", "answer": a, "steps": sub})
            elif do == "ask_bot":
                if depth >= MAX_DEPTH - 1:
                    probs.append("%s: an ask_bot step nests at most %d blocks deep" % (at, MAX_DEPTH - 1))
                    continue
                got = ask_step(s, at, lambda sub, w: steps_of(sub, depth + 1, w, items))
                if got is None:
                    continue
                asks[0] += 1
                if asks[0] > MAX_ASKS:
                    probs.append("%s: at most %d ask_bot steps" % (at, MAX_ASKS))
                    continue
                want = (got.get("context") or {}).get("vars") or []
                if want:  # the loop values in scope here, as for a script step
                    vs = [loops[x.split("|")[0]]["as"] for x in items if loops[x.split("|")[0]].get("as")]
                    vs += [k for k, v in list(numbers.items()) + list(texts.items()) if tuple(items[:len(v)]) == v]
                    miss = [v for v in want if v not in vs]
                    if miss:
                        probs.append("%s: context.vars %s are not values in scope here (for_each as, read numbers and "
                                     "texts before this step)" % (at, ", ".join(miss)))
                        continue
                n.update(got)
            elif do == "if_screen":
                if depth >= MAX_DEPTH:
                    probs.append("%s: blocks nest at most %d deep" % (at, MAX_DEPTH))
                    continue
                if not isinstance(s.get("screen"), str) or not SCREEN_RE.match(s["screen"]):
                    probs.append("%s: if_screen needs a screen" % at)
                    continue
                n["screen"] = s["screen"]
                n["then"] = steps_of(s.get("then") or [], depth + 1, at + ".then", items)
                n["else"] = steps_of(s.get("else") or [], depth + 1, at + ".else", items)
                if not n["then"] and not n["else"]:
                    probs.append("%s: if_screen needs then or else steps" % at)
            out.append(n)
        flush()
        return out

    steps = steps_of(lst.get("steps"), 0, "steps")
    if any(s_.get("do") == "script" for s_ in walk(steps)):  # scripts get every input; never secrets
        for k_ in inputs:
            if CHECK.secret_input(k_):
                probs.append(CHECK.secret_input_why(k_))
    for i_, (k_, at_) in enumerate(order):
        if k_ == "hold" and not any(k2 == "script" for k2, _ in order[i_ + 1:]):
            probs.append("%s: hold: true needs a script step after it that names and dates the files (bp.save), or "
                         "they are handed off with the phone's names" % at_)
    if not steps and not probs:
        probs.append("the list has no steps")
    if not steps or steps[0]["do"] != "start":
        probs.append("start: the list must begin with {\"do\": \"start\"} (force-stop the app, launch it and wait "
                     "for its first screen), so every run starts from the same place")
    succ = lst.get("success")
    success = {}
    if not isinstance(succ, dict) or set(succ) - {"end_screen", "files", "files_min", "by_ext", "files_equal"}:
        probs.append("success: a success check is required: {end_screen, files | files_min | files_equal, by_ext}, "
                     "how a run shows it reached the goal")
    else:
        if not isinstance(succ.get("end_screen"), str) or not SCREEN_RE.match(succ["end_screen"]):
            probs.append("success.end_screen: the screen a successful run ends on")
        else:
            success["end_screen"] = succ["end_screen"]
        if "files" in succ and "files_min" in succ:
            probs.append("success: files or files_min, not both")
        for k in ("files", "files_min"):
            if k in succ:
                if not _int(succ[k], 0, 200):
                    probs.append("success.%s is 0-200" % k)
                else:
                    success[k] = succ[k]
        if "by_ext" in succ:
            b = succ["by_ext"]
            if not isinstance(b, dict) or not all(isinstance(k, str) and (EXT_RE.match(k) and k or k == "(none)")
                                                  and _int(v, 0, 200) for k, v in b.items()):
                probs.append("success.by_ext maps .ext to a count")
            else:
                success["by_ext"] = dict(sorted(b.items()))
        if "files_equal" in succ:
            fe = succ["files_equal"]
            names_ = fe if isinstance(fe, list) else [fe]
            if not names_ or len(names_) > MAX_SUMS or not all(isinstance(x, str) and x in numbers for x in names_) or \
                    len(set(names_)) != len(names_):
                probs.append("success.files_equal names a number read by a read_number step, or a list of them: the "
                             "files collected must equal their sum (a read inside for_each adds up over the items)")
            elif "files" in succ or "files_min" in succ:
                probs.append("success: files_equal or files / files_min, not both (files_equal already passes a "
                             "0-file run when it is a verified quiet day: every counter read, or its dated loop reached "
                             "a row before since)")
            else:
                success["files_equal"] = succ["files_equal"]
        pulls = [s for s in walk(steps) if s["do"] == "pull"]
        if pulls and not {"files", "files_min", "files_equal"} & set(success):
            success["files_min"] = 1
        if not pulls and (success.get("files") or success.get("files_min") or "files_equal" in success):
            probs.append("success expects files but no step pulls any")
    if probs:
        raise StepListError(probs)
    out = {"app": app, "launch": launch, "first_screen": first, "goal": goal, "inputs": dict(sorted(inputs.items())),
           "steps": steps, "success": success, "dismiss": dismiss}
    if ask_cfg is not None:
        out["ask_bot"] = ask_cfg
    if isinstance(ou, dict) and ou.get("system_dialogs") is False:
        out["system_dialogs"] = False  # default (left out): Android's permission dialogs are closed with Back
    if tzn:
        out["time_zone"] = tzn
    if intent:
        out["intent"] = intent
    return out


def coordinate_flags(norm: dict) -> list:
    """Raw taps and swipes are flagged for the person (raw tap/swipe stay available, each raw one
    is flagged): a tap by position only breaks when the layout moves; a raw swipe is steadier as scroll_until; a tap
    the bot did raw that was drafted on its resource id is noted."""
    out = []

    def visit(steps, where):
        for i, s in enumerate(steps):
            at = "%s[%d]" % (where, i)
            if s["do"] == "tap" and "x" in s and not ({"id", "text", "text_input", "desc", "item"} & set(s)):
                out.append({"step": at, "level": "fallback",
                            "msg": "raw tap by position (%d, %d): no resource id or text; breaks if the layout moves"
                            % (s["x"], s["y"])})
            elif s["do"] == "tap" and s.get("raw"):
                out.append({"step": at, "level": "raw", "msg": "raw tap, drafted as a tap on %s; use tap_id live"
                            % (s.get("id") or s.get("text") or s.get("desc") or "?")[:80]})
            elif s["do"] == "swipe":
                out.append({"step": at, "level": "raw", "msg": "raw swipe %s -> %s; scroll_until is steadier"
                            % (s["from"], s["to"])})
            for k in ("steps", "then", "else"):
                if isinstance(s.get(k), list):
                    visit(s[k], "%s.%s" % (at, k))
    visit(norm["steps"], "steps")
    return out


raw_flags = coordinate_flags


LIVE_COMMANDS = ("scroll_until", "wait_for_screen", "tap_id", "dismiss")


def live_step(cmd) -> tuple:
    """A live command {do: scroll_until | wait_for_screen | tap_id | dismiss, ...; rules: [popups]} -> (the normalized
    step, the dismiss rules). Checked by the same validate as a submitted list: one vocabulary."""
    if not isinstance(cmd, dict) or cmd.get("do") not in LIVE_COMMANDS:
        raise StepListError(["do is one of %s" % ", ".join(LIVE_COMMANDS)])
    c = {k: v for k, v in cmd.items() if k != "rules"}
    lst = {"app": "live.command", "first_screen": "Live", "steps": [{"do": "start"}, c],
           "success": {"end_screen": "Live"}}
    if cmd.get("rules"):
        lst["on_unexpected"] = {"dismiss": cmd["rules"], "otherwise": "stop"}
    try:
        norm = validate(lst, require_intent=False, require_launch=False, engine=True)
    except StepListError as e:
        raise StepListError([p.replace("steps[1]: ", "") for p in e.problems
                             if not p.startswith(("success", "app ", "first_screen"))] or e.problems)
    return norm["steps"][1], norm["dismiss"]


def public(norm: dict) -> dict:
    """A normalized list back in the submit form, in the neutral names (the tools' names: screen_wait, screen_tap,
    ...; botphone_steps/vocab.py): what the bot sees in the draft view and can edit and submit again.
    validate(public(x)) == x."""
    def step(s):
        s = {k: v for k, v in s.items() if k != "var"}
        do = s["do"]
        if isinstance(s.get("in"), dict) and "row_of" in s["in"]:
            s["in"] = {k: v for k, v in s["in"].items() if k != "row_of"}
        if do == "wait":
            s["do"] = "wait_for_screen"
        elif do == "tap" and s.get("item"):
            s = dict({"do": "tap", "item": True}, **{k: s[k] for k in ("id", "intent", "note") if s.get(k)})
        elif do == "tap" and s.get("id") and not ({"text_input", "desc", "x", "y"} & set(s)):
            s["do"] = "tap_id"
        elif do == "swipe":
            s.pop("raw", None)
        elif do == "script":
            s.pop("vars", None)
        if do == "for_each" and s.get("date") and s.get("as") and "relative_days" not in s:
            s["relative_days"] = "skip"  # the default, shown (the draft view left it out)
        for k in ("steps", "then", "else"):
            if isinstance(s.get(k), list):
                s[k] = [step(x) for x in s[k]]
        return s
    out = {"app": norm["app"], "launch": norm["launch"], "first_screen": norm["first_screen"], "goal": norm["goal"],
           "inputs": norm["inputs"], "steps": V.neutral_steps([step(x) for x in norm["steps"]]), "success": norm["success"],
           "time_zone": norm.get("time_zone"), "intent": norm.get("intent")}
    if norm.get("ask_bot") is not None:
        out["ask_bot"] = dict(norm["ask_bot"])
    dz = norm.get("dismiss") or []
    if dz:
        out["on_unexpected"] = {"dismiss": [{"screen": v, "button": "back"} if k == "back_on" else
                                            {"label" if k == "desc" else k: v} for k, v in dz], "otherwise": "stop"}
    if norm.get("system_dialogs") is False:
        out["on_unexpected"] = dict(out.get("on_unexpected") or {"otherwise": "stop"}, system_dialogs=False)
    return {k: v for k, v in out.items() if v not in (None, {}, [])} | {"steps": out["steps"], "success": out["success"]}


def walk(steps):
    for s in steps:
        yield s
        for k in ("steps", "then", "else"):
            if isinstance(s.get(k), list):
                yield from walk(s[k])


# ---- per-run input values ------------------------------------------------------------------------------------------
def valid_input(spec: dict, v) -> bool:
    t = spec.get("type", "text")
    if t == "number":
        return (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10 ** 9) or \
            (isinstance(v, str) and re.fullmatch(r"\d{1,9}", v) is not None)
    if not isinstance(v, str):
        return False
    if t == "date":
        if RELATIVE_DATE.match(v) or v in (SINCE_LAST, SINCE_OK):
            return True
        try:
            dt.date.fromisoformat(v)
            return len(v) == 10
        except ValueError:
            return False
    return re.fullmatch(r"[\x20-\x7e]{1,200}", v) is not None


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def file_name(pattern: str, day: str, name: str, nn: int) -> str:
    """A dated file's name (no extension) from the list's pattern: {date} {name} {nn} (botphone_steps/filedates.py)."""
    return FD.file_name(pattern, day, name, nn)


def fmt_date(d: dt.date, fmt: str) -> str:
    m = MONTHS[d.month - 1]
    return {"YYYY-MM-DD": d.isoformat(), "DD/MM/YYYY": "%02d/%02d/%04d" % (d.day, d.month, d.year),
            "MM/DD/YYYY": "%02d/%02d/%04d" % (d.month, d.day, d.year), "D MMM YYYY": "%d %s %04d" % (d.day, m, d.year),
            "DD MMM YYYY": "%02d %s %04d" % (d.day, m, d.year), "MMM D, YYYY": "%s %d, %04d" % (m, d.day, d.year),
            "D/M/YYYY": "%d/%d/%04d" % (d.day, d.month, d.year), "MMM D": "%s %d" % (m, d.day),
            "D MMM": "%d %s" % (d.day, m)}[fmt]


def input_date(spec: dict, v, today: dt.date, since: dt.date = None) -> dt.date:
    """A date input's day for this run (today, today-N, since_last_run or a date); ValueError if missing or invalid."""
    if v is None:
        v = spec.get("default")
    if spec.get("type") != "date" or v is None or not valid_input(spec, v):
        raise ValueError("missing or invalid")
    if v == SINCE_LAST:
        return since or (today - dt.timedelta(days=14))
    if v == SINCE_OK:  # not resolved at run start (a try): no good run yet
        return today - dt.timedelta(days=14)
    m = RELATIVE_DATE.match(v)
    return today - dt.timedelta(days=int(m.group(2) or 0)) if m else dt.date.fromisoformat(v)


_TOK = {"YYYY": r"(?P<y>\d{4})", "MMM": r"(?P<b>[A-Za-z]{3})", "MM": r"(?P<m>\d{2})", "DD": r"(?P<d>\d{2})",
        "M": r"(?P<m>\d{1,2})", "D": r"(?P<d>\d{1,2})"}


# Relative times an app shows instead of a date for recent items (a feed post under a
# day old reads "1 hour ago"). Read against the run's clock in the list's time_zone, so "3 hours ago" at 01:00 is
# yesterday. Months and years are not exact, so they stay unread (an error, or skip_if passes the row over).
_REL_UNITS = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1, "m": 60, "min": 60, "mins": 60, "minute": 60,
              "minutes": 60, "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600, "d": 86400, "day": 86400,
              "days": 86400, "w": 604800, "wk": 604800, "wks": 604800, "week": 604800, "weeks": 604800,
              "秒": 1, "秒钟": 1, "分": 60, "分钟": 60, "小时": 3600, "个小时": 3600, "天": 86400, "日": 86400,
              "周": 604800, "星期": 604800, "个星期": 604800}
_REL_WORDS = {"just now": 0, "now": 0, "moments ago": 0, "a moment ago": 0, "刚刚": 0, "刚才": 0, "today": 0,
              "今天": 0, "yesterday": 1, "昨天": 1, "前天": 2}
_REL_EN = re.compile(r"(\d{1,5}|an?|one)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|wks?|w)"
                     r"(?:\s+ago)?", re.I)
_REL_ZH = re.compile(r"(\d{1,5})\s*(秒钟|秒|分钟|分|个小时|小时|天|日|个星期|星期|周)\s*前")


def relative_date(text, now: dt.datetime):
    """'just now', 'N minutes ago', '2h', 'yesterday', '3 days ago', '刚刚', '5分钟前', '昨天', '2天前' ... -> the
    date it means on `now`'s clock (seconds, minutes and hours count back from now, so they can cross midnight;
    days and weeks count calendar days back from today), or None if the text is not one of these."""
    if not isinstance(text, str) or not isinstance(now, dt.datetime):
        return None
    t = re.sub(r"\s+", " ", text.strip()).lower()
    if t in _REL_WORDS:
        return now.date() - dt.timedelta(days=_REL_WORDS[t])
    m = _REL_EN.fullmatch(t) or _REL_ZH.fullmatch(t)
    if not m:
        return None
    n = int(m.group(1)) if m.group(1).isdigit() else 1
    unit = _REL_UNITS[m.group(2).lower()]
    if unit >= 86400:
        return now.date() - dt.timedelta(days=n * unit // 86400)
    return (now - dt.timedelta(seconds=n * unit)).date()


def relative_range(text, now: dt.datetime):
    """A
    relative time as the span of moments it can mean -> (earliest, latest) datetimes, or None. The app floors the
    time elapsed: "N <unit>s ago" is at least N and under N+1 units back from now, so "1 day ago" is 24-48 hours ago
    (two calendar dates, whatever the time of day). Words (today, yesterday, 昨天, 前天) are calendar days."""
    if not isinstance(text, str) or not isinstance(now, dt.datetime):
        return None
    t = re.sub(r"\s+", " ", text.strip()).lower()
    if t in _REL_WORDS:
        d = now.date() - dt.timedelta(days=_REL_WORDS[t])
        a = dt.datetime.combine(d, dt.time(0, 0), tzinfo=now.tzinfo)
        return (a, min(now, a + dt.timedelta(days=1) - dt.timedelta(seconds=1)))
    m = _REL_EN.fullmatch(t) or _REL_ZH.fullmatch(t)
    if not m:
        return None
    n = int(m.group(1)) if m.group(1).isdigit() else 1
    unit = _REL_UNITS[m.group(2).lower()]
    return (now - dt.timedelta(seconds=(n + 1) * unit - 1), now - dt.timedelta(seconds=n * unit))


def row_dates(text, fmt: str, today: dt.date, year_text=None, now: dt.datetime = None):
    """row_date as a span: -> (oldest date, newest date, earliest moment, latest moment) the row's text can mean,
    or None. A date the row shows is one day (the moments are None); a relative time is relative_range's span."""
    if not isinstance(text, str) or fmt not in ROW_DATE_FORMATS:
        return None
    nw = now if isinstance(now, dt.datetime) else dt.datetime.combine(today, dt.time(23, 59, 59))
    r = relative_range(text, nw)
    if r is not None:
        return (r[0].date(), r[1].date(), r[0], r[1])
    d = row_date(text, fmt, today, year_text, now)
    return None if d is None else (d, d, None, None)


# a dated for_each's relative_days: how a relative time that can mean two dates ("1 day ago" at noon:
# yesterday or the day before) is dated. skip: not walked, never misdated;
# newer: the newer date (the old reading, today - N; definitions compiled before keep it); older: the older date
RELATIVE_DAYS = ("skip", "newer", "older")


def row_date(text, fmt: str, today: dt.date, year_text=None, now: dt.datetime = None):
    """How a list row shows its date -> the date, or None if it is not one. Without a year in the text (MMM D, D MMM)
    a year heading's text wins (year_id), else the latest such date on or before today: the list is newest first and
    a run looks back days, not years. A relative
    time ("2 hours ago", "yesterday", "昨天"; relative_date) is read against `now`, the run's clock in the list's
    time zone (without it: the end of `today`)."""
    if not isinstance(text, str) or fmt not in ROW_DATE_FORMATS:
        return None
    rel = relative_date(text, now if isinstance(now, dt.datetime) else dt.datetime.combine(today, dt.time(23, 59, 59)))
    if rel is not None:
        return rel
    rx = "".join(_TOK.get(p, re.escape(p)) for p in re.findall(r"YYYY|MMM|MM|DD|M|D|[^YMD]+", fmt))
    m = re.fullmatch(r"\s*" + rx.replace(r"\ ", r"\s+") + r"\s*", text.strip())
    if not m:
        return None
    g = m.groupdict()
    try:
        mon = MONTHS.index(g["b"][:1].upper() + g["b"][1:].lower()) + 1 if g.get("b") else int(g["m"])
        day = int(g["d"])
        if g.get("y"):
            return dt.date(int(g["y"]), mon, day)
        yt = str(year_text or "").strip()
        if re.fullmatch(r"\d{4}", yt):
            return dt.date(int(yt), mon, day)
        try:
            d = dt.date(today.year, mon, day)
        except ValueError:  # Feb 29 in a year without it: the last leap year's
            d = None
        if d is None or d > today:
            for y in range(today.year - 1, today.year - 9, -1):
                try:
                    return dt.date(y, mon, day)
                except ValueError:
                    continue
            return None
        return d
    except (ValueError, KeyError):
        return None


def resolve_input(spec: dict, v, today: dt.date, since: dt.date = None) -> str:
    """The text a run uses for an input: dates may be 'today' or 'today-N' (resolved per run, so a job that runs every
    day uses that day), formatted as the app shows them."""
    if v is None:
        v = spec.get("default")
    if v is None or not valid_input(spec, v):
        raise ValueError("missing or invalid")
    t = spec.get("type", "text")
    if t == "number":
        return str(int(v))
    if t == "date":
        if v == SINCE_LAST:
            d = since or (today - dt.timedelta(days=14))
        elif v == SINCE_OK:
            d = today - dt.timedelta(days=14)
        else:
            m = RELATIVE_DATE.match(v)
            d = today - dt.timedelta(days=int(m.group(2) or 0)) if m else dt.date.fromisoformat(v)
        return fmt_date(d, spec.get("format", "YYYY-MM-DD"))
    return v


def zero_proof_map(norm: dict, files_equal) -> dict:
    """{counter: the as of the innermost dated for_each with since around its read_number, or None}: what proves a
    0-file run was a quiet day rather than a broken one."""
    names = files_equal if isinstance(files_equal, list) else [files_equal]
    out = {}

    def go(steps, loop):
        for st in steps or []:
            if st.get("do") == "read_number" and st.get("as") in names and st["as"] not in out:
                out[st["as"]] = loop
            inner = st.get("as") if st.get("do") == "for_each" and st.get("date") and st.get("since") else loop
            for k in ("steps", "then", "else"):
                if isinstance(st.get(k), list):
                    go(st[k], inner if k == "steps" else loop)
    go(norm.get("steps"), None)
    return {n: out.get(n) for n in names}


def compile_list(norm: dict, name: str, title: str, meta: dict) -> dict:
    """Normalized list -> {files, plan, task, screens, expected}. meta: drafted_at, by (who submitted)."""
    from . import sidefx as FX
    from .convert import KEY_WORDS, _clean, _key, _lit
    pkg = norm["app"]
    if not norm["launch"]:
        raise StepListError(["launch is needed: the app's start activity (e.g. %s/.MainActivity)" % pkg])
    first = norm["first_screen"] or norm["launch"].split("/", 1)[1].split(".")[-1]
    screens, ids, folders, scr_key = {}, {}, {}, {}

    def skey(a):
        if a not in scr_key:
            scr_key[a] = _key(a, screens, "screen")
        return scr_key[a]

    skey(first)
    helpers = {"start_app", "wait_focus"}
    inputs = {}
    for k, spec in norm["inputs"].items():
        inputs[k] = dict(spec)
    pull_dirs = []
    for s in walk(norm["steps"]):
        if s["do"] == "pull" and s["dir"] not in pull_dirs:
            pull_dirs.append(s["dir"])
        # a script step's own dirs are the list's folders too (the same checks, snapshot,
        # leftover cleanup and files.read grant as a pull's dir), so a list needs no dummy pull for its scripts
        for d in (s.get("dirs") or []) if s["do"] == "script" else []:
            if d not in pull_dirs:
                pull_dirs.append(d)
    for d in pull_dirs:
        folders[_key(d.rstrip("/").split("/")[-1] or "files", folders, "files")] = d
    fkey = {v: k for k, v in folders.items()}
    fresh = norm["steps"][0].get("fresh", True) if norm["steps"] and norm["steps"][0]["do"] == "start" else True
    counted = "files_equal" in norm["success"]
    # Every top-level step N runs under `if ctx.step(N):` so a failed run can resume from a step (the bot did the
    # failed one did). Values a resumed run needs come back with ctx.kept.
    lines = ["def run(ctx):", "    S = ctx.S"]
    texts_all = {s0["as"] for s0 in walk(norm["steps"]) if s0["do"] == "read_text"}
    for s0 in norm["steps"]:
        if s0["do"] in ("read_number", "read_text") and "    %s = ctx.kept(%s)" % (s0["as"], _lit(s0["as"])) not in lines:
            lines.append("    %s = ctx.kept(%s)" % (s0["as"], _lit(s0["as"])))
    reads, n_reads = [], {}
    for s0 in walk(norm["steps"]):
        if s0["do"] == "read_number":
            n_reads[s0["as"]] = n_reads.get(s0["as"], 0) + 1
    top = [s0["as"] for s0 in norm["steps"] if s0["do"] == "read_number"]
    for v, c in n_reads.items():  # read in a loop or more than once: the success check adds them up
        if c > 1 or v not in top:
            reads.append(v)
    for v in reads:  # what each number added up to over the run (a read inside for_each adds per item)
        lines.append("    sum_%s = ctx.kept(%s, 0)" % (v, _lit("sum_" + v)))
    if counted:
        lines.append("    pulled = ctx.kept(\"pulled\", 0)")
    lines += ["    if ctx.step(0):",
              "        # Fixed start: %s on its first screen" % ("close %s, then open it" % _clean(pkg) if fresh else
                                                             "open %s" % _clean(pkg)),
              "        start_app(ctx, S[\"launch\"], S[\"screens\"][%s]%s)" % (_lit(skey(first)),
                                                                            ", fresh=True" if fresh else "")]
    if pull_dirs:
        helpers |= {"snapshot", "pull_new"}
        for d in pull_dirs:
            lines.append("        seen_%s = ctx.keep(%s, snapshot(ctx, S[\"files\"][%s]))"
                         % (fkey[d], _lit("seen_" + fkey[d]), _lit(fkey[d])))
        lines.append("    else:")
        for d in pull_dirs:
            lines.append("        seen_%s = ctx.kept(%s, [])" % (fkey[d], _lit("seen_" + fkey[d])))
    plan = ["%s %s and wait for its first screen (%s)." % ("Close and reopen" if fresh else "Open", _clean(pkg),
                                                          _clean(first))]
    dz = norm.get("dismiss") or []
    if dz:
        words = []
        for k, v in dz:
            words.append("go back on %s" % _clean(v) if k == "back_on" else "tap \"%s\"" % _clean(v, 60))
        plan.append("If a known popup shows, dismiss it (%s). Any other unexpected screen stops the run and reports "
                    "where it stopped." % "; ".join(words))
    else:
        plan.append("If an unexpected screen shows, stop the run and report where it stopped.")
    if norm.get("system_dialogs") is not False:
        plan.append("If Android asks for a permission over the app (e.g. notifications), close it with Back (no "
                    "answer is given, never Allow); the run records it.")
    n_screen = [0]
    weight = [0]
    keyed = {}  # for_each vars that walk rows by their text (as)
    generic = {}  # for_each vars over a selector -> (their S["sel"] name, the row code of their section)
    sels = {}  # screens.json "sel": the for_each specs and sections, by name
    judges = {}  # screens.json "judge": j1.. -> {question, answers, intent} (the parent reads them; the child names one)
    askers = {}  # screens.json "ask_bot": a1.. -> the ask_bot spec (the parent reads it; the child names one)
    scripts_ = {}  # screens.json "scripts": p1.. -> {code, as, intent, timeout_s} (the parent runs them; the child names one)

    def selname(spec):
        for k, v in sels.items():
            if v == spec:
                return k
        k = "s%d" % (len(sels) + 1)
        sels[k] = spec
        return k

    def rowcode(sec):
        """The loop row a {heading: "row"} section hangs on: [its id, its text] as code, or None."""
        if sec and sec.get("row_of"):
            var, rid = sec["row_of"].split("|", 1)
            return "[S[\"ids\"][%s], row_%s[0]]" % (_lit(_key(rid, ids, "id")), var)
        return "None"

    def seccode(sec):
        """A step's `in` as the helpers' sec: [S["sel"][name], the row's id, its text]."""
        spec = {k: v for k, v in sec.items() if k != "row_of"}
        r = rowcode(sec)
        return "[S[\"sel\"][%s], %s]" % (_lit(selname(spec)), "None, None" if r == "None" else r[1:-1])

    def selwords(sel):
        return ", ".join("%s %s" % (k.replace("_re", " like"), _clean(str(v), 40)) for k, v in sel.items())

    def secplan(sec):
        if not sec:
            return ""
        if "container" in sec:
            return " inside the element with %s%s" % (selwords(sec["container"]), (" (number %d)" % sec["nth"])
                                                      if sec.get("nth") else "")
        if sec["heading"] == "row":
            return " in that row's section (down to the next one)"
        return " in the section under %s (down to %s)" % (selwords(sec["heading"]), ("the next " + selwords(
            sec["until"])) if sec.get("until") else "the next one")

    def label_of(s):
        if s.get("label"):
            return "\"%s\"" % _clean(s["label"], 60)
        if s.get("text"):
            return "\"%s\"" % _clean(s["text"], 60)
        if s.get("text_input"):
            return "the item named by your %s" % s["text_input"]
        if s.get("desc"):
            return "\"%s\"" % _clean(s["desc"], 60)
        return "the %s button" % _clean(s.get("id") or "", 60)

    def emit(steps, ind, scr, mult, pre):
        sp = " " * ind
        for s in steps:
            at = len(plan)
            # if_input runs the step only when that input has that value; a step with a side effect (marked,
            # or a tap on a Send / Post / Pay / Delete-like button) is skipped in draft checks unless asked
            ind2 = ind
            if s.get("if_input"):
                c = s["if_input"]
                lines.append("%sif ctx.input_is(%s, %s):" % (" " * ind2, _lit(c["name"]), _lit(c["equals"])))
                ind2 += 4
            if FX.step_side_effect(s):
                lines.append("%sif ctx.side_effect(%s):" % (" " * ind2, _lit(_clean(s.get("intent") or s["do"], 80))))
                ind2 += 4
            if s.get("expect_text_input"):
                e = s["expect_text_input"]
                nm, fid = (e, "") if isinstance(e, str) else (e["input"], e.get("id") or "")
                lines.append("%sctx.expect_text(%s, %s)" % (" " * ind2, _lit(nm), _lit(fid)))
            n_lines = len(lines)
            scr = emit_one(s, ind2, " " * ind2, scr, mult, pre)
            if ind2 != ind and len(lines) == n_lines:
                lines.append("%spass" % (" " * ind2))
            if len(plan) > at:
                tags = []
                if s.get("if_input"):
                    tags.append("only when %s is \"%s\"" % (s["if_input"]["name"], _clean(str(s["if_input"]["equals"]), 40)))
                if s.get("expect_text_input"):
                    e = s["expect_text_input"]
                    tags.append("first checks the text box shows exactly your %s, or stops without tapping"
                                % (e if isinstance(e, str) else e["input"]))
                if FX.step_side_effect(s):
                    tags.append("a side effect: skipped in draft checks unless asked")
                if tags:
                    plan[at] = plan[at].rstrip(".") + " (" + "; ".join(tags) + ")."
            if s.get("intent") and len(plan) > at:
                old = plan[at][len(pre):] if plan[at].startswith(pre) else plan[at]
                it = s["intent"].rstrip(".")
                # the bot's words first, then what the code does: the person reads both
                plan[at] = pre + it[:1].upper() + it[1:] + ": " + old[:1].lower() + old[1:]
        return scr

    def emit_one(s, ind, sp, scr, mult, pre):
        if True:
            do = s["do"]
            if do in ("tap", "swipe", "key", "type", "login", "pull"):
                weight[0] += mult
            if do == "scroll_until":
                weight[0] += mult * (s["max_swipes"] + 1)
            if do == "start":
                return scr
            on = ("On %s, " % _clean(scr)) if scr else ""
            cap = (lambda t: t[:1].upper() + t[1:])
            if do == "wait":
                if ind == 8 and s.get("screen"):
                    n_screen[0] += 1
                    head = ["", "    # Screen %d: %s" % (n_screen[0], _clean(s["screen"]))]
                    at = len(lines) - 1 if lines and lines[-1].startswith("    if ctx.step(") else len(lines)
                    lines[at:at] = head  # before the step's `if ctx.step(N):`, at the function's indent
                to = (", timeout=%d" % s["timeout_s"]) if s.get("timeout_s") else ""
                wid = (", id=S[\"ids\"][%s]" % _lit(_key(s["id"], ids, "id"))) if s.get("id") else ""
                part = ("S[\"screens\"][%s]" % _lit(skey(s["screen"]))) if s.get("screen") else "None"
                wtx = (", text=%s" % _lit(s["text"])) if s.get("text") is not None else ""
                lines.append("%swait_focus(ctx, %s%s%s%s)" % (sp, part, to, wid, wtx))
                if ind > 8 or s.get("timeout_s") or s.get("id") or s.get("text") is not None:
                    what = " with ".join(x for x in (_clean(s.get("screen") or ""),
                                                     _clean((s.get("id") or "").split(":id/")[-1], 60),
                                                     ("\"%s\" showing" % _clean(s["text"], 60)) if s.get("text") is not None
                                                     else "") if x)
                    plan.append(pre + "Wait for %s%s." % (what, (" (up to %d s)" % s["timeout_s"])
                                                          if s.get("timeout_s") else ""))
                if s.get("screen"):
                    scr = s["screen"]
            elif do == "dismiss":
                helpers.add("dismiss")
                lines.append("%sdismiss(ctx)" % sp)
                plan.append(pre + "If a known popup is showing, dismiss it.")
            elif do == "tap" and s.get("item") and s.get("id"):
                var, rid = s["item"].split("|", 1)
                helpers.add("tap_row")
                lines.append("%stap_row(ctx, S[\"ids\"][%s], row_%s, S[\"ids\"][%s])"
                             % (sp, _lit(_key(rid, ids, "id")), var, _lit(_key(s["id"], ids, "id"))))
                plan.append(pre + "Tap the %s in that %s's row." % (_clean(s["id"].split(":id/")[-1], 60),
                                                                    _clean(rid.split(":id/")[-1], 60)))
            elif do == "tap" and s.get("item") and s["item"].split("|", 1)[0] in generic:
                var = s["item"].split("|", 1)[0]
                helpers.add("tap_match")
                lines.append("%stap_match(ctx, S[\"sel\"][%s], done_%s, row_%s, %s)" % (sp, _lit(generic[var][0]), var, var,
                                                                                     generic[var][1]))
                plan.append(pre + "Tap that item.")
            elif do == "tap" and s.get("item"):
                var, rid = s["item"].split("|", 1)
                k = _key(rid, ids, "id")
                if keyed.get(var):
                    helpers.add("tap_row")
                    lines.append("%stap_row(ctx, S[\"ids\"][%s], row_%s, None)" % (sp, _lit(k), var))
                else:
                    helpers.add("tap_id")
                    lines.append("%stap_id(ctx, S[\"ids\"][%s], nth=%s + 1)" % (sp, _lit(k), var))
                plan.append(pre + "Tap that %s." % _clean(rid.split(":id/")[-1], 60))
            elif do == "tap":
                tin = s.get("text_input")
                if tin:
                    helpers.add("tap_input")
                    if s.get("id"):
                        k = _key(s["id"], ids, "id")
                        lines.append("%stap_input(ctx, %s, S[\"ids\"][%s])" % (sp, _lit(tin), _lit(k)))
                        plan.append(pre + cap("%stap the %s that shows your %s." % (on, _clean(s["id"], 60), tin)))
                    else:
                        lines.append("%stap_input(ctx, %s)" % (sp, _lit(tin)))
                        plan.append(pre + cap("%stap the text that is your %s." % (on, tin)))
                elif s.get("id"):
                    helpers.add("tap_id")
                    k = _key(s["id"], ids, "id")
                    extra = ""
                    if s.get("text"):
                        extra = ", text=%s" % _lit(s["text"])
                    elif s.get("nth") and s["nth"] > 1:
                        extra = ", nth=%d" % s["nth"]
                    if s.get("in"):
                        extra += ", sec=" + seccode(s["in"])
                    lines.append("%stap_id(ctx, S[\"ids\"][%s]%s)" % (sp, _lit(k), extra))
                    what = label_of(s)
                    if s.get("nth") and s["nth"] > 1 and not s.get("text"):
                        what += " (number %d of its kind)" % s["nth"]
                    what += secplan(s.get("in"))
                    plan.append(pre + cap("%stap %s.%s" % (on, what, RAW_TAP_IDS if s.get("raw") else "")))
                elif s.get("text"):
                    helpers.add("tap_text")
                    lines.append("%stap_text(ctx, %s)" % (sp, _lit(s["text"])))
                    plan.append(pre + cap("%stap the text \"%s\"." % (on, _clean(s["text"], 60))))
                elif s.get("desc"):
                    helpers.add("tap_desc")
                    lines.append("%stap_desc(ctx, %s)" % (sp, _lit(s["desc"])))
                    plan.append(pre + cap("%stap \"%s\"." % (on, _clean(s["desc"], 60))))
                else:
                    helpers.add("tap_xy")
                    lines.append("%stap_xy(ctx, %d, %d)  # no id, text or description on this spot: coordinates"
                                 % (sp, s["x"], s["y"]))
                    plan.append(pre + cap("%stap the spot at %d, %d (no button name found, so this breaks if the "
                                          "layout moves).%s" % (on, s["x"], s["y"], RAW_TAP)))
            elif do == "swipe":
                helpers.add("scroll")
                (x, y), (x2, y2) = s["from"], s["to"]
                lines.append("%sscroll(ctx, %d, %d, %d, %d, %d)" % (sp, x, y, x2, y2, s["ms"]))
                plan.append(pre + cap("%sscroll %s.%s" % (on, "down" if y2 < y else "up" if y2 > y else "sideways",
                                                         RAW_SWIPE)))
            elif do == "key":
                if s["key"] == "KEYCODE_BACK":
                    helpers.add("go_back")
                    lines.append("%sgo_back(ctx)" % sp)
                    plan.append(pre + "Go back.")
                else:
                    helpers.add("press")
                    lines.append("%spress(ctx, %s)" % (sp, _lit(s["key"])))
                    plan.append(pre + "%s." % KEY_WORDS.get(s["key"], "press " + _clean(s["key"])).capitalize())
            elif do == "login":
                helpers.add("login_fill")
                lines.append("%slogin_fill(ctx, %s)" % (sp, _lit(s["login"])))
                plan.append(pre + "Fill the saved login %s into the focused field (Bot Phone types it; the task never "
                            "holds it)." % _clean(s["login"], 40))
            elif do == "type":
                helpers.add("type_input")
                fk = _key(s["field"], ids, "id")
                lines.append("%stype_input(ctx, %s, S[\"ids\"][%s])" % (sp, _lit(s["input"]), _lit(fk)))
                plan.append(pre + "Type your %s into %s (you give it each run; it is never stored in the task)."
                            % (s["input"], _clean(s["field"], 60)))
            elif do == "pause":
                helpers.add("pause")
                lines.append("%spause(ctx, %s)" % (sp, s["s"]))
                plan.append(pre + "Wait %s s." % s["s"])
            elif do == "pull":
                exp = s.get("expect") or s.get("count")
                byvar = isinstance(exp, str)
                dated_ = bool(s.get("date")) and not s.get("hold")  # hold: the script step names and dates them
                tmc = _lit(s["time"]) if dated_ else ""
                if dated_ and s["time"].partition("/")[0] in texts_all:
                    helpers.add("time_of")
                    tv, _, rest = s["time"].partition("/")
                    tmc = "time_of(ctx, %s%s, name=%s%s)" % (tv, (", " + _lit(rest)) if rest else "", _lit(tv),
                                                             (", default=%s" % _lit(s["time_default"]))
                                                             if s.get("time_default") else "")
                tail = ""
                if s.get("nn"):
                    tail = ", %s, %s, %s" % (_lit(s.get("pattern") or PATTERN_DEFAULT), _lit(s.get("time_by") or ""),
                                             _lit(str(s["nn"])))
                elif s.get("time_by"):
                    tail = ", %s, %s" % (_lit(s.get("pattern") or PATTERN_DEFAULT), _lit(s["time_by"]))
                elif s.get("pattern"):
                    tail = ", " + _lit(s["pattern"])
                tag = (", tag=[%s, %s, %s%s]" % (s["date"], _lit(s["name"]), tmc, tail)) if s.get("date") and \
                    not s.get("hold") else ""
                if s.get("hold"):
                    tag = ", hold=[%s]" % (s["date"] if s.get("date") else "\"\"")
                if s.get("wait_s"):
                    tag += ", wait_s=%d" % s["wait_s"]
                if s.get("retry_tap"):
                    rt = s["retry_tap"]
                    tag += ", retry=[%s, %s]" % (("S[\"ids\"][%s]" % _lit(_key(rt["id"], ids, "id"))) if rt.get("id")
                                                 else "None", _lit(rt["text"]) if rt.get("text") else "None")
                if s.get("wait_s") or s.get("retry_tap"):
                    tag += ", strict=True"
                if s.get("duplicates") == "same_bytes":
                    tag += ", dups=\"same_bytes\""
                call = "pull_new(ctx, S[\"files\"][%s], %s, seen_%s%s%s)" % (
                    _lit(fkey[s["dir"]]), _lit(s["ext"]), fkey[s["dir"]],
                    ((", expect=%s" % exp) if byvar else (", expect=%d" % exp)) if exp else "", tag)
                if byvar:
                    helpers.add("require")
                    lines.append("%sgot = %s" % (sp, call))
                    if counted:
                        lines.append("%spulled += got" % sp)
                    lines.append("%srequire(ctx, got == %s, %s)" % (sp, exp, _lit("the files this pull collected equal %s"
                                                                                % exp)))
                else:
                    lines.append("%s%s%s" % (sp, "pulled += " if counted else "", call))
                got = (" (as many as %s; any other number fails the run)" % exp) if byvar else \
                    (" (expect %d)" % exp) if exp else ""
                when = ""
                if dated_:
                    t1, _, t2 = s["time"].partition("/")
                    dflt = (", or %s when that text is empty" % s["time_default"]) if s.get("time_default") else ""
                    ts1 = ("the time read as %s (:NN%s)" % (t1, dflt)) if t1 in texts_all else \
                        ("%s exactly (one second more for each further file)" % t1) if SEC_TIME_RE.match(t1) else "%s:NN" % t1
                    tf1 = ("the time read as %s (:01%s)" % (t1, dflt)) if t1 in texts_all else "%s:01" % t1
                    zone = norm.get("time_zone") or TZ_DEFAULT
                    pat_ = s.get("pattern") or PATTERN_DEFAULT
                    nnw = ("%02d" % s["nn"]) if s.get("nn") else "NN"
                    when = (", named %s (+ extension%s) and dated %s (Bot Phone writes the date into each file after "
                            "pulling it: %s)" % (
                                pat_.replace("{name}", s["name"]).replace("{date}", "<date>").replace("{nn}", nnw),
                                (", the others counting on from %02d" % s["nn"]) if s.get("nn") else
                                "; one file per date, a second one stops the run" if "{nn}" not in pat_ else "",
                                "that %s" % s["date"],
                                ("%s %s" % (ts1, zone)) if not t2 else
                                ("the first%s at %s, the others at %s:NN, %s" % (
                                    {"row": " of each row", "pull": " of each pull"}.get(s.get("time_by"),
                                                                                         " of each date"),
                                    tf1, t2, zone))))
                if s.get("hold"):
                    when = ", held unnamed%s for the script step after it (bp.save names and dates them)" % (
                        (" with the date %s" % s["date"]) if s.get("date") else "")
                if s.get("wait_s") or s.get("retry_tap"):
                    when += "; it waits up to %d s for them%s, and fewer fails the run" % (
                        s.get("wait_s") or PULL_WAIT_DEFAULT, (", then taps %s once and waits again" % (
                            _clean(s["retry_tap"].get("id") or "\"%s\"" % s["retry_tap"].get("text"), 60)))
                        if s.get("retry_tap") else "")
                if s.get("duplicates") == "same_bytes":
                    when += "; only a file with the same bytes as one this run already kept is a duplicate (look-alike " \
                            "photos are all kept)"
                plan.append(pre + "Collect the new %sfiles in %s%s%s." % (((s["ext"].lstrip(".") + " ") if s["ext"] else ""),
                                                                          _clean(s["dir"]), got, when))
            elif do == "for_each" and s.get("match"):
                helpers.add("next_match")
                v = s["var"]
                spec = {k: s[k] for k in ("match", "in", "order", "dedupe", "scroll", "stop_before", "direction") if k in s}
                if spec.get("in"):
                    spec["in"] = {k: x for k, x in spec["in"].items() if k != "row_of"}
                name = selname(spec)
                generic[v] = (name, rowcode(s.get("in")))
                lines.append("%sdone_%s = {}" % (sp, v))
                lines.append("%sfor %s in range(%d):" % (sp, v, s.get("max") or ITEMS_DEFAULT))
                lines.append("%s    row_%s = next_match(ctx, S[\"sel\"][%s], done_%s, %s)" % (sp, v, _lit(name), v,
                                                                                       generic[v][1]))
                lines.append("%s    if row_%s is None:" % (sp, v))
                lines.append("%s        break" % sp)
                if s.get("as"):
                    lines.append("%s    %s = row_%s[0]" % (sp, s["as"], v))
                weight[0] += mult * (s.get("scroll") or 0)
                bits = ["%s first" % ("bottom-right" if s.get("order") == "reverse" else
                                      "in screen order: rows top to bottom, each left to right")]
                if s.get("scroll"):
                    bits.append("scrolling%s for more (at most %d swipes in all)" % (
                        " the strip sideways" if s.get("direction") == "right" else "", s["scroll"]))
                if s.get("stop_before"):
                    bits.append("stopping before %s" % selwords(s["stop_before"]))
                if s.get("as"):
                    bits.append("its text into %s" % s["as"])
                plan.append(pre + cap("%sfor each element with %s%s (%s; %s):" % (
                    on, selwords(s["match"]), secplan(s.get("in")), ("at most %d" % s["max"]) if s.get("max") else
                    "every one", "; ".join(bits))))
                emit(s["steps"], ind + 4, scr, mult * (s.get("max") or ITEMS_DEFAULT), pre + "  - ")
            elif do == "for_each" and s.get("next") and not s.get("date"):  # a viewer: pages by a button or a swipe
                helpers.add("next_page")
                v = s["var"]
                sw = s["next"].get("swipe")
                ropts = {k: s["next"][k] for k in ("retries", "retry_wait_s", "confirm") if k in s["next"]}
                if sw is not None:
                    spec = {"swipe": sw}
                    if s["next"].get("ms"):
                        spec["ms"] = s["next"]["ms"]
                    if s.get("in"):
                        spec["in"] = s["in"]
                else:
                    spec = {"match": {k: v for k, v in s["next"].items() if k not in ropts}}
                spec.update(ropts)
                nk = selname(spec)
                rid = ("S[\"ids\"][%s]" % _lit(_key(s["id"], ids, "id"))) if s.get("id") else "None"
                lines.append("%sdone_%s = []" % (sp, v))
                lines.append("%sfor %s in range(%d):" % (sp, v, s.get("max") or PAGES_UNDATED))
                lines.append("%s    row_%s = next_page(ctx, %s, S[\"sel\"][%s], done_%s)" % (sp, v, rid, _lit(nk), v))
                lines.append("%s    if row_%s is None:" % (sp, v))
                lines.append("%s        break" % sp)
                if s.get("as"):
                    lines.append("%s    %s = row_%s[0]" % (sp, s["as"], v))
                weight[0] += mult
                if sw is None:
                    turn = "tapping %s" % selwords(s["next"])
                    ends = "that button is gone, the page does not change, or a page comes back"
                elif isinstance(sw, dict):
                    turn = "swiping from %s to %s%s" % (sw["from"], sw["to"], secplan(s.get("in")))
                    ends = "the page does not change, or a page comes back"
                else:
                    turn = "swiping %s%s" % (sw, secplan(s.get("in")))
                    ends = "the page does not change, or a page comes back"
                told = ("told apart by the text of %s%s" % (_clean(s["id"].split(":id/")[-1], 60),
                                                             (", into %s" % s["as"]) if s.get("as") else "")
                        if s.get("id") else "told apart by the whole screen (a page counter if it shows one, else its "
                                            "elements and a small picture of it; not the status bar), each waiting "
                                            "until it holds still")
                nre = ropts.get("retries", 2)
                if sw is not None:
                    first = s["next"].get("ms") or 350
                    turn += " over %d ms" % first
                    tries = ("; a turn that changes nothing is looked at again after %s s and swiped again at another "
                             "speed (%s ms; the speed that last worked goes first), up to %d more time%s" % (
                                 ropts.get("retry_wait_s", 1.5), ", ".join(str(m) for m in (350, 450, 250, 600)
                                                                           if m != first), nre,
                                 "" if nre == 1 else "s")) if nre else ""
                else:
                    tries = ("; a turn that changes nothing is looked at again after %s s and tried again, up to %d "
                             "more time%s" % (ropts.get("retry_wait_s", 1.5), nre, "" if nre == 1 else "s")) if nre else ""
                ends = ends.replace("the page does not change", "the page does not change%s" % (
                    " after %d turns in a row" % (nre + 1) if nre else ""))
                if sw is not None:
                    ends += (", or it reached the photo count of the grid it was opened from (when that grid showed "
                             "all of the post's photos, counted after it was dragged into view) and one more turn "
                             "showed nothing new (a new photo there: the count was wrong, it goes on and the check is "
                             "not a full pass), after trying other gestures if it has fewer")
                if ropts.get("confirm") == "saved_file":
                    ends += ("; but while it has fewer pages than the grid showed (or no count), a turn that looks like "
                             "no change still counts as a page when the file saved on it has new bytes (a look-alike "
                             "photo), and the loop ends when that file has the same bytes as one already kept")
                plan.append(pre + cap("%sfor each page (%s; %s; then %s for the next one, waiting up to %s for it "
                                      "to change%s; it ends when %s):" % (
                                          on, ("at most %d" % s["max"]) if s.get("max") else "at most %d" % PAGES_UNDATED,
                                          told, turn, "3 s (1.5 s more on each try; its last try up to 25 s in all)" if nre else "10 s",
                                          tries, ends)))
                emit(s["steps"], ind + 4, scr, mult * (s.get("max") or PAGES_UNDATED), pre + "  - ")
            elif do == "for_each" and s.get("next"):  # one day per page, turned by a button
                helpers.add("next_day")
                k = _key(s["id"], ids, "id")
                v = s["var"]
                nk = selname({"match": dict(s["next"])})
                dspec = "[%s, None, %s, %s]" % (_lit(s["date"]), _lit(s.get("since") or ""), _lit(s["as"]))
                lines.append("%sdone_%s = []" % (sp, v))
                lines.append("%sfor %s in range(%d):" % (sp, v, s.get("max") or PAGES_DEFAULT))
                lines.append("%s    row_%s = next_day(ctx, S[\"ids\"][%s], S[\"sel\"][%s], done_%s, %s)"
                             % (sp, v, _lit(k), _lit(nk), v, dspec))
                lines.append("%s    if row_%s is None or not row_%s[2]:" % (sp, v, v))
                lines.append("%s        break" % sp)
                lines.append("%s    %s = row_%s[1]" % (sp, s["as"], v))
                weight[0] += mult
                bits = ["its %s heading read as a date (%s) into %s" % (_clean(s["id"].split(":id/")[-1], 60), s["date"],
                                                                         s["as"])]
                if s.get("since"):
                    bits.append("stopping at the first day before your %s; if it stops sooner (%s, the next button not "
                                "turning the page, or the run's time limit), the run says more_to_fetch and the next run "
                                "goes on from there" % (s["since"], ("its max of %d" % s["max"]) if s.get("max") else
                                                       "at most %d days" % PAGES_DEFAULT))
                bits.append("then tapping %s for the day before (the heading must change to an earlier date)"
                            % selwords(s["next"]))
                plan.append(pre + cap("%sfor each day shown, newest first (%s; %s):"
                                      % (on, ("at most %d" % s["max"]) if s.get("max") else "every one", "; ".join(bits))))
                emit(s["steps"], ind + 4, scr, mult * (s.get("max") or PAGES_DEFAULT), pre + "  - ")
                if s.get("since"):  # all of max used: turn once more and look at that day's date (no other action)
                    lines.append("%snext_day(ctx, S[\"ids\"][%s], S[\"sel\"][%s], done_%s, %s, peek=True)"
                                 % (sp, _lit(k), _lit(nk), v, dspec))
            elif do == "for_each" and s.get("as"):
                helpers.add("next_item")
                k = _key(s["id"], ids, "id")
                v = s["var"]
                keyed[v] = True
                dspec = ""
                if s.get("date"):
                    yid = ("S[\"ids\"][%s]" % _lit(_key(s["year_id"], ids, "id"))) if s.get("year_id") else "None"
                    dspec = ", date=[%s, %s, %s, %s]" % (_lit(s["date"]), yid, _lit(s.get("since") or ""), _lit(s["as"]))
                ropts = {x: s[x] for x in ("dedupe", "skip_if", "only_if") if s.get(x)}
                if ropts:
                    dspec += ", rows=S[\"sel\"][%s]" % _lit(selname(ropts))
                lines.append("%sdone_%s = [0]" % (sp, v))
                lines.append("%sfor %s in range(%d):" % (sp, v, s.get("max") or ITEMS_DEFAULT))
                lines.append("%s    row_%s = next_item(ctx, S[\"ids\"][%s], done_%s, %d%s)"
                             % (sp, v, _lit(k), v, s.get("scroll") or 0, dspec))
                lines.append("%s    if row_%s is None:" % (sp, v))
                lines.append("%s        break" % sp)
                if s.get("since"):
                    lines.append("%s    if not row_%s[2]:" % (sp, v))
                    lines.append("%s        break" % sp)
                lines.append("%s    %s = row_%s[%d]" % (sp, s["as"], v, 1 if s.get("date") else 0))
                weight[0] += mult * (s.get("scroll") or 0)
                bits = []
                if s.get("date"):
                    bits.append("its text read as a date (%s%s) into %s" % (s["date"], (", the year from %s" % _clean(
                        s["year_id"].split(":id/")[-1], 60)) if s.get("year_id") else ", the year guessed: the latest such "
                        "date on or before today", s["as"]))
                else:
                    bits.append("its text into %s" % s["as"])
                if s.get("since"):
                    bits.append("stopping at the first one before your %s; if it stops sooner (%s, the swipes "
                                "or the run's time limit), the run says more_to_fetch, the last synced day does not move "
                                "past what was done and the next run goes on from there" % (
                                    s["since"], "its max of %d" % s["max"] if s.get("max") else "the list's end"))
                if s.get("scroll"):
                    bits.append("scrolling down for more (at most %d swipes in all; it ends sooner when a swipe moves "
                                "nothing)" % s["scroll"])
                if s.get("dedupe") == "position":
                    bits.append("rows told apart by their place in the list, so rows with the same text are each done")
                if s.get("skip_if"):
                    bits.append("passing over rows with %s in them" % selwords(s["skip_if"]))
                if s.get("only_if"):
                    bits.append("only rows with %s in them" % selwords(s["only_if"]))
                plan.append(pre + cap("%sfor each %s, top to bottom (%s; %s):"
                                      % (on, _clean(s["id"].split(":id/")[-1], 60),
                                         ("at most %d" % s["max"]) if s.get("max") else "every one", "; ".join(bits))))
                emit(s["steps"], ind + 4, scr, mult * (s.get("max") or ITEMS_DEFAULT), pre + "  - ")
                if s.get("date") and s.get("since"):  # all of max used: one look (no action) at the next row's date
                    lines.append("%snext_item(ctx, S[\"ids\"][%s], done_%s, %d%s, peek=True)"
                                 % (sp, _lit(k), v, s.get("scroll") or 0, dspec))
            elif do == "for_each":
                helpers.add("item_count")
                k = _key(s["id"], ids, "id")
                v = s["var"]
                lines.append("%sfor %s in range(%d):" % (sp, v, s.get("max") or ITEMS_DEFAULT))
                lines.append("%s    if %s >= item_count(ctx, S[\"ids\"][%s]):" % (sp, v, _lit(k)))
                lines.append("%s        break" % sp)
                plan.append(pre + cap("%sfor each %s on the screen%s:"
                                      % (on, _clean(s["id"].split(":id/")[-1], 60),
                                         (" (at most %d)" % s["max"]) if s.get("max") else "")))
                emit(s["steps"], ind + 4, scr, mult * (s.get("max") or ITEMS_DEFAULT), pre + "  - ")
            elif do == "read_text":
                helpers.add("read_text")
                sel = {"id": "S[\"ids\"][%s]" % _lit(_key(s["id"], ids, "id"))} if s.get("id") else None
                selc = ("{\"id\": %s}" % sel["id"]) if sel else "S[\"sel\"][%s]" % _lit(selname(s["match"]))
                extra = (", pattern=%s" % _lit(s["pattern"])) if s.get("pattern") else ""
                if s.get("in"):
                    extra += ", sec=" + seccode(s["in"])
                if s.get("optional"):
                    extra += ", optional=True"
                call = "read_text(ctx, %s%s)" % (selc, extra)
                if s.get("date"):  # the text read as a date by Bot Phone (YYYY-MM-DD); not a date: the run stops
                    helpers.add("date_of")
                    call = "date_of(ctx, %s, %s, %s)" % (call, _lit(s["date"]), _lit(s["as"]))
                lines.append("%s%s = ctx.keep(%s, %s)" % (sp, s["as"], _lit(s["as"]), call))
                what = _clean(s["id"].split(":id/")[-1], 60) if s.get("id") else selwords(s["match"])
                plan.append(pre + cap("%sread the text of %s%s%s as %s%s." % (
                    on, what, secplan(s.get("in")), " (the part its pattern keeps)"
                    if s.get("pattern") else "", s["as"], (" (a date shown as %s; anything else stops the run)"
                                                           % s["date"]) if s.get("date") else "")))
            elif do == "wait_any":
                helpers.add("wait_any")
                call = "wait_any(ctx, S[\"sel\"][%s], %d)" % (_lit(selname({"any": s["any"]})), s.get("timeout_s") or 20)
                if s.get("as"):
                    lines.append("%s%s = ctx.keep(%s, %s)" % (sp, s["as"], _lit(s["as"]), call))
                else:
                    lines.append("%s%s" % (sp, call))
                plan.append(pre + cap("%swait up to %d s until one of these shows: %s%s." % (
                    on, s.get("timeout_s") or 20, "; ".join("(%d) %s" % (k + 1, selwords(a)) for k, a in enumerate(s["any"])),
                    (" (which one into %s)" % s["as"]) if s.get("as") else "")))
            elif do == "read_number":
                helpers.add("read_number")
                k = _key(s["id"], ids, "id")
                lines.append("%s%s = ctx.keep(%s, read_number(ctx, S[\"ids\"][%s]))" % (sp, s["as"], _lit(s["as"]), _lit(k)))
                if s["as"] in reads:
                    lines.append("%ssum_%s = ctx.keep(%s, sum_%s + %s)" % (sp, s["as"], _lit("sum_" + s["as"]), s["as"],
                                                                       s["as"]))
                plan.append(pre + cap("%sread the number shown in %s (%s)." % (on, _clean(s["id"].split(":id/")[-1], 60),
                                                                              s["as"])))
            elif do == "scroll_until":
                helpers.add("scroll_to")
                idl = ("S[\"ids\"][%s]" % _lit(_key(s["id"], ids, "id"))) if s.get("id") else "None"
                what = " ".join(x for x in (_clean((s.get("id") or "").split(":id/")[-1], 60),
                                            (("text containing \"%s\"" if s.get("contains") else "\"%s\"")
                                             % _clean(s["text"], 60)) if s.get("text") else "") if x)
                lines.append("%sscroll_to(ctx, %s, %s, %d, %s%s%s)" % (sp, idl, _lit(s["text"]) if s.get("text") else "None",
                                                                      s["max_swipes"], _lit(s["direction"]),
                                                                      ", contains=True" if s.get("contains") else "",
                                                                      (", sec=" + seccode(s["in"]))
                                                                      if s.get("in") else ""))
                what += secplan(s.get("in"))
                plan.append(pre + cap("%sscroll %s until %s shows (at most %d swipes, else stop)."
                                      % (on, s["direction"], what, s["max_swipes"])))
            elif do == "repeat":
                helpers.add("on_screen") if s.get("until_screen") else None
                lines.append("%sfor r%d in range(%d):" % (sp, ind // 4, s.get("times") or TIMES_DEFAULT))
                if s.get("until_screen"):
                    lines.append("%s    if on_screen(ctx, S[\"screens\"][%s]):" % (sp, _lit(skey(s["until_screen"]))))
                    lines.append("%s        break" % sp)
                plan.append(pre + ("Repeat up to %d times%s:" % (s["times"], (", until %s shows" % _clean(
                    s["until_screen"])) if s.get("until_screen") else "") if s.get("times") else
                    "Repeat until %s shows:" % _clean(s["until_screen"])))
                emit(s["steps"], ind + 4, scr, mult * (s.get("times") or TIMES_DEFAULT), pre + "  - ")
            elif do == "if_screen":
                helpers.add("on_screen")
                lines.append("%sif on_screen(ctx, S[\"screens\"][%s]):" % (sp, _lit(skey(s["screen"]))))
                plan.append(pre + "If %s shows:" % _clean(s["screen"]))
                if s["then"]:
                    emit(s["then"], ind + 4, s["screen"], mult, pre + "  - ")
                else:
                    lines.append("%s    pass" % sp)
                    plan.append(pre + "  - nothing.")
                if s["else"]:
                    lines.append("%selse:" % sp)
                    plan.append(pre + "Otherwise:")
                    emit(s["else"], ind + 4, scr, mult, pre + "  - ")
            elif do == "script":
                helpers.add("script")
                k = "p%d" % (len(scripts_) + 1)
                scripts_[k] = {"code": s["code"]}
                for f_ in ("as", "timeout_s", "duplicates"):
                    if s.get(f_) is not None:
                        scripts_[k][f_] = s[f_]
                if s.get("intent"):
                    scripts_[k]["intent"] = s["intent"][:300]
                if s.get("dirs"):
                    plan.append(pre + "The script may list and collect files in %s." % ", ".join(_clean(d) for d in s["dirs"]))
                kw = "".join(", %s=%s" % (v_, v_) for v_ in s.get("vars") or [])
                lines.append("%sscript(ctx, %s%s)" % (sp, _lit(k), kw))
                plan.append(pre + cap("%srun the bot's script %s (%d lines, in the scripts sandbox: only this app and "
                                      "these folders%s; it sees the run's rows and held files%s and can name and date "
                                      "them)." % (on, k, s["code"].count("\n") + 1, (", up to %d s" % s["timeout_s"])
                                                  if s.get("timeout_s") else "",
                                                  (" and " + ", ".join(s["vars"])) if s.get("vars") else "")))
            elif do == "ask_bot":
                helpers.add("ask_bot")
                k = "a%d" % (len(askers) + 1)
                askers[k] = {x: (list(s[x]) if isinstance(s[x], list) else dict(s[x]) if isinstance(s[x], dict) else s[x])
                             for x in ("kind", "question", "answers", "default", "check", "context", "allow",
                                       "wait_min", "max_per_run", "exact_from_screen") if s.get(x) is not None}
                if s.get("intent"):
                    askers[k]["intent"] = s["intent"]
                if s.get("steps"):  # the answers this step has steps for (a verify without a differs case stops)
                    askers[k]["cases"] = [c["answer"] for c in s["steps"]]
                var = "a%d" % (ind // 4)
                kw = "".join(", %s=%s" % (v_, v_) for v_ in (s.get("context") or {}).get("vars") or [])
                lines.append("%s%s = ask_bot(ctx, %s%s)" % (sp, var, _lit(k), kw))
                if s["kind"] == "act":
                    plan.append(pre + cap("%sask your bot: \"%s\" (it may only %s; then the run goes on)." % (
                        on, _clean(s["question"], 200), ", ".join(x if isinstance(x, str) else "press the one button %s"
                                                                  % json.dumps(x["commit"]) for x in s["allow"]))))
                elif s.get("exact_from_screen"):
                    plan.append(pre + cap("%sask your bot: \"%s\" (it answers with one label exactly as the screen shows "
                                          "it; anything else fails the step)." % (on, _clean(s["question"], 200))))
                else:
                    plan.append(pre + cap("%sask your bot: \"%s\" (it picks one of: %s%s)." % (
                        on, _clean(s["question"], 200), ", ".join(s["answers"]),
                        ("; %s if it does not answer in time" % s["default"]) if s.get("default") else
                        "; the run stops if it does not answer in time")))
                for i_, c in enumerate(s.get("steps") or []):
                    lines.append("%s%s %s == %s:" % (sp, "if" if i_ == 0 else "elif", var, _lit(c["answer"])))
                    plan.append(pre + "If the answer is %s:" % c["answer"])
                    emit(c["steps"], ind + 4, scr, mult, pre + "  - ")
            elif do == "judge":
                helpers.add("judge")
                k = "j%d" % (len(judges) + 1)
                judges[k] = {"question": s["question"], "answers": list(s["answers"])}
                if s.get("intent"):
                    judges[k]["intent"] = s["intent"]
                var = "j%d" % (ind // 4)
                lines.append("%s%s = judge(ctx, %s)" % (sp, var, _lit(k)))
                plan.append(pre + cap("%sask the AI: \"%s\" (it picks one of: %s; the run stops if it cannot)." % (
                    on, _clean(s["question"], 200), ", ".join(s["answers"]))))
                for i_, c in enumerate(s.get("steps") or []):
                    lines.append("%s%s %s == %s:" % (sp, "if" if i_ == 0 else "elif", var, _lit(c["answer"])))
                    plan.append(pre + "If the answer is %s:" % c["answer"])
                    emit(c["steps"], ind + 4, scr, mult, pre + "  - ")
        return scr

    scr = first
    intents = []
    for i, s0 in enumerate(norm["steps"]):
        if s0.get("intent"):
            intents.append({"step": i, "do": s0["do"], "intent": s0["intent"],
                            **({"on_fail": s0["on_fail"]} if s0.get("on_fail") else {})})
        if i == 0 and s0["do"] == "start":
            if s0.get("intent"):
                plan[0] = "%s: %s" % (s0["intent"][:1].upper() + s0["intent"][1:].rstrip("."), plan[0][:1].lower() + plan[0][1:])
            continue
        lines.append("    if ctx.step(%d):%s" % (i, ("  # " + _clean(s0["intent"], 100)) if s0.get("intent") else ""))
        if s0["do"] != "read_number":  # a step that reads in a loop starts again from its own start value on resume
            for v in sorted({x["as"] for x in walk([s0]) if x["do"] == "read_number" and x["as"] in reads}):
                lines.append("        sum_%s = ctx.kept(%s, sum_%s)" % (v, _lit("sum_%s_s%d" % (v, i)), v))
                lines.append("        ctx.keep(%s, sum_%s)" % (_lit("sum_%s_s%d" % (v, i)), v))
        scr = emit([s0], 8, scr, 1, "")
    succ = norm["success"]
    end = succ.get("end_screen") or first
    skey(end)
    lines.append("")
    lines.append("    # Done: a successful run ends on %s" % _clean(end))
    lines.append("    wait_focus(ctx, S[\"screens\"][%s])" % _lit(skey(end)))
    if counted:
        helpers.add("require")
        fe = succ["files_equal"] if isinstance(succ["files_equal"], list) else [succ["files_equal"]]
        lines.append("    require(ctx, pulled == %s, %s)" % (" + ".join(("sum_" + x) if x in reads else x for x in fe),
                                                           _lit("the files collected equal %s" % " + ".join(fe))))
    nfiles = succ.get("files")
    files_txt = ""
    if nfiles:
        files_txt = " and hand the %d file(s) to your bot" % nfiles
    elif succ.get("files_min"):
        files_txt = " and hand at least %d file(s) to your bot" % succ["files_min"]
    plan.append("Finish on %s%s." % (_clean(end), files_txt))
    if counted:
        fe = succ["files_equal"] if isinstance(succ["files_equal"], list) else [succ["files_equal"]]
        plan.append("Success check: the number of files collected must equal %s%s, or the run fails." % (
            " + ".join(fe), " (each added up over every item it was read for)" if any(
                x["do"] == "read_number" and x["as"] in fe for s0 in norm["steps"] if s0["do"] != "read_number"
                for x in walk([s0])) else ""))
    head = "drafted by Bot Phone from a step list submitted by %s." % _clean(meta.get("by") or "a bot", 60)
    note = "Screens and resource ids from the submitted step list. One place to fix when the app changes."
    ends = "Ends on %s%s." % (_clean(end), (", with %d new file(s)" % nfiles) if nfiles else
                              (", with at least %d new file(s)" % succ["files_min"]) if succ.get("files_min") else "")
    doc = ['"""%s: %s' % (_clean(title, 80) or name, head), "",
           "Goal: %s" % (_clean(norm.get("goal"), 300) or "(not given)"), ends,
           "Generated code: only ctx.phone driver calls through the botphone_task helpers. The self-serve gate checks",
           "it before it can run (step_list_reference). Screen names and resource ids live in screens.json.",
           '"""']
    imp = "from botphone_task import " + ", ".join(sorted(helpers))
    steps_py = "\n".join(doc) + "\n" + imp + "\n\n\n" + "\n".join(lines) + "\n"
    screens_json = {"_note": note, "package": pkg, "launch": norm["launch"], "screens": dict(sorted(screens.items())),
                    "ids": dict(sorted(ids.items())), "files": dict(sorted(folders.items()))}
    rdays = {s0["as"]: s0.get("relative_days", "skip") for s0 in walk(norm["steps"])
             if s0["do"] == "for_each" and s0.get("date") and s0.get("as")}
    if rdays:  # the parent dates each loop's rows this way (selfserve.py day); left out (older lists): "newer"
        screens_json["relative_days"] = dict(sorted(rdays.items()))
    if dz:
        screens_json["dismiss"] = [list(x) for x in dz]
    if norm.get("system_dialogs") is False:
        screens_json["system_dialogs"] = False
    if sels:
        screens_json["sel"] = dict(sorted(sels.items()))
    if judges:
        screens_json["judge"] = judges
    if askers:
        screens_json["ask_bot"] = askers
    if scripts_:
        screens_json["scripts"] = scripts_
    by_ext = succ.get("by_ext")
    expected = {"end_screen": end}
    if "files" in succ:
        expected["files"] = succ["files"]
    elif "files_min" in succ:
        expected["files_min"] = succ["files_min"]
    elif counted:
        # the run's own require compares with the numbers on the screen; 0 files is a pass only with proof that
        # the day was quiet (selfserve.matches: each counter read, or its dated loop reached a row before since)
        expected["files_equal"] = succ["files_equal"]
        expected["zero_proof"] = zero_proof_map(norm, succ["files_equal"])
    else:
        expected["files"] = 0
    if by_ext is not None:   # file types are checked only when the list states them (no by_ext: the count decides)
        expected["by_ext"] = by_ext
    actions = ["screen", "input", "apps"] + (["files.read"] if pull_dirs else [])
    gen = {"from_steps": True}
    gen["drafted_at"] = dt.datetime.fromtimestamp(meta.get("drafted_at") or 0, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    task = {
        "name": name, "version": "1.0.0", "title": _clean(title, 80) or name.replace("_", " "), "engine": "selfserve",
        "generated": gen,
        "app": {"package": pkg, "name": pkg.split(".")[-1], "login": "human"},
        "grants_hint": {"actions": actions, "packages": [pkg]},
        "inputs": dict(sorted(inputs.items())),
        "outputs": ({"files": {"type": "files", "from": sorted(pull_dirs),
                               "note": "the files that appeared in these folders during the run, as the app made them"}}
                    if pull_dirs else {}),
        "questions": {}, "steps": ["extract", "handoff"],
        # one run-wide backstop: no action cap; the owner may set 5 min-4 h at publish
        # runs a day: the owner's daily cap (kept by the host), shown by get_shortcut; nothing here to disagree with it
        "limits": {"max_runtime_min": CHECK.RUNTIME_DEFAULT_MIN, "one_run_per_phone": True},
        "expected": expected,
        "time_zone": norm.get("time_zone") or TZ_DEFAULT,  # dated files' times and an input's "today"
    }
    if norm.get("ask_bot") is not None:
        task["ask_bot"] = dict(norm["ask_bot"])  # recover / wait_min
    if norm.get("intent"):
        task["intent"] = norm["intent"]  # kept with every version: why, success, the plain steps (a rebuild's basis)
    task["intents"] = intents  # what each top-level step is for: the plan, failure reports and resume use it
    files = {"shortcut.json": json.dumps(task, ensure_ascii=False, indent=1, sort_keys=False) + "\n",
             "screens.json": json.dumps(screens_json, ensure_ascii=False, indent=1) + "\n", "steps.py": steps_py}
    return {"files": files, "plan": plan, "task": task, "screens": screens_json, "expected": expected}
