"""botphone_task: the step helpers. ONE implementation for both uses (live
connector tools and saved steps share one vocabulary):
- a generated steps.py calls them inside the sandbox (botphone_steps/child.py: ctx.phone is the RPC proxy, every call
  re-checked by the parent);
- the host calls the same functions for the bots' live commands (POST /phones/{name}/do: scroll_until,
  wait_for_screen, tap_id, dismiss; ctx.phone is the host's PhoneDriver, gated like any bot action).
So what a bot sees working live is what its saved task does.

Only plain Python, no imports: this module is loaded into the sandbox before it locks itself down.
ctx needs: ctx.phone (nodes, focus, tap, swipe, back, key, start, stop, files, sleep; type_input, tap_input, pull for
saved tasks), ctx.S (screens.json; "dismiss" rules), ctx.count.
"""


from botphone_steps import uisel as U  # plain Python selectors (re only); loaded before the sandbox locks down


class Stuck(Exception):
    pass


def _rid_is(n, rid):
    r = n.resource_id or ""
    return bool(r) and (r == rid or r.split(":id/")[-1] == rid.split(":id/")[-1])


def _sec_box(ctx, nodes, sec):
    """sec = [the step's `in` (botphone_steps/uisel.py), the loop row's id or None, its text or None] -> the section's
    box on this screen, or None when it is not on it."""
    row = None
    if sec[1] and sec[2] is not None:
        rs = [n for n in nodes if _rid_is(n, sec[1]) and n.text == sec[2]]
        row = _at_place(nodes, rs, sec[1], sec[2]) if rs else None
    return U.section_box(nodes, sec[0], row)


# Rows by position (for_each id + as, dedupe: position): the row being walked, by (short id, text) -> [place, state],
# so a step `in` the row ({heading: "row"}) finds that row and not an earlier one with the same text (two posts of
# one date). One run is one sandbox process, so this lives as long as the run.
_CUR_ROW = {}


def _short(rid):
    return (rid or "").split(":id/")[-1]


def _anchors(nodes):
    """The elements with a text or description that is unique on the screen, with their tops (system UI left out):
    how far a list moved between two looks, whoever moved it (the loop's own swipes, or a step of its body such as
    screen_scroll, or the list coming back after another screen)."""
    seen = {}
    for n in nodes:
        rid = n.resource_id or ""
        k = (rid, n.text or "", getattr(n, "desc", "") or "")
        if not (k[1] or k[2]) or rid.startswith("com.android.systemui"):
            continue
        seen[k] = None if k in seen else n.bounds[1]
    return [[k[0], k[1], k[2], v] for k, v in seen.items() if v is not None][:400]


