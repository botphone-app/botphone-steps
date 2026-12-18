"""Policy data the host can extend privately: the vocabulary of commit-class buttons (Send, Post, Pay, Delete ...).

The gate's mechanism and its default vocabulary are public. A host that wants a longer list (more words, more languages)
keeps the extra words in a private JSON file and points BOTPHONE_STEPS_POLICY_FILE at it:

    {"commit_words_en": ["tip", "bid"], "commit_words_zh": ["\u6253\u8d4f"]}

The file only ever adds words. A file that cannot be read, or holds anything else, raises PolicyError at import: a
mistake must not quietly weaken the gate. With no file set the vocabulary below is the whole list.

The lists and heuristics a host uses to refuse risky apps, terms and abuse are not part of this package and have no
seam here: they live with the host.
"""
import json
import os
import re

COMMIT_WORDS_EN = ("send", "post", "publish", "submit", "share", "pay", "buy", "purchase", "confirm", "delete", "remove",
                   "reply", "forward", "order", "checkout", "check out", "transfer", "subscribe", "donate")
COMMIT_WORDS_ZH = ("\u53d1\u9001", "\u767c\u9001", "\u53d1\u5e03", "\u767c\u5e03", "\u767c\u4f48", "\u63d0\u4ea4",
                   "\u5206\u4eab", "\u652f\u4ed8", "\u4ed8\u6b3e", "\u8d2d\u4e70", "\u8cfc\u8cb7", "\u786e\u8ba4",
                   "\u78ba\u8a8d", "\u5220\u9664", "\u522a\u9664", "\u79fb\u9664", "\u56de\u590d", "\u56de\u8986",
                   "\u8f6c\u53d1", "\u8f49\u767c", "\u4e0b\u5355", "\u4e0b\u55ae", "\u7ed3\u8d26", "\u7d50\u5e33",
                   "\u8f6c\u8d26", "\u8f49\u5e33")
ENV = "BOTPHONE_STEPS_POLICY_FILE"
MAX_EXTRA = 500


class PolicyError(Exception):
    pass


def _words(data, key):
    v = data.get(key, [])
    if not isinstance(v, list) or len(v) > MAX_EXTRA or not all(isinstance(w, str) and 1 <= len(w.strip()) <= 40 for w in v):
        raise PolicyError("%s must be a list of up to %d words of 1-40 characters" % (key, MAX_EXTRA))
    return tuple(w.strip() for w in v)


def load(path=None, environ=None):
    """-> (extra English words, extra Chinese words) from the private policy file, or two empty tuples."""
    path = path if path is not None else (environ if environ is not None else os.environ).get(ENV)
    if not path:
        return (), ()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise PolicyError("cannot read the policy file %s: %s" % (ENV, e))
    if not isinstance(data, dict) or set(data) - {"commit_words_en", "commit_words_zh"}:
        raise PolicyError("the policy file may only hold commit_words_en and commit_words_zh")
    return _words(data, "commit_words_en"), _words(data, "commit_words_zh")


def commit_vocabulary(path=None, environ=None):
    """-> (the English alternation, the Chinese alternation) as regex source: the public words plus the private extras."""
    extra_en, extra_zh = load(path, environ)
    en = COMMIT_WORDS_EN + tuple(w for w in extra_en if w.lower() not in COMMIT_WORDS_EN)
    zh = COMMIT_WORDS_ZH + tuple(w for w in extra_zh if w not in COMMIT_WORDS_ZH)
    return "|".join(re.escape(w).replace("\\ ", " ") if w not in COMMIT_WORDS_EN else w for w in en), \
        "(" + "|".join(re.escape(w) if w not in COMMIT_WORDS_ZH else w for w in zh) + ")"
