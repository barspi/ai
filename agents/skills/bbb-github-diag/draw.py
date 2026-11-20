#!/usr/bin/env python3
"""Drawing pieces shared by build.py, add_nodes.py and relayout.py: the box, the arrow vocabulary, the legend, the page frame.

Nothing here decides a position. A caller gives a box its x, y and gets an element (dom.py) and a size back; an arrow gets its points
from route.py. Every piece is built as elements, never as markup text.

Text rules kept in one place:
- Titles and notes wrap by the measured width of the real font (fonts.py), never by a character count. The box is always 260 wide;
  only its height changes with the number of lines.
- A reference to another item is written `#N` (any number of digits) in a title or note; `PR #N` marks a pull request. It becomes a
  link to https://github.com/OWNER/REPO/issues/N or /pull/N, underlined, with the item's title as a tooltip. `**text**` is bold.
"""
import os, re, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fonts import load
import box_header, dom, svgmeta

PAGE, INK, INK2 = '#ebe5d7', '#1c2430', '#3b4350'   # the page is a step darker than a frame's inside (FRAME_FILL_OPACITY)
FRAME_FILL_OPACITY = '0.5'                          # white over the page: a frame reads as a lighter panel among many arrows
BOX_W, INNER = 260, 232

# state -> colours. `kind` is the tag; flags: dashed (draft), stripes + cross (pull request closed unmerged), cross (issue closed by hand)
STY = {
    'open':       dict(fill='#f8e8e4', stroke='#8a3030', pill='#9f2d2d', pw=47.6, word='open',    kind='ISSUE'),
    'closed':     dict(fill='#eceae6', stroke='#6e6a64', pill='#4e4b48', pw=62.4, word='closed',  kind='ISSUE'),
    'handclosed': dict(fill='#eceae6', stroke='#6e6a64', pill='#4e4b48', pw=62.4, word='closed',  kind='ISSUE', cross=True),
    'merged':     dict(fill='#e7f0fb', stroke='#1d4e89', pill='#163e73', pw=62.4, word='merged',  kind='PR'),
    'waiting':    dict(fill='#ffeb85', stroke='#8f6400', pill='#9a6700', pw=69.8, word='waiting', kind='PR'),
    'draft':      dict(fill='#fff6c9', stroke='#8f6400', pill='#9a6700', pw=55.0, word='draft',   kind='PR', dashed=True),
    'prclosed':   dict(fill='#eceae6', stroke='#6e6a64', pill='#4e4b48', pw=62.4, word='closed',  kind='PR', stripes=True, cross=True),
}

# arrow word -> colour, dashed, marker, forward (points from the earlier item to the later one), what it means (legend)
EDGE = {
    'child':        ('#1c2430', False, 'h-child',   True,  'B is a formal child of umbrella A'),
    'follow-up':    ('#8a4b12', False, 'h-led',     True,  'B was filed for what A left out'),
    'led to':       ('#8a4b12', False, 'h-led',     True,  'work on A produced B'),
    'spawned':      ('#8a4b12', False, 'h-led',     True,  'A caused B to be filed as a new work stream'),
    'revised by':   ('#8a4b12', False, 'h-led',     True,  'B is a later pull request that changes what A delivered'),
    'closed by':    ('#1d4e89', False, 'h-closed',  True,  'B is the pull request that closed issue A'),
    'work done by': ('#1d4e89', True,  'h-work',    True,  'B worked on A without closing it'),
    'evidence, does not close': ('#9a6700', True, 'h-evid', True, 'B is evidence for A; A stays open'),
    'supersedes':   ('#b02a2a', False, 'h-cross',   False, 'pull request A replaced B (B closed unmerged)'),
    'duplicate of': ('#b02a2a', False, 'h-dup',     False, 'issue A was closed as a duplicate of B'),
    'blocked by':   ('#8a3030', False, 'h-blocked', False, 'A cannot finish until B is done'),
    'depends on':   ('#6e6a64', True,  'h-ref',     False, 'A needs the result of B, which does not block it'),
    'references':   ('#6e6a64', True,  'h-ref',     False, 'A points to B as relevant prior work'),
    'mentioned':    ('#6e6a64', True,  'h-ref',     False, 'A names B in passing'),
    'related':      ('#6e6a64', True,  'h-ref',     False, 'related work, neither is the parent'),
}

