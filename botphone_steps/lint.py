"""Save-time lint for submitted step lists. lint_list: feedback flags
(level "lint") the bot sees in the draft answer and the person under Checks. gate_list: the hard gate, which rejects a
list with a fix-it hint naming the replacement command for each problem.

- runs of raw swipes            -> scroll_until {id | text, max_swipes}
- repeated UI reads (polling)   -> wait_for_screen {screen | id, timeout_s}
- taps by coordinates           -> tap_id {id (text as the fallback)}
- repeat blocks of pauses/swipes, pauses right before a wait -> wait_for_screen / scroll_until

goal_flags (level "goal"): a plan that does not check what its goal needs. A number read_number reads
that nothing compares, an input no step uses, a success check that only counts files while the list reads counters.
Shown to the bot with the lint and to the person next to the goal on the review page, with what the run really checks
(verifies). Plain rules on the list, no AI.
"""

import json

from . import vocab as V

SWIPE_RUN = 2  # this many raw swipes in a row is a scroll_until


def _lint(rule, where, msg, suggest):
    # what the bot reads is in the neutral names (the tools' names; botphone_steps/vocab.py)
    return {"step": where, "level": "lint", "rule": rule, "msg": V.words(msg),
            "suggest": V.to_neutral(suggest) if isinstance(suggest, dict) and "do" in suggest else suggest}


def lint_list(norm: dict) -> list:
    """A step list (normalized) -> lint flags; where = the step's path."""
    out = []

    def visit(steps, where):
        i = 0
        while i < len(steps):
            s, at = steps[i], "%s[%d]" % (where, i)
            if s["do"] == "swipe":
                j = i
                while j < len(steps) and steps[j]["do"] == "swipe":
                    j += 1
                if j - i >= SWIPE_RUN:
                    nxt = steps[j] if j < len(steps) else {}
                    target = ({"id": nxt["id"]} if nxt.get("do") == "tap" and nxt.get("id") else
                              {"text": nxt["text"]} if nxt.get("do") == "tap" and nxt.get("text") else
                              {"id": "<the id you are looking for>"})
                    out.append(_lint("swipe_run", "%s[%d-%d]" % (where, i, j - 1), "%d raw swipes in a row" % (j - i),
                                     dict({"do": "scroll_until"}, **target, max_swipes=min(30, j - i + 3))))
                    i = j
                    continue
            if s["do"] == "pause" and i + 1 < len(steps) and steps[i + 1]["do"] == "wait":
                out.append(_lint("pause_before_wait", at, "a pause right before a wait: the wait already waits",
                                 {"do": "wait_for_screen", "screen": steps[i + 1].get("screen"),
                                  "timeout_s": min(60, int(20 + s["s"]))}))
            if s["do"] == "repeat" and s.get("until_screen") and s["steps"] and \
                    all(x["do"] in ("pause", "wait") for x in s["steps"]):
                out.append(_lint("polling", at, "a repeat that only waits: polling",
                                 {"do": "wait_for_screen", "screen": s["until_screen"], "timeout_s": 60}))
            elif s["do"] == "repeat" and s["steps"] and all(x["do"] in ("swipe", "pause") for x in s["steps"]):
                out.append(_lint("swipe_run", at, "a repeat of raw swipes",
                                 {"do": "scroll_until", "id": "<the id you are looking for>",
                                  "max_swipes": min(30, s.get("times") or 30)}))
            if s["do"] == "ask_bot":  # 7: every ask wakes a bot and waits for it
                if s.get("kind") == "choose" and not s.get("default") and not s.get("exact_from_screen"):
                    # exact_from_screen may not have a default (steplist.py): nothing to suggest
                    out.append(_lint("ask_no_default", at, "an ask_bot choose without default: a scheduled run fails "
                                     "(waited_on_bot) when the bot does not answer in time",
                                     "default: the answer that is safe when nobody answers"))
                if loop_depth[0] and not s.get("max_per_run"):
                    out.append(_lint("ask_in_loop", at, "an ask_bot step in a loop asks the bot once per row (at most "
                                     "10 by default)", "max_per_run: how many times it may ask in one run"))
                if any(isinstance(e, dict) and "commit" in e for e in s.get("allow") or []):
                    out.append(_lint("ask_commit", at, "this ask lets the bot press a Send / Post-like button",
                                     "only when the shortcut's goal is to send it; a person checks the plan"))
            for k in ("steps", "then", "else"):
                if isinstance(s.get(k), list):
                    loop = s["do"] in ("for_each", "repeat") and k == "steps"
                    loop_depth[0] += loop
                    visit(s[k], "%s.%s" % (at, k))
                    loop_depth[0] -= loop
            i += 1
    loop_depth = [0]
    visit(norm["steps"], "steps")
    return out


