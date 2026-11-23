#!/usr/bin/env python3
"""Patch the state of boxes in a lineage diagram in place, from live GitHub data. No layout work, no rebuild.

Used by refresh_meta.apply_live. A box is patched when its pill disagrees with the live state, or its assignee label, merge line or
date line is out of date. Everything is an edit of the box's elements (dom.py: attributes set, elements added or removed):

  - state change (open, closed, merged, waiting, draft): box fill, stroke, dash, pill (word, width, colour),
    the kind and assignee colours, the divider line, and the `opened ... . still open | closed D | merged D` line;
  - merged pull request: the `merge <sha9> (<authors>)` line (added or refreshed; the notes move down 14px);
  - issue closed by a pull request that is also a box: a note line `Closed by PR #N.` (added once);
  - assignee label of an issue.

A change that makes a box taller (a new merge line or note line) is applied only when the 14px below the box
are free of other boxes and still inside the frame that holds it; otherwise it is reported and left alone.
What needs thought is only reported: a closed pull request that was not merged (stripes, red cross, supersedes
arrow), a kind change (ISSUE to UMBRELLA), stale note text such as `Fix in PR #N (open)`.
A changed title is applied (retitle): rewrapped as draw.py wraps it; when it needs more lines the box grows only where
room_below() allows, else it is reported. Every link's tooltip gets the box's current title (retitle_links).

`apply(doc, live, repo)` changes the document and returns (log lines, report lines). No network.
"""
import copy, json, os, re, sys, tempfile
import xml.etree.ElementTree as ET
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import box_header, dom, svgmeta

# state ->(fill, stroke, pill colour, pill width, dashed); the same table as the skill's palette
STY = {
    'open':    ('#f8e8e4', '#8a3030', '#9f2d2d', 47.6, False),
    'closed':  ('#eceae6', '#6e6a64', '#4e4b48', 62.4, False),
    'merged':  ('#e7f0fb', '#1d4e89', '#163e73', 62.4, False),
    'waiting': ('#ffeb85', '#8f6400', '#9a6700', 69.8, False),
    'draft':   ('#fff6c9', '#8f6400', '#9a6700', 55.0, True),
}
DOT = '(?:·)'                         # the dot of a date line (the text as the page shows it)
fmt = dom.fmt


def kids(b, tag=None, cls=None):
    """The direct children of a box group, by tag and class."""
    return [e for e in b if (tag is None or dom.tag(e) == tag) and (cls is None or e.get('class') == cls)]


def rect_of(b):
    """The box's own rectangle (its first rect)."""
    return dom.box_rect(b)


def frames_of(doc):
    return [dom.frame_rect(f) for f in doc.frames()]


def bottom_ends(doc, x, y, w, h):
    """Arrows that end on the bottom edge of the box (x, y, w, h): [(path, index of that point, index of its neighbour)] over the
    pairs of its d attribute. An orthogonal arrow that ends on a bottom edge comes in vertically, so growing the box shortens that
    last stretch."""
    out = []
    for p in doc.arrows():
        ps = dom.PAIR.findall(p.get('d', ''))
        for k, nb in ((0, 1), (len(ps) - 1, len(ps) - 2)):
            if len(ps) > 1 and abs(float(ps[k][1]) - (y + h)) < 1.5 and x - 1 <= float(ps[k][0]) <= x + w + 1:
                out.append((p, k, nb))
    return out


def follow_bottom(doc, rect, dy):
    """Move the ends of the arrows that touch the bottom edge of `rect` down by dy, so they still touch the box after it grew."""
    x, y, w, h = rect
    for p, k, _ in bottom_ends(doc, x, y, w, h):
        ms = list(dom.PAIR.finditer(p.get('d')))
        m = ms[k]
        d = p.get('d')
        p.set('d', d[:m.start(2)] + fmt(float(m.group(2)) + dy) + d[m.end(2):])     # one number of the path data


def room_below(doc, num, dy, b=None):
    """True when the box can grow by dy: no other box in the way, still inside its frame, and every arrow that comes in from below
    keeps a straight stretch of at least 20px after its end moves down (follow_bottom)."""
    b = b if b is not None else doc.box(num)
    x, y, w, h = rect_of(b)
    for p, k, nb in bottom_ends(doc, x, y, w, h):
        ps = dom.PAIR.findall(p.get('d'))
        if abs(float(ps[nb][1]) - (y + h)) < dy + 20:
            return False
    for n, (ox, oy, ow, oh) in doc.box_rects().items():
        if n == num:
            continue
        if ox < x + w and ox + ow > x and oy < y + h + dy + 6 and oy + oh > y + h:
            return False
    for fx, fy, fw, fh in frames_of(doc):
        if fx <= x and x + w <= fx + fw and fy <= y and y + h <= fy + fh:      # the frame that holds the box
            return y + h + dy + 12 <= fy + fh
    return True