# How much an arrow matters to the reader, 3 (very) to 1 (low). It decides which arrows shape the layout (how hard each pulls two frames
# together) and which are routed first, so the important ones get the short, simple paths and a low one is the one left out when space
# runs out. Its direction (forward or not, the 4th field of EDGE) is a separate fact: it sets the columns.
IMPORTANCE = {'child': 3, 'closed by': 3, 'blocked by': 3, 'depends on': 3,
              'follow-up': 2, 'led to': 2, 'spawned': 2, 'revised by': 2, 'work done by': 2, 'evidence, does not close': 2,
              'supersedes': 2, 'duplicate of': 2, 'references': 2,
              'related': 1, 'mentioned': 1}
LOW_NOTE = {'related': 'Related:', 'mentioned': 'Mentions'}   # an IMPORTANCE 1 arrow not drawn: the tail box's note "<word> #N."
PULL = {3: 1.0, 2: 0.6, 1: 0.2}                     # tier -> how hard the arrow pulls its two frames together


def pull(kind):
    return PULL[IMPORTANCE.get(kind, 2)]
# A `blocked by` arrow whose blocker is closed or merged: the block is over. Grey path, grey arrowhead, grey label struck through
# (svg_state.grey_resolved sets and clears it; data-resolved="1" marks it). The grey is the closed box's border grey.
RESOLVED = ('#9a968f', 'h-resolved')
MARKERS = (('h-child', '#1c2430'), ('h-closed', '#1d4e89'), ('h-work', '#1d4e89'), ('h-led', '#8a4b12'), ('h-blocked', '#8a3030'),
           ('h-ref', '#6e6a64'), ('h-evid', '#9a6700'), ('h-dup', '#b02a2a'), RESOLVED[::-1])


def base_marker(mk):
    """The arrowhead an arrow word owns (EDGE): the grey head of a resolved block is still the `blocked by` head."""
    return EDGE['blocked by'][2] if mk == RESOLVED[1] else mk


def marker_def(mk, col):
    """One filled triangle arrowhead, as every arrow word but `supersedes` has: a <marker> element."""
    return dom.E('marker', {'id': mk, 'viewBox': '0 0 12 12', 'refX': '11', 'refY': '6', 'markerWidth': '11', 'markerHeight': '11',
                            'markerUnits': 'userSpaceOnUse', 'orient': 'auto'},
                 children=[dom.E('path', {'d': 'M0,0 L12,6 L0,12 z', 'fill': col}, tail=None)])


def fmt(v):
    return ('%.1f' % v).rstrip('0').rstrip('.')


_bold = load('bold', 46)


def label_width(word):
    """Width of the opaque label that sits on an arrow: the bold 11.5px word plus 18.4px of padding."""
    return round(_bold.getlength(word) / 4 + 18.4, 1)


MARK_STYLE = {'**': 'font-weight:700', '~~': 'text-decoration:line-through'}


def marked(text):
    """The runs of a line with markers: [(part, mark)], mark '**' (bold), '~~' (struck through: a claim that no longer holds) or ''."""
    out, mark = [], ''
    for i, p in enumerate(re.split(r'(\*\*|~~)', text)):
        if i % 2:
            mark = '' if mark == p else p
        elif p:
            out.append((p, mark))
    return out


