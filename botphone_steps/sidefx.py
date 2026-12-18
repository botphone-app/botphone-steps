"""Steps with side effects: try_steps and
REST draft checks - never send, post, pay or delete unless asked with side_effects: true.

A step has a side effect when the bot marks it side_effect: true, or when it taps a commit-class button: the same
English and Chinese words the host's purchase guard and ask_bot
treat as committing (botphone_steps/check.py COMMIT_*, one list). Text and descriptions count when short (a post's body that mentions "send" is not a button); ids
only in button-like forms (text_send, btn_post, iv_delete, ...)."""
from .check import COMMIT_EN, COMMIT_ID, COMMIT_TEXT, COMMIT_ZH, commit_like  # noqa: F401  one list with ask_bot


def step_side_effect(s: dict) -> bool:
    """A normalized step: marked side_effect: true, or a tap on a commit-class button (by its id, text or label)."""
    if s.get("side_effect") is True:
        return True
    if s.get("do") == "tap":
        return commit_like(s.get("id") or "", s.get("text") or s.get("label") or "", s.get("desc") or "")
    return False
