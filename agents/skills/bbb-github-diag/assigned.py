#!/usr/bin/env python3
"""Assigned items and groups: a red pill on the boxes that chosen people assigned to one user lately, and a purple dotted frame round
the boxes that a comment says must ship together. Deterministic: the facts come from one GitHub read, the places from the push
cascade (push.py), the paths from the router (model.py). No model judgment.

Every project word is a setting of the diagram, not of this module: the pill word, the comment rules that give a place and a group,
and the legend text. They are kept in the metadata block (key "assign", ASSIGN_KEYS), so a later run needs no flags. With no place
rule a pill has no number; with no group rule there are no groups.

Facts (read(), one GraphQL search, the open issues and pull requests assigned to FOR):
- assigned: the item is open, assigned to FOR, and its latest AssignedEvent to FOR was made in the last DAYS days by one of BY
  (with no BY: by anyone but FOR; a self-assignment never counts). Its place is the number that the place rule (a regular expression
  whose first group is the number) finds last in a comment by one of BY, when there is one.
- a group: a comment by one of BY on an assigned item that the group rule matches (a regular expression whose first group holds
  the #numbers of the other items) puts the item and every number it names in one group; groups that share an item are one group
  (union-find). Only the members drawn as boxes count; a group of fewer than two drawn boxes is not drawn (a PROBLEM line says so).
  A group is history: an open assigned item is the trigger that finds it, not the condition that keeps it. apply() joins the new
  groups with those of the metadata block (union-find again), so the frame stays when its items are closed and their pull request
  merged. Only collapse.py --remove takes a member out of a kept group.
The facts are kept in the metadata block too (keys "assigned", "groups"), so `assigned.py IN OUT` without --for finds them.

The pill (pills()): an assigned box whose pill says `open` gets the red pill of the `new` ribbon (draw.new_pill) with the pill word
and its place ("WORD N"; "WORD" with none) and the box attribute data-assigned="N" (0: no place). The page search reads a box's text,
so the pill word finds them. clear() puts the `open` pill back first, so the state refresh (svg_state.py) always reads a state word.

The place of a group (place()), "a ball inserted between other balls":
1. the anchor is the member with the most arrows to boxes outside the group (then the lowest place, then the lowest number); it does
   not move. The others go in a row to its right, in order of number, their tops level with the anchor's, INNER px apart
   (inner_gap: room for the label of an arrow between two members, its width plus route.LABEL_SHAFT each side; at least push.GAP).
2. before a member moves into its slot, the slot is cleared. The group rectangle (PAD px round the members and the slot, TOP px
   above them for the `new` ribbon) must lie EDGE_PAD px inside the frame that holds the anchor: that frame grows on each side where
   it does not (frames.grow: what lies beyond moves; with no frame the page grows). Then the group rectangle plus CLEAR px must hold
   no other box or frame of that container: each block in the way is pushed by push.push_box (the cascade: what lies beyond moves
   too, the container grows), the first one first (by x, then y), by the smallest push that takes it out: right (only a block
   that starts right of the anchor), down, or up (only when it stays below the top of the content, where the page header is);
   until none is in the way (at most MAX_PUSHES). A push of 20px up is chosen over one of 200px right: the least displacement.
3. the member moves (move.move: its arrows and every arrow a push cut are routed again; a box moved into a frame belongs to it).
A member already in its slot with nothing in the way does not move: a second run changes nothing.

The frame (draw_groups()): one `<g class="group" data-members="A,B" data-place="N">` per group in the layer `<g id="groups">`,
right after the frames layer and before the arrows (an arrow that crosses it is painted over it). It is NOT a frame of the router
(doc.frames() does not list it): arrows may cross it. Its `<title>` (the group text and the members: the hover text) and its rect
(rx RX, purple dots, a faint purple fill). No text is drawn in it: an arrow may run through any band of it. The legend gets rows for
the pill and the frame (legend(): under the `new` corner row; the rows below move down). check_diag.py FAILs a group frame that
misses a member or holds another box.

usage: assigned.py IN.svg OUT.svg [--for LOGIN] [--by A,B] [--days N] [--word W] [--place RE] [--place-text T] [--group RE]
                   [--group-text T] [--data FILE] [--repo OWNER/NAME]
       --for, --by, --days: who and when (module docstring); a new --for replaces every setting not given again
       --word: the pill word (default WORD); --place-text: the legend's sentence on the number; --group-text: the legend and hover
       text of a group frame; --place and --group: the comment rules (Python regular expressions, first group as above)
       --data: the facts from a JSON file ({"assigned": {"N": place or null}, "groups": [[A, B]]}) instead of GitHub
"""
import datetime, json, os, re, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import box_header, dom, draw, frames, push, route, svgmeta, svg_state