def wrap_px(text, style, size, maxw=INNER):
    """Greedy word wrap by the measured width of the real font. **bold** words are measured in the bold face, and every wrapped line
    that holds bold (or ~~struck~~) words gets its own pair of markers, so a marked sentence wraps like any other."""
    f = load(style, int(size * 4))
    fb = load({'italic': 'bolditalic', 'regular': 'bold'}.get(style, style), int(size * 4))
    words = [(w, mk) for part, mk in marked(text) for w in part.split()]

    def width(ws):
        return sum((fb if b == '**' else f).getlength(w) for w, b in ws) / 4 + f.getlength(' ') / 4 * max(len(ws) - 1, 0)

    def render(ws):                               # runs of plain and marked words; each marked run gets its markers
        runs = []
        for w, b in ws:
            if runs and runs[-1][1] == b:
                runs[-1][0].append(w)
            else:
                runs.append(([w], b))
        return ' '.join(('%s%s%s' % (b, ' '.join(r), b)) for r, b in runs)

    lines, cur = [], []
    for wb in words:
        if cur and width(cur + [wb]) > maxw:
            lines.append(cur)
            cur = [wb]
        else:
            cur.append(wb)
    return [render(ws) for ws in lines + ([cur] if cur else [])]


def link_el(repo, num, pr, tip=None):
    """The `<a>` of an item number: a link to its issue or pull request, its title as a tooltip, the number underlined."""
    u = 'https://github.com/%s/%s/%s' % (repo, 'pull' if pr else 'issues', num)
    a = dom.E('a', {'href': u, dom.HREF: u, 'target': '_blank'}, tail=None)
    if tip is not None:
        a.append(dom.E('title', {}, tip, tail=None))
    a.append(dom.E('tspan', {'style': 'text-decoration:underline'}, '#%s' % num, tail=None))
    return a


def rich_into(el, t, link):
    """Append one title or note line to the text element el: every #N a link (link(num, pr) -> `<a>`; a `PR #N` links a pull
    request), **bold** and ~~struck~~ runs as styled tspans."""
    if '**' in t or '~~' in t:
        for p, mk in marked(t):
            if mk:
                ts = dom.E('tspan', {'style': MARK_STYLE[mk]}, tail=None)
                rich_into(ts, p, link)
                el.append(ts)
            else:
                rich_into(el, p, link)
        return
    pos = 0
    for m in re.finditer(r'#(\d+)', t):
        pr = True if t[:m.start()].endswith('PR ') else None
        box_header.add_text(el, t[pos:m.start()])
        el.append(link(m.group(1), pr))
        pos = m.end()
    box_header.add_text(el, t[pos:])


def text_line(cls, x, y, t, link):
    """A `<text class=cls>` line with the rich content of t (rich_into)."""
    el = dom.E('text', {'class': cls, 'x': x, 'y': y})
    rich_into(el, t, link)
    return el


class Ctx:
    """What a box needs to know about the diagram: the repository, the titles (link tooltips) and which numbers are pull requests."""

    def __init__(self, repo, titles=None, prs=()):
        self.repo, self.titles, self.prs = repo, {str(k): v for k, v in (titles or {}).items()}, {str(p) for p in prs}

    def link(self, num, pr=None):
        pr = (str(num) in self.prs) if pr is None else pr
        return link_el(self.repo, num, pr, self.titles.get(str(num)))


def box_lines(b):
    """The wrapped title and note lines of a spec box (dict: title, notes, mono)."""
    title = wrap_px(b['title'], 'regular', 12.5)
    notes = []
    for n in b.get('notes', []):
        notes += wrap_px(n, 'italic', 11)                                 # bold words wrap too (wrap_px keeps their markers)
    return title, notes


def box_height(b, min_h=0):
    title, notes = box_lines(b)
    return max(min_h, 78 + 15 * len(title) + 14 * len(notes) + (14 if b.get('mono') else 0))


def _who(st, b):
    if st['kind'] == 'PR':
        return 'by ' + b['author'] if b.get('author') else None
    names = b.get('assignees') or []
    return '?' if not names else names[0] + (' +%d' % (len(names) - 1) if len(names) > 1 else '')


def two_lines(ctx, b):
    """Does the first line of this box (tag, number, arrow, name) need a second line? Then a collapsed box needs 78px, not 62px."""
    st = STY[b['state']]
    pr = st['kind'] == 'PR'
    limit = 248 - st['pw'] - (31 if st.get('cross') else 6)
    return box_header.header(14, 28, st['stroke'], st['kind'], ctx.link(b['num'], pr), _who(st, b), bool(b.get('umbrella')) and not pr, limit)[1]