def link(repo, n, pr, title):
    import draw
    return draw.link_el(repo, n, pr, title)


TTL_SIZE, TTL_STEP = 12.5, 15        # the title lines of a box (draw.py): 12.5px, 15px apart


def _linker(repo, live, text):
    """A link maker for draw.rich_into: the tooltip is the box's title when it is a box; `PR #N` or a known PR links a pull request."""
    def mk(num, pr):
        info = live.get(int(num)) or {}
        return link(repo, int(num), bool(pr) or info.get('kind') == 'PR', info.get('title', ''))
    return mk


def _line(cls, x, y, text, repo, live):
    import draw
    return draw.text_line(cls, x, y, text, _linker(repo, live, text))


def _same(a, b):
    return [ET.tostring(e) for e in a] == [ET.tostring(e) for e in b]


def _after(b, el):
    """The children of box b after the child el."""
    ks = list(b)
    return ks[ks.index(el) + 1:]


def retitle(b, title, repo, live):
    """Rewrite the title lines of box b for a new title: the lines below them move by the change in height and the box grows by it
    (never shrinks). Returns (dy, log text), or (0, None) when the drawn title already reads so. Changes the box."""
    import draw
    tl = kids(b, 'text', 'ttl')
    if not tl:
        return 0, None
    drawn = ' '.join(dom.visible(t) for t in tl)
    norm = lambda t: re.sub(r'\s+', ' ', t.replace('**', '')).strip()
    if norm(drawn) == norm(title):
        return 0, None
    rows = draw.wrap_px(title, 'regular', TTL_SIZE)
    x, y0 = tl[0].get('x'), dom.num(tl[0], 'y')
    dy = (len(rows) - len(tl)) * TTL_STEP
    kept = ''
    if dy < 0:          # never shrink: arrows touch the bottom edge and the sides below; a short gap under the title is harmless
        dy, kept = 0, ', box kept its height'
    if dy:
        for e in _after(b, tl[-1]):
            if not (dom.tag(e) == 'g' and (e.get('transform') or '').startswith('rotate(')):   # the `new` corner stays at the top
                dom.shift(e, 0, dy)
    at = list(b).index(tl[0])
    for t in tl:
        b.remove(t)
    for k, r in enumerate(rows):
        b.insert(at + k, _line('ttl', x, y0 + TTL_STEP * k, r, repo, live))
    if dy:
        grow(b, dy)
    return dy, 'title "%s" -> "%s"%s' % (norm(drawn)[:50], norm(title)[:50], (', box %+dpx' % dy) if dy else kept)


def retitle_links(doc, live, repo):
    """The tooltip (<title>) of every link to a box, anywhere in the picture, says that box's title as GitHub has it now. Returns
    whether one changed."""
    pre = 'https://github.com/%s/' % repo
    changed = False
    for a in doc.root.iter(dom.T('a')):
        href = a.get('href') or ''
        parts = href[len(pre):].split('/') if href.startswith(pre) else []
        if len(parts) != 2 or parts[0] not in ('issues', 'pull') or not parts[1].isdigit():
            continue
        t = (live.get(int(parts[1])) or {}).get('title')
        tip = a.find(dom.T('title'))
        if t and tip is not None and tip.text != t:
            tip.text = t
            changed = True
    return changed


def authors_text(authors):
    return ', '.join(authors) if len(authors) <= 2 else authors[0] + ' et al.'


MONO_PAD = 12                        # the checker's right margin for a line of the text column (check_diag: text inside boxes)


def merge_text(sha, authors, room):
    """The merge line of a merged pull request: the longest form that fits `room` px (the checker's own measure): both authors, then
    the first "et al." (only when narrower: "a et al." can be wider than "a, b"), then the hash alone."""
    from check_diag import width
    forms = (['merge %s (%s)' % (sha, ', '.join(authors))] if len(authors) <= 2 else []) + \
            (['merge %s (%s et al.)' % (sha, authors[0])] if authors else []) + ['merge %s' % sha]
    forms = [t for k, t in enumerate(forms) if not k or width('mono', t) < width('mono', forms[k - 1])]   # each one narrower
    return next((t for t in forms if width('mono', t) <= room), forms[-1])


