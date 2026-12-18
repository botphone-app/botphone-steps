"""Generic element selectors and screen sections.

One shape for saved steps (for_each, tap_id, scroll_until) and the live tools (read_ui, tap_element, tap_id,
scroll_until), not tied to any app's layout:

  selector  {id | id_re, text | text_re, desc | desc_re}       every given part must match; *_re is a regular
                                                               expression matching the whole value
  section   {container: selector, nth}                         the bounds of the nth element matching container
          | {heading: selector, until: selector, nth}          from the nth heading down to the next element below
                                                               it matching until (default: the next element with the
                                                               heading's id), else to the bottom of the screen
          | {heading: "row"}                                   (steps only) the current row of the for_each with
                                                               `as` around it
  order     "screen" (rows top to bottom, each row left to right: a grid is row-major) | "reverse"

Works on the host's node objects (resource_id, text, desc, bounds) and on /ui's dicts (id, text, desc,
bounds). Pure functions: no phone access here.
"""
import re

PARTS = ("id", "text", "desc")
RE_MAX = 100
VALUE_MAX = 300
NESTED_QUANT = re.compile(r"\([^)]*[+*][^)]*\)\s*[+*{]")  # (a+)+ and friends: refused (slow on long texts)


# ---- validation (shared by step lists and live tools) -------------------------------------------------------------
def selector_problem(sel, what="selector") -> str:
    """'' when sel is a valid selector, else why (one line)."""
    shape = ("%s is {id | id_re, text | text_re, desc | desc_re}: at least one; each a short string; *_re a regular "
             "expression matching the whole value" % what)
    if not isinstance(sel, dict) or not sel or set(sel) - {p + s for p in PARTS for s in ("", "_re")}:
        return shape
    for p in PARTS:
        if p in sel and p + "_re" in sel:
            return "%s: %s or %s_re, not both" % (what, p, p)
    for k, v in sel.items():
        if not isinstance(v, str) or not v or len(v) > (RE_MAX if k.endswith("_re") else 160):
            return shape
        if k.endswith("_re"):
            if NESTED_QUANT.search(v):
                return "%s: %s has a nested repeat like (a+)+; write it without one" % (what, k)
            try:
                re.compile(v)
            except re.error as e:
                return "%s: %s is not a regular expression (%s)" % (what, k, str(e)[:60])
    return ""


def pattern_problem(pat) -> str:
    """read_text's pattern: a regular expression matching the element's whole text, at most one group (the part
    kept). '' when fine."""
    if not isinstance(pat, str) or not pat or len(pat) > RE_MAX:
        return "pattern is a short regular expression matching the whole text (its first group is kept)"
    if NESTED_QUANT.search(pat):
        return "pattern has a nested repeat like (a+)+; write it without one"
    try:
        rx = re.compile(pat)
    except re.error as e:
        return "pattern is not a regular expression (%s)" % str(e)[:60]
    if rx.groups > 1:
        return "pattern has at most one group (the part kept)"
    return ""


def text_value(text, pat=None):
    """read_text: the element's text (stripped), or with pattern the first group (or all) of a whole-text match;
    None when it does not match. At most VALUE_MAX characters."""
    t = " ".join(str(text or "").split())
    if not pat:
        return t[:VALUE_MAX] if t else None
    m = re.fullmatch(pat, t)
    if not m:
        return None
    v = m.group(1) if m.re.groups else m.group(0)
    return (v or "")[:VALUE_MAX] or None


TIME_TEXT = re.compile(r"^\s*([01]?\d|2[0-3])[:.h]([0-5]\d)\s*$")


def as_time(v):
    """'8:05', '08:05', '8.05', '8h05' -> '08:05'; None when it is not a time of day."""
    m = TIME_TEXT.match(str(v or ""))
    return "%02d:%s" % (int(m.group(1)), m.group(2)) if m else None


def section_problem(sec, allow_row=False) -> str:
    shape = ("in is {container: selector, nth} or {heading: selector, until: selector, nth}%s"
             % (" or {heading: \"row\"} (the current row of the for_each with as around it)" if allow_row else ""))
    if not isinstance(sec, dict) or ("container" in sec) == ("heading" in sec) or \
            set(sec) - {"container", "heading", "until", "nth"}:
        return shape
    if "nth" in sec and not (isinstance(sec["nth"], int) and not isinstance(sec["nth"], bool) and 1 <= sec["nth"] <= 50):
        return "in: nth is 1-50"
    if "container" in sec:
        if "until" in sec:
            return "in: until goes with heading"
        return selector_problem(sec["container"], "in.container")
    if sec["heading"] == "row":
        if not allow_row:
            return shape
        if set(sec) - {"heading", "until"}:
            return "in: {heading: \"row\"} takes until only"
    else:
        p = selector_problem(sec["heading"], "in.heading")
        if p:
            return p
        if "until" not in sec and "id" not in sec["heading"]:
            return "in: a heading without id needs until (what starts the next section)"
    if "until" in sec:
        return selector_problem(sec["until"], "in.until")
    return ""


# ---- matching -----------------------------------------------------------------------------------------------------
def _get(n, k):
    if isinstance(n, dict):
        v = n.get("id" if k == "id" else k)
    else:
        v = getattr(n, "resource_id" if k == "id" else k, None)
    return (v or "")[:VALUE_MAX]


def bounds(n):
    b = n.get("bounds") if isinstance(n, dict) else getattr(n, "bounds", None)
    return tuple(int(x) for x in b) if b and len(b) == 4 else (0, 0, 0, 0)