def box(ctx, b, x, y, min_h=0):
    """One full box as a `<g id="nN">` element. b: num, state, title, meta, notes, mono, assignees, author, umbrella, new, frame,
    github. Returns (element, height)."""
    st = STY[b['state']]
    num = b['num']
    pr = st['kind'] == 'PR'
    umb = bool(b.get('umbrella')) and not pr
    title, notes = box_lines(b)
    t = len(title)
    h = box_height(b, min_h)
    E = dom.E
    o = [E('rect', {'x': x, 'y': y, 'width': '260', 'height': h, 'rx': '10', 'fill': st['fill'], 'stroke': st['stroke'],
                    'stroke-width': '%s' % (2.6 if umb else 1.6), 'stroke-dasharray': '6 4' if st.get('dashed') else None})]
    if umb:                                                  # the double border of an umbrella
        o.append(E('rect', {'x': x + 4, 'y': y + 4, 'width': '252', 'height': h - 8, 'rx': '7', 'fill': 'none', 'stroke': st['stroke'],
                            'stroke-width': '0.9'}))
    limit = x + 248 - st['pw'] - (31 if st.get('cross') else 6)         # the cross's left edge is 19px left of the pill, and 12px clear of it
    o += box_header.header(fmt(x + 14), fmt(y + 28), st['stroke'], st['kind'], ctx.link(num, pr), _who(st, b), umb, limit)[0]
    o.append(E('rect', {'x': '%.1f' % (x + 248 - st['pw']), 'y': y + 13, 'width': '%s' % st['pw'], 'height': '20', 'rx': '10', 'fill': st['pill']}))
    o.append(E('text', {'class': 'pill', 'x': '%.1f' % (x + 248 - st['pw'] / 2), 'y': y + 27, 'text-anchor': 'middle',
                        'style': 'fill:%s' % st['fill']}, st['word']))
    if st.get('stripes'):                                    # a pull request closed without merging: soft red stripes under the text
        pat = E('pattern', {'id': 'stripes%s' % num, 'width': '22', 'height': '22', 'patternUnits': 'userSpaceOnUse',
                            'patternTransform': 'rotate(45)'}, tail=None,
                children=[E('rect', {'width': '9', 'height': '22', 'fill': '#b84a4a', 'fill-opacity': '.10'}, tail=None)])
        o.append(E('defs', {}, tail=None, children=[pat]))
        o.append(E('rect', {'x': x, 'y': y, 'width': '260', 'height': h, 'rx': '10', 'fill': 'url(#stripes%s)' % num}))
    if st.get('cross'):                                      # and a red cross left of the pill
        kx, ky = x + 248 - st['pw'] - 13, y + 23
        for s1 in (1, -1):
            o.append(E('line', {'x1': kx - 6 * s1, 'y1': ky - 6, 'x2': kx + 6 * s1, 'y2': ky + 6, 'stroke': '#ff2a2a',
                                'stroke-width': '2.8', 'stroke-linecap': 'round'}))
    for i, l in enumerate(title):
        o.append(text_line('ttl', x + 14, y + 55 + 15 * i, l, ctx.link))
    o.append(E('line', {'x1': x + 14, 'y1': y + 52 + 15 * t, 'x2': x + 246, 'y2': y + 52 + 15 * t, 'stroke': st['stroke'],
                        'stroke-opacity': '0.35'}))
    o.append(E('text', {'class': 'meta', 'x': x + 14, 'y': y + 65 + 15 * t}, b.get('meta', '')))
    ny = y + 79 + 15 * t
    if b.get('mono'):
        o.append(E('text', {'class': 'mono', 'x': x + 14, 'y': ny}, b['mono']))
        ny += 14
    for i, n in enumerate(notes):
        o.append(text_line('note', x + 14, ny + 14 * i, n, ctx.link))
    if b.get('new'):
        o.append(new_pill(x, y))
    return dom.group(svgmeta.box_attrs(num, b.get('frame'), b.get('github')), o), h