DAYS = 7                    # the default window of an assignment
WORD = 'ASSIGNED'           # the default pill word
PLACE_TEXT = 'N is the number their comment gives'          # the default legend sentence on the number
GROUP_TEXT = 'items to ship together'                       # the default legend and hover text of a group frame
ASSIGN_KEYS = ('for', 'by', 'days', 'word', 'place', 'place_text', 'group', 'group_text')   # the settings (metadata key "assign")
PILL = '#ff2a2a'            # the red of draw.new_pill
PURPLE = '#7b2cbf'          # the stroke of a group frame
PAD = 14.0                  # px from a member to its group frame (sides and bottom)
TOP = 26.0                  # px above the members: the `new` ribbon reaches 21px above a box (draw.new_pill), so it stays inside
RX = 14                     # corner radius of a group frame (a dotted frame has 18, a box 10)
CLEAR = push.GAP            # px kept between a group frame and any other box or frame
EDGE_PAD = 16.0             # px kept between a group frame and the border of the frame that holds it
TITLE_BAND = 34.0           # px under the top border of a frame that its title takes (text.ftl at y + 24)
LEG_ROW = 20.0              # px between two text rows of the legend (draw.legend)
LEG_AFTER = 'corner: added' # the legend rows go under the row that holds this text (the `new` corner)
MAX_PUSHES = 40             # pushes for one slot; more is a PROBLEM (the cascade did not converge)


def settings_of(given, old=None):
    """The settings: `given` (flags, None for a flag not given) over `old` (the metadata block). A new `for` starts from nothing.
    A rule that does not compile, or has no first group, stops the run."""
    st = {} if given.get('for') else dict(old or {})
    st.update({k: v for k, v in given.items() if v is not None and k in ASSIGN_KEYS})
    for k in ('place', 'group'):
        if st.get(k) and re.compile(st[k]).groups < 1:
            raise ValueError('the %s rule %r has no group (the first group is the number or the list of numbers)' % (k, st[k]))
    return {k: st[k] for k in ASSIGN_KEYS if k in st}


# ------------------------------------------------------------------ facts
def read(owner, name, st, now=None):
    """The facts from GitHub for the settings `st` (module docstring). Returns {'assigned': {num: place or None}, 'groups':
    [[nums]], 'read': iso time}."""
    import refresh_meta
    part = '''number state timelineItems(itemTypes: [ASSIGNED_EVENT], last: 30) { nodes { ... on AssignedEvent {
          createdAt actor { login } assignee { ... on User { login } } } } }
        comments(last: 50) { nodes { author { login } createdAt body } }'''
    q = 'query($q: String!) { search(query: $q, type: ISSUE, first: 100) { nodes { ... on Issue { %s } ... on PullRequest { %s } } } }' \
        % (part, part)
    data = refresh_meta.gql(q, 'assigned: open items assigned to %s' % st['for'], 0,
                            {'q': 'repo:%s/%s is:open assignee:%s' % (owner, name, st['for'])})
    return facts(data['search']['nodes'], st, now)