def _walk(steps):
    for s in steps if isinstance(steps, list) else []:
        if isinstance(s, dict):
            yield s
            for k in ("steps", "then", "else"):
                yield from _walk(s.get(k))


def goal_flags(norm: dict) -> list:
    """A normalized list -> flags where the plan checks less than it reads or declares."""
    out = []
    steps = list(_walk(norm.get("steps")))
    succ = norm.get("success") or {}
    fe = succ.get("files_equal")
    fe = fe if isinstance(fe, list) else ([fe] if fe else [])
    reads = []
    for s in steps:
        if s["do"] == "read_number" and s["as"] not in reads:
            reads.append(s["as"])
    used = set(fe) | {s["expect"] for s in steps if s["do"] == "pull" and isinstance(s.get("expect"), str)}
    for v in reads:
        if v not in used:
            out.append({"step": "success", "level": "goal", "rule": "unused_read",
                        "msg": "read_number %s is read but nothing compares it with the files: use pull {expect: %s} "
                               "(per item) or success {files_equal: %s}" % (v, v, v)})
    ins = set()
    for s in steps:
        for k in ("input", "text_input", "since"):
            if isinstance(s.get(k), str):
                ins.add(s[k])
        if isinstance(s.get("if_input"), dict):
            ins.add(s["if_input"].get("name"))
        e = s.get("expect_text_input")
        if e:
            ins.add(e if isinstance(e, str) else e.get("input"))
    # a script step gets every declared input (run(bp, inputs), bp.context.inputs) and may read one by a
    # computed name, so a list with a script step uses them all (simpler and surer than reading the script's source)
    scripted = any(s.get("do") == "script" for s in steps)
    for k in sorted(norm.get("inputs") or {}):
        if k not in ins and not scripted:
            out.append({"step": "inputs", "level": "goal", "rule": "unused_input",
                        "msg": "the input %s is declared but no step uses it (type, tap text_input, for_each since, "
                               "if_input, expect_text_input, or a script step)" % k})
    if reads and not used:
        out.append({"step": "success", "level": "goal", "rule": "count_only",
                    "msg": "the success check only counts files, but the list reads %s: check the files against "
                           "%s" % (", ".join(reads), "it" if len(reads) == 1 else "them")})
    return out