def new_pill(x, y):
    """The red `new` corner ribbon, rotated -45 degrees, centred 3px inside the top-left corner of a box at x, y."""
    cx, cy, pw, ph = x + 3, y + 3, 47.0, 21.7
    return dom.group({'transform': 'rotate(-45 %s %s)' % (fmt(cx), fmt(cy))}, [
        dom.E('rect', {'x': cx - pw / 2, 'y': cy - ph / 2, 'width': '%s' % pw, 'height': '%s' % ph, 'rx': '%s' % (ph / 2),
                       'fill': '#ff2a2a', 'stroke': PAGE, 'stroke-width': '1.2'}),
        dom.E('text', {'class': 'pill', 'x': cx + .45, 'y': cy + 4.2, 'text-anchor': 'middle',
                       'style': 'fill:#ffffff;font-size:15.75px;letter-spacing:.9px'}, 'new')])


def arrow(pts, kind, a=None, b=None):
    """The path element of one arrow from box a to box b. Points are final coordinates; hops.py adds the jump arcs afterwards. With a
    and b the path carries data-from, data-to and data-kind (svgmeta.py) and its id, so the arrow's meaning never depends on reading
    its geometry."""
    col, dash, mk = EDGE[kind][:3]
    p = dom.E('path', {'d': 'M' + ' L'.join('%s,%s' % (fmt(px), fmt(py)) for px, py in pts), 'fill': 'none', 'stroke': col,
                       'stroke-width': '1.9', 'stroke-dasharray': '7 5' if dash else None, 'stroke-linejoin': 'round',
                       'marker-end': 'url(#%s)' % mk})
    if a is not None:
        for k, v in svgmeta.arrow_attrs(a, b, kind).items():
            p.set(k, v)
        p.set('id', dom.arrow_id(a, b, kind))
    return p


def label(kind, cx, cy, shift=None, arrow_id=None):
    """The opaque label of an arrow, centred on cx, cy: a `<g class="label" data-arrow=...>` with its rectangle and its text.
    shift (dx, dy): a label BESIDE its shaft (an arrow too short to carry one, route.place_label_beside). Its x and y stay on the
    shaft; a transform draws it shift px away. dom.label_box gives the rectangle as drawn."""
    col, w = EDGE[kind][0], label_width(kind)
    tr = 'translate(%.1f,%.1f)' % tuple(shift) if shift else None
    return dom.group({'class': 'label', 'data-arrow': arrow_id}, [
        dom.E('rect', {'x': '%.1f' % (cx - w / 2), 'y': '%.1f' % (cy - 9), 'width': '%s' % w, 'height': '18.0', 'rx': '4',
                       'fill': '#fffdf7', 'stroke': col, 'stroke-width': '0.9', 'transform': tr}),
        dom.E('text', {'class': 'lbl', 'x': '%.1f' % cx, 'y': '%.1f' % (cy + 4), 'text-anchor': 'middle', 'style': 'fill:%s' % col,
                       'transform': tr}, kind)])


def frame(x, y, w, h, title):
    """A dotted frame that names an area of work (it names no relation): a `<g class="frame">`."""
    return dom.group({'class': 'frame', 'data-name': title}, [
        dom.E('rect', {'x': x, 'y': y, 'width': w, 'height': h, 'rx': '18', 'fill': '#ffffff', 'fill-opacity': FRAME_FILL_OPACITY,
                       'stroke': '#8d877e', 'stroke-width': '1.6', 'stroke-dasharray': '2 6', 'stroke-linecap': 'round'}),
        dom.E('text', {'class': 'ftl', 'x': x + 16, 'y': y + 24}, title)])


LEGEND_W = 500


