"""Submitted step list -> draft task.

Input: the step list a bot submits (the connector commands that worked, botphone_steps/steplist.py). Output: a
deterministic draft: shortcut.json, screens.json, steps.py (only ctx.phone driver calls through the botphone_task
helpers, every screen change waited for with wait_focus / Stuck) and a plain-language plan for the person to approve.
There is no recording: the host never drafts from what a bot did live.
"""
from __future__ import annotations

import hashlib
import json
import re

# "=" kept (a title "only when send=yes" read "sendyes"); it can't end a docstring
# or a comment. Quotes, backslashes, newlines, <, > and backticks still go.
SAFE_TEXT = re.compile(r"[^\w .,:;!?()&+/'@#%=-]", re.UNICODE)
KEY_WORDS = {"KEYCODE_ENTER": "press Enter", "KEYCODE_SEARCH": "press Search", "KEYCODE_TAB": "press Tab",
             "KEYCODE_DEL": "press Delete (backspace)", "KEYCODE_BACK": "go back"}


class ConvertError(Exception):
    pass


def _clean(s, n=120) -> str:
    return SAFE_TEXT.sub("", " ".join(str(s or "").split()))[:n].strip()


def _key(s: str, used: dict, prefix: str) -> str:
    base = re.sub(r"[^a-z0-9_]", "_", (s or "").lower()).strip("_")[:40] or prefix
    if not base[0].isalpha():
        base = prefix + "_" + base
    k, i = base, 2
    while k in used and used[k] != s:
        k, i = "%s_%d" % (base, i), i + 1
    used[k] = s
    return k


def _lit(v) -> str:
    """A Python string literal in double quotes (a JSON string is one)."""
    return json.dumps(v, ensure_ascii=False)


def plan_hash(out: dict) -> str:
    return hashlib.sha256(json.dumps({"plan": out["plan"], "files": out["files"]}, sort_keys=True,
                                     ensure_ascii=False).encode()).hexdigest()


def convert_steps(lst: dict, name: str, title: str = "", by: str = "", drafted_at: float = 0.0) -> dict:
    """A submitted step list -> files. Raises steplist.StepListError (every problem listed) for a list that is not
    valid, steplist.RewriteNeeded when the lint hard gate refuses it."""
    from . import steplist as SL
    from . import lint as LINT
    norm = SL.validate(lst)
    flags = LINT.lint_list(norm) + LINT.goal_flags(norm)  # save-time lint and goal flags (feedback), then the gates
    hard = LINT.gate_list(norm)  # the hard gate: rewrite, not re-plan
    if hard:
        raise SL.RewriteNeeded(hard + [LINT.REWRITE])
    out = SL.compile_list(norm, name, title, {"source": "steps", "by": by, "drafted_at": drafted_at})
    out.update(level="submitted", plan_sha=plan_hash(out), package=norm["app"], step_list=norm, flags=flags,
               source="steps", lint=LINT.summary(flags))
    return out