def verifies(lst) -> list:
    """What a run of this list really checks, in plain words (shown next to the goal). lst: the public or normalized
    list."""
    out = []
    if not isinstance(lst, dict):
        return out
    succ = lst.get("success") or {}
    if succ.get("end_screen"):
        out.append("It ends on %s." % succ["end_screen"])
    fe = succ.get("files_equal")
    fe = fe if isinstance(fe, list) else ([fe] if fe else [])
    if fe:
        out.append("The files collected equal the number(s) read on the screen (%s), added up over the run." % " + ".join(fe))
    elif "files" in succ:
        out.append("Exactly %s file(s) are collected." % succ["files"])
    elif succ.get("files_min"):
        out.append("At least %s file(s) are collected; the number is not compared with anything on the screen."
                   % succ["files_min"])
    if succ.get("by_ext"):
        out.append("File types: %s." % ", ".join("%s %s" % (v, k) for k, v in sorted(succ["by_ext"].items())))
    for s in _walk(lst.get("steps")):
        do = s.get("do")
        if do == "for_each" and s.get("since"):
            out.append("Only %s rows dated on or after your %s are walked (newest first; it stops at the first older "
                       "one)." % (s.get("id"), s["since"]))
        elif do == "for_each" and s.get("scroll") and s.get("match"):
            out.append("The section is scrolled for more items matching %s (at most %s swipes; each item once)." % (
                ", ".join("%s %s" % (k, v) for k, v in s["match"].items())[:80], s["scroll"]))
        elif do == "for_each" and s.get("scroll"):
            out.append("The %s list is scrolled for more rows (at most %s swipes)." % (s.get("id"), s["scroll"]))
        if do == "pull" and isinstance(s.get("expect"), str):
            out.append("Each pull from %s must collect exactly %s file(s), or the run fails." % (s.get("dir"), s["expect"]))
        if do == "pull" and s.get("date") and s.get("hold"):  # a script step names them, not the pull
            scr = [x for x in _walk(lst.get("steps")) if x.get("do") == "script"]
            out.append("Files from %s are held with the row's date (%s) for the script step%s after them, which name%s "
                       "and date%s them with bp.save (the names and times the script gives%s); held files no script "
                       "saved are handed off with plain names and a warning." % (
                           s.get("dir"), s["date"], "" if len(scr) == 1 else "s", "s" if len(scr) == 1 else "",
                           "s" if len(scr) == 1 else "",
                           (": " + "; ".join(str(x.get("intent"))[:160] for x in scr[:2] if x.get("intent")))
                           if any(x.get("intent") for x in scr) else ""))
        elif do == "pull" and s.get("date"):
            out.append("Files from %s get the row's date (named %s, the date written into them after the pull, at "
                       "%s %s)." % (s.get("dir"), (s.get("pattern") or "{date}_{name}_{nn}").replace(
                           "{name}", s.get("name") or "file").replace("{date}", "<date>").replace("{nn}", "NN"),
                           s.get("time") or "12:00", lst.get("time_zone") or "UTC"))
    if not any(s.get("do") == "pull" and s.get("date") for s in _walk(lst.get("steps"))) and \
            any(s.get("do") == "pull" for s in _walk(lst.get("steps"))):
        out.append("Files keep the app's names and carry no date of their own (the run's day goes in the manifest).")
    return out


def summary(flags: list) -> str:
    g = [f for f in flags if f.get("level") == "goal"]
    gtxt = ("Check the plan against the goal: %s." % "; ".join(f["msg"] for f in g[:3])) if g else ""
    n = [f for f in flags if f.get("level") == "lint"]
    if not n:
        return gtxt
    rules = sorted({f["rule"] for f in n})
    return ("Tip: %d place(s) would be steadier with the high-level commands (%s); see Checks. Next time use "
            "screen_scroll, screen_wait and screen_tap {target: {id}} live: the calls that work become the task." % (
                len(n), ", ".join(r.replace("_", " ") for r in rules))) + ((" " + gtxt) if gtxt else "")


# ---- the hard gate for submitted lists -----------------------------------------
REWRITE = ("Rewrite the list with the commands named above; you do not need to redo your planning (the same screens, "
           "ids and order still hold).")
ACTIONS = ("tap", "type", "swipe", "key", "pull", "scroll_until", "read_number", "for_each", "dismiss")
MAX_SEQ = 6


def _fmt(sug: dict) -> str:
    sug = V.to_neutral(sug)
    args = ", ".join("%s: %s" % (k, json.dumps(v)) for k, v in sug.items() if k != "do")
    return "%s {%s}" % (sug["do"], args)


def _sig(s: dict):
    """A step's shape: a tap on an id without which-one (nth / text), so per-item repeats look the same."""
    t = {k: v for k, v in s.items() if k not in ("label", "raw") and not k.startswith("_")}
    if t["do"] == "tap" and t.get("id"):
        t.pop("nth", None)
        t.pop("text", None)
        t.pop("text_input", None)
    return json.dumps(t, sort_keys=True)