def legend(lx, ly, kinds, states):
    """The 'How to read this graph' block: pills for the states in use, the marks, one line per arrow word in use. Returns
    ([elements], height): the frame first."""
    E = dom.E
    lg, y = [], ly + 30
    lg.append(E('text', {'class': 'lgb', 'x': lx + 16, 'y': y, 'style': 'font-size:16px'}, 'How to read this graph'))
    y += 28                                                      # no line on which way arrows run: each reads as its label says
    shown = [k for k in ('open', 'closed', 'merged', 'waiting', 'draft') if k in states] or ['open', 'closed', 'merged']
    for i, k in enumerate(shown):
        c = STY[k]
        px = lx + 16 + i * 96
        lg.append(E('rect', {'x': px, 'y': y, 'width': '88', 'height': '30', 'rx': '7', 'fill': c['fill'], 'stroke': c['stroke'],
                             'stroke-width': '1.4', 'stroke-dasharray': '6 4' if c.get('dashed') else None}))
        lg.append(E('text', {'class': 'pill', 'x': px + 44, 'y': y + 19, 'text-anchor': 'middle', 'style': 'fill:%s' % c['stroke']}, c['word']))
    y += 50

    def line(parts):
        """A legend text line: [(text, style or None)]."""
        el = E('text', {'class': 'lg', 'x': lx + 16, 'y': y})
        for t, st in parts:
            if st:
                el.append(E('tspan', {'style': st}, t, tail=None))
            else:
                box_header.add_text(el, t)
        return el
    if 'prclosed' in states:
        lg.append(line([('Closed pull request, not merged: gray, red stripes, red cross.', None)]))
        y += 20
    if 'handclosed' in states:
        lg.append(line([('Red cross on a closed issue: closed by hand, the work not done.', None)]))
        y += 20
    lg.append(line([('Red ', None), ('new', 'font-weight:700'), (' corner: added in the latest revision.', None)]))
    y += 20
    lg.append(line([('Bold', 'font-weight:700'), (' lines are claims that hold now (blocks, found, not merged).', None)]))
    y += 20
    lg.append(line([('Struck', 'text-decoration:line-through'), (' lines no longer hold (a block that is over).', None)]))
    y += 14
    for word in [k for k in EDGE if k in kinds]:
        y += 28
        col, dash, mk = EDGE[word][:3]
        lg.append(E('line', {'x1': lx + 16, 'y1': y - 4, 'x2': lx + 62, 'y2': y - 4, 'stroke': col, 'stroke-width': '1.9',
                             'stroke-dasharray': '7 5' if dash else None, 'marker-end': 'url(#%s)' % mk}))
        lg.append(E('text', {'class': 'lgb', 'x': lx + 74, 'y': y, 'style': 'font-size:12.5px'}, word))
        lg.append(E('text', {'class': 'lg', 'x': lx + 200, 'y': y, 'style': 'font-size:12px'}, EDGE[word][4]))
    h = y + 22 - ly
    return [E('rect', {'x': lx, 'y': ly, 'width': LEGEND_W, 'height': h, 'rx': '14', 'fill': '#fbfaf6', 'stroke': '#b9b3a8',
                       'stroke-width': '1.2'})] + lg, h


def defs():
    """The <defs> element: every arrowhead marker and the style sheet."""
    d = dom.E('defs', {}, text='\n')
    for mk, col in MARKERS:
        d.append(marker_def(mk, col))
    d.append(dom.E('marker', {'id': 'h-cross', 'overflow': 'visible', 'viewBox': '0 0 16 16', 'refX': '8', 'refY': '8',
                              'markerWidth': '16', 'markerHeight': '16', 'markerUnits': 'userSpaceOnUse', 'orient': 'auto'},
                   children=[dom.E('path', {'d': 'M2.5,2.5 L13.5,13.5 M13.5,2.5 L2.5,13.5', 'stroke': '#ff2a2a', 'stroke-width': '3',
                                            'stroke-linecap': 'round', 'fill': 'none'}, tail=None)]))
    css = ('.kind{font-size:13.5px;font-weight:700;letter-spacing:.3px}.ttl{font-size:12.5px;fill:%s}.meta{font-size:11px;fill:%s}.mono{font-size:11px;font-family:Menlo,Consolas,monospace;fill:%s}'
           '.note{font-size:11px;font-style:italic;fill:%s}.pill{font-size:10.5px;font-weight:700;letter-spacing:.6px}.lbl{font-size:11.5px;font-weight:600}.ftl{font-size:15px;font-style:italic;fill:#6e6a64;letter-spacing:.4px}'
           '.h1{font-size:30px;font-weight:700;fill:%s}.h2{font-size:15px;fill:%s}.lg{font-size:13px;fill:%s}.lgb{font-size:13px;font-weight:700;fill:%s}') % (INK, INK2, INK, INK2, INK, INK2, INK, INK)
    d.append(dom.E('style', {}, css))
    return d