def pill_word(state, kind):
    return 'waiting' if state == 'open' and kind == 'PR' else state


NOTE_STEP = 14                       # note lines (draw.py): 11px italic, 14px apart


def blocks_stated(doc):
    """{(a, b)}: the blocks the picture states, "a blocked by b": a drawn `blocked by` arrow, or one in the metadata's nopath list (a
    true block the picture could not draw)."""
    out = set()
    for p in doc.arrows():
        at = dom.key(p)
        if at and at[2] == 'blocked by':
            out.add(at[:2])
    for e in (svgmeta.read(doc) or {}).get('nopath', []):
        if isinstance(e, dict) and e.get('kind') == 'blocked by':
            out.add((e.get('from'), e.get('to')))
    return out


def blocker_holds(n, b, records, stated):
    """Whether #b still blocks box n, as far as #b goes: True, False, or None when not known (#b is not a box with a record). Over
    when #b is closed, and also while #b is open when GitHub no longer links #b as a blocker of n (n's record knows its links) and
    the picture states no such block either (blocks_stated): the link was removed, so the note's claim is stale. A block known only
    from a text has its arrow (or a nopath entry) and keeps its claim."""
    rb = records.get(b) or {}
    if not rb.get('state') or rb.get('missing'):
        return None
    if rb['state'] not in ('open', 'draft'):
        return False
    rel = (records.get(n) or {}).get('rel')
    if rel is not None and b not in (rel.get('blockedBy') or []) and (n, b) not in stated:
        return False
    return True


def reblock(b, box_open, blocker_open, repo, live):
    """Rewrite every "Blocked by" note of box b by rules.blocked_notes: one line per blocker, bold while that block holds, struck
    through once the box or that blocker is closed. A note is the run of note lines from one that starts a sentence to the one that
    ends it ('.'); a "Blocked by" or "Was blocked by" line always starts one. What lies below a rewritten note moves by the change in
    height (what lies above the notes, the pill and the cross, never moves). Works on a copy of the box: returns (the new box element
    or None when nothing changed, dy: the change in height, the notes changed as plain text)."""
    import draw, rules
    nb = copy.deepcopy(b)
    lines = kids(nb, 'text', 'note')
    if not lines:
        return None, 0, []
    starts = re.compile(r'(?:was\s+)?blocked\s+by\b', re.I)
    paras, cur = [], []
    for t in lines:
        s = dom.visible(t).strip()
        if cur and starts.match(s):
            paras.append(cur)
            cur = []
        cur.append(t)
        if s.endswith('.'):
            paras.append(cur)
            cur = []
    if cur:
        paras.append(cur)
    top = dom.num(lines[0], 'y')                                 # the notes start here: what lies above (pill, cross) never moves
    changed, owner, step = [], {}, {}                             # new row -> its paragraph; paragraph -> its change in height
    for k, para in enumerate(paras):
        text = ' '.join(dom.visible(t).strip() for t in para)
        if not starts.match(text):
            continue
        known = dict(live)                                       # kinds and tooltips of items that are not boxes: from the links drawn
        for t in para:
            for a in t.iter(dom.T('a')):
                parts = (a.get('href') or '').split('/')
                if len(parts) >= 7 and parts[6].isdigit():
                    tip = a.find(dom.T('title'))
                    known.setdefault(int(parts[6]), {'kind': 'PR' if parts[5] == 'pull' else 'ISSUE',
                                                     'title': (tip.text or '') if tip is not None else ''})
        notes = rules.blocked_notes(text, box_open, blocker_open)
        rows = [r for nt in notes for r in draw.wrap_px(nt, 'italic', 11)]
        x, y0 = para[0].get('x'), dom.num(para[0], 'y')
        new = [_line('note', x, y0 + NOTE_STEP * j, r, repo, live) for j, r in enumerate(rows)]
        if not _same(new, para):
            changed.append(' | '.join(n.replace('**', '*').replace('~~', '~') for n in notes))
        at = list(nb).index(para[0])
        for t in para:
            nb.remove(t)
        for j, e in enumerate(new):
            nb.insert(at + j, e)
            owner[id(e)] = k
        step[k] = (len(rows) - len(para)) * NOTE_STEP
    if not changed:
        return None, 0, []
    cum, done = 0, set()                                         # each element moves by the change of the notes above it
    for e in list(nb):
        k = owner.get(id(e))
        if k is None:
            if cum:
                dom.shift_below(e, top, cum)
            continue
        if cum:
            dom.shift(e, 0, cum)
        if k not in done and e is [c for c in nb if owner.get(id(c)) == k][-1]:
            cum += step[k]
            done.add(k)
    return nb, cum, changed