def facts(nodes, st, now=None):
    """The facts from the search nodes (read()); separate so the selftest can feed it."""
    login, by, days = st['for'], set(st.get('by') or ()), st.get('days') or DAYS
    place_re = re.compile(st['place']) if st.get('place') else None
    group_re = re.compile(st['group']) if st.get('group') else None
    now = now or datetime.datetime.now(datetime.timezone.utc)
    since = now - datetime.timedelta(days=days)
    ok = (lambda a: a in by) if by else (lambda a: bool(a) and a != login)
    assigned, links = {}, []
    for it in nodes:
        if not it or it.get('state') != 'OPEN':
            continue
        ev = [e for e in it['timelineItems']['nodes'] if e and (e.get('assignee') or {}).get('login') == login]
        if not ev:
            continue
        last = max(ev, key=lambda e: e['createdAt'])
        at = datetime.datetime.fromisoformat(last['createdAt'].replace('Z', '+00:00'))
        if not ok((last.get('actor') or {}).get('login')) or at < since:
            continue
        place = None
        for c in sorted(it['comments']['nodes'], key=lambda c: c['createdAt']):
            if not ok((c.get('author') or {}).get('login')):
                continue
            body = c['body'] or ''
            m = [g.group(1) for g in place_re.finditer(body)] if place_re else []
            if m and m[-1].isdigit():
                place = int(m[-1])
            for g in group_re.finditer(body) if group_re else ():
                links.append([it['number']] + [int(x) for x in re.findall(r'#(\d+)', g.group(1))])
        assigned[it['number']] = place
    return {'assigned': assigned, 'groups': union(links), 'read': now.strftime('%Y-%m-%dT%H:%M:%SZ')}


def union(links):
    """Lists of numbers that share a number joined (union-find); each group sorted, the groups sorted."""
    parent = {}

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for ln in links:
        for b in ln[1:]:
            parent[find(b)] = find(ln[0])
        find(ln[0])
    out = {}
    for a in parent:
        out.setdefault(find(a), []).append(a)
    return sorted(sorted(g) for g in out.values() if len(g) > 1)


# ------------------------------------------------------------------ the pill
_bold = draw.load('bold', 46)


def pill_width(word):
    """The pill width of a word: bold 10.5px, letter-spacing .6px (the .pill class), plus the padding the `open` pill has."""
    w = lambda s: _bold.getlength(s) * 10.5 / 46 + .6 * len(s)
    return round(w(word) + draw.STY['open']['pw'] - w('open'), 1)


def _pill_of(b):
    rect = next((r for r in b if dom.tag(r) == 'rect' and r.get('height') == '20' and r.get('rx') == '10'), None)
    word = next((t for t in b if dom.tag(t) == 'text' and t.get('class') == 'pill'), None)
    return rect, word


def _set_pill(b, word, fill, text_fill, pw):
    rect, t = _pill_of(b)
    if rect is None or t is None:
        return False
    x = dom.num(b.find(dom.T('rect')), 'x')                  # the box's own rect comes first in a box and in its pop-up
    rect.set('x', dom.fmt(x + 248 - pw))
    rect.set('width', dom.fmt(pw))
    rect.set('fill', fill)
    t.set('x', dom.fmt(x + 248 - pw / 2))
    t.set('style', 'fill:%s' % text_fill)
    t.text = word
    box_header.refit(b)
    return True


def _targets(doc, n):
    return [el for el in (doc.box(n), doc.pop(n)) if el is not None]


def clear(doc):
    """Undo pills() and draw_groups(): the `open` pill back on every assigned box, the group layer out. Returns the numbers cleared."""
    st = draw.STY['open']
    done = []
    for n, b in sorted(doc.boxes().items()):
        if b.get('data-assigned') is None:
            continue
        for el in _targets(doc, n):
            _set_pill(el, st['word'], st['pill'], st['fill'], st['pw'])
            el.attrib.pop('data-assigned', None)
        done.append(n)
    g = groups_layer(doc)
    if g is not None:
        doc.root.remove(g)
    legend(doc, [])
    return done


def pills(doc, assigned, word=WORD):
    """The pill on every assigned box whose pill says `open` (module docstring). Returns (pilled, not open)."""
    pilled, other = [], []
    for n, place in sorted(assigned.items()):
        b = doc.box(n)
        if b is None:
            continue
        if svg_state.pill_of(b) != 'open':
            other.append(n)
            continue
        text = word if place is None else '%s %d' % (word, place)
        for el in _targets(doc, n):
            _set_pill(el, text, PILL, '#ffffff', pill_width(text))
        b.set('data-assigned', str(place or 0))
        pilled.append(n)
    return pilled, other


# ------------------------------------------------------------------ the place of a group
def groups_layer(doc):
    return doc.root.find(dom.T('g') + "[@id='groups']")


def _outside(doc, n, members):
    return sum(1 for k in (dom.key(p) for p in doc.arrows()) if k and n in k[:2] and not set(k[:2]) <= set(members))