def center(n):
    b = bounds(n)
    return ((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)


def _id_eq(have, want):
    return bool(have) and (have == want or have.split(":id/")[-1] == want.split(":id/")[-1])


def matches(n, sel) -> bool:
    for k, want in sel.items():
        part = k[:-3] if k.endswith("_re") else k
        have = _get(n, part)
        if part == "id" and not k.endswith("_re"):
            if not _id_eq(have, want):
                return False
        elif k.endswith("_re"):
            if part == "id":
                have = have.split(":id/")[-1]
            if not re.fullmatch(want, have):
                return False
        elif have.strip() != want.strip():
            return False
    return True


def screen_order(nodes, reverse=False):
    """Rows top to bottom (elements whose vertical middles are within half the smaller height share a row), each
    row left to right: row-major for a grid."""
    xs = sorted(nodes, key=lambda n: (center(n)[1], center(n)[0]))
    rows = []
    for n in xs:
        b, c = bounds(n), center(n)
        h = max(1, b[3] - b[1])
        if rows:
            r = rows[-1]
            rb = bounds(r[0])
            if abs(center(r[0])[1] - c[1]) <= min(h, max(1, rb[3] - rb[1])) // 2:
                r.append(n)
                continue
        rows.append([n])
    out = [n for r in rows for n in sorted(r, key=lambda n: center(n)[0])]
    return out[::-1] if reverse else out


def section_box(nodes, sec, row=None, gone_above=False, row_id=None):
    """The section's box (left, top, right, bottom) on this screen, or None when it is not on it.
    row = the current row element of the loop around (heading: "row"). gone_above: the heading was seen and has
    scrolled away above, so the section starts at the top of the screen (down to the next until element)."""
    if not sec:
        w = max([bounds(n)[2] for n in nodes] or [10000])
        h = max([bounds(n)[3] for n in nodes] or [10000])
        return (0, 0, w, h)
    nth = int(sec.get("nth") or 1)
    if "container" in sec:
        cs = screen_order([n for n in nodes if matches(n, sec["container"])])
        return bounds(cs[nth - 1]) if len(cs) >= nth else None
    w = max([bounds(n)[2] for n in nodes] or [10000])
    h = max([bounds(n)[3] for n in nodes] or [10000])
    if sec["heading"] == "row":
        # row_id: the rows' id when the row itself has scrolled away above (the next
        # row still ends this one's section, not the screen's bottom)
        rid = _get(row, "id") if row is not None else row_id
        until = sec.get("until") or ({"id": rid} if rid else None)
        hd = row
    else:
        until = sec.get("until") or {"id": sec["heading"]["id"]}
        hs = screen_order([n for n in nodes if matches(n, sec["heading"])])
        hd = hs[nth - 1] if len(hs) >= nth else None
    if hd is None:
        if not gone_above:
            return None
        tops = [bounds(n)[1] for n in nodes if until and matches(n, until)]
        return (0, 0, w, min(tops) if tops else h)
    hb = bounds(hd)
    below = [bounds(n)[1] for n in nodes if until and matches(n, until) and bounds(n)[1] > hb[1] and n is not hd
             and bounds(n) != hb]
    return (0, hb[3], w, min(below) if below else h)


def inside(n, box) -> bool:
    c = center(n)
    return box[0] <= c[0] <= box[2] and box[1] <= c[1] < box[3]


def pick(nodes, sel, sec=None, order="screen", row=None, stop_before=None):
    """The elements matching sel inside the section, in screen order, cut at the first stop_before element.
    -> (elements, box or None, stopped: a stop_before element was on the screen)"""
    box = section_box(nodes, sec, row)
    if box is None:
        return [], None, False
    hits = screen_order([n for n in nodes if inside(n, box) and (not sel or matches(n, sel))])
    stopped = False
    if stop_before:
        stops = screen_order([n for n in nodes if inside(n, box) and matches(n, stop_before)])
        if stops:
            s = stops[0]
            sb, sc = bounds(s), center(s)
            def before(n):  # row-major: an earlier row, or the same row and further left
                c = center(n)
                return c[1] < sb[1] or (c[1] <= sb[3] and c[0] < sc[0] and not c[1] > sc[1] + (sb[3] - sb[1]))
            hits = [n for n in hits if before(n)]
            stopped = True
    if order == "reverse":
        hits = hits[::-1]
    return hits, box, stopped


def shift(before, after):
    """How far the content moved up between two screens (pixels), measured by elements with text or description
    that are unique on both; None when nothing tells."""
    def uniq(nodes):
        seen = {}
        for n in nodes:
            k = (_get(n, "id"), _get(n, "text"), _get(n, "desc"))
            if not (k[1] or k[2]):
                continue
            seen[k] = None if k in seen else bounds(n)[1]
        return {k: v for k, v in seen.items() if v is not None}
    a, b = uniq(before), uniq(after)
    ds = sorted(a[k] - b[k] for k in a.keys() & b.keys())
    return ds[len(ds) // 2] if ds else None


def key(n, how, offset=0):
    """How an item is told apart: position (its place in the content: steady while the list scrolls, measured by
    shift), bounds (where it is on the screen: for lists that do not scroll) or text (its text, else description)."""
    b = bounds(n)
    if how == "text":
        return ["t", _get(n, "text") or _get(n, "desc")]
    if how == "bounds":
        return ["b"] + list(b)
    return ["p", b[0], b[1] + int(offset), max(8, (b[3] - b[1]) // 3)]


def same(a, b) -> bool:
    if a[0] != b[0]:
        return False
    if a[0] == "p":
        return abs(a[1] - b[1]) <= a[3] and abs(a[2] - b[2]) <= a[3]
    return a == b