def border(b, color):
    """The box's border (and an umbrella's inner frame) in this colour."""
    for r in kids(b, 'rect'):
        if (r.get('width') in ('260', '260.0') and r.get('rx') == '10' and r.get('stroke')) or \
                (r.get('width') in ('252', '252.0') and r.get('rx') == '7' and r.get('fill') == 'none'):
            r.set('stroke', color)


def grow(b, dy):
    """The box's rect (and an umbrella's inner frame, or the stripes over a closed pull request) dy taller."""
    n = 0
    for r in kids(b, 'rect'):
        if r.get('width') in ('260', '260.0', '252', '252.0') and r.get('rx') in ('10', '7'):
            r.set('height', fmt(dom.num(r, 'height') + dy))
            n += 1
            if n == 2:
                break


# ---------------------------------------------------------------- a block that is over: the `blocked by` arrow goes grey
STATES = ('open', 'closed', 'merged', 'waiting', 'draft')
OVER = ('closed', 'merged')
LEG_STEP = 28                        # one arrow row of the legend (draw.legend)


def pill_of(b):
    """The state word of a box's pill as drawn, or None."""
    words = [t.text for t in kids(b, 'text', 'pill') if t.text in STATES]
    return words[-1] if words else None


def box_done(b):
    """Is the box closed or merged: its pill as drawn (apply() keeps it current), else the state in its data-github record."""
    have = pill_of(b)
    if have:
        return have in OVER
    gh = json.loads(b.get('data-github') or '{}')
    return (gh.get('state') or '').lower() in OVER


def _set_resolved(el, over):
    if over:
        el.set('data-resolved', '1')
    elif 'data-resolved' in el.attrib:
        del el.attrib['data-resolved']


def grey_resolved(doc):
    """Every `blocked by` arrow (A blocked by B: from A to B) whose blocker B is closed or merged is drawn greyed out: path and
    arrowhead grey (draw.RESOLVED), its label's border and text grey and the text struck through; data-resolved="1" on the path and
    on the label's parts. Every other `blocked by` arrow gets the normal style back (B reopened). Routing, checks, the find box and
    the hover treat it as any `blocked by` arrow (draw.base_marker, model.MARKER_KIND). While one arrow is grey the picture has the
    grey arrowhead and one legend row for it; with none, the row goes. Idempotent. Run by model.finish (every script that routes) and
    by refresh_meta.apply_live (states change there). Returns [(a, b)] of the grey arrows."""
    import draw
    grey, gmk = draw.RESOLVED
    red, rmk = draw.EDGE['blocked by'][0], draw.EDGE['blocked by'][2]
    done = {n: box_done(b) for n, b in doc.boxes().items()}
    out = []
    for p in doc.arrows():
        at = dom.key(p)
        if not at or at[2] != 'blocked by':
            continue
        over = bool(done.get(at[1]))
        p.set('stroke', grey if over else red)
        p.set('marker-end', 'url(#%s)' % (gmk if over else rmk))
        _set_resolved(p, over)
        if over:
            out.append(at[:2])
        lab = doc.label_of(p)
        if lab is None:
            continue
        r, texts = dom.label_parts(lab)
        if r is not None:
            r.set('stroke', grey if over else red)
            _set_resolved(r, over)
        for t in texts:
            t.set('style', 'fill:%s' % (grey + ';text-decoration:line-through' if over else red))
            _set_resolved(t, over)
    if out and not any(m.get('id') == gmk for m in doc.root.iter(dom.T('marker'))):
        defs = doc.root.find(dom.T('defs'))
        if defs is not None:
            red_m = next((i for i, m in enumerate(defs) if m.get('id') == rmk), None)
            defs.insert(red_m + 1 if red_m is not None else 0, draw.marker_def(gmk, grey))
    _legend_row(doc, bool(out))
    return out