def inner_gap(doc, members):
    """px between two members in their row: room for the widest label of an arrow between members (module docstring)."""
    words = [k[2] for k in (dom.key(p) for p in doc.arrows()) if k and k[0] in members and k[1] in members]
    return max([push.GAP] + [draw.label_width(w) + 2 * route.LABEL_SHAFT + 8 for w in words])   # 8: 4px of air each side


def anchor_of(doc, members, assigned):
    return min(members, key=lambda n: (-_outside(doc, n, members), assigned.get(n) or 999, n))


def group_rect(rects):
    """The rectangle of a group frame round the member rectangles."""
    x0 = min(r[0] for r in rects) - PAD
    y0 = min(r[1] for r in rects) - TOP
    x1 = max(r[0] + r[2] for r in rects) + PAD
    y1 = max(r[1] + r[3] for r in rects) + PAD
    return (x0, y0, x1 - x0, y1 - y0)


def _hit(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _grow(r, d):
    return (r[0] - d, r[1] - d, r[2] + 2 * d, r[3] + 2 * d)


def _container(doc, n):
    """Index (in doc.frames()) of the smallest frame that holds box n, or None."""
    return push._innermost([dom.frame_rect(f) for f in doc.frames()], doc.box_rects()[n])


def _in_the_way(doc, anchor, members, want):
    """The first block (('b', n) or ('f', k)) of the anchor's container in the cleared area of `want`, with its rectangle; None."""
    rects = [dom.frame_rect(f) for f in doc.frames()]
    home = _container(doc, anchor)
    area = _grow(want, CLEAR)
    hits = [(('b', n), r) for n, r in doc.box_rects().items()
            if n not in members and _hit(r, area) and push._innermost(rects, r) == home]
    hits += [(('f', k), r) for k, r in enumerate(rects) if k != home and _hit(r, area) and push._innermost(rects, r, skip=k) == home]
    return min(hits, key=lambda h: (h[1][0], h[1][1], str(h[0]))) if hits else None


def _push_need(r, want, anchor_r, top_edge):
    """(side, px): the smallest push that takes the block r out of the cleared area of `want`. Right only for a block that starts
    right of the anchor, never left (the anchor and the row are there); up only when the block stays below top_edge (the top of the
    content: the page header is above it); ties in the order right, bottom, top."""
    area = _grow(want, CLEAR)
    need = [('bottom', area[1] + area[3] - r[1])]
    if r[1] - (r[1] + r[3] - area[1]) >= top_edge:
        need.append(('top', r[1] + r[3] - area[1]))
    if r[0] >= anchor_r[0] + anchor_r[2]:
        need.insert(0, ('right', area[0] + area[2] - r[0]))
    return min(need, key=lambda s: s[1])


def top_edge(doc):
    """The top of the content: the highest box or frame."""
    return min([r[1] for r in doc.box_rects().values()] + [dom.frame_rect(f)[1] for f in doc.frames()])


def content_bottom(doc):
    """The lowest y of the boxes, frames and arrows."""
    ys = [r[1] + r[3] for r in doc.box_rects().values()] + [r[1] + r[3] for r in (dom.frame_rect(f) for f in doc.frames())]
    ys += [y for p in doc.arrows() for _, y in dom.points(p)]
    return max(ys) if ys else 0.0


def _fit_container(doc, anchor, want_of, log):
    """Grow the frame that holds the anchor where the group rectangle (want_of(): read again after each growth, which may move the
    whole picture) lies less than EDGE_PAD inside it (the top: less than TITLE_BAND). Returns the arrows the growths cut."""
    home = _container(doc, anchor)
    if home is None:
        w = want_of()
        frames.set_canvas_width(doc, max(doc.size()[0], w[0] + w[2] + frames.CANVAS_BOTTOM))
        frames.set_canvas_height(doc, max(doc.size()[1], w[1] + w[3] + frames.CANVAS_BOTTOM))
        return []
    name = dom.frame_name(doc.frames()[home])
    cut = []
    for side in ('right', 'bottom', 'left', 'top'):
        c = dom.frame_rect(doc.frames()[_container(doc, anchor)])
        w = want_of()
        d = {'right': w[0] + w[2] + EDGE_PAD - (c[0] + c[2]), 'bottom': w[1] + w[3] + EDGE_PAD - (c[1] + c[3]),
             'left': c[0] + EDGE_PAD - w[0], 'top': c[1] + TITLE_BAND - w[1]}[side]
        if d > .5:
            g = frames.grow(doc, c, round(d + .49), side=side)
            cut += list(g.cut)
            log.append('frame "%s" grown %dpx on the %s for a group' % (name, round(d + .49), side))
    return cut


def place(doc, members, assigned, log, problems):
    """Put the members of one group side by side next to the anchor (module docstring). Changes doc; returns the members moved."""
    import model, move
    members = sorted(members)
    anchor = anchor_of(doc, members, assigned)
    gap = inner_gap(doc, members)
    name = '+'.join('#%d' % n for n in members)
    row, moved = [anchor], []
    top0 = top_edge(doc)

    def want_now():
        rects = doc.box_rects()
        ar = rects[anchor]
        sx = max(rects[k][0] + rects[k][2] for k in row) + gap
        return ar, (sx, ar[1]), group_rect([rects[k] for k in row] + [(sx, ar[1], rects[m][2], rects[m][3])])
    for m in [n for n in members if n != anchor]:
        before = doc.copy()                                  # model.settle: what the pushes and the move left invalid, judged from here
        cut = {model.arrow_at(p) for p in _fit_container(doc, anchor, lambda: want_now()[2], log)}
        n_log = len(log)
        for _ in range(MAX_PUSHES):
            ar, _, want = want_now()
            block = _in_the_way(doc, anchor, set(members), want)
            if block is None:
                break
            side, d = _push_need(block[1], want, ar, top0)
            key = block[0] if block[0][0] == 'f' else block[0][1]
            what = '#%d' % key if block[0][0] == 'b' else 'frame "%s"' % frames.name_of(doc, block[1])
            pushed = push.push_box(doc, key, side, round(d + .49))
            cut |= set(pushed.cut)
            log.append('PUSH %s %s %dpx for the group %s' % (what, side, round(d + .49), name))
        else:
            problems.append('group %s: the slot of #%d was not cleared in %d pushes' % (name, m, MAX_PUSHES))
        rects = doc.box_rects()
        _, (sx, sy), _ = want_now()
        cut.discard(None)
        if abs(rects[m][0] - sx) > .5 or abs(rects[m][1] - sy) > .5 or cut:
            routed, failed, where = move.move(doc, {m: (sx, sy)}, extra=[tuple(c)[:2] for c in cut])
            problems += ['#%d > #%d: %s' % (a, b, why) for a, b, why in failed] + where
            if abs(rects[m][0] - sx) > .5 or abs(rects[m][1] - sy) > .5:
                log.append('moved #%d next to #%d (group %s)' % (m, row[-1], name))
                moved.append(m)
        if len(log) > n_log:                                 # a push or a growth: an arrow a box now lies on is routed again
            _, more = model.settle(before, doc)
            problems += more
        row.append(m)
    return moved


# ------------------------------------------------------------------ the frame
def draw_groups(doc, groups, assigned, text=GROUP_TEXT):
    """The group layer from the members as they are now (module docstring). Returns the groups drawn."""
    g = groups_layer(doc)
    if g is not None:
        doc.root.remove(g)
    drawn = []
    layer = dom.E('g', {'id': 'groups'}, text='\n')
    rects = doc.box_rects()
    for members in groups:
        here = [n for n in members if n in rects]
        if len(here) < 2:
            continue
        x, y, w, h = group_rect([rects[n] for n in here])
        places = sorted(assigned[n] for n in here if assigned.get(n))
        tip = '%s: %s%s' % (text, ', '.join('#%d' % n for n in here), ' (place %d)' % places[0] if places else '')
        layer.append(dom.group({'class': 'group', 'data-members': ','.join(str(n) for n in here),
                                'data-place': str(places[0]) if places else None}, [
            dom.E('title', {}, tip),
            dom.E('rect', {'x': x, 'y': y, 'width': w, 'height': h, 'rx': str(RX), 'fill': PURPLE, 'fill-opacity': '0.05',
                           'stroke': PURPLE, 'stroke-width': '2.2', 'stroke-dasharray': '2 5', 'stroke-linecap': 'round'})]))
        drawn.append(here)
    doc.root.insert(list(doc.root).index(doc.frames_g) + 1, layer)
    return drawn


def _y(e):
    return dom.num(e, 'y1') if dom.tag(e) == 'line' else dom.num(e, 'y')


def legend(doc, rows):
    """The legend rows of this module (data-legend="assigned"): the old ones out, `rows` ([[(text, style or None)]]) in under the
    LEG_AFTER row; the rows below and the legend's bottom move by as much. No legend, or no LEG_AFTER row: nothing."""
    g = doc.legend_g
    if g is None:
        return
    frame = next((e for e in g if dom.tag(e) == 'rect' and e.get('rx') == '14'), None)
    old = [e for e in g if e.get('data-legend') == 'assigned']
    if old:
        y0 = min(_y(e) for e in old)
        for e in old:
            g.remove(e)
        for e in g:
            if e is not frame and _y(e) > y0:
                dom.shift(e, 0, -LEG_ROW * len(old))
        if frame is not None:
            frame.set('height', dom.fmt(dom.num(frame, 'height') - LEG_ROW * len(old)))
    after = next((e for e in g if dom.tag(e) == 'text' and LEG_AFTER in ''.join(e.itertext())), None)
    if not rows or after is None:
        return
    y0, at = _y(after), list(g).index(after)
    for e in g:
        if e is not frame and _y(e) > y0:
            dom.shift(e, 0, LEG_ROW * len(rows))
    for i, parts in enumerate(rows):
        el = dom.E('text', {'class': 'lg', 'x': after.get('x'), 'y': y0 + LEG_ROW * (i + 1), 'data-legend': 'assigned'})
        for t, st in parts:
            if st:
                el.append(dom.E('tspan', {'style': st}, t, tail=None))
            else:
                box_header.add_text(el, t)
        g.insert(at + 1 + i, el)
    if frame is not None:
        frame.set('height', dom.fmt(dom.num(frame, 'height') + LEG_ROW * len(rows)))


def legend_rows(st, data, has_groups):
    """The legend rows for the pills and the group frames in use, in the words of the settings."""
    rows = []
    if st.get('for') and data.get('assigned'):
        by = ' or '.join(st.get('by') or []) or 'anyone else'
        since = data.get('read', '')[:10]
        word = st.get('word') or WORD
        rows.append([('Red ', None), (word + (' N' if st.get('place') else ''), 'font-weight:700;fill:%s' % PILL),
                     (' pill: assigned to %s by %s' % (st['for'], by), None)])
        rows.append([('in the %d days to %s%s.' % (st.get('days') or DAYS, since,
                                                   '; ' + (st.get('place_text') or PLACE_TEXT) if st.get('place') else ''), None)])
    if has_groups:
        rows.append([('Purple dotted frame', 'font-weight:700;fill:%s' % PURPLE),
                     (': %s.' % (st.get('group_text') or GROUP_TEXT), None)])
    return rows


def group_frames(doc):
    """[(members, rect)] of the group frames as drawn."""
    g = groups_layer(doc)
    if g is None:
        return []
    return [([int(x) for x in el.get('data-members', '').split(',') if x], dom.rect_of(el.find(dom.T('rect'))))
            for el in g if dom.tag(el) == 'g' and el.get('class') == 'group']


# ------------------------------------------------------------------ the step
def apply(doc, data, log, problems, st=None):
    """Pills, places, frames and legend rows from the facts `data` ({'assigned': {num: place}, 'groups': [[nums]]}) and the
    settings `st` (ASSIGN_KEYS). Changes doc; clear() first."""
    st = st or {}
    word = st.get('word') or WORD
    assigned = {int(k): v for k, v in data.get('assigned', {}).items()}
    kept = (svgmeta.read(doc) or {}).get('groups') or []            # the groups of earlier runs stay (module docstring: history)
    groups = union([[int(n) for n in g] for g in kept] + [[int(n) for n in g] for g in data.get('groups', [])])
    data['groups'] = groups                                         # save() writes the joined list
    pilled, other = pills(doc, assigned, word)
    log += ['%s pill on #%d%s' % (word, n, '' if assigned[n] is None else ' (place %d)' % assigned[n]) for n in pilled]
    problems += ['#%d is assigned but its pill is not `open`: no %s pill' % (n, word) for n in other]
    problems += ['#%d is assigned but not drawn (add it with --add)' % n for n in sorted(n for n in assigned if doc.box(n) is None)]
    boxes = set(doc.boxes())
    bottom0 = content_bottom(doc)
    order = sorted(groups, key=lambda g: (min([assigned.get(n) or 999 for n in g]), g))
    for g in order:
        here = [n for n in g if n in boxes]
        if len(here) < 2:
            problems.append('group %s: %s drawn; no group frame' % ('+'.join('#%d' % n for n in g),
                                                                   'only #%d' % here[0] if here else 'none'))
            continue
        place(doc, here, assigned, log, problems)
    freed = bottom0 - content_bottom(doc)
    if freed > 1:                                            # a member left the bottom row: the page loses the band it freed
        w, h = doc.size()
        doc.set_size(None, h - int(freed))
        log.append('page %dpx shorter (a member left the bottom)' % int(freed))
    drawn_g = draw_groups(doc, order, assigned, st.get('group_text') or GROUP_TEXT)
    log += ['group frame round %s' % '+'.join('#%d' % n for n in g) for g in drawn_g]
    legend(doc, legend_rows(st, data, bool(drawn_g)) if pilled or drawn_g else [])
    return drawn_g


def check(doc):
    """FAIL lines: a group frame that misses a member or holds another box (check_diag.py)."""
    out = []
    rects = doc.box_rects()
    for members, r in group_frames(doc):
        for n in members:
            b = rects.get(n)
            if b is None:
                out.append('group frame %s: #%d is not drawn' % (members, n))
            elif not (r[0] <= b[0] and b[0] + b[2] <= r[0] + r[2] and r[1] <= b[1] and b[1] + b[3] <= r[1] + r[3]):
                out.append('group frame %s does not hold #%d: assigned.py IN OUT draws it again' % (members, n))
        for n, b in rects.items():
            if n not in members and _hit(b, r):
                out.append('group frame %s holds #%d, which is not a member' % (members, n))
    return out


def save(doc, st, data):
    """The settings and the facts into the metadata block."""
    meta = svgmeta.read(doc)
    if meta is None:
        return
    if st:
        meta['assign'] = st
    meta['assigned'] = {str(k): v for k, v in data.get('assigned', {}).items()}
    meta['groups'] = data.get('groups', [])
    svgmeta.write(doc, meta)


def main():
    import argparse, check_diag, hops
    ap = argparse.ArgumentParser()
    ap.add_argument('old')
    ap.add_argument('new')
    ap.add_argument('--for', dest='login')
    ap.add_argument('--by')
    ap.add_argument('--days', type=int)
    ap.add_argument('--word')
    ap.add_argument('--place')
    ap.add_argument('--place-text')
    ap.add_argument('--group')
    ap.add_argument('--group-text')
    ap.add_argument('--data')
    ap.add_argument('--repo')
    o = ap.parse_args()
    if os.path.exists(o.new):
        sys.exit('%s exists: a revision is never overwritten' % o.new)
    doc = dom.load(o.old)
    meta = svgmeta.read(doc) or {}
    try:
        st = settings_of({'for': o.login, 'by': [x for x in o.by.split(',') if x] if o.by is not None else None, 'days': o.days,
                          'word': o.word, 'place': o.place, 'place_text': o.place_text, 'group': o.group,
                          'group_text': o.group_text}, meta.get('assign'))
    except (ValueError, re.error) as e:
        sys.exit(str(e))
    if o.data:
        data = json.load(open(o.data))
    elif st.get('for'):
        repo = o.repo or meta.get('repo')
        if not repo:
            sys.exit('no repository: give --repo OWNER/NAME')
        owner, name = repo.split('/')
        data = read(owner, name, st)
    else:
        data = {'assigned': meta.get('assigned') or {}, 'groups': meta.get('groups') or []}
    clear(doc)
    log, problems = [], []
    apply(doc, data, log, problems, st)
    hops.add_hops(doc)
    save(doc, st, data)
    doc.write(o.new)
    chk, _, _ = check_diag.check(doc)
    print('\n'.join(log))
    if problems:
        print('-- PROBLEM (%d)' % len(problems))
        print('\n'.join('  ' + x for x in problems))
    print('\n'.join(ln for ln in chk if ln.startswith(('FAIL', 'WARNS'))))


if __name__ == '__main__':
    main()