# ---------------------------------------------------------------- page header: facts as of a commit
FACTS_REST = 'Dotted frames name an area of work only; the arrows carry the relationships.'


def facts(el, repo, sha=None, branch=None, date=''):
    """Fill the header's facts line (a text element): the head commit of the default branch the facts were read against, as a link
    to it, and that branch (`Facts as of 1a2b3c4d5 / main.`); a date only when no commit is known (a first picture before its first
    refresh)."""
    for c in list(el):
        el.remove(c)
    if sha:
        u = 'https://github.com/%s/commit/%s' % (repo, sha)
        el.text = 'Facts as of '
        a = dom.E('a', {'href': u, dom.HREF: u, 'target': '_blank'}, tail=' / %s. %s' % (branch or '', FACTS_REST),
                  children=[dom.E('tspan', {'style': 'text-decoration:underline'}, sha[:9], tail=None)])
        el.append(a)
    else:
        el.text = 'Facts as of %s. %s' % (date, FACTS_REST)


def set_header(doc, repo, sha=None, branch=None):
    """Bring the header of an existing diagram up to date: the facts line says the commit and branch (when sha is given); the old
    line on how to read the arrows (the arrows follow their labels, which need no explanation) goes, and the lines below it move up.
    The legend's matching lines go too (drop_legend_reading). Returns log lines."""
    log = []
    h2 = [t for t in doc.root if dom.tag(t) == 'text' and t.get('class') == 'h2']
    for t in [t for t in h2 if 'Arrows point from the earlier item' in dom.plain(t)]:
        y = dom.num(t, 'y')
        doc.root.remove(t)
        for o in h2:
            if o is not t and dom.num(o, 'y') > y:
                o.set('y', '%g' % (dom.num(o, 'y') - 24))
        log.append('header: the line on how to read the arrows removed')
    for t in doc.root:
        if dom.tag(t) == 'text' and t.get('class') == 'h2' and dom.plain(t).startswith('Facts as of '):
            if sha:                                       # no commit known (no refresh yet): the facts line stays as it is
                before = dom.ET.tostring(t)
                facts(t, repo, sha, branch)
                if dom.ET.tostring(t) != before:
                    log.append('header: facts as of %s / %s' % (sha[:9], branch))
            break
    return log + drop_legend_reading(doc)


LEGEND_READING = ('Arrows run from the earlier item to the later one;', 'blocked by, supersedes and related may point back.')
LEGEND_READING_H = 40          # the height those two lines took in the legend (legend() no longer writes them)


def drop_legend_reading(doc):
    """Remove the legend's two lines on which way arrows run (an older file has them; each arrow reads as its label says): the rest of
    the legend moves up LEGEND_READING_H and its box gets as much shorter. Returns log lines."""
    g = doc.legend_g
    if g is None:
        return []
    kids = list(g)
    hit = [i for i, el in enumerate(kids) if any(r in dom.plain(el) for r in LEGEND_READING)]
    if not hit:
        return []
    for el in kids[max(hit) + 1:]:
        dom.shift(el, 0, -LEGEND_READING_H)
    box = next((el for el in kids if dom.tag(el) == 'rect'), None)
    if box is not None:
        box.set('height', fmt(dom.num(box, 'height') - LEGEND_READING_H))
    for i in hit:
        g.remove(kids[i])
    return ['legend: the lines on which way arrows run removed']