def _legend_row(doc, want):
    """Add (want) or take out the legend row of a block that is over, right under the `blocked by` row; the rows below it and the
    legend's bottom move by one row. Only in a legend that has the `blocked by` row."""
    import draw
    g = doc.legend_g
    if g is None:
        return
    ks = list(g)
    have = [e for e in ks if e.get('data-legend') == 'resolved']
    row = next((i for i, e in enumerate(ks) if dom.tag(e) == 'text' and e.get('class') == 'lgb' and e.text == 'blocked by'), None)
    if row is None or bool(have) == want:
        return
    if want:
        grey, gmk = draw.RESOLVED
        new = [copy.deepcopy(ks[row - 1]), copy.deepcopy(ks[row]), copy.deepcopy(ks[row + 1])]
        new[0].set('stroke', grey)
        new[0].set('marker-end', 'url(#%s)' % gmk)
        new[1].set('style', 'font-size:12.5px;fill:%s;text-decoration:line-through' % grey)
        new[2].text = 'B is closed or merged: the block is over'
        for e in new:
            e.set('data-legend', 'resolved')
            dom.shift(e, 0, LEG_STEP)
        below, dy = ks[row + 2:], LEG_STEP
        for j, e in enumerate(new):
            g.insert(row + 2 + j, e)
    else:
        for e in have:
            g.remove(e)
        below, dy = [e for e in ks[ks.index(have[0]):] if e not in have], -LEG_STEP
    for e in below:
        if not (dom.tag(e) == 'rect' and e.get('rx') == '14'):
            dom.shift(e, 0, dy)
    box = next((e for e in g if dom.tag(e) == 'rect' and e.get('rx') == '14'), None)
    if box is not None:                               # the legend's frame: its height grows or shrinks by one row
        box.set('height', fmt(dom.num(box, 'height') + dy))


def apply(doc, live, repo, only=None):
    """Two passes. The boxes as drawn (a collapsed box gets only what its compact form shows: colour, pill, assignee), then the
    pop-ups of the collapsed boxes, which are full copies that float over the picture: they get every edit and need no room.
    live: the records of every item known (a note names another box by its record); only: the boxes to patch (None: all).
    Returns (log, report)."""
    log, report, bands = [], [], []
    _apply(doc, live, repo, log, report, False, bands, only)
    if bands:                         # boxes whose Blocked by lines had no room: a band of free space under each, then once more
        for num, more in bands:
            make_room(doc, num, more, log, report)
        _apply(doc, live, repo, log, report, False, None, only)
    _apply(doc, live, repo, log, report, True, None, only)
    if retitle_links(doc, live, repo):
        log.append('link tooltips: titles brought up to date')
    return log, sorted(set(report))


def _append_note(b, el):
    """Put the note line el (a text element; its x and y are set here) under the last note of box b, or under its date line or merge
    line when it has no note yet; the box grows NOTE_STEP px. False when it has no line of text to put it under."""
    notes = kids(b, 'text', 'note') or sorted(kids(b, 'text', 'meta') + kids(b, 'text', 'mono'), key=lambda t: dom.num(t, 'y'))
    if not notes:
        return False
    last = notes[-1]
    el.set('x', last.get('x'))
    el.set('y', fmt(dom.num(last, 'y') + NOTE_STEP))
    el.tail = '\n'
    b.insert(list(b).index(last) + 1, el)
    grow(b, NOTE_STEP)
    return True


def add_note(doc, num, text):
    """Box num gets one more note line, `text` (each #N a link, its tooltip the title of box N), and grows NOTE_STEP px; the arrows
    that end on its bottom follow it. Only where room_below() allows, and not on a collapsed box (its small form has no notes).
    Returns None, or why it was not added."""
    b = doc.box(num)
    if b is None:
        return 'not a box'
    if dom.is_collapsed(b):
        return 'a collapsed box has no notes'
    if not room_below(doc, num, NOTE_STEP):
        return 'no %dpx of room below the box' % NOTE_STEP
    meta = svgmeta.read(doc) or {}
    live = {n: (v.get('github') or {}) for n, v in svgmeta.boxes(doc).items()}
    r = rect_of(b)
    if not _append_note(b, _line('note', 0, 0, text, meta.get('repo', ''), live)):
        return 'no line of text to put the note under'
    follow_bottom(doc, r, NOTE_STEP)
    return None