def _anchor_shift(old, nodes):
    """How far the content moved up (pixels) since the look `old` (_anchors), or None when nothing tells. Elements
    that did not move (a tab bar, a title) are outvoted when most of the others moved together."""
    if not old:
        return None
    a = {(x[0], x[1], x[2]): x[3] for x in old}
    b = {(x[0], x[1], x[2]): x[3] for x in _anchors(nodes)}
    ds = sorted(a[k] - b[k] for k in a.keys() & b.keys())
    if not ds:
        return None
    moved = [d for d in ds if d != 0]
    if moved and len(moved) * 3 >= len(ds):
        ds = moved
    return ds[len(ds) // 2]


def _swipe_shift(before, after, went):
    """How far our own swipe moved the content up (pixels), by the unique texts that moved: the fixed ones (a title,
    filter chips, a tab bar) are left out however many they are. The moves that agree (within 6 px) with the most
    others win, nearest to the swipe's length on a tie. 0 when nothing moved; None when nothing tells."""
    return _swipe_shift_anchors(_anchors(before), _anchors(after), went)


def _swipe_shift_anchors(old, new, went):
    """_swipe_shift on two _anchors lists."""
    if not old or not new:
        return None
    a = {(x[0], x[1], x[2]): x[3] for x in old}
    b = {(x[0], x[1], x[2]): x[3] for x in new}
    ds = [a[k] - b[k] for k in a.keys() & b.keys()]
    if not ds:
        return None
    moved = [d for d in ds if d != 0]
    if not moved:
        return 0
    best = max(moved, key=lambda d: (sum(1 for e in moved if abs(e - d) <= 6), -abs(d - went)))
    near = sorted(e for e in moved if abs(e - best) <= 6)
    return near[len(near) // 2]


def _shapes(nodes):
    """The elements without a
    text (a post's photo thumbnails, its card) as [id, left, top, width, height]. A big photo grid can fill the part of
    the screen a swipe keeps, so no unique text is left in common; the thumbnails still tell how far it moved."""
    out = []
    for n in nodes:
        rid = n.resource_id or ""
        b = n.bounds
        if not rid or n.text or getattr(n, "desc", "") or rid.startswith("com.android.systemui"):
            continue
        if b[2] - b[0] >= 40 and b[3] - b[1] >= 40:
            out.append([rid, b[0], b[1], b[2] - b[0], b[3] - b[1]])
    return out[:300]


SHAPE_NEAR = 150  # a shape-measured move must be this close to the swipe's length (half a 310-px thumbnail row)


def _shape_shift(old, nodes, expect):
    """How far the content moved up by the text-less elements (_shapes) of the same id, left, width and height (whole
    ones: a clipped one changes its height), or None. Repeating rows (a 3 x 3 grid) also match one row off, so only a
    move within SHAPE_NEAR of `expect` (the swipe or drag we made) with at least 2 votes counts, and only when no
    other such move is that close, and only when it has the most votes of all moves (a one-row-off match pairs
    fewer thumbnails than the true move)."""
    if not old or not expect:
        return None
    new = _shapes(nodes)
    votes = {}
    for a in old:
        for b in new:
            if a[0] == b[0] and abs(a[1] - b[1]) <= 2 and abs(a[3] - b[3]) <= 2 and abs(a[4] - b[4]) <= 2:
                d = a[2] - b[2]
                if d:
                    votes[d] = votes.get(d, 0) + 1
    groups = []
    for d in sorted(votes):  # moves within 3 px are one
        if groups and d - groups[-1][-1] <= 3:
            groups[-1].append(d)
        else:
            groups.append([d])
    cands, top = [], 0
    for g in groups:
        v = sum(votes[d] for d in g)
        top = max(top, v)
        mid = sorted(d for d in g for _ in range(votes[d]))[v // 2]
        if v >= 2 and abs(mid - expect) <= SHAPE_NEAR:
            cands.append((mid, v))
    # the true move pairs every whole thumbnail with itself, so it has the most votes; a row-off match has fewer
    return cands[0][0] if len(cands) == 1 and cands[0][1] == top else None


def _expect_move(sec, d, slow=True):
    """The rows loop's state of the row this step works in (sec = [in, row id, row text]) learns that we are about to
    move the list up by about d pixels (a drag or swipe of ours), so _track can measure it when only fixed texts or
    no texts are left in common. slow: no fling (the move is about d; the thumbnails may tell it); a faster swipe may
    fling further, so only the texts that moved tell it."""
    if not sec or not sec[1] or sec[2] is None or not d or d <= 0:
        return
    cur = _CUR_ROW.get((_short(sec[1]), sec[2]))
    if cur is not None and isinstance(cur[1], dict):
        cur[1]["expect"] = [int(d), bool(slow)]


FP_LONG, FP_SHARE = 15, 0.6  # a row's fingerprint needs a text this long in common (a caption), and this much overlap


def _row_fp(nodes, n, rows):
    """A row's fingerprint: the texts and descriptions in its block (down to the next row),
    without the row's own element. Steady wherever the list is scrolled; two posts of one date differ by their caption."""
    out = set()
    for x in _row_block(nodes, n, rows):
        if x is n:
            continue
        for t in (x.text or "", getattr(x, "desc", "") or ""):
            t = t.strip()
            if t:
                out.add(t[:200])
    return sorted(out)[:60]


def _fp_match(a, b):
    """Two fingerprints are the same row: a long text (a caption) in common and most of the shorter one shared (the
    block can be cut by the screen's edge, so one may hold fewer texts)."""
    if not a or not b:
        return False
    common = set(a) & set(b)
    return any(len(t) >= FP_LONG for t in common) and len(common) >= FP_SHARE * min(len(a), len(b))


def _fp_seen(stt, text, fp):
    """The place of a walked row with this text and fingerprint, or None."""
    for t, f, place in stt.get("fps", []):
        if t == text and _fp_match(f, fp):
            return place
    return None


def _resync(stt, nodes, rows):
    """After the list moved by an unknown amount (no element in common with the last look): a walked row recognised
    by its fingerprint tells the offset again. -> True when it did."""
    for n in rows:
        place = _fp_seen(stt, n.text, _row_fp(nodes, n, rows))
        if place is not None:
            stt["offset"] = place - n.center[1]
            stt["blind"] = False
            return True
    return False


def _track(stt, nodes):
    """Rows by position: bring the loop's offset up to date with this screen (the list may have moved since the loop
    last looked), then remember this screen. -> how far it moved (0 when nothing tells). When nothing on the screen
    is in common with the last look (it moved by more than a screen), the offset is unknown ("blind") until a walked
    row is recognised by its fingerprint (_resync); rows are then told apart by their fingerprints."""
    ex = stt.pop("expect", None)
    d = _anchor_shift(stt.get("last"), nodes)
    if ex and not d:
        # after our own drag or swipe, a 0 from fixed texts only (a tab bar) or nothing in common is not the
        # answer: the texts that moved (_swipe_shift) or, for a slow move, the thumbnails (_shape_shift) tell it
        went, slow = ex
        d2 = _swipe_shift_anchors(stt.get("last"), _anchors(nodes), went)
        if not (d2 and 0 < d2 <= (1.5 if slow else 3.0) * went):
            d2 = _shape_shift(stt.get("shapes"), nodes, went) if slow else None
        if d2:
            d = d2
    if d:
        stt["offset"] += d
    elif d is None and stt.get("last"):
        stt["blind"] = True
    stt["last"] = _anchors(nodes)
    stt["shapes"] = _shapes(nodes)
    return d or 0


def _at_place(nodes, rs, rid, text):
    """Of the rows with this id and text, the one at the walked row's place (rows by position), else the first."""
    cur = _CUR_ROW.get((_short(rid), text))
    if cur is None:
        return rs[0]
    if len(rs) < 2:
        _track(cur[1], nodes)
        if _at_its_place(cur[1], rs[0], cur[0]):
            rows = sorted([n for n in nodes if _rid_is(n, rid) and n.text], key=lambda n: (n.center[1], n.center[0]))
            _learn_fp(cur[1], cur, _row_fp(nodes, rs[0], rows))
        return rs[0]
    place, stt = cur[0], cur[1]
    _track(stt, nodes)
    fp = cur[2] if len(cur) > 2 else None
    rows = sorted([n for n in nodes if _rid_is(n, rid) and n.text], key=lambda n: (n.center[1], n.center[0]))
    hit = [n for n in rs if fp and _fp_match(_row_fp(nodes, n, rows), fp)]
    r = hit[0] if hit else min(rs, key=lambda n: abs(n.center[1] + stt["offset"] - place))
    if hit or _at_its_place(stt, r, place):
        _learn_fp(stt, cur, _row_fp(nodes, r, rows))
    return r


def _at_its_place(stt, n, place):
    """The row is where the walked row should be (the offset is known and agrees): safe to learn its texts."""
    return not stt.get("blind") and abs(n.center[1] + stt["offset"] - place) < 150


def _learn_fp(stt, cur, fp):
    """The walked row seen whole (its steps brought it on screen): its fingerprint gains the texts it showed, so the
    row is known later even if it was cut by the screen's edge when the loop found it."""
    i = cur[3] if len(cur) > 3 else None
    fps = stt.get("fps") or []
    if i is None or not (0 <= i < len(fps)):
        return
    merged = sorted(set(fps[i][1]) | set(fp))[:60]
    fps[i][1] = merged
    cur[2] = merged


def _in(nodes, sec, ctx=None, need=True):
    """The nodes inside the section (all of them without one). need: Stuck when the section is missing, so a loop
    over a section that is not there never looks like an empty one."""
    if not sec:
        return nodes
    b = _sec_box(ctx, nodes, sec)
    if b is None:
        if need:
            raise Stuck("the section %s is not on the screen" % _sec_words(sec))
        return []
    return [n for n in nodes if U.inside(n, b) and tuple(n.bounds) != tuple(b)]


def _sec_words(sec):
    x = sec[0] or {}
    if "container" in x:
        return "in %s" % ", ".join("%s=%s" % (k, str(v)[:40]) for k, v in x["container"].items())
    if x.get("heading") == "row":
        return "under the row '%s'" % str(sec[2])[:40]
    return "under %s" % ", ".join("%s=%s" % (k, str(v)[:40]) for k, v in (x.get("heading") or {}).items())


def _match(n, rid=None, text=None, contains=False, desc=None):
    if rid and not _rid_is(n, rid):
        return False
    if text is not None and not ((text in (n.text or "")) if contains else n.text == text):
        return False
    if desc is not None and n.desc != desc:
        return False
    return bool(rid or text is not None or desc is not None)


def _dismiss(ctx, f, rules=None):
    """A known popup (screens.json dismiss = the step list's on_unexpected; live: the request's rules) is dismissed:
    True if one was. Rules: [kind, value] with kind id | text | desc (tap it) or back_on (go back on that screen)."""
    if ctx.S.get("system_dialogs", True) is not False and ("permissioncontroller" in f or "packageinstaller" in f):
        # Android's own permission question over the app: the trusted side closes it with Back (never
        # Allow, nothing denied) and records it (botphone_steps/sysdialogs.py); on unless the list says on_unexpected.system_dialogs: false
        if ctx.phone.deny_dialog():
            return True
    rules = (ctx.S.get("dismiss") or []) if rules is None else rules
    if not rules:
        return False
    for kind, v in rules:
        if kind == "back_on" and v in f:
            ctx.phone.back()
            return True
    nodes = ctx.phone.nodes()
    for kind, v in rules:
        for n in nodes:
            if (kind == "id" and _match(n, rid=v)) or (kind == "text" and _match(n, text=v)) or \
                    (kind == "desc" and _match(n, desc=v)):
                ctx.phone.tap(*n.center)
                return True
    return False


def dismiss(ctx, rules=None):
    """One look for a known popup; dismissed -> True."""
    if _dismiss(ctx, ctx.phone.focus() or "", rules):
        ctx.phone.sleep(1.0)
        return True
    return False


def _shows(ctx, id, text):
    """An element with resource id `id` (if given) showing exactly `text` (if given) is on the screen."""
    if not id and text is None:
        return True
    return any((not id or _rid_is(n, id)) and (text is None or n.text == text) for n in ctx.phone.nodes())


def wait_focus(ctx, part, timeout=20.0, id=None, text=None):
    """wait_for_screen: wait until the screen (activity) `part` is in front and, if given, an element with resource
    id `id` is on it (showing exactly `text`, if given; text alone: any element showing it). Known popups are
    dismissed (at most 3 per wait); any other unexpected screen stops the run with where it is (on_unexpected:
    otherwise stop and report)."""
    if not part and not id and text is None:
        raise Stuck("wait_for_screen needs a screen, an id or a text")
    t, dismissed = 0.0, 0
    while t <= timeout:
        f = ctx.phone.focus() or ""
        if (not part or part in f) and _shows(ctx, id, text):
            return f
        if dismissed < 3 and t >= 1.4 and _dismiss(ctx, f):
            dismissed += 1
            ctx.phone.sleep(1.0)
            continue
        ctx.phone.sleep(0.7)
        t += 0.7
    raise Stuck("unexpected screen: waited %.0f s for %s, the phone shows %s" % (
        timeout, " with ".join(x for x in (part, id, ("'%s'" % text[:60]) if text is not None else "") if x),
        (ctx.phone.focus() or "?").split("/")[-1][:80]))


def wait_any(ctx, spec, timeout=20):
    """screen_wait {any: [selector, ...]}: wait (up to timeout s) until one of the elements shows; -> which one, as
    text: "1" for the first in the list, "2" for the second, ... (the first in list order when several show). Known
    popups are dismissed (at most 3). None shows in time: the run stops with what the phone shows."""
    sels = list((spec or {}).get("any") or [])
    if not sels:
        raise Stuck("screen_wait any needs selectors")
    t, dismissed = 0.0, 0
    while t <= float(timeout):
        nodes = ctx.phone.nodes()
        for k, sel in enumerate(sels):
            if any(U.matches(n, sel) for n in nodes):
                ctx.count("wait_any_%d" % (k + 1), 1)
                return str(k + 1)
        f = ctx.phone.focus() or ""
        if dismissed < 3 and t >= 1.4 and _dismiss(ctx, f):
            dismissed += 1
            ctx.phone.sleep(1.0)
            continue
        ctx.phone.sleep(0.7)
        t += 0.7
    raise Stuck("unexpected screen: waited %.0f s for any of %s, the phone shows %s" % (
        float(timeout), "; ".join(", ".join("%s=%s" % (k, str(v)[:40]) for k, v in s.items()) for s in sels)[:240],
        (ctx.phone.focus() or "?").split("/")[-1][:80]))


def start_app(ctx, component, first, fresh=False):
    """The fixed starting point: (force-stop the app,) start it, wait for its first screen; if Android brings back
    another of its screens, go back to the first one."""
    if fresh:
        ctx.phone.stop(component.split("/")[0])
        ctx.phone.sleep(1.0)
    ctx.phone.start(component)
    try:
        return wait_focus(ctx, first, timeout=15)
    except Stuck:
        pkg = component.split("/")[0]
        for _ in range(6):
            ctx.phone.back()
            ctx.phone.sleep(1.5)
            f = ctx.phone.focus()
            if first in f:
                ctx.warn("the app was not on its first screen; went back to it")
                return f
            if pkg not in f:
                ctx.phone.start(component)
                return wait_focus(ctx, first, timeout=30)
        raise Stuck("could not get back to %s" % first)


# Elements on the last look of _find: a tap that finds nothing says so when the screen was nearly empty (an app still starting).
_LAST_SEEN = [None]
EMPTY_SCREEN = 3


def _loading_hint():
    n = _LAST_SEEN[0]
    return (" (the screen showed only %d elements: the app may still be loading; screen_wait or read again in a few seconds, "
            "then retry)" % n) if n is not None and n <= EMPTY_SCREEN else ""


def _find(ctx, pred, nth=1, tries=3, sec=None):
    """The nth element matching pred (in the section), looking up to `tries` times a second apart.
    (Android's 'Allow <app> to send you notifications' came up just after the start
    step's wait had returned, and step 1's tap looked for Home under it three times): a look that finds nothing
    first dismisses a known popup (the list's on_unexpected rules, Android's permission questions answered "Don't
    allow"), at most twice per call, and that look does not count as a try."""
    cleared, i = 0, 0
    while i < tries:
        nodes = ctx.phone.nodes()
        _LAST_SEEN[0] = len(nodes)
        if sec:
            hits = U.screen_order([n for n in _in(nodes, sec, ctx, need=False) if pred(n)])
        else:
            hits = sorted([n for n in nodes if pred(n)], key=lambda n: (n.center[1] // 40, n.center[0]))
        if len(hits) >= nth:
            return hits[nth - 1]
        fo = getattr(ctx.phone, "focus", None)
        if cleared < 2 and fo is not None and isinstance(getattr(ctx, "S", None), dict) and _dismiss(ctx, fo() or ""):
            cleared += 1
            _count(ctx, "popups_dismissed_before_tap")
            ctx.phone.sleep(1.0)
            continue
        i += 1
        ctx.phone.sleep(1.0)
    return None


def _plus_n(t):
    """A grid's "more photos" badge: "+4" -> 4, else 0 (plain Python)."""
    t = str(t or "").strip()
    return int(t[1:]) if len(t) >= 2 and t[0] == "+" and t[1:].isdigit() and len(t) <= 5 else 0


# A feed's photo grid shows at most this many thumbnails (3 x 3, as in most chat-style feeds): a full
# grid of 9 may hide more photos, so its count is "at least" unless a "+N" badge says how many more.
GRID_CAP = 9
REVEAL_TOP, REVEAL_FROM, REVEAL_MAX, REVEAL_MS = 0.18, 0.75, 0.55, 900  # where the section's top goes; the drag
BOTTOM_BAR = 0.10  # the screen's bottom share where tab / nav bars sit: nothing there proves a grid's end


def _grid_ends(nodes, like, box, bottom):
    """Every thumbnail is whole (none
    cut by the screen's or a bar's edge) and the grid visibly ends: its last row is not full (fewer than the first
    row), or something of the post with a text shows right below the last row inside the section.
    only ever asked after the drag-into-view
    step (_grid_count in_view), and a text in the screen's bottom BOTTOM_BAR share (a tab bar's label, which sat right
    under the first row while the other rows were below the list's edge) is never 'the post's text'."""
    if not like:
        return False
    hs = [x.bounds[3] - x.bounds[1] for x in like]
    if min(hs) < max(hs) - 4:  # a thumbnail cut by an edge: rows may hide below it
        return False
    th = max(hs)
    rows = sorted({x.bounds[1] for x in like})
    rws = []
    for y in rows:  # thumbnails within a few pixels of one top are one row
        if not rws or y - rws[-1][0] > 4:
            rws.append([y, 0])
    for x in like:
        for r in rws:
            if abs(x.bounds[1] - r[0]) <= 4:
                r[1] += 1
                break
    low = max(x.bounds[3] for x in like)
    if low > bottom * (1 - BOTTOM_BAR):  # the grid reaches the bars' band: its end is not seen
        return False
    if len(rws) > 1 and rws[-1][1] < rws[0][1]:
        return True
    ids = {id(x) for x in like}
    # a caption, a like bar ... right under the last row (not a bar at the screen's bottom, which may hide a row)
    return any(id(x) not in ids and U.inside(x, box) and low - 2 <= x.bounds[1] < low + th and
               x.bounds[3] < bottom - 5 and x.bounds[1] < bottom * (1 - BOTTOM_BAR) and
               (x.text or getattr(x, "desc", "")) for x in nodes)


def _grid_count(ctx, nodes, rid, sec, in_view=False):
    """The grid in the row's section: {count, exact, box, source} or None. count = the thumbnails like the tapped one
    in the section plus a "+N" badge's number. exact only when in_view (measured after the drag-into-view step,
    never on the look before it), there is no badge, fewer than GRID_CAP thumbnails, and the
    section's end is on the screen (the next row shows) or the whole grid shows and visibly ends (_grid_ends).
    source: next_row | grid_end (exact), badge | full_grid | cut (at least)."""
    box = _sec_box(ctx, nodes, sec)
    if box is None:
        return None
    like = [x for x in nodes if _rid_is(x, rid) and U.inside(x, box)]
    bottom = max([x.bounds[3] for x in nodes] or [0])
    more = sum(_plus_n(x.text) or _plus_n(getattr(x, "desc", "")) for x in nodes if U.inside(x, box))
    if more:
        src = "badge"
    elif len(like) >= GRID_CAP:
        src = "full_grid"
    elif not like:
        src = "cut"
    elif box[3] < bottom * (1 - BOTTOM_BAR) and \
            min(x.bounds[3] - x.bounds[1] for x in like) >= max(x.bounds[3] - x.bounds[1] for x in like) - 4:
        src = "next_row"  # the next row's heading shows above the bars and every thumbnail is whole
    elif _grid_ends(nodes, like, box, bottom):
        src = "grid_end"
    else:
        src = "cut"
    return {"count": len(like) + more, "box": box, "source": src,
            "exact": bool(in_view) and src in ("next_row", "grid_end")}


def _reveal(ctx, nodes, box, sec=None):
    """Drag the list up slowly so a section cut by the screen's bottom shows whole: its top goes to REVEAL_TOP of the
    height (at most REVEAL_MAX of the height in one drag; nothing when it is already up there). -> whether it dragged.
    The rows loop follows the move by its anchors (_track), as after a step's screen_scroll."""
    w = max([x.bounds[2] for x in nodes] or [1080])
    h = max([x.bounds[3] for x in nodes] or [1920])
    d = min(box[1] - h * REVEAL_TOP, h * REVEAL_MAX)
    if d < h * 0.05:
        return False
    y1 = h * REVEAL_FROM
    _expect_move(sec, int(d))
    ctx.phone.swipe(int(w / 2), int(y1), int(w / 2), int(y1 - d), REVEAL_MS)
    ctx.phone.sleep(1.0)
    _count(ctx, "grid_revealed")
    return True


def tap_id(ctx, rid, text=None, nth=1, tries=3, sec=None):
    """Tap the element with resource id `rid` (with this text, or the nth of them in screen order); if there is
    none, fall back to the element showing `text`. sec: only elements inside that section count (the step's `in`).
    Returns what was tapped (\"id\" or \"text\")."""
    n = _find(ctx, lambda n: _rid_is(n, rid) and (text is None or n.text == text), nth, tries, sec)
    how = "id"
    if not n and text:
        n, how = _find(ctx, lambda n: n.text == text, 1, 1), "text"
    if not n:
        raise Stuck("no %s%s on screen%s" % (rid, (" '%s'" % text[:60]) if text else "", (" (number %d)" % nth)
                                             if nth > 1 else "") + ((" " + _sec_words(sec)) if sec else "") + _loading_hint())
    if sec and sec[1]:  # in a row's section: the grid it showed is the post's expected photo count (next_page)
        try:
            nodes = ctx.phone.nodes()
            g = _grid_count(ctx, nodes, rid, sec)
            # the grid was cut by the screen's bottom (7-14 photos read as 6, 4 as 3), so
            # the count was only "at least" and every post ended on ~58 s of no-change turns: bring the whole
            # section up with a slow drag (no fling), count again and find the thumbnail again.
            # the drag-into-view step always comes first, and only the count after it can be exact
            if g is not None and g["source"] not in ("badge", "full_grid"):
                if _reveal(ctx, nodes, g["box"], sec):
                    nodes = ctx.phone.nodes()
                    g2 = _grid_count(ctx, nodes, rid, sec, in_view=True)
                    n2 = _find(ctx, lambda x: _rid_is(x, rid) and (text is None or x.text == text), nth, 2, sec)
                    g = dict(g2, revealed=True) if g2 is not None and n2 is not None else dict(g, exact=False)
                    if n2 is not None:
                        n = n2
                else:  # already up (nothing to drag): this look is the one after the step
                    g = _grid_count(ctx, nodes, rid, sec, in_view=True)
            if g is not None:
                _LAST_TAP.clear()
                _LAST_TAP.update({"row": sec[2], "count": g["count"], "exact": g["exact"],
                                  "revealed": bool(g.get("revealed")), "source": g.get("source")})
        except Stuck:
            pass
    ctx.phone.tap(*n.center)
    ctx.phone.sleep(1.0)
    return how


def tap_text(ctx, text, tries=3):
    n = _find(ctx, lambda n: n.text == text, 1, tries)
    if not n:
        raise Stuck("no '%s' on screen" % text[:60])
    ctx.phone.tap(*n.center)
    ctx.phone.sleep(1.0)
    return n


def tap_desc(ctx, desc, tries=3):
    n = _find(ctx, lambda n: n.desc == desc, 1, tries)
    if not n:
        raise Stuck("no '%s' on screen" % desc[:60])
    ctx.phone.tap(*n.center)
    ctx.phone.sleep(1.0)
    return n


def tap_xy(ctx, x, y):
    ctx.phone.tap(x, y)
    ctx.phone.sleep(1.0)


def scroll(ctx, x, y, x2, y2, ms=400):
    ctx.phone.swipe(x, y, x2, y2, ms)
    ctx.phone.sleep(1.0)


def go_back(ctx):
    ctx.phone.back()
    ctx.phone.sleep(1.0)


def press(ctx, key):
    ctx.phone.key(key)
    ctx.phone.sleep(0.5)


def type_input(ctx, name, field=None):
    """Types the run input `name`; the parent looks the value up and checks the field is not a password field."""
    ctx.phone.type_input(str(name), str(field or ""))
    ctx.phone.sleep(0.5)


def login_fill(ctx, label):
    """Fills the saved login `label` into the focused field. The parent checks the app, its signing certificate and the
    field on the phone and refuses with a reason code; the child never sees the value."""
    ctx.phone.login(str(label))
    ctx.phone.sleep(0.5)


def tap_input(ctx, name, rid=None, tries=3):
    """Taps the element whose text is the run input `name` (optionally with resource id `rid`). The value stays in
    the parent: the child never sees it, it only learns whether the tap happened."""
    for _ in range(tries):
        if ctx.phone.tap_input(str(name), str(rid or "")):
            ctx.phone.sleep(1.0)
            return True
        ctx.phone.sleep(1.0)
    raise Stuck("your %s is not on the screen" % str(name)[:30])


def item_count(ctx, rid):
    """How many elements with this resource id are on the screen (for_each)."""
    return len([n for n in ctx.phone.nodes() if n.resource_id and (
        n.resource_id == rid or n.resource_id.split(":id/")[-1] == rid)])


def _slow_swipe(ctx, nodes):
    w = max([n.bounds[2] for n in nodes] or [1080])
    h = max([n.bounds[3] for n in nodes] or [1920])
    ctx.phone.swipe(w // 2, h * 3 // 4, w // 2, h // 3, 1500)  # slow: no fling, so the rows move predictably
    ctx.phone.sleep(1.2)
    return h * 3 // 4 - h // 3


def _screen_sig(nodes):
    """What the whole screen shows (ids, texts, descriptions, places): equal before and after a swipe only when
    nothing moved."""
    return [(n.resource_id, n.text, getattr(n, "desc", ""), tuple(n.bounds)) for n in nodes]


def _row_block(nodes, n, rows):
    """A row's block: from its top down to the next row's top (the screen's bottom for the last one): the elements
    whose middles lie in it belong to that row (rows are often a heading over its content, e.g. a date over a post)."""
    below = [r.bounds[1] for r in rows if r.bounds[1] > n.bounds[1] + 2]
    bot = min(below) if below else max([x.bounds[3] for x in nodes] or [100000])
    return [x for x in nodes if n.bounds[1] <= x.center[1] < bot]


def _row_kept(nodes, n, rows, opts):
    """rows {skip_if, only_if}: a row is passed over when an element of its block matches skip_if, or none matches
    only_if. -> True (kept), "skip_if" / "only_if" (passed over, why) or "edge" (no only_if match, but the
    row is the last on the screen, so the rest of its block may be below the screen's edge: look again lower down;
    passed a dated post over unopened this way)."""
    if not opts or not (opts.get("skip_if") or opts.get("only_if")):
        return True
    blk = _row_block(nodes, n, rows)  # the row's own element is in its block (skip_if {id: <row id>, text_re: ".*ago"})
    if opts.get("skip_if") and any(U.matches(x, opts["skip_if"]) for x in blk):
        return "skip_if"
    if opts.get("only_if") and not any(U.matches(x, opts["only_if"]) for x in blk):
        if not [r for r in rows if r.bounds[1] > n.bounds[1] + 2]:
            return "edge"
        return "only_if"
    return True


NOT_A_DATE = ("cannot read %r as a date (%s; relative times such as 'just now', '3 hours ago', '2d', 'yesterday', "
              "'5分钟前' or '昨天' are read too)")


def _align(before, after, axis, expect):
    """How far the content moved (pixels, along axis 1 = up, 0 = left) between two lists of like elements (no text
    needed: thumbnails): of the shifts that line some of them up, the one nearest to how far the swipe went (a grid
    of equal items lines up every item's width; a slow swipe moves the content by about its length)."""
    votes = {}
    for a in before:
        for b in after:
            if abs((a.bounds[2] - a.bounds[0]) - (b.bounds[2] - b.bounds[0])) > 4 or \
                    abs((a.bounds[3] - a.bounds[1]) - (b.bounds[3] - b.bounds[1])) > 4 or \
                    abs(a.bounds[1 - axis] - b.bounds[1 - axis]) > 4:
                continue
            d = a.bounds[axis] - b.bounds[axis]
            if d > 0:
                votes[d] = votes.get(d, 0) + 1
    if not votes:
        return None
    return min(votes, key=lambda d: (abs(d - expect), -votes[d]))


def next_item(ctx, rid, done, scroll=0, date=None, peek=False, rows=None):
    """for_each with as: the next row with resource id `rid`, top to bottom, not walked yet (rows are told apart by
    their text; done[1:] holds the texts walked). When none is left on the screen, slow swipes down bring more: at
    most `scroll` in all (done[0] counts them), and none once the list stops moving.
    date = [format, year_id or None, since input or "", loop name]: the host reads the text as a date (with
    the year from the nearest year heading above it, else the latest such date on or before today) and compares it
    with the input, whose value never reaches the task. Rows an earlier run of a long backlog already did are passed
    over here (no actions), and near the time limit the loop ends so the run can finish with what it has; the
    host then marks it more_to_fetch. peek (after the loop used all of its max): read the next row's date
    without doing it, so the host knows whether rows in range were left. -> [text, "YYYY-MM-DD" or None, in
    range], or None when there are no more (always None with peek).
    rows = {dedupe, skip_if, only_if} (S["sel"]): dedupe "position" tells rows apart by their place in the list
    (steady while it scrolls), so two rows with the same text (two posts of one date) are both walked; the row then
    carries its place ([text, date, in range, place, state]) and tap_row finds that one again. skip_if / only_if: a
    selector for an element in the row's block (down to the next row): rows with a skip_if match, or without an
    only_if match, are passed over (a dated row still counts for since: a skipped row before since ends the loop)."""
    loop = date[3] if date and len(date) > 3 else ""
    if None in done[1:]:  # this loop already ended (no more rows, or the row before since)
        return None
    if not date and not peek and _time_up(ctx, "item", not done[1:]):  # dated rows: the host's day says
        done.append(None)
        return None
    opts = rows or {}
    pos = opts.get("dedupe") == "position"
    if pos:
        if len(done) < 2 or not isinstance(done[1], dict):
            done.insert(1, {"offset": 0, "seen": [], "last": None, "fps": [], "blind": False})
        stt = done[1]
    first_look = True
    edge_seen = None  # the row looked at again lower down (its only_if may have been below the edge)
    while True:
        nodes = ctx.phone.nodes()
        if pos and first_look:  # the body (e.g. screen_scroll to the row's photos) moved the list since the
            _track(stt, nodes)   # loop last looked; without this the same row came back at a new place
        first_look = False
        rws = sorted([n for n in nodes if _rid_is(n, rid) and n.text], key=lambda n: (n.center[1], n.center[0]))
        if pos and stt.get("blind"):
            _resync(stt, nodes, rws)
        edge_relook = False
        for n in rws:
            if pos:
                fp = _row_fp(nodes, n, rws)
                if _fp_seen(stt, n.text, fp) is not None:  # walked already, wherever the list put it
                    continue
                k = U.key(n, "position", stt["offset"])
                if not stt.get("blind") and any(U.same(k, x) for x in stt["seen"]):
                    continue
                stt["seen"].append(k)
                stt.setdefault("fps", []).append([n.text, fp, n.center[1] + stt["offset"]])
            elif n.text in done[1:]:
                continue
            else:
                done.append(n.text)
            kept = _row_kept(nodes, n, rws, opts)
            if kept == "edge":
                if edge_seen != n.text:
                    # undo this row's mark and bring it up the screen first (counts as one of the loop's swipes)
                    edge_seen = n.text
                    if pos:
                        stt["seen"].pop()
                        stt["fps"].pop()
                    else:
                        done.pop()
                    edge_relook = True
                    break
                kept = "only_if_edge"  # looked again lower down: still no match, passed over (the run says so)
            edge_seen = None
            mode = "" if kept is True else ("filtered_edge" if kept == "only_if_edge" else "filtered_" + kept)
            kept = kept is True
            out = [n.text, None, True] + ([n.center[1] + stt["offset"], stt] if pos else [])
            if pos:
                stt["last"], stt["shapes"] = _anchors(nodes), _shapes(nodes)
                _CUR_ROW[(_short(rid), n.text)] = [n.center[1] + stt["offset"], stt, fp, len(stt["fps"]) - 1]
            if not date:
                if not kept:
                    continue
                return out
            yr = ""
            if date[1]:
                ys = [y for y in nodes if _rid_is(y, date[1]) and 0 < n.center[1] - y.center[1] < 260 and
                      y.text.strip().isdigit()]
                if ys:
                    yr = max(ys, key=lambda y: y.center[1]).text.strip()
            got = ctx.phone.day(n.text, yr, date[0], date[2] or "", loop, "peek" if peek else mode)
            if peek and not (len(got) > 2 and got[2] and got[0]):  # the next row tells; rows done before: look on
                return None
            if not got or not got[0]:
                if not kept:  # filtered out (skip_if / only_if): a row that is not a date is passed over too
                    continue
                raise Stuck(NOT_A_DATE % (n.text[:30], date[0]) + "; a skip_if on the row passes such rows over")
            if len(got) > 3 and got[3]:  # the time limit is near: end the loop, the run finishes with what it has
                done.append(None)
                return None
            if len(got) > 2 and got[2]:  # done by an earlier run of this backlog: on to the next row
                continue
            if not got[1]:
                done.append(None)
            elif not kept:  # filtered out (skip_if / only_if): its date counted, no steps
                continue
            out[1], out[2] = got[0], bool(got[1])
            return out
        if done[0] >= int(scroll) and edge_relook:  # no swipe left to look lower: decide on what shows
            continue
        if done[0] >= int(scroll):
            if date:
                ctx.phone.loop_end(loop, "scroll" if int(scroll) else "end")
                done.append(None)
            return None
        went = _slow_swipe(ctx, nodes)
        done[0] += 1
        after = ctx.phone.nodes()
        if _screen_sig(after) == _screen_sig(nodes) and edge_relook:  # the list's end: decide on what shows
            continue
        if _screen_sig(after) == _screen_sig(nodes):  # nothing moved: the list's real end
            if date:
                ctx.phone.loop_end(loop, "end")
            done.append(None)
            return None
        if pos:
            # U.shift took the median of every unique text, and
            # on a feed the fixed ones (title, chips, tabs) outnumber the few unique texts of the posts still on the
            # screen after a swipe, so it said 0; _swipe_shift measures by the texts that moved
            d = _swipe_shift(nodes, after, went)
            if d is not None and not 0 < d <= 1.5 * went:  # a slow swipe moves the list up by about its
                d = None  # length; anything else is two rows with the same text matched up (two posts of one date)
            if d is None:
                d = _align([n for n in nodes if _rid_is(n, rid)], [n for n in after if _rid_is(n, rid)], 1, went)
            if d is not None and not 0 < d <= 1.5 * went:
                d = None
            if d is None:  # a photo grid filled the kept part; its thumbnails tell
                d = _shape_shift(_shapes(nodes), after, went)
            if d is None:  # not a failure; walked rows are known by their fingerprints
                stt["blind"] = True
                _count(ctx, "rows_scroll_unmeasured")
            else:
                stt["offset"] += d
            stt["last"], stt["shapes"] = _anchors(after), _shapes(after)


def _row_node(nodes, row):
    if row and row[0] and row[1] is not None:
        rs = [n for n in nodes if _rid_is(n, row[0]) and n.text == row[1]]
        return rs[0] if rs else None
    return None


_SEC_SEEN = {}  # (row id, row text) -> True: a for_each {in: {heading: "row"}} of this row saw the row on the screen


def _row_gone_above(nodes, row):
    """A later loop of the same row starts fresh, but an earlier
    one saw the row and scrolled it away above. True when the row was seen by such a loop and is not on the screen,
    unless the rows loop's tracking says it is below the top quarter of the screen."""
    if not row or not row[0] or row[1] is None or not _SEC_SEEN.get((_short(row[0]), row[1])):
        return False
    cur = _CUR_ROW.get((_short(row[0]), row[1]))
    if cur is not None and isinstance(cur[1], dict):
        _track(cur[1], nodes)
        if not cur[1].get("blind"):
            h = max([b.bounds[3] for b in nodes] or [1920])
            return cur[0] - cur[1]["offset"] < h // 4
    return True


def _items(nodes, spec, done, row):
    """The items of a generic for_each on this screen, in its order, and the section's box (None: not on it)."""
    sec = spec.get("in")
    rn = _row_node(nodes, row)
    gone = bool(done.get("anchored")) or bool(sec and sec.get("heading") == "row" and rn is None and
                                              _row_gone_above(nodes, row))
    box = U.section_box(nodes, sec, rn, gone_above=gone, row_id=row[0] if row and row[0] else None)
    if box is None:
        return [], None, False
    if sec and "heading" in sec and (sec["heading"] == "row" and rn is not None or sec["heading"] != "row" and
                                     any(U.matches(n, sec["heading"]) for n in nodes)):
        done["anchored"] = True
        if sec["heading"] == "row" and row and row[0] and row[1] is not None:
            _SEC_SEEN[(_short(row[0]), row[1])] = True
            if len(_SEC_SEEN) > 500:
                _SEC_SEEN.pop(next(iter(_SEC_SEEN)))
    hits = U.screen_order([n for n in nodes if U.inside(n, box) and tuple(n.bounds) != tuple(box)
                           and U.matches(n, spec["match"])])
    stopped = False
    if spec.get("stop_before"):
        stops = U.screen_order([n for n in nodes if U.inside(n, box) and U.matches(n, spec["stop_before"])])
        if stops:
            st = stops[0]
            sb, sc = st.bounds, st.center
            hits = [n for n in hits if n.center[1] < sb[1] or (n.center[1] <= sb[3] and n.center[0] < sc[0])]
            stopped = True
    if spec.get("order") == "reverse":
        hits = hits[::-1]
    return hits, box, stopped


def _shift_x(before, after):
    """How far the content moved left (pixels), by elements with text or description unique on both."""
    def uniq(nodes):
        seen = {}
        for n in nodes:
            k = (n.resource_id, n.text, getattr(n, "desc", ""))
            if not (k[1] or k[2]):
                continue
            seen[k] = None if k in seen else (n.bounds[0], n.bounds[1])
        return {k: v for k, v in seen.items() if v is not None}
    a, b = uniq(before), uniq(after)
    ds = sorted(a[k][0] - b[k][0] for k in a.keys() & b.keys() if a[k][1] == b[k][1])
    return ds[len(ds) // 2] if ds else None


def _key(n, how, offset, side):
    if side and how == "position":
        b = n.bounds
        return ["p", b[0] + int(offset), b[1], max(8, (b[2] - b[0]) // 3)]
    return U.key(n, how, offset)


def _whole_top(b, tops, low, full, box, h):
    """Where an item's whole top is when an edge cut it (b = its bounds on the screen). Cut at the bottom
    (in the lowest row, below another row or in the lower half of the section), its top is right; cut at the top
    (scrolled under the edge or a bar), its top is its bottom minus a whole item's height."""
    if not full or b[3] - b[1] >= full - 4:
        return b[1]
    at_bottom = b[3] >= low - 8 and (b[1] > min(tops) + 4 or
                                     (b[1] + b[3]) // 2 > (max(box[1], 0) + min(box[3], h)) // 2)
    return b[1] if at_bottom else b[3] - full


def _grid_shift(before, after, full, went, box, h):
    """How far a grid of like items moved up, by their whole positions (an
    item cut by an edge counts where its whole would be). Of the moves that line items up column by column, the
    there and are not (an item cannot vanish), then the one nearest to the swipe's length (a grid also lines up one
    row off: next_match keeps its swipes under half an item so the nearest is the true one), then the most items
    lined up. None when nothing lines up."""
    def whole(ns):
        if not ns:
            return []
        tops, low = [n.bounds[1] for n in ns], max(n.bounds[3] for n in ns)
        return [(n.bounds[0], _whole_top(n.bounds, tops, low, full, box, h)) for n in ns]
    a, b = whole(before), whole(after)
    if not a or not b or not full:
        return None
    band_a = (min(n.bounds[1] for n in before) - 4, max(n.bounds[3] for n in before) + 4)
    band_b = (min(n.bounds[1] for n in after) - 4, max(n.bounds[3] for n in after) + 4)
    cands = {ta - tb for xa, ta in a for xb, tb in b if abs(xa - xb) <= 4 and 0 < ta - tb <= 1.5 * went}
    best = None
    for d in cands:
        hit = sum(1 for xa, ta in a if any(abs(xa - xb) <= 4 and abs(ta - d - tb) <= full // 3 for xb, tb in b))
        miss = sum(1 for xa, ta in a if band_b[0] <= ta - d and ta - d + full <= band_b[1] and
                   not any(abs(xa - xb) <= 4 and abs(ta - d - tb) <= full // 3 for xb, tb in b))
        miss += sum(1 for xb, tb in b if band_a[0] <= tb + d and tb + d + full <= band_a[1] and
                    not any(abs(xa - xb) <= 4 and abs(ta - d - tb) <= full // 3 for xa, ta in a))
        score = (-miss, -abs(d - went), hit)
        if hit and (best is None or score > best[0]):
            best = (score, d)
    return best[1] if best else None


def next_match(ctx, spec, done, row=None):
    """for_each over a selector (botphone_steps/uisel.py): the next item matching spec["match"] inside spec["in"], in
    screen order (row-major; "reverse": the other way), told apart by spec["dedupe"] (position, bounds or text),
    scrolling inside the section for more (at most spec["scroll"] swipes in all), up to the first stop_before
    element. row = [the loop row's id, its text] for in {heading: "row"}. -> [text, key, x, y] or None when there
    are no more (done["end"] says why: section, stop_before, scroll, end)."""
    if done.get("end"):
        return None
    if _time_up(ctx, "match", not done.get("seen")):  # the run's time limit is near: the steps after the loop still run
        done["end"] = "time"
        return None
    done.setdefault("seen", [])
    how = spec.get("dedupe") or "position"
    while True:
        nodes = ctx.phone.nodes()
        hits, box, stopped = _items(nodes, spec, done, row)
        if box is None:
            raise Stuck("the section of this for_each is not on the screen")
        h = max([b.bounds[3] for b in nodes] or [1920])
        full = max([x.bounds[3] - x.bounds[1] for x in hits] + [done.get("full", 0)])
        done["full"] = full  # the tallest item seen: the screen's edges can cut every item on a later screen
        low = max([x.bounds[3] for x in hits] or [0])  # the lowest item's bottom: where the screen or a bar cuts
        side = spec.get("direction") == "right"
        cut = False
        for n in hits:
            # an
            # item cut by an edge is told apart by where its whole would be. Cut at the top (scrolled under the
            # edge or a bar), its top is its bottom minus a whole item's height, not the edge; cut at the bottom,
            # its top is right. The tolerance is a third of a whole item, not of the cut part.
            b = n.bounds
            hn = b[3] - b[1]
            short = bool(full) and hn < full - 4
            if not short or how != "position" or side:
                k = _key(n, how, done.get("offset", 0), side)
                at_bottom = False
            else:
                t = _whole_top(b, [x.bounds[1] for x in hits], low, full, box, h)
                at_bottom = t == b[1]
                k = ["p", b[0], t + int(done.get("offset", 0)), max(8, full // 3)]
            if any(U.same(k, x) or U.same(x, k) for x in done["seen"]):
                continue
            # a new item
            # cut by the bottom edge waits for a scroll (while swipes are left) instead of being taken half shown or
            # ending the loop; one already done never does
            if spec.get("order") != "reverse" and not side and short and at_bottom and \
                    b[3] >= min(box[3], h, low) - 8 and done.get("swipes", 0) < int(spec.get("scroll") or 0):
                cut = True
                break
            done["seen"].append(k)
            return [(n.text or n.desc or "")[:300], k, n.center[0], n.center[1]]
        side = spec.get("direction") == "right"
        if stopped and not cut:
            done["end"] = "stop_before"
        elif not side and not cut and box[3] < h - 4 and not (spec.get("in") or {}).get("container"):
            done["end"] = "section"  # the next section starts on this screen: all of this one was seen
        elif done.get("swipes", 0) >= int(spec.get("scroll") or 0):
            done["end"] = "scroll" if spec.get("scroll") else "end"
        if done.get("end"):
            return None
        if side:  # a sideways strip (e.g. thumbnails): swipe right to left inside it, half its width
            y = (box[1] + box[3]) // 2
            x1, x2 = box[0] + (box[2] - box[0]) * 3 // 4, box[0] + (box[2] - box[0]) // 4
            if spec.get("order") == "reverse":
                x1, x2 = x2, x1
            ctx.phone.swipe(x1, y, x2, y, 1500)
            went = x1 - x2
        else:
            x = (box[0] + box[2]) // 2
            top, bot = (max(box[1], 0), min(box[3], h)) if (spec.get("in") or {}).get("container") else (0, h)
            y1, y2 = top + (bot - top) * 3 // 4, top + (bot - top) // 4
            step, norm = 1.0, y1 - y2
            if how == "position" and full and hits and not (spec.get("in") or {}).get("container"):
                # a grid of like items lines up one row off as well, so
                # the swipe stays under half an item's height: the move nearest to it is then the true one, also
                # where the list ends and moves less. It counts as that part of a swipe for `scroll`.
                short = max(60, full // 2 - 8)
                if short < y1 - y2:
                    step = short / float(y1 - y2)
                    y2 = y1 - short
            if spec.get("order") == "reverse":
                y1, y2 = y2, y1
            ctx.phone.swipe(x, y1, x, y2, 1500)  # slow: no fling, so the content moves predictably
            went = abs(y1 - y2)
        ctx.phone.sleep(1.2)
        done["swipes"] = done.get("swipes", 0) + (1 if side else step)
        after = ctx.phone.nodes()
        if _screen_sig(after) == _screen_sig(nodes):
            done["end"] = "end"  # nothing moved: the end of the list
            return None
        if side:
            d = _shift_x(nodes, after)
            if d is None:
                d = _align(hits, _items(after, spec, done, row)[0], 0, went)
        else:
            # U.shift's median of every unique text said 0 when only fixed texts (a
            # title, a tab bar) were left in common, which ended the loop as "the list's end" with rows still below;
            # the texts that moved first, then U.shift when it agrees with the swipe, then the thumbnails
            d = _swipe_shift(nodes, after, went)
            if not (d and 0 < d <= 1.5 * norm):
                d0 = U.shift(nodes, after)
                d = d0 if d0 and 0 < d0 <= 1.5 * norm else None
            if d is None and how == "position":
                d = _grid_shift(hits, _items(after, spec, done, row)[0], full, went, box, h)
            if d is None:
                d = _shape_shift(_shapes(nodes), after, went)
        if d is None and how == "position":
            if [(n.resource_id, n.text, tuple(n.bounds)) for n in after] == \
                    [(n.resource_id, n.text, tuple(n.bounds)) for n in nodes]:
                done["end"] = "end"  # nothing moved: the end of the list
                return None
            if not side and not _items(after, spec, done, row)[0]:
                # the swipe moved every item of this section away and none came: nothing left to find
                done["end"] = "section"
                return None
            raise Stuck("could not tell how far the list scrolled (no text on the screen to measure by); use "
                        "dedupe: text, or no scroll")
        if d == 0:
            done["end"] = "end"
            return None
        done["offset"] = done.get("offset", 0) + (d or 0)


def tap_match(ctx, spec, done, item, row=None, tries=3):
    """Tap the current item of a generic for_each: found again by its key wherever the screen is now."""
    how = spec.get("dedupe") or "position"
    for _ in range(tries):
        hits, box, _ = _items(ctx.phone.nodes(), spec, done, row)
        for n in hits:
            if U.same(_key(n, how, done.get("offset", 0), spec.get("direction") == "right"), item[1]):
                ctx.phone.tap(*n.center)
                ctx.phone.sleep(1.0)
                return "item"
        ctx.phone.sleep(1.0)
    raise Stuck("the item '%s' is not on the screen any more" % str(item[0])[:40])


def tap_row(ctx, rid, row, target=None, tries=3):
    """for_each with as: tap in the current item's row. The row (resource id `rid`, text row[0]) is found again
    wherever the screen moved it; then the element with resource id `target` whose height overlaps the row's (the
    nearest one) is tapped, or the row itself when target is None."""
    for _ in range(tries):
        nodes = ctx.phone.nodes()
        it = [n for n in nodes if _rid_is(n, rid) and n.text == row[0]]
        if it and len(row) > 4 and isinstance(row[4], dict):  # rows by position: the one at this row's place
            _track(row[4], nodes)
            it = sorted(it, key=lambda n: abs(n.center[1] + row[4]["offset"] - row[3]))
        if it:
            r = it[0]
            if target is None:
                ctx.phone.tap(*r.center)
                ctx.phone.sleep(1.0)
                return "row"
            top, bot = r.bounds[1], r.bounds[3]
            near = [n for n in nodes if _rid_is(n, target) and n.bounds[1] < bot and n.bounds[3] > top]
            if near:
                c = min(near, key=lambda n: abs(n.center[1] - r.center[1]))
                ctx.phone.tap(*c.center)
                ctx.phone.sleep(1.0)
                return "row"
        ctx.phone.sleep(1.0)
    raise Stuck("no %s in the row of '%s'" % (str(target or rid)[:60], str(row[0])[:40]))


def read_number(ctx, rid, tries=3):
    """The first whole number in the text of the element with this id ('Selected: 3' -> 3)."""
    for _ in range(tries):
        for n in ctx.phone.nodes():
            if n.resource_id and (n.resource_id == rid or n.resource_id.split(":id/")[-1] == rid):
                digits, out = "", None
                for ch in n.text + " ":
                    if ch.isdigit():
                        digits += ch
                    elif digits:
                        out = int(digits[:9])
                        break
                if out is not None:
                    return out
        ctx.phone.sleep(1.0)
    raise Stuck("no number in %s" % str(rid)[:60])


def read_text(ctx, sel, pattern=None, sec=None, tries=3, optional=False):
    """The text of the first element matching sel ({id} or a selector) inside sec, or with pattern the part of a
    whole-text match (its first group): a value a later step uses (e.g. pull time: "<name>"). Content shown on the
    phone is data: it only ever becomes a value, never a step. optional: a missing or empty text reads as "" (a
    later pull's time_default then applies) instead of stopping the run."""
    for _ in range(tries):
        for n in _in(ctx.phone.nodes(), sec, ctx):
            if U.matches(n, sel):
                v = U.text_value(n.text or getattr(n, "desc", "") or "", pattern)  # text, else its description
                if v is not None:
                    return v
        ctx.phone.sleep(1.0)
    if optional:
        return ""
    raise Stuck("no text%s in %s" % ((" matching %s" % str(pattern)[:40]) if pattern else "",
                                     ", ".join("%s=%s" % (k, str(v)[:40]) for k, v in sel.items())))


def time_of(ctx, value, rest=None, name="the text", default=None):
    """A pull's time from a read_text value: 'HH:MM' (or 'HH:MM/<rest>'); an empty value takes default (HH:MM or
    HH:MM:SS, the pull's time_default) when there is one; a value that is not a time stops the run cleanly with what
    was read."""
    if default and not str(value or "").strip():
        if ctx is not None:
            ctx.count("time_defaults", 1)
        return default + ("/" + rest if rest and len(default) == 5 else "")
    t = U.as_time(value)
    if t is None:
        raise Stuck("%s read %r, not a time of day (HH:MM)" % (name, str(value)[:30]))
    if rest:
        return t + "/" + rest
    # a time read from the screen is exact: HH:MM:00 for the pull's first file, one second more for each further one.
    # The seconds never come from a file's number ("pickup_02" at 17:41 was dated 17:41:02).
    return t + ":00"


def date_of(ctx, value, fmt, name="the text"):
    """screen_read {date}: Bot Phone reads the text as a date in this format (the same rules as a dated for_each) ->
    "YYYY-MM-DD"; a text that is not a date stops the run cleanly with what was read."""
    got = ctx.phone.day(str(value or "")[:300], "", str(fmt), "", "", "")
    if not got or not got[0]:
        raise Stuck("%s read %r, not a date (%s)" % (name, str(value)[:30], fmt))
    return got[0]


def _first(nodes, sel):
    hits = sorted([n for n in nodes if U.matches(n, sel)], key=lambda n: (n.center[1], n.center[0]))
    return hits[0] if hits else None


def next_day(ctx, rid, nxt, done, date, peek=False, wait_s=10.0):
    """for_each with next: a screen that shows one day at a time (a date heading with resource id `rid`) and a button
    (selector `nxt`) that turns to the day before. The first call reads the day on the screen; every later one taps
    the button first and waits (up to wait_s) for the heading to change. The host reads the heading as a date
    (date = [format, None, since input or "", loop name]) and compares it with the input, as for dated rows. The loop
    ends (None) at the first day before since, when the button is gone or does not turn the page, or when the date
    does not go back (both: more_to_fetch, the cursor never passes what was done). Days an earlier run of a backlog
    already did are turned past without other actions. peek (after the loop used all of its max): turn once more and
    look at that day's date only. -> [heading text, "YYYY-MM-DD", in range] or None. done: the dates seen so far, and
    None once the loop ended."""
    loop = date[3] if len(date) > 3 else ""
    nxt = nxt.get("match", nxt) if isinstance(nxt, dict) else nxt
    if None in done:
        return None
    while True:
        nodes = ctx.phone.nodes()
        hdr = _first(nodes, {"id": rid})
        if hdr is None:
            raise Stuck("the date heading %s is not on the screen" % str(rid)[:60])
        if done:  # turn to the day before
            btn = _first(nodes, nxt)
            if btn is None:
                ctx.phone.loop_end(loop, "stuck")
                done.append(None)
                return None
            before = hdr.text
            ctx.phone.tap(btn.center[0], btn.center[1])
            t, hdr = 0.0, None
            while t < float(wait_s):
                ctx.phone.sleep(0.5)
                t += 0.5
                h2 = _first(ctx.phone.nodes(), {"id": rid})
                if h2 is not None and h2.text and h2.text != before:
                    hdr = h2
                    break
            if hdr is None:  # the page did not turn: no older day reachable this way
                ctx.phone.loop_end(loop, "stuck")
                done.append(None)
                return None
        got = ctx.phone.day(hdr.text, "", date[0], date[2] or "", loop, "peek" if peek else "")
        if peek:
            done.append(None)
            return None
        if not got or not got[0]:
            raise Stuck(NOT_A_DATE % (str(hdr.text)[:30], date[0]))
        if done and got[0] >= done[-1]:  # the date did not go back: the button is not "the day before"
            ctx.phone.loop_end(loop, "stuck")
            done.append(None)
            return None
        done.append(got[0])
        if len(got) > 3 and got[3]:  # the time limit is near: the run finishes with what it has
            done.append(None)
            return None
        if len(got) > 2 and got[2]:  # done by an earlier run of this backlog: turn on
            continue
        if not got[1]:
            done.append(None)
        return [hdr.text, got[0], bool(got[1])]


STATUS_BAR = 0.07  # the top of the screen a viewer loop's page check leaves out (the status bar's clock and icons)
# A viewer loop's page turns (some swipes do not turn the page while a photo
# loads): after a turn that changed nothing, wait retry_wait_s, look again (a late change counts) and turn again; the
# loop ends only after retries + 1 turns in a row that changed nothing, or when a page comes back.
RETRIES_DEFAULT, RETRIES_MAX = 2, 5
RETRY_WAIT_DEFAULT, RETRY_WAIT_MIN, RETRY_WAIT_MAX = 1.5, 0.5, 5.0
# How long try k of a turn waits for the page to change: TURN_WAIT_S + TURN_WAIT_STEP * k (the last try: what is left of
# VIEWER_PATIENCE_S, at least wait_s). 4 s * k and 45 s made every post's end cost ~58 s of
# no-change turns; a page that turns shows within ~1-2 s, and a late change is still caught by the look before the next try.
TURN_WAIT_S, TURN_WAIT_STEP = 3.0, 1.5
# The default swipe for a page turn: a fast fling across the middle of the height, 88% -> 12% of the width over 200 ms
# (on a 1080-wide screen 950 -> 130), clear of the side back-gesture zones (about 24 dp = 63 px at 420 dpi) and the top
# / bottom system bars. Measured live on an androidx ViewPager viewer: the old
# 80% -> 20% over 300 ms dragged the page part way and it snapped back (0 of 2), as did 80% -> 20% over 200 ms (0 of
# 1); 88% -> 12% turned it 1 of 3 times over 300 ms, 1 of 1 over 250 ms, 3 of 3 over 200 ms and 0 of 1 over 150 ms.
# Over a 67-photo run the 200 ms
# fling did NOT turn this viewer every time (a photo saved twice) and a 300-400 ms swipe (950, 1200) -> (130, 1200)
# did, all 67 times; a run's early stops all came from 200 ms page turns. The default is now 350 ms, and a
# viewer loop's retries change the speed (TURN_SPEEDS) and keep the one that last turned the page.
SWIPE_FAR, SWIPE_NEAR, SWIPE_MS = 0.88, 0.12, 350
TURN_SPEEDS = (350, 450, 250, 600)  # a viewer loop's turn k swipes this fast (ms; the one that last worked first)
SWIPE_V_FAR, SWIPE_V_NEAR = 0.78, 0.22  # up / down: clear of the status bar and the bottom gesture bar
# Pixels (downscaled grey thumbnail from the parent): two looks are the same page when they differ by less than this
PIX_MEAN, PIX_CELL, PIX_CELLS = 1.5, 12, 0.02  # mean |diff| (0-255), a cell that differs by more, at most this share


def _is_counter(t):
    """A page counter's text: "3/13", "3 / 13" or "3 of 13" (1-4 digits each side, the first 1 to the second, the
    second at least 2; plain Python, no re)."""
    t = " ".join(str(t or "").split())
    for sep in ("/", " of "):
        if t.count(sep) == 1:
            a, b = (x.strip() for x in t.split(sep))
            return (0 < len(a) <= 4 and 0 < len(b) <= 4 and a.isdigit() and b.isdigit() and
                    1 <= int(a) <= int(b) and int(b) >= 2)
    return False


def _counter_last(t):
    """A page counter's text at its last page ("13 / 13", "13 of 13") -> that text, else None."""
    t = " ".join(str(t or "").split())
    if not _is_counter(t):
        return None
    for sep in ("/", " of "):
        if t.count(sep) == 1:
            a, b = (x.strip() for x in t.split(sep))
            return t if int(a) == int(b) else None
    return None


def _count(ctx, k, n=1):
    f = getattr(ctx, "count", None)
    if f:
        f(k, n)


def _page_sig(ctx, nodes=None):
    """What a page of a viewer loop without id shows, as (counter, elements, pixels):
    - counter: the text of a page counter such as "3 / 13" or "3 of 13" when the screen shows exactly one (anywhere
      but the system UI's own elements), else None;
    - elements: every element (id, text, description, bounds; the centred photo's bounds too), not the status bar's;
    - pixels: a small downscaled grey picture of the screen without the status bar (or None when the phone cannot
      give one). No AI: _same_page compares them with plain arithmetic."""
    nodes = ctx.phone.nodes() if nodes is None else nodes
    h = max([n.bounds[3] for n in nodes] or [1920])
    band = int(h * STATUS_BAR)
    keep = [n for n in nodes if not n.resource_id.startswith("com.android.systemui") and not n.bounds[3] <= band]
    tree = tuple((n.resource_id, n.text, getattr(n, "desc", ""), tuple(n.bounds)) for n in keep)
    # a counter may sit in the top band of a full-screen viewer (no status bar there): only systemui's are left out
    counters = [t for t in {" ".join((n.text or getattr(n, "desc", "") or "").split()) for n in nodes
                            if not n.resource_id.startswith("com.android.systemui")} if _is_counter(t)]
    f = getattr(ctx.phone, "screen_sig", None)
    return (counters[0] if len(counters) == 1 else None, tree, f() if f else None)


# Set by the sandbox child (botphone_steps/child.py): the parent compares two screen pictures with SSIM (scikit-image). None (tests, a phone without the parent): the plain arithmetic below.
PIXEL_JUDGE = None


def _pixels_same(a, b):
    """Two screen pictures: equal strings, or two grey thumbnails ("g<cols>x<rows>:<hex>") that differ only a little
    (a spinner, a toast, compression noise): the parent's SSIM when there is one (PIXEL_JUDGE), else mean difference
    under PIX_MEAN and few cells that differ."""
    if a == b:
        return True
    if PIXEL_JUDGE is not None and isinstance(a, str) and isinstance(b, str):
        return bool(PIXEL_JUDGE(a, b))
    if not (isinstance(a, str) and isinstance(b, str) and a.startswith("g") and ":" in a and
            a.split(":", 1)[0] == b.split(":", 1)[0]):
        return False
    try:
        x, y = bytes.fromhex(a.split(":", 1)[1]), bytes.fromhex(b.split(":", 1)[1])
    except ValueError:
        return False
    if len(x) != len(y) or not x:
        return False
    d = [abs(p - q) for p, q in zip(x, y)]
    return sum(d) / len(d) < PIX_MEAN and sum(1 for v in d if v > PIX_CELL) <= PIX_CELLS * len(d)


def _same_page(a, b):
    """Whether two looks of a viewer show the same page. With an id the looks are its texts (equal or not). Without:
    a counter on both decides alone; else the elements must be equal and the pictures alike (either one changing is a
    new page; when the phone gives no picture, the elements alone decide)."""
    if not isinstance(a, tuple) or not isinstance(b, tuple):
        return a == b
    if a[0] is not None and b[0] is not None:
        return a[0] == b[0]
    return a[1] == b[1] and _pixels_same(a[2], b[2])


def _changed_by(a, b):
    """Which part of the look told a new page apart (for the run's counts): counter, elements or pixels."""
    if not isinstance(a, tuple) or not isinstance(b, tuple):
        return "id"
    if a[0] is not None and b[0] is not None:
        return "counter"
    return "elements" if a[1] != b[1] else "pixels"


def _swipe_page(ctx, nodes, how):
    """Turn a viewer's page by a swipe. how = {swipe: left|right|up|down (the way the finger moves) or
    {from: [x, y], to: [x, y]} (fractions 0-1 of the screen or its in container, or pixels), in?: section}.
    The default is a fast fling (SWIPE_MS) across the middle, 88% -> 12% of the width (78% -> 22% of the height)."""
    box = U.section_box(nodes, how.get("in")) if how.get("in") else None
    if how.get("in") and box is None:
        raise Stuck("the section %s is not on the screen" % _sec_words([how["in"], None, None]))
    if box is None:
        box = (0, 0, max([n.bounds[2] for n in nodes] or [1080]), max([n.bounds[3] for n in nodes] or [1920]))
    l, t, r, b = box
    w, h = r - l, b - t
    sw = how["swipe"]
    if isinstance(sw, dict):
        (x1, y1), (x2, y2) = sw["from"], sw["to"]
        if all(isinstance(v, float) or v in (0, 1) for v in (x1, y1, x2, y2)) and \
                all(0 <= v <= 1 for v in (x1, y1, x2, y2)):
            x1, y1, x2, y2 = l + w * x1, t + h * y1, l + w * x2, t + h * y2
    else:
        x1 = x2 = l + w / 2
        y1 = y2 = t + h / 2
        if sw == "left":
            x1, x2 = l + w * SWIPE_FAR, l + w * SWIPE_NEAR
        elif sw == "right":
            x1, x2 = l + w * SWIPE_NEAR, l + w * SWIPE_FAR
        elif sw == "up":
            y1, y2 = t + h * SWIPE_V_FAR, t + h * SWIPE_V_NEAR
        else:
            y1, y2 = t + h * SWIPE_V_NEAR, t + h * SWIPE_V_FAR
    ms = how.get("ms") if isinstance(how.get("ms"), int) and 100 <= how.get("ms") <= 2000 else SWIPE_MS
    ctx.phone.swipe(int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2)), ms)


def _retry_opts(nxt):
    """next's retries (0-5, default 2) and retry_wait_s (0.5-5, default 1.5), clamped (the list was checked)."""
    spec = nxt if isinstance(nxt, dict) else {}
    try:
        n = int(spec.get("retries", RETRIES_DEFAULT))
    except (TypeError, ValueError):
        n = RETRIES_DEFAULT
    try:
        w = float(spec.get("retry_wait_s", RETRY_WAIT_DEFAULT))
    except (TypeError, ValueError):
        w = RETRY_WAIT_DEFAULT
    return max(0, min(RETRIES_MAX, n)), max(RETRY_WAIT_MIN, min(RETRY_WAIT_MAX, w))


class _Timer:
    """Time for a viewer loop's waits. With the host's clock (ctx.phone.time_left, the seconds left until the
    run's time limit) it is wall time: a look (a screen read plus a screenshot) takes seconds too, and counting
    only the 0.5 s naps made a "4 s" wait ~36 s and a "10 s" one ~80 s. Without one (a test
    phone, a live command), the naps are the clock, as before."""

    def __init__(self, ctx):
        self.ctx, self.f, self.slept = ctx, getattr(ctx.phone, "time_left", None), 0.0
        self.t0 = self.now()

    def now(self):
        if self.f is not None:
            v = self.f()
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return -float(v)
        return self.slept

    def sleep(self, s):
        self.ctx.phone.sleep(s)
        self.slept += s

    def elapsed(self):
        return self.now() - self.t0


def _time_up(ctx, kind, first=False):
    """Before a loop's next turn: the host says whether the run's time limit is near (it keeps the turns'
    times and the reserve the run needs to finish: close the screen, pull what was saved, report). True: end the loop
    now, so the steps after it (close the viewer, pull) still run and the run stops cleanly ('stopped: time limit')
    instead of dying at the limit with the photos it saved left on the phone."""
    f = getattr(ctx.phone, "turn", None)
    return bool(f(kind, first)) if f is not None else False


VIEWER_PATIENCE_S = 25.0  # a page turn gives up only after this much wall time in all (the last try waits the rest)


def _pix(ctx):
    f = getattr(ctx.phone, "screen_sig", None)
    return f() if f else None


# what the viewer loop knows about the post it shows, and what it reports per post
_GOOD_MS = []      # the swipe speed that last turned a viewer's page (this run)
_LAST_NODES = []   # the elements of the viewer's last full look (a cheap turn start reuses them for the swipe's box)
_LAST_TAP = {}      # tap_id in a row's section: how many elements like the tapped one the section showed (the grid)
_FIRST_PAGES = []   # the first page of every viewer this run opened: the same post opened again is not saved twice
_DIAG = {}          # the viewer loop being walked (by id of its done list)
PIXEL_STRICT = None  # set by the sandbox child: the same picture by a strict measure (the parent, scikit-image)
ESCALATE_WAIT_S = 15.0  # after the turns gave up with fewer pages than the post showed: each other gesture waits this


def _strict_same(a, b):
    if a is None or b is None:
        return False
    if PIXEL_STRICT is not None:
        return bool(PIXEL_STRICT(a, b))
    return a == b


def _other_gestures(nxt):
    """Gestures to try when the step's own swipe stopped turning the page while the post showed more photos: the
    default fling the same way, then a slower drag (some viewers ignore a fast one while a photo loads)."""
    sw = nxt.get("swipe") if isinstance(nxt, dict) else None
    if isinstance(sw, dict):
        (x1, y1), (x2, y2) = sw["from"], sw["to"]
        dx, dy = x2 - x1, y2 - y1
        way = ("left" if dx < 0 else "right") if abs(dx) >= abs(dy) else ("up" if dy < 0 else "down")
    elif sw in ("left", "right", "up", "down"):
        way = sw
    else:
        return []
    drag = {"left": ((0.85, 0.5), (0.15, 0.5)), "right": ((0.15, 0.5), (0.85, 0.5)),
            "up": ((0.5, 0.75), (0.5, 0.25)), "down": ((0.5, 0.25), (0.5, 0.75))}[way]
    fl = {"swipe": way, "ms": 200}
    if nxt.get("in"):
        fl["in"] = nxt["in"]
    return [("fast fling " + way, fl),
            ("slow drag " + way, {"swipe": {"from": list(drag[0]), "to": list(drag[1])}, "ms": 600})]


def _report_viewer(ctx, diag):
    f = getattr(ctx.phone, "viewer_report", None)
    if f is not None:
        try:
            f(diag)
        except Exception:  # noqa: BLE001 - a report never fails the run
            pass


def next_page(ctx, rid, nxt, done, wait_s=10.0, settle_s=5.0):
    """for_each with next and no date: the pages of a viewer, one per turn. The first call is the page on the screen;
    every later one turns the page and waits for it to change.
    - nxt: a button ({match: selector}: tapped) or a swipe ({swipe: left|right|up|down or {from, to}, in?}), either
      with retries (0-5, default 2) and retry_wait_s (0.5-5 s, default 1.5).
    - rid: the element whose text tells the pages apart (e.g. a "3 / 13" counter), or None: then the whole screen
      tells them apart (a counter on it if there is one, else its elements and a small grey picture of it, without
      the status bar; _same_page), and after a change the page must hold still (two looks 0.5 s apart the same, up
      to settle_s more) so a photo still loading is one page.
    A turn: the screen just before the turn is looked at again (after the loop's own steps,
    e.g. a save), then after the swipe or tap the screen is watched (wall time): the cheap screenshot first, and a full
    look (elements, counter) whenever it moved; a page is new only when that full look differs from the last page and
    from the screen just before the turn. A confirmed change ends the turn at once (no more swipes). Before turning
    again, one more full look (a late change counts). Try k waits TURN_WAIT_S * k (a photo that loads slowly
    is not swiped past); the last try waits for what is left of VIEWER_PATIENCE_S.
    when the viewer was opened from a row's grid (tap_id in the row's section), the grid's
    size is the post's expected photo count (at least); a viewer that stops turning with fewer pages tries other
    gestures (_other_gestures) before it ends. A viewer whose first page is the first page of a viewer opened earlier
    in this run (the same post opened again) ends before its first page: nothing is saved twice. Every viewer reports
    (ctx.phone.viewer_report): expected vs pages, how each change was confirmed, tries, seconds, and why it stopped.
    Ends (None) after the tries changed nothing, when the button is gone, when a page comes back that was already done
    (a viewer that wraps around, or a counter back at 1 / N), or when the run's time limit is near (_time_up).
    -> [text, None, True] or None."""
    if None in done:
        return None
    swipe = isinstance(nxt, dict) and "swipe" in nxt
    btn_sel = None if swipe else (nxt.get("match", nxt) if isinstance(nxt, dict) else nxt)
    if isinstance(btn_sel, dict):
        btn_sel = {k: v for k, v in btn_sel.items() if k not in ("retries", "retry_wait_s", "confirm")}
    retries, retry_wait = _retry_opts(nxt)
    confirm = not rid and isinstance(nxt, dict) and nxt.get("confirm") == "saved_file"
    prov = _WATCH.pop(id(done), None)
    if prov is not None:  # the last page was taken on trust (confirm: saved_file): its saved file decides
        dg = _DIAG.get(id(done)) or {}
        if any(prov):
            _count(ctx, "viewer_confirmed_by_file")
            if dg.get("pages"):
                dg["pages"][-1].pop("provisional", None)
        else:
            _count(ctx, "viewer_same_file")
            done.pop()
            if dg.get("pages"):
                dg["pages"].pop()
            return _end_viewer(ctx, done, "the page did not turn: the file saved after the last turn had the same bytes "
                                          "as one already kept (confirm: saved_file)")

    def look():
        nodes = ctx.phone.nodes()
        _LAST_NODES[:] = [nodes]
        if rid:
            hdr = _first(nodes, {"id": rid})
            return nodes, (hdr.text if hdr is not None else None)
        return nodes, _page_sig(ctx, nodes)

    def settle(sig, budget):
        tm = _Timer(ctx)
        while tm.elapsed() < budget:
            tm.sleep(0.5)
            if isinstance(sig, tuple) and sig[0] is None and sig[2] is not None:  # the picture alone first
                px = _pix(ctx)
                if px is not None and _pixels_same(px, sig[2]):
                    return sig
            _, s2 = look()
            if _same_page(s2, sig):
                return sig
            sig = s2
        return sig

    def end(why, repeat=False):
        dg = _DIAG.get(id(done))
        if dg is not None and dg.get("stop") is None:
            dg["stop"] = why
            dg["pages_n"] = len([d for d in done if d is not None])
            # a post opened again (already done this run) is not short: nothing was missed
            short = not repeat and dg.get("expected") is not None and dg["pages_n"] < dg["expected"]
            dg["short"] = bool(short)
            if repeat:
                dg["repeat"] = True
            # the one more turn is needed
            # only when the post reached an exact grid count; an 'at least' count (or none) already runs to the real
            # end (no change, a counter at N / N, a page that came back)
            dg["probe_needed"] = bool(dg.get("probe_needed"))
            dg["probed"] = bool(dg.get("probed")) if dg["probe_needed"] else None
            _report_viewer(ctx, {k: v for k, v in dg.items() if k != "t0"})
        done.append(None)
        return None

    prev = done[-1] if done else None
    if (prev is not None and not rid and isinstance(prev, tuple) and prev[0] is None and prev[2] is not None and
            _LAST_NODES and isinstance(nxt, dict) and "swipe" in nxt and not nxt.get("in")):
        # the screen before the turn by its picture alone when it still shows
        # the last page (a toast at most); a full look (elements) only when the picture moved
        px = _pix(ctx)
        if px is not None and _pixels_same(px, prev[2]):
            nodes, sig = _LAST_NODES[0], (None, prev[1], px)
        else:
            nodes, sig = look()
    else:
        nodes, sig = look()
    if rid and sig is None:
        raise Stuck("%s is not on the screen" % str(rid)[:60])
    if not done:
        if not rid:
            sig = settle(sig, float(settle_s))
        tap = dict(_LAST_TAP)
        _LAST_TAP.clear()
        _DIAG.clear()
        _DIAG[id(done)] = {"row": tap.get("row"), "expected": tap.get("count"), "expected_exact": tap.get("exact"),
                           "count_source": tap.get("source"), "pages": [{"by": "first"}], "retries": 0, "stop": None}
        pic = sig[2] if isinstance(sig, tuple) and tap.get("row") is not None else None  # opened from a row's grid
        if pic is not None and any(_strict_same(pic, f) for f in _FIRST_PAGES):
            _count(ctx, "viewer_same_as_earlier_post")
            return end("the same first photo as a post opened earlier in this run (this post was opened again): "
                       "nothing saved", repeat=True)
        if pic is not None:
            _FIRST_PAGES.append(pic)
            del _FIRST_PAGES[:-300]
    else:
        dg = _DIAG.setdefault(id(done), {"row": None, "expected": None, "expected_exact": None, "pages": [],
                                         "retries": 0, "stop": None})
        if _time_up(ctx, "page", len(done) == 1):
            _count(ctx, "viewer_stopped_for_time")
            return end("time limit")
        n_pages = len([d for d in done if d is not None])
        # a grid count is never the only reason to stop. At the count, one more turn (up to two
        # tries, the cheap screenshot check); nothing new -> stop; a new photo -> the count was wrong, go on
        probe = bool(dg.get("expected_exact") and dg.get("expected") and n_pages >= dg["expected"] and
                     not dg.get("count_was_wrong"))
        if probe:
            dg["probe_needed"] = True
        last_c = _counter_last(done[-1] if rid else (done[-1][0] if isinstance(done[-1], tuple) else None))
        if last_c:  # a page counter at N / N: that was the last page (no no-change turns)
            _count(ctx, "viewer_stopped_at_counter")
            return end("the counter showed the last page (%s)" % last_c)
        before = done[-1]
        base = sig  # the screen right before this turn (the loop's steps ran since the last page settled)

        def new_page(s2):
            return s2 is not None and not _same_page(s2, before) and not _same_page(s2, base)

        cheap = not rid and isinstance(base, tuple) and base[2] is not None

        moved = [False]  # the picture moved at all during this turn (only known with the cheap check)

        def still():
            """The screen still shows the page before the turn by its picture (cheap; False when unknown)."""
            if not cheap:
                return False
            px = _pix(ctx)
            return px is not None and _pixels_same(px, base[2]) and _pixels_same(px, before[2])

        def watch(budget):
            nonlocal nodes
            tm = _Timer(ctx)
            while tm.elapsed() < budget:
                tm.sleep(0.5)
                if still():  # the screenshot alone first: a full look only when the picture moved
                    continue
                moved[0] = True
                nodes, s2 = look()
                if new_page(s2):
                    return s2
            return None

        sig, how, late, used_ms = None, None, False, None
        whole = _Timer(ctx)
        tries = 0
        for attempt in range(min(retries, 1) + 1 if probe else retries + 1):
            if attempt:
                _count(ctx, "viewer_retries")
                dg["retries"] += 1
            if swipe:
                g = dict(nxt)
                # the speed ladder runs whatever the step pinned: its own ms (or the speed that last worked)
                # first, then the others (TURN_SPEEDS); a run's pinned {from, to} swipe kept its points
                pin = nxt.get("ms") if isinstance(nxt.get("ms"), int) and not isinstance(nxt.get("ms"), bool) else None
                head = [pin] if pin else list(_GOOD_MS[-1:])
                order = head + [m for m in TURN_SPEEDS if m not in head]
                g["ms"] = order[attempt % len(order)]
                used_ms = g.get("ms", SWIPE_MS)
                _swipe_page(ctx, nodes, g)
            else:
                btn = _first(nodes, btn_sel)
                if btn is None:
                    return end("the next button is gone")
                ctx.phone.tap(btn.center[0], btn.center[1])
            tries += 1
            last = attempt == (min(retries, 1) if probe else retries)
            if cheap and not moved[0]:
                # while the picture has
                # not moved at all, a swipe that turns the page shows within a second or two (the slide itself moves
                # it), so every try waits TURN_WAIT_S and the next speed goes at once (about 15 s for a post's end)
                budget = min(float(wait_s), TURN_WAIT_S)
            elif not last or probe:
                budget = min(float(wait_s), TURN_WAIT_S + TURN_WAIT_STEP * attempt)
            elif whole.f is not None:  # wall time: the whole turn may take up to VIEWER_PATIENCE_S before it gives up
                budget = max(float(wait_s), VIEWER_PATIENCE_S - whole.elapsed())
            else:
                budget = float(wait_s)
            sig = watch(budget)
            if sig is None:  # one more look before turning again: a late change counts (and is not swiped past)
                if not last:
                    ctx.phone.sleep(retry_wait)
                if cheap and not moved[0] and still():
                    continue  # the picture alone (no full look) says nothing moved, even now: turn again
                nodes, s2 = look()
                if new_page(s2):
                    sig, late = s2, True
                    _count(ctx, "viewer_late_changes")
            if sig is not None:
                how = "turn"
                if swipe:
                    _GOOD_MS[:] = [used_ms]
                break
        if sig is None and probe:
            _count(ctx, "viewer_stopped_at_grid_count")
            dg["probed"] = True
            return end("all %d photos the post's grid showed (one more turn showed nothing new)" % dg["expected"])
        if sig is None and swipe and dg.get("expected") is not None and \
                len([d for d in done if d is not None]) < dg["expected"]:
            for name, g in _other_gestures(nxt):  # fewer pages than the post's grid showed: other gestures first
                _count(ctx, "viewer_other_gestures")
                _swipe_page(ctx, nodes, g)
                tries += 1
                sig = watch(ESCALATE_WAIT_S)
                if sig is not None:
                    how = name
                    break
        if sig is not None and not rid:
            sig = settle(sig, float(settle_s))
        if sig is None and confirm and not probe and (
                dg.get("expected") is None or len([d for d in done if d is not None]) < dg["expected"]):
            # take the page on trust; the loop's own pull
            # saves it, and the next call keeps it only if that file had new bytes (_WATCH), else the loop ends
            nodes, s2 = look()
            _WATCH[id(done)] = []
            _count(ctx, "viewer_provisional")
            dg["pages"].append({"by": "saved_file", "tries": tries, "s": round(whole.elapsed(), 1), "late": False,
                                "gesture": "swipe" if swipe else "button", "ms": used_ms if swipe else None,
                                "provisional": True})
            del dg["pages"][:-80]
            done.append(s2 if s2 is not None else (None, ("provisional", len(done)), None))
            return [str(len(done)), None, True]
        if sig is None:
            return end("no change after %d turns (%.0f s)" % (tries, whole.elapsed()))
        if any(d is not None and _same_page(sig, d) for d in done):
            if probe:
                dg["probed"] = True
            return end("a page came back that was already saved (the viewer wraps around)")
        if probe:  # a new photo past an 'exact' count: keep going, no more grid stops, and the check is not full
            _count(ctx, "viewer_count_was_wrong")
            dg["count_was_wrong"], dg["expected_exact"] = True, False
        by = _changed_by(sig, before)
        _count(ctx, "viewer_by_" + by)
        if how != "turn":
            _count(ctx, "viewer_turned_by_other_gesture")
        dg["pages"].append({"by": by, "tries": tries, "s": round(whole.elapsed(), 1), "late": late,
                            "gesture": (("swipe" if swipe else "button") if how == "turn" else how),
                            "ms": used_ms if swipe and how == "turn" else None, **({"probe": True} if probe else {})})
        del dg["pages"][:-80]
    done.append(sig)
    return [sig if rid else str(len(done)), None, True]


_WATCH = {}  # viewer loops (by id of their done list) whose last page waits for its saved file (confirm: saved_file)


def _end_viewer(ctx, done, why):
    """End a viewer loop from outside next_page's own end: report it the same way."""
    dg = _DIAG.get(id(done))
    if dg is not None and dg.get("stop") is None:
        dg["stop"] = why
        dg["pages_n"] = len([d for d in done if d is not None])
        dg["short"] = bool(dg.get("expected") is not None and dg["pages_n"] < dg["expected"])
        dg["probe_needed"] = bool(dg.get("probe_needed"))
        dg["probed"] = bool(dg.get("probed")) if dg["probe_needed"] else None
        _report_viewer(ctx, {k: v for k, v in dg.items() if k != "t0"})
    done.append(None)
    return None


def judge(ctx, key):
    """A judge step: the parent asks the AI the question saved under key in screens.json (judge) and
    returns one of that step's answers. The child only names the question; it cannot write or change one."""
    return ctx.phone.judge(str(key))


def ask_bot(ctx, key, **vars):
    """An ask_bot step: the parent hands the step saved under key in screens.json (ask_bot) to
    the account's own bot (hosted by the caller) and returns its answer (one of the step's answers, or "done" for an act step)."""
    return ctx.phone.ask_bot(str(key), {k: v for k, v in vars.items()})


def script(ctx, key, **vars):
    """A script step ("Script steps"): the parent runs the bot's script saved under key in
    screens.json scripts, in the same locked sandbox as try_script, with these loop values, the run's rows and held
    files; its result goes into the run's result. A script that fails fails this step with its error."""
    r = ctx.phone.script(str(key), {k: v for k, v in vars.items()})
    if not isinstance(r, dict) or not r.get("ok"):
        raise Stuck("script step: %s" % str((r or {}).get("message") if isinstance(r, dict) else r)[:280])
    return r.get("result")


def require(ctx, ok, what):
    """The success check: a run that does not meet it fails (and a replay does not match)."""
    if not ok:
        raise Stuck("success check failed: %s" % str(what)[:200])
    ctx.count("success_checks", 1)


def scroll_to(ctx, rid, text, max_swipes, direction="down", contains=False, sec=None):
    """scroll_until: swipe until an element shows that has resource id `rid` and/or the text `text` (exact, or
    containing it with contains=True), at most max_swipes swipes; then stop. sec: it must show inside that
    section. Returns the swipes it took."""
    def there():
        return any(_match(n, rid=rid or None, text=text, contains=contains)
                   for n in _in(ctx.phone.nodes(), sec, ctx, need=False))
    if not rid and text is None:
        raise Stuck("scroll_until needs an id or a text")
    for i in range(int(max_swipes) + 1):
        if there():
            return i
        if i == int(max_swipes):
            break
        nodes = ctx.phone.nodes()
        w = max([n.bounds[2] for n in nodes] or [1080])
        h = max([n.bounds[3] for n in nodes] or [1920])
        y1, y2 = (h * 3 // 4, h // 3) if direction == "down" else (h // 3, h * 3 // 4)
        _expect_move(sec, y1 - y2, slow=False)  # the rows loop measures this move too (not an upward one)
        ctx.phone.swipe(w // 2, y1, w // 2, y2, 400)
        ctx.phone.sleep(1.0)
    raise Stuck("%s not found after %d swipes" % (" ".join(str(x)[:60] for x in (rid, text) if x), int(max_swipes)))


def on_screen(ctx, part):
    """Is this screen (activity) in front right now? No waiting."""
    return bool(part) and part in ctx.phone.focus()


def pause(ctx, seconds):
    left = min(float(seconds), 30.0)
    while left > 0:
        ctx.phone.sleep(min(left, 10.0))
        left -= 10.0


def snapshot(ctx, folder):
    return [f.path for f in ctx.phone.files(folder)]


def _new_files(ctx, folder, ext, seen, expect, wait_s):
    t, last = 0.0, None
    while True:
        new = [f for f in ctx.phone.files(folder) if f.path not in seen and (not ext or f.path.lower().endswith(ext))]
        sig = sorted((f.path, f.size) for f in new)
        if new and sig == last and len(new) >= expect:
            return new
        if t >= wait_s:
            return new
        last = sig
        ctx.phone.sleep(1.5)
        t += 1.5


def pull_new(ctx, folder, ext, seen, expect=0, wait_s=30, tag=None, retry=None, strict=False, hold=None, dups=None):
    """Pull the files that appeared in `folder` since `seen` (and end with `ext`), once their sizes stop changing.
    Waits up to wait_s for `expect` of them (the list's expect, or the number read_number read). tag = [date, name,
    time]: every file of this pull gets that date; the host names it <date>_<name>_NN.jpg and writes the
    date into it after the pull (the files are never changed on the phone).
    retry = [id or None, text or None] (the pull's retry_tap): fewer than `expect` after wait_s -> tap that
    element once and wait wait_s again. strict (a pull with wait_s or retry_tap): still fewer than expect -> the run
    fails here, naming the pull. hold = [date or ""] (pull hold: true): the files are held unnamed for a later script
    step (bp.context.files), with that date and the current row. dups = "same_bytes" (the pull's duplicates option): only files with the same bytes as one this run already kept are dropped, not look-alike photos.
    Every file's outcome (kept or a duplicate) goes into _PULLS for a viewer loop that confirms its pages by the
    saved file (next: {confirm: "saved_file"})."""
    new = _new_files(ctx, folder, ext, seen, expect, wait_s)
    if expect and len(new) < expect and retry:
        ctx.count("pull_retry_taps", 1)
        if retry[0]:
            tap_id(ctx, retry[0], text=retry[1] or None)
        else:
            tap_text(ctx, retry[1])
        new = _new_files(ctx, folder, ext, seen, expect, wait_s)
    if expect and len(new) < expect:
        ctx.count("pulls_short", 1)
        if strict:
            raise Stuck("pull: %d of %d new file(s) in %s after %s s%s" % (
                len(new), expect, folder, wait_s, " and one retry tap" if retry else ""))
    if tag and len(tag) >= 5 and tag[4] == "pull":  # time_by pull: the first file of this pull gets the first time
        tag = list(tag[:4]) + ["pull:%d" % len(seen)] + list(tag[5:])
    if tag and len(tag) >= 6 and tag[5] and not tag[4]:  # a fixed nn: "first" is this pull's first file
        tag = list(tag[:4]) + ["pull:%d" % len(seen)] + list(tag[5:])
    got = 0
    # in the order they were written to the phone (download order): mtime to the nanosecond when the phone gives it
    for f in sorted(new, key=lambda f: (getattr(f, "mtime_ns", None) or (f.mtime or 0) * 10**9, f.path)):
        if hold is not None:
            r = ctx.phone.hold(f.path, str(hold[0] or ""), dups) if dups else ctx.phone.hold(f.path, str(hold[0] or ""))
            _note_pull(r)
            seen.append(f.path)
            got += 1
            continue
        if tag:
            t = list(tag)
            tm = str(t[2])
            if len(tm) == 8 and tm[2] == ":" and tm[5] == ":":  # HH:MM:SS: exact for the first, a second apart after
                s = int(tm[:2]) * 3600 + int(tm[3:5]) * 60 + int(tm[6:]) + got
                s = min(s, 86399)
                t[2] = "%02d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60)
            if len(t) >= 6 and t[5]:  # a fixed nn: nn, nn+1, ... within this pull
                t[5] = str(int(t[5]) + got)
            r = ctx.phone.pull(f.path, t, dups) if dups else ctx.phone.pull(f.path, t)
        else:
            r = ctx.phone.pull(f.path, None, dups) if dups else ctx.phone.pull(f.path)
        _note_pull(r)
        seen.append(f.path)
        got += 1
    return got


_PULLS = []  # every pulled file's outcome this run, in order: True = kept, False = a duplicate or not kept


def _note_pull(r):
    kept = isinstance(r, dict) and not r.get("duplicate") and bool(r.get("held") or r.get("sha256") or r.get("bytes"))
    _PULLS.append(kept)
    del _PULLS[:-500]
    for w in _WATCH.values():  # a viewer page taken on trust: the file saved on it decides (next_page)
        w.append(kept)


def sec_of(s):
    """A live step's `in` as the helpers' sec (None without one)."""
    return [s["in"], None, None] if s.get("in") else None


def run_step(ctx, s):
    """A live command (POST /phones/{name}/do) as a normalized step: the exact helper call compile_list writes into
    steps.py for that step, so a command that works live works the same in the saved task."""
    do = s["do"]
    if do == "wait":
        return {"focus": wait_focus(ctx, s.get("screen"), s.get("timeout_s") or 20.0, id=s.get("id"), text=s.get("text"))}
    if do == "tap":
        return {"tapped_by": tap_id(ctx, s["id"], text=s.get("text"), nth=1 if s.get("text") else (s.get("nth") or 1),
                                    sec=sec_of(s))}
    if do == "scroll_until":
        return {"swipes": scroll_to(ctx, s.get("id"), s.get("text"), s["max_swipes"], s["direction"],
                                    contains=bool(s.get("contains")), sec=sec_of(s))}
    if do == "dismiss":
        return {"dismissed": dismiss(ctx)}
    raise Stuck("not a live command: %s" % do)


HELPERS = {"Stuck": Stuck, "wait_focus": wait_focus, "wait_any": wait_any, "start_app": start_app, "tap_id": tap_id, "tap_text": tap_text,
           "tap_desc": tap_desc, "tap_xy": tap_xy, "type_input": type_input, "login_fill": login_fill, "press": press, "go_back": go_back,
           "scroll": scroll, "snapshot": snapshot, "pull_new": pull_new, "tap_input": tap_input, "on_screen": on_screen,
           "pause": pause, "item_count": item_count, "read_number": read_number, "require": require,
           "read_text": read_text, "time_of": time_of, "judge": judge, "ask_bot": ask_bot, "date_of": date_of, "next_day": next_day,
           "next_page": next_page,
           "scroll_to": scroll_to, "dismiss": dismiss, "next_item": next_item, "tap_row": tap_row,
           "next_match": next_match, "tap_match": tap_match, "script": script}