def gate_list(norm: dict) -> list:
    """A submitted list (normalized) -> problems (strings with the fix). Any problem rejects the list before the
    other gates."""
    probs = []

    def bad(where, what, sug):
        probs.append(V.words("%s: %s. Fix: use %s" % (where, what, _fmt(sug))))

    def block(steps, where, in_for_each=False):
        n = len(steps)
        i = 0
        while i < n:  # 2+ raw swipes in a row
            if steps[i]["do"] == "swipe":
                j = i
                while j < n and steps[j]["do"] == "swipe":
                    j += 1
                if j - i >= 2:
                    nxt = steps[j] if j < n else {}
                    tgt = ({"id": nxt["id"]} if nxt.get("do") == "tap" and nxt.get("id") else
                           {"text": nxt["text"]} if nxt.get("do") == "tap" and nxt.get("text") else {"id": "<what you scroll to>"})
                    bad("%s[%d-%d]" % (where, i, j - 1), "%d raw swipes in a row" % (j - i),
                        dict({"do": "scroll_until"}, **tgt, max_swipes=min(30, j - i + 3)))
                i = max(j, i + 1)
                continue
            i += 1
        for i, s in enumerate(steps):
            at = "%s[%d]" % (where, i)
            do = s["do"]
            if do == "repeat" and s["steps"] and all(x["do"] in ("swipe", "pause") for x in s["steps"]) and \
                    any(x["do"] == "swipe" for x in s["steps"]):
                bad(at, "a repeat of raw swipes", {"do": "scroll_until", "id": "<what you scroll to>",
                                                  "max_swipes": min(30, s.get("times") or 30)})
            if do == "repeat" and s["steps"] and all(x["do"] in ("pause", "wait") for x in s["steps"]):
                bad(at, "a repeat that only waits or reads the screen: polling",
                    {"do": "wait_for_screen", "screen": s.get("until_screen") or "<the screen>", "timeout_s": 60})
            if do == "pause" and i + 1 < len(steps) and steps[i + 1]["do"] == "wait":
                w = steps[i + 1]
                bad(at, "a pause before a wait (polling by hand): the wait already waits",
                    dict({"do": "wait_for_screen"}, **{k: w[k] for k in ("screen", "id") if w.get(k)},
                         timeout_s=min(60, int((w.get("timeout_s") or 20) + s["s"]))))
            if do == "wait" and i + 1 < len(steps) and steps[i + 1]["do"] == "wait" and \
                    steps[i + 1].get("screen") == s.get("screen") and steps[i + 1].get("id") == s.get("id"):
                bad(at, "the same wait twice in a row: polling", {"do": "wait_for_screen", "screen": s.get("screen"),
                                                                 "timeout_s": 60})
            # a screen change with no wait_for_screen before the next action
            changes = do == "key" and s["key"] == "KEYCODE_BACK"
            if changes:
                nxt = next((k for k in range(i + 1, len(steps)) if steps[k]["do"] in ACTIONS + ("wait", "if_screen",
                                                                                                  "repeat")), None)
                if nxt is not None and steps[nxt]["do"] in ACTIONS:
                    bad(at, "this BACK changes the screen and the next step acts without waiting for it",
                        {"do": "wait_for_screen", "screen": "<the screen it opens>"})
            for k in ("steps", "then", "else"):
                if isinstance(s.get(k), list):
                    block(s[k], "%s.%s" % (at, k), in_for_each or do == "for_each")
        # the same tap sequence per item without for_each
        i = 0
        while i < n:
            hit = None
            for L in range(1, MAX_SEQ + 1):
                if i + 2 * L > n:
                    break
                seq = steps[i:i + L]
                if not any(x["do"] == "tap" and x.get("id") for x in seq):
                    continue
                k = 1
                while i + (k + 1) * L <= n and [_sig(x) for x in steps[i + k * L:i + (k + 1) * L]] == [_sig(x) for x in seq]:
                    k += 1
                if k >= 2:
                    reps = [steps[i + r * L:i + (r + 1) * L] for r in range(k)]
                    if any(json.dumps(reps[r], sort_keys=True) != json.dumps(reps[0], sort_keys=True) for r in range(1, k)):
                        hit = (L, k)
                        break
            if hit:
                L, k = hit
                rid = next(x["id"] for x in steps[i:i + L] if x["do"] == "tap" and x.get("id"))
                bad("%s[%d-%d]" % (where, i, i + L * k - 1), "the same %d step(s) repeated for %d items" % (L, k),
                    {"do": "for_each", "id": rid,
                     "steps": "<the %d step(s) once, with tap {item: true} for the row>" % L})
                i += L * k
                continue
            i += 1

    block(norm["steps"], "steps")
    return probs