def make_room(doc, num, more, log, report):
    """A band of `more` px of free space (band.py) just under box num: below its bottom, above the next box under it in its column and
    inside its own frame, at the first y that cuts no box, label or jump arc. The box can then grow; nothing else changes shape."""
    import band
    b = doc.box(num)
    if b is None:
        return
    x, y, w, h = rect_of(b)
    hi = min([ry for n, (rx, ry, rw, rh) in doc.box_rects().items() if n != num and rx < x + w and rx + rw > x and ry >= y + h] + [1e18])
    own = [f for f in frames_of(doc) if f[0] <= x and x + w <= f[0] + f[2] and f[1] <= y and y + h <= f[1] + f[3]]
    if own:
        hi = min(hi, min(f[1] + f[3] for f in own))
    at = band.free_y(doc, y + h + 0.5, hi)
    if at is None:
        report.append('#%d: needs %dpx more room below it and no band fits under it: move boxes, then refresh again' % (num, more))
        return
    log.append('#%d: a band of %dpx inserted at y %s to make room (everything below moved down)' % (num, more, fmt(at)))
    band.insert(doc, at, more)


def _restate(b, have, want, x):
    """The colours, dash and pill of box b from state `have` to state `want`."""
    f0, s0, p0, w0, d0 = STY[have]
    f1, s1, p1, w1, d1 = STY[want]
    r = b.find(dom.T('rect'))
    if r.get('fill') == f0 and r.get('stroke') == s0:
        r.set('fill', f1)
        r.set('stroke', s1)
        if d1:
            r.set('stroke-dasharray', '6 4')
        elif 'stroke-dasharray' in r.attrib:
            del r.attrib['stroke-dasharray']
    for e in b.iter():                                    # the kind text (which holds the assignee) in the new stroke colour
        st = e.get('style') if isinstance(e.tag, str) else None
        if st and st.startswith('fill:%s' % s0):
            e.set('style', 'fill:%s' % s1 + st[len('fill:%s' % s0):])
    for ln in kids(b, 'line'):
        if ln.get('stroke') == s0 and ln.get('stroke-opacity') == '0.35':
            ln.set('stroke', s1)
    pill = next((q for q in kids(b, 'rect') if q.get('height') == '20' and q.get('rx') == '10' and q.get('fill') == p0), None)
    if pill is not None:
        pill.set('x', fmt(x + 248 - w1))
        pill.set('width', fmt(w1))
        pill.set('fill', p1)
    word = next((t for t in kids(b, 'text', 'pill') if t.text == have and t.get('style') == 'fill:%s' % f0), None)
    if word is not None:
        word.set('x', fmt(x + 248 - w1 / 2))
        word.set('style', 'fill:%s' % f1)
        word.text = want


def _apply(doc, live, repo, log, report, pop, bands=None, only=None):
    stated = blocks_stated(doc)
    marks = (svgmeta.read(doc) or {}).get('label_marks') or []        # per chart: [{"label", "letter", "fill"}] (box_header.set_mark)
    groups = doc.pops() if pop else doc.boxes()
    room = (lambda num, dy, b: True) if pop else (lambda num, dy, b: room_below(doc, num, dy, b))   # a pop-up grows over the picture
    for num in sorted(groups):
        if only is not None and num not in only:
            continue
        l = live.get(num)
        if not l or l.get('missing'):
            continue
        b = groups[num]
        before = ET.tostring(b)
        stroke0 = b.find(dom.T('rect')).get('stroke')      # the border as the box came (a mark border is put back below)
        x, y, w, h = rect_of(b)
        if kids(b, 'rect', 'mark'):                        # a mark-coloured border goes back to the state's own before any restyle
            hv = pill_of(b)
            if hv in STY:
                border(b, STY[hv][1])
        compact = (not pop) and dom.is_collapsed(b)       # the small form has no date line, merge line or notes
        tag = '#%d%s' % (num, ' (pop-up)' if pop else '')
        kind = l['kind']
        want = pill_word(l['state'], kind)
        have = pill_of(b) or '?'
        if any((r.get('fill') or '').startswith('url(#stripes') for r in kids(b, 'rect')):
            if want != 'closed':
                report.append('#%d: closed pull request (stripes) is now %s: restyle by hand' % (num, want))
            continue
        if kind == 'PR' and l['state'] == 'closed':
            report.append('#%d: pull request closed without merging: needs stripes, red cross and a supersedes or work-done-by arrow' % num)
            continue
        if have != want and have in STY and want in STY:
            _restate(b, have, want, x)
            log.append('%s: pill %s -> %s' % (tag, have, want))
        elif have != want:
            report.append('#%d: pill %s, GitHub says %s: not patched' % (num, have, want))
            continue
        # date line (the small form of a collapsed box has none)
        dl = None if compact else next((t for t in kids(b, 'text', 'meta') if (t.text or '').startswith('opened ')), None)
        mm = re.match(r'opened ([\d-]+)( %s )(still open|closed [\d-]+|merged [\d-]+|draft.*)$' % DOT, dl.text or '') if dl is not None else None
        if mm:
            new = ('merged ' + l['mergedAt']) if l['state'] == 'merged' else ('closed ' + l['closedAt']) if l['state'] == 'closed' else 'still open'
            opened = l.get('createdAt') or mm.group(1)              # dates in the reader's zone (refresh_meta.local_day)
            if (mm.group(1), mm.group(3)) != (opened, new):
                dl.text = 'opened ' + opened + mm.group(2) + new
                log.append('%s: date line "opened %s %s" -> "opened %s %s"' % (tag, mm.group(1), mm.group(3), opened, new))
            meta_y = dom.num(dl, 'y')
        else:
            meta_y = None
            if not compact:
                report.append('#%d: no date line found' % num)
        # merge line
        if kind == 'PR' and l['state'] == 'merged' and l.get('mergeSha') and meta_y is not None:
            bx, _, bw, _ = dom.box_rect(b)
            text = merge_text(l['mergeSha'], l['authors'], bx + bw - MONO_PAD - dom.num(dl, 'x'))
            if kids(b, 'text', 'mono'):
                pass          # an existing merge line is kept: the diagram's author list may follow a convention that GitHub data does not carry
            elif not room(num, 14, b):
                report.append('#%d: merge line needs 14px more room below the box: rebuild or move boxes' % num)
            else:
                for t in kids(b, 'text', 'note'):
                    t.set('y', fmt(dom.num(t, 'y') + 14))
                b.insert(list(b).index(dl) + 1, dom.E('text', {'class': 'mono', 'x': dl.get('x'), 'y': meta_y + 14}, text))
                grow(b, 14)
                log.append('%s: merge line added, box 14px taller' % tag)
        # a closing pull request that is a box
        if not compact and kind == 'ISSUE' and l['state'] == 'closed' and 'Closed by' not in dom.visible(b):
            prs = [p for p in l.get('rel', {}).get('closedBy', []) if p in live and p != num]
            # under the last note; a box with no note yet: under its date line or merge line (the lowest line of text)
            if prs:
                el = dom.E('text', {'class': 'note'}, 'Closed by PR ')
                for k, p in enumerate(prs[:2]):
                    if k:
                        box_header.add_text(el, ' and ')
                    el.append(link(repo, p, True, live[p]['title']))
                box_header.add_text(el, '.')
                if not room(num, 14, b):
                    report.append('#%d: closed by PR #%s: note line needs 14px more room below the box' % (num, prs[0]))
                elif not _append_note(b, el):
                    report.append('#%d: closed by PR #%s: no line of text to put the note under' % (num, prs[0]))
                else:
                    log.append('%s: note "Closed by PR #%s." added, box 14px taller' % (tag, prs[0]))
        # the red cross on a closed issue: closed by hand, the work not done (rules.close_verdict decides, refresh_meta.py stores it)
        if kind == 'ISSUE' and l['state'] == 'closed' and l.get('closeVerdict'):
            v, why = l['closeVerdict']
            cross = [ln for ln in kids(b, 'line') if ln.get('stroke') == '#ff2a2a']
            if v == 'done' and cross:
                for ln in cross:
                    b.remove(ln)
                log.append('%s: red cross removed (%s)' % (tag, why))
            elif v == 'hand' and not cross:
                pill = next((q for q in kids(b, 'rect') if q.get('height') == '20' and q.get('rx') == '10' and q.get('fill') == '#4e4b48'), None)
                word = next((t for t in kids(b, 'text', 'pill')), None)
                if pill is not None and word is not None:
                    kx, ky = dom.num(pill, 'x') - 13, dom.num(pill, 'y') + 10
                    at = list(b).index(word) + 1
                    for j, s1 in enumerate((-1, 1)):
                        b.insert(at + j, dom.E('line', {'x1': kx + s1 * 6, 'y1': ky - 6, 'x2': kx - s1 * 6, 'y2': ky + 6, 'stroke': '#ff2a2a',
                                                        'stroke-width': '2.8', 'stroke-linecap': 'round'}))
                    log.append('%s: red cross added (%s)' % (tag, why))
                else:
                    report.append('#%d: closed by hand (%s) but no closed pill found to put the cross beside' % (num, why))
            elif v == 'ask' and not pop:
                report.append('ASK #%d: %s; %s now. Read its last comments, ask the user when they do not say, then: '
                              'rules.py closed IN.svg %d hand|done "reason"' % (num, why, 'red cross' if cross else 'no cross', num))
        # assignee label
        if kind == 'ISSUE':
            names = l.get('assignees') or []
            label = '?' if not names else names[0] + (' +%d' % (len(names) - 1) if len(names) > 1 else '')
            old_label = box_header.who_of(b)                    # the login is a tspan of the kind text (box_header.py)
            if old_label is not None and old_label != label:
                box_header.set_who(b, label)
                log.append('%s: assignee %s -> %s' % (tag, old_label, label))
        # label mark: a GitHub label the chart's metadata lists in "label_marks" (box_header.set_mark); the first listed wins
        if kind == 'ISSUE' and 'labels' in l:
            mk = next((m for m in marks if m.get('label') in l['labels']), None)
            if box_header.set_mark(b, mk):
                log.append('%s: label mark %s' % (tag, ('"%s" (%s)' % (mk['letter'], mk['label'])) if mk else 'removed'))
            if mk and mk.get('border') and want == 'open':              # an open issue with this label: border in the mark's colour
                border(b, mk['fill'])
                if stroke0 != mk['fill']:                               # new, not the same border put back after the restyle step
                    log.append('%s: border %s (%s)' % (tag, mk['fill'], mk['label']))
        # the first line, on EVERY box: a login (or a wider pill) may no longer end before the pill. Only that is fixed: a header on
        # two lines that would fit on one again stays (harmless; the box and its pop-up keep the same form)
        n0, n1 = box_header.refit(b, dry=True)
        if n1 is not None and n1 > n0:
            if compact:                                                 # the keywords sit under the first line: collapse.py places them
                report.append('#%d: its first line needs %d line(s) on a collapsed box: run collapse.py --set %d="<its keywords>" '
                              'again' % (num, n1, num))
            else:                                                       # a full box has room: the second line sits above the title
                box_header.refit(b)
                log.append('%s: first line on %d line(s) (%s)' % (tag, n1, box_header.who_of(b)))
        # title: a full box or a pop-up shows it (a collapsed box shows its keywords); rewrapped as draw.py wraps it (12.5px, 232px)
        if not compact and l.get('title'):
            trial = copy.deepcopy(b)
            dy, msg = retitle(trial, l['title'], repo, live)
            if msg and dy > 0 and not room(num, dy + rect_of(b)[3] - h, b):     # with what this box grew already
                report.append('#%d: new title needs %dpx more room below the box: move boxes, then refresh again' % (num, dy))
            elif msg:
                b[:] = list(trial)
                log.append('%s: %s' % (tag, msg))
        # "Blocked by" notes, on EVERY box at each refresh (a blocker that closes changes the boxes it blocked, which GitHub does not
        # mark as updated): one line per blocker, bold while that block holds, struck once the box or that blocker is closed, or
        # once GitHub and the picture no longer state that block (blocker_holds)
        if not compact:
            holds = lambda bl, n=num: blocker_holds(n, bl, live, stated)
            nb, dyb, what = reblock(b, l['state'] in ('open', 'draft'), holds, repo, live)
            if what:
                more = max(dyb, 0)                                      # fewer lines: the box keeps its height
                if more and not room(num, more + rect_of(b)[3] - h, b):
                    if bands is not None:                               # apply() inserts a band under it, then runs again
                        bands.append((num, more))
                    else:
                        report.append('#%d: its Blocked by lines need %dpx more room below the box: move boxes, then refresh again' % (num, more))
                else:
                    if more:
                        grow(nb, more)
                    b[:] = list(nb)
                    log.append('%s: Blocked by lines: %s%s' % (tag, '; '.join(what), (', box %+dpx' % more) if more else ''))
        # report only: things that need thought
        shown = box_header.kind_of(b)
        if shown and kind == 'ISSUE':
            wantk = 'UMBRELLA' if (l['rel']['children'] or re.search('umbrella', l['title'], re.I)) else 'ISSUE'
            if shown != wantk:
                report.append('#%d: shows %s, the rule says %s: relabel by hand (the tag, the thick border and the inner frame)' % (num, shown, wantk))
        if not compact and want in ('closed', 'merged') and re.search(r'\((?:open|draft)\)', dom.visible(b)):
            report.append('#%d: a note still says "(open)" or "(draft)": edit the note' % num)
        if ET.tostring(b) != before and not pop and rect_of(b)[3] > h:
            follow_bottom(doc, (x, y, w, h), rect_of(b)[3] - h)   # the box grew: the arrows that come in from below follow its bottom
