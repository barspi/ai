#!/usr/bin/env python3
"""Collapse boxes of a lineage SVG into one-line boxes with a hover pop-up, or expand them again. Local text edits, no gh.

usage: collapse.py in.svg out.svg [--set N=keywords]... [--spec spec.tsv] [--expand N,N|all]
                                  [--moves moves.json] [--shrink-frames] [--remove N,N [--reason TEXT]] [--center] [--no-cue]

A collapsed box keeps the first line (kind, number link, name, pill, `new` pill) and ONE line of keywords; everything under the
separator is dropped from the box and kept in a pop-up (a full copy of the box, links included) shown on hover. The state lives
in the SVG: the first <rect> of a collapsed box carries data-collapsed="1" data-keywords="...". Collapse only on request.

  --set N=keywords   collapse box N with these keywords (one line, at most 232px at 12.5px; fewer words is better). On a box that
                     is already collapsed it only changes the keywords.
  --spec file.tsv    the same, one `N<TAB>keywords` per line
  --expand N,N|all   put the full box back (taken from its pop-up); arrows are not touched
  --moves file.json  {"boxes": {"123": 3251, ...}, "frames": {"frame title": {"y": 100, "h": 420}}}: new top y of boxes and new y/h of
                     dotted frames (plain title text). Use it for the second step, the rearrangement; this script does not decide a layout.
  --shrink-frames    pull the bottom edge of each frame up to its lowest box (+ the old bottom padding); nothing else moves
  --remove N,N       delete boxes (and their pop-ups) and every arrow into or out of them; the boxes go into "ignored" of the
                     metadata block, so the next revision does not propose them again
  --reason TEXT      the reason recorded with --remove (default: "removed on request")
  --center           a straight arrow between two collapsed boxes with the same top runs through their centres (default: it keeps its old height)
  --no-cue           leave out the small "..." at the bottom right of a collapsed box

Every arrow that ends on a collapsed or moved box is re-attached keeping its shape and its lanes; its label is put on a straight
stretch. Then, in the same run (settle(), model.settle), every arrow that the re-attachment left invalid is routed again with its label,
the jump arcs are redone and every label that sits badly is placed again: nothing is left for a later step. Arrows between boxes that
did not change are left as they are. A collapsed box gets taller when many arrows end on one side (14px apart) or when a straight arrow
must keep its height. Run check_diag.py afterwards.
"""
import copy, json, os, re, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fonts import load
import dom, hops, draw
fmt = dom.fmt

HC = 62.0                # least height of a collapsed box
CUE = '…'                # the "..." at the bottom right of a collapsed box
STEP = 14.0               # least distance between two arrows on one side of a box (the checker wants 14)
INNER = 232.0             # text width inside a box
POP_CSS = ('.pop{visibility:hidden;opacity:0;pointer-events:none;filter:drop-shadow(0 6px 12px rgba(0,0,0,.35))}')
MARK = ('/*collapse-begin*/', '/*collapse-end*/')
NOTE = ('collapsed boxes: data-collapsed and data-keywords on the first rect of a box group; run collapse.py again after an edit. '
        'Pop-ups (g id="popN") are siblings of the boxes and come before the script element: keep boxes and pop-ups direct children of the '
        'root, or the hover rule stops working.')
_font = load('regular', 50)


HC_TWO = 78.0            # least height of a collapsed box whose first line needed a second line (box_header.py)


def two_lines(b):
    """Does this box group have a second `kind` text (the arrow and the name 13px lower)?"""
    import box_header
    return len(box_header.kind_texts(b)) > 1


def tw(t, size=12.5):
    return _font.getlength(t) * size / 50


def set_height(doc, n, h):
    """Give the collapsed box n the height h: its rect, an umbrella's inner frame, a closed pull request's stripes and the "..." cue at
    the bottom. Used by build.py and fit_heights.py."""
    b = doc.box(n)
    x, y, w, _ = dom.box_rect(b)
    rects = [r for r in b if dom.tag(r) == 'rect']
    rects[0].set('height', fmt(h))
    for r in rects[1:]:
        if r.get('rx') == '7':
            r.set('height', fmt(h - 8))
        elif (r.get('fill') or '').startswith('url(#stripes'):
            r.set('height', fmt(h))
    for t in b:
        if dom.tag(t) == 'text' and t.text == CUE:
            t.set('y', fmt(y + h - 10))


def expand(doc, nums):
    """Put the full box of every collapsed box in `nums` back, from its pop-up (the box keeps its own attributes)."""
    pops = doc.pops()
    for n in nums:
        b = doc.box(n)
        if b is None or not dom.is_collapsed(b) or n not in pops:
            continue
        p = pops[n]
        b[:] = list(p)
        b.text = p.text
        doc.root.remove(p)


def _ends_on(p, rect):
    """True when the tail or the tip of arrow path p touches the box rect (3px of slack: an arrow ends on the edge)."""
    x, y, w, h = rect
    pts = dom.points(p)
    return any(x - 3 <= px <= x + w + 3 and y - 3 <= py <= y + h + 3 for px, py in (pts[0], pts[-1]))


def remove_boxes(doc, nums, reason='removed on request'):
    """Delete boxes, their pop-ups and hover rules, and every arrow into or out of them (with its label), in one pass on the DOM.
    An arrow belongs to a removed box by its data-from/data-to, or, in a file drawn before those attributes, by an end on the box.
    The jump arcs are redone once at the end (an arc that hopped over a removed arrow now hops over nothing). In the metadata block
    each removed box goes into "ignored" with the reason, so the next revision does not propose it again, and the "nopath" entries
    that name it go. Returns log lines; a box that is a member of a delivery-group frame is reported (run assigned.py again)."""
    import svgmeta
    rects = doc.box_rects()
    pops = doc.pops()
    gone = set(nums)
    for n in nums:
        if n not in rects:
            sys.exit('no box #%d' % n)
    log = ['removed #%d' % n for n in nums]
    dropped = 0
    for p in list(doc.arrows()):
        k = svgmeta.arrow_of(p)
        if (k and (k[0] in gone or k[1] in gone)) or any(_ends_on(p, rects[n]) for n in nums):
            doc.remove_arrow(p)
            dropped += 1
            log.append('removed arrow %s' % ('#%d %s #%d' % (k[0], k[2], k[1]) if k else p.get('id', '(no id)')))
    for n in nums:
        doc.root.remove(doc.box(n))
        if n in pops:
            doc.root.remove(pops[n])
    if dropped:
        hops.add_hops(doc)
    st = _css(doc)
    if st is not None and st.text:                         # their hover rules go too (CSS text, not markup)
        rule = re.compile(r'#n(%s):hover~#pop\1,#pop\1:hover\{[^}]*\}' % '|'.join(str(n) for n in nums))
        st.text = rule.sub('', st.text)
    for g in doc.root.iter(dom.T('g')):                    # delivery-group frames (assigned.py) are drawn from GitHub facts
        if g.get('class') == 'group' and gone & {int(v) for v in (g.get('data-members') or '').split(',') if v.strip().isdigit()}:
            log.append('PROBLEM a delivery-group frame names a removed box (%s): run assigned.py again' % g.get('data-members'))
    meta = svgmeta.read(doc)
    if meta is not None:
        meta['ignored'] = [x for x in meta['ignored'] if x['num'] not in gone] + [{'num': n, 'reason': reason} for n in nums]
        meta['nopath'] = [x for x in meta['nopath'] if x['from'] not in gone and x['to'] not in gone]
        if meta.get('groups'):                             # assigned.py keeps groups as history: a removed box leaves them
            meta['groups'] = [g for g in ([n for n in g if n not in gone] for g in meta['groups']) if len(g) > 1]
        svgmeta.write(doc, meta)
    return log


def process(doc, sets, moves=None, shrink_frames=False, cue=True, expand_nums=(), remove=(), center_pairs=False,
            reason='removed on request'):
    """The collapse, expand, move and remove of the module text, on the document. Returns log lines."""
    log = []
    if remove:
        log += remove_boxes(doc, remove, reason)
    box0 = {n: dict(zip('xywh', r), coll=dom.is_collapsed(b)) for n, b in doc.boxes().items() for r in [dom.box_rect(b)]}
    if expand_nums == 'all':
        expand_nums = [n for n, b in box0.items() if b['coll']]
    redo = [n for n in sets if n in box0 and box0[n]['coll']]                  # new keywords on a collapsed box: expand, then collapse again
    expand(doc, set(expand_nums) | set(redo))
    groups = doc.boxes()
    BOX = {n: dict(zip('xywh', dom.box_rect(b)), coll=dom.is_collapsed(b)) for n, b in groups.items()}
    for n in sets:
        if n not in BOX:
            sys.exit('no box #%d' % n)
    COLL = {n: kw for n, kw in sets.items()}
    for n, b in BOX.items():                                                    # boxes collapsed by an earlier run stay collapsed
        if b['coll'] and n not in COLL:
            COLL[n] = groups[n].find(dom.T('rect')).get('data-keywords') or ''
    for n, kw in COLL.items():
        if tw(kw) > INNER:
            sys.exit('keywords of #%d are %.0fpx wide (limit %.0f): shorten them' % (n, tw(kw), INNER))
    new_coll = {n for n in COLL if not BOX[n]['coll']}

    PATH = []
    for el in doc.arrows():
        d = el.get('d', '')
        PATH.append(dict(el=el, pts=dom.points(el), d=d, arc=' A' in d))

    def attach(p, tol=3.0):
        """The box side the point p lies on, by the boxes as drawn BEFORE this run: a box collapsed again was expanded above, and
        its arrows still end on its collapsed sides."""
        px, py = p
        for n, b in ((n, box0.get(n, b)) for n, b in BOX.items()):
            x, y, w, h = b['x'], b['y'], b['w'], b['h']
            if y - tol <= py <= y + h + tol:
                if abs(px - x) <= tol:
                    return n, 'L'
                if abs(px - (x + w)) <= tol:
                    return n, 'R'
            if x - tol <= px <= x + w + tol:
                if abs(py - y) <= tol:
                    return n, 'T'
                if abs(py - (y + h)) <= tol:
                    return n, 'B'
        return None, None

    for p in PATH:
        p['s'], p['e'] = (attach(p['pts'][0]), attach(p['pts'][-1])) if p['pts'] else ((None, None), (None, None))

    # ---- positions
    NEWY = {n: b['y'] for n, b in BOX.items()}
    for n, y in ((moves or {}).get('boxes') or {}).items():
        NEWY[int(n)] = float(y)
    DY = {n: NEWY[n] - BOX[n]['y'] for n in BOX}

    def fixed_y(k, e, n):
        """New y a straight arrow keeps on collapsed box n (its end e), or None."""
        p = PATH[k]
        if len(p['pts']) != 2 or abs(p['pts'][0][1] - p['pts'][1][1]) > .01:
            return None
        on, _side = p['e'] if e == 0 else p['s']
        if on is None:
            return None
        oy = p['pts'][0][1]
        if on in new_coll:
            if center_pairs and abs(NEWY[n] - NEWY[on]) < .01:               # two collapsed boxes with the same top: through their centres
                return NEWY[n] + HC / 2
            return oy + DY[n] if abs(DY[n] - DY[on]) < .01 else None
        return oy + DY[on]

    NEWH = {n: b['h'] for n, b in BOX.items()}

    def side_slots(n, side, h):
        """New y of every arrow end on (box n, side L/R) for a box h tall: ({(k, e): y}, ok). ok: spacing and margins hold and every straight arrow keeps its height."""
        ends = [(k, e) for k, p in enumerate(PATH) for e, key in ((0, 's'), (1, 'e')) if p[key] == (n, side)]
        y = NEWY[n]
        if n not in new_coll:                                                   # not collapsed in this run: its arrows only move with it
            return {(k, e): PATH[k]['pts'][0 if e == 0 else -1][1] + DY[n] for k, e in ends}, True
        ends.sort(key=lambda ke: PATH[ke[0]]['pts'][0 if ke[1] == 0 else -1][1])
        cnt = len(ends)
        ideal = [y + h / 2 + (i - (cnt - 1) / 2) * STEP for i in range(cnt)]
        fixed, want_fixed = [None] * cnt, True
        for i, (k, e) in enumerate(ends):
            fy = fixed_y(k, e, n)
            if fy is not None and fy >= y + 8:
                if fy <= y + h - 8:
                    fixed[i] = fy
                else:
                    want_fixed = False                                    # the box is too short for this straight arrow
        ys = [fixed[i] if fixed[i] is not None else ideal[i] for i in range(cnt)]
        for _ in range(3):
            for i in range(cnt):
                if fixed[i] is not None:
                    continue
                lo = ys[i - 1] + STEP if i > 0 else y + 8
                hi = ys[i + 1] - STEP if i + 1 < cnt else y + h - 8
                ys[i] = min(max(ideal[i], lo), max(lo, hi)) if lo <= hi else (lo + hi) / 2
        ok = want_fixed and all(y + 8 - .01 <= v <= y + h - 8 + .01 for v in ys) and all(ys[i + 1] - ys[i] >= STEP - .01 for i in range(cnt - 1))
        return {ends[i]: ys[i] for i in range(cnt)}, ok

    for n in new_coll:                      # a box collapsed by an earlier run keeps its height (fit_heights.py, move.py may have set it)
        h = HC_TWO if two_lines(groups[n]) else HC
        while h < 600 and not all(side_slots(n, side, h)[1] for side in 'LR'):
            h += 1
        NEWH[n] = float(h)

    SLOT = {}
    for n in BOX:
        if not (n in new_coll or abs(DY[n]) > .01):
            continue
        for side in 'LR':
            SLOT.update({(n, side) + ke: v for ke, v in side_slots(n, side, NEWH[n])[0].items()})

    def end_xy(p, k, e):
        n, side = p['s'] if e == 0 else p['e']
        ox, oy = p['pts'][0 if e == 0 else -1]
        if n is None:
            return ox, oy
        if side in 'LR':
            return ox, SLOT.get((n, side, k, e), oy + DY.get(n, 0.0))
        if side == 'T':
            return ox, NEWY[n]
        return ox, NEWY[n] + NEWH[n]

    def rebuild(k, p):
        """(dy for every point of the path data, None) when the arrow moves whole with its arcs, else (None, new corner points)."""
        pts = p['pts']
        s_new, e_new = end_xy(p, k, 0), end_xy(p, k, 1)
        if p['arc'] and abs((s_new[1] - pts[0][1]) - (e_new[1] - pts[-1][1])) < .01:      # both ends move alike: the arcs move with it
            dy = s_new[1] - pts[0][1]
            return dy, [(a, b + dy) for a, b in pts]
        # otherwise the arcs are dropped (pts has none) and the polyline is rebuilt like any other; the caller redoes the jump arcs.
        # Points in a straight run (where an arc was) are merged first, so a straight arrow is two points and gets an elbow below.
        import route
        pts = route.straight(pts)
        n = len(pts)
        seg_h = [abs(pts[i][1] - pts[i + 1][1]) < .01 for i in range(n - 1)]
        ny = [None] * n
        ny[0], ny[-1] = s_new[1], e_new[1]
        if n == 2:
            if seg_h[0] and abs(ny[0] - ny[1]) > .01:                      # a straight arrow whose ends no longer line up: an elbow
                xm = (pts[0][0] + pts[1][0]) / 2
                return None, [(pts[0][0], ny[0]), (xm, ny[0]), (xm, ny[1]), (pts[1][0], ny[1])]
            return None, [(pts[0][0], ny[0]), (pts[1][0], ny[1])]
        for i in range(1, n):
            if seg_h[i - 1] and ny[i - 1] is not None and ny[i] is None:
                ny[i] = ny[i - 1]
        for i in range(n - 2, -1, -1):
            if seg_h[i] and ny[i + 1] is not None and ny[i] is None:
                ny[i] = ny[i + 1]
        for i in range(n):
            if ny[i] is None:
                near_start = abs(pts[i][1] - pts[0][1]) <= abs(pts[i][1] - pts[-1][1])
                ny[i] = pts[i][1] + ((s_new[1] - pts[0][1]) if near_start else (e_new[1] - pts[-1][1]))
        out = []
        for q in zip([a for a, _ in pts], ny):
            if out and abs(q[0] - out[-1][0]) > .01 and abs(q[1] - out[-1][1]) > .01:      # never a slanted stretch: an elbow
                xm = (q[0] + out[-1][0]) / 2
                out += [(xm, out[-1][1]), (xm, q[1])]
            if not out or abs(q[0] - out[-1][0]) > .01 or abs(q[1] - out[-1][1]) > .01:
                out.append(q)
        return None, out

    def seg_dist(a, b, c):
        if abs(a[1] - b[1]) < .01:
            return abs(c[1] - a[1]) + max(0, min(a[0], b[0]) - c[0], c[0] - max(a[0], b[0]))
        return abs(c[0] - a[0]) + max(0, min(a[1], b[1]) - c[1], c[1] - max(a[1], b[1]))

    def place_label(newpts, old_pts, oc, lw, shift):
        cands, last = [], len(newpts) - 2
        for i in range(len(newpts) - 1):
            a, b = newpts[i], newpts[i + 1]
            horiz = abs(a[1] - b[1]) < .01
            ln = abs(a[0] - b[0]) + abs(a[1] - b[1])
            if horiz:
                lo, hi = min(a[0], b[0]), max(a[0], b[0])
                if i == last:
                    if b[0] < a[0]:
                        lo += 11
                    else:
                        hi -= 11
                cands.append((hi - lo >= lw + 40, ln, ((lo + hi) / 2, a[1])))
            else:
                lo, hi = min(a[1], b[1]), max(a[1], b[1])
                if i == last:
                    if b[1] > a[1]:
                        hi -= 11
                    else:
                        lo += 11
                cands.append((ln >= 80, ln, (a[0], (lo + hi) / 2)))
        if len(newpts) == len(old_pts):                                         # same shape: keep the label on the same stretch if it fits
            oi = min(range(len(old_pts) - 1), key=lambda i: seg_dist(old_pts[i], old_pts[i + 1], oc))
            if cands[oi][0]:
                return cands[oi][2], True
        ok = [c for c in cands if c[0]]
        best = min(ok or cands, key=lambda c: abs(c[2][0] - oc[0] - shift[0]) + abs(c[2][1] - oc[1] - shift[1]) - 0.2 * c[1])
        return best[2], bool(ok)

    # ---- pop-ups already in the document (boxes collapsed by an earlier run): they move with their boxes
    pops = doc.pops()
    for n, p in pops.items():
        dom.shift(p, 0, DY.get(n, 0.0))
    # ---- boxes
    for n, b in BOX.items():
        g = groups[n]
        dy = DY[n]
        if n not in COLL or b['coll']:                                          # not collapsed now, or already collapsed: only move it
            dom.shift(g, 0, dy)
            continue
        full = copy.deepcopy(g)
        kids = list(g)
        first_ttl = next(i for i, e in enumerate(kids) if dom.tag(e) == 'text' and e.get('class') == 'ttl')
        keep = kids[:first_ttl]
        pill = [e for e in kids[first_ttl:] if dom.tag(e) == 'g' and (e.get('transform') or '').startswith('rotate(-45')]
        kw = COLL[n]
        r0 = keep[0]
        r0.set('height', fmt(NEWH[n]))
        r0.set('data-collapsed', '1')
        r0.set('data-keywords', kw)
        for r in keep[1:]:
            if dom.tag(r) == 'rect' and r.get('rx') == '7':                     # an umbrella's inner frame
                r.set('height', fmt(NEWH[n] - 8))
            elif dom.tag(r) == 'rect' and (r.get('fill') or '').startswith('url(#stripes'):   # the red stripes of a closed pull request
                r.set('height', fmt(NEWH[n]))
        full_title = ' '.join(dom.visible(t) for t in kids[first_ttl:] if dom.tag(t) == 'text' and t.get('class') == 'ttl')
        kw_y = 64 if two_lines(g) else 51                                      # a second kind line (a long name) pushes the keywords down
        new = keep + [dom.E('text', {'class': 'ttl', 'x': b['x'] + 14, 'y': b['y'] + kw_y}, kw)]
        if cue:
            new.append(dom.E('text', {'class': 'meta', 'x': b['x'] + 248, 'y': b['y'] + NEWH[n] - 10, 'text-anchor': 'end',
                                      'style': 'fill:#8d877e;font-size:12px'}, CUE))
        new.append(dom.E('title', {}, full_title))                              # a native tooltip where there is no hover
        g[:] = new + pill
        for e in g:
            e.tail = '\n'
        dom.shift(g, 0, dy)
        dom.shift(full, 0, dy)
        full.attrib.clear()
        full.set('id', 'pop%d' % n)
        full.set('class', 'pop')
        pops[n] = full
    # ---- frames
    FN = {}
    if moves:
        FN.update({k: v for k, v in (moves.get('frames') or {}).items()})
    frames = doc.frames()
    if shrink_frames:
        for f in frames:
            fx, fy, fw, fh = dom.frame_rect(f)
            inside = [n for n, b in BOX.items() if fx <= b['x'] and b['x'] + b['w'] <= fx + fw and fy <= b['y'] and b['y'] + b['h'] <= fy + fh]
            if inside and dom.frame_name(f) not in FN:
                pad = fy + fh - max(BOX[n]['y'] + BOX[n]['h'] for n in inside)
                h = max(NEWY[n] + NEWH[n] for n in inside) + pad - fy
                if h < fh - 1:
                    FN[dom.frame_name(f)] = {'y': fy, 'h': h}
    fbottom = []
    for f in frames:
        fx, fy, fw, fh = dom.frame_rect(f)
        v = FN.get(dom.frame_name(f))
        y, h = (float(v.get('y', fy)), float(v.get('h', fh))) if v else (fy, fh)
        fbottom.append(y + h)
        if v:
            dom.set_frame_rect(f, (fx, y, fw, h))
    # ---- arrows and labels: only those that end on a box that changed
    for k, p in enumerate(PATH):
        if p['s'][0] is None or p['e'][0] is None:
            continue
        if not any(n in new_coll or abs(DY[n]) > .01 for n in (p['s'][0], p['e'][0])):
            continue
        dy, newpts = rebuild(k, p)
        if dy is not None:                                     # every point of the path data, the arcs with it
            p['el'].set('d', dom.PAIR.sub(lambda m: '%s,%s' % (m.group(1), fmt(float(m.group(2)) + dy)), p['d']))
        else:
            dom.set_points(p['el'], newpts)
        lab = doc.label_of(p['el'])
        if lab is None:
            continue
        cx, cy = dom.label_centre(lab)
        lw = dom.label_rect(lab)[2]
        d0 = abs(cy - p['pts'][0][1]) + abs(cx - p['pts'][0][0])
        d1 = abs(cy - p['pts'][-1][1]) + abs(cx - p['pts'][-1][0])
        sh = (0.0, (newpts[0][1] - p['pts'][0][1]) if d0 <= d1 else (newpts[-1][1] - p['pts'][-1][1]))
        c, ok = place_label(newpts, p['pts'], (cx, cy), lw, sh)
        if not ok:
            log.append('NOTE no straight stretch long enough for a label near (%d,%d): move a box or redraw that arrow' % c)
        dom.move_label(lab, c[0], c[1])
    # ---- canvas
    if moves or shrink_frames:
        bottom = max(fbottom + [NEWY[n] + NEWH[n] for n in BOX])
        doc.set_size(None, int(bottom + 80))
    # ---- CSS (rewritten every run) and the pop-up layer (before the <script>: the find box moves every node that exists when it runs)
    st = _css(doc)
    if st is not None:
        st.text = re.sub(re.escape(MARK[0]) + '.*?' + re.escape(MARK[1]), '', st.text or '', flags=re.S)
    for c in [c for c in doc.root if not isinstance(c.tag, str) and (c.text or '').strip() == NOTE]:
        doc.root.remove(c)
    for p in doc.pops().values():
        doc.root.remove(p)
    coll_now = sorted(COLL)
    if coll_now:
        if st is not None:
            st.text += MARK[0] + POP_CSS + ''.join('#n%d:hover~#pop%d,#pop%d:hover{visibility:visible;opacity:1;pointer-events:auto}'
                                                   % (n, n, n) for n in coll_now) + MARK[1]
        at = next((i for i, e in enumerate(doc.root) if dom.tag(e) == 'script'), len(doc.root))
        note = dom.ET.Comment(' ' + NOTE + ' ')
        note.tail = '\n'
        for j, e in enumerate([note] + [pops[n] for n in coll_now]):
            e.tail = '\n'
            doc.root.insert(at + j, e)
    for n in sorted(new_coll):
        log.append('collapsed #%d: %s (%.0fpx tall)' % (n, COLL[n], NEWH[n]))
    for n in sorted(set(expand_nums)):
        log.append('expanded #%d' % n)
    return log


def settle(before, doc):
    """No stale state after a collapse: the arrows re-attached by shape that are now invalid (an end off its box, a run through a box,
    a run too close beside another) are routed again, with their labels (model.settle), the jump arcs are redone and every label that
    sits badly is placed again. before: a copy of the document from before the collapse. Returns (rerouted, problems)."""
    import model
    old, new = before.box_rects(), doc.box_rects()
    changed = {n for n, b in new.items() if n in old and any(abs(u - v) > .01 for u, v in zip(b, old[n]))}
    touched = [k[:2] for k in (dom.key(p) for p in doc.arrows()) if k and set(k[:2]) & changed]
    return model.settle(before, doc, touched)


def main():
    args = sys.argv[1:]
    if len(args) < 2 or args[0].startswith('--'):
        sys.exit(__doc__)
    src, dst = args[0], args[1]
    sets, moves, shrink, cue, exp, rem, center, reason = {}, None, False, True, (), (), False, 'removed on request'
    i = 2
    while i < len(args):
        a = args[i]
        if a == '--set':
            n, kw = args[i + 1].split('=', 1)
            sets[int(n)] = kw
            i += 2
        elif a == '--spec':
            for line in open(args[i + 1], encoding='utf-8'):
                if line.strip() and not line.startswith('#'):
                    n, kw = line.rstrip('\n').split('\t', 1)
                    sets[int(n)] = kw
            i += 2
        elif a == '--expand':
            exp = 'all' if args[i + 1] == 'all' else [int(v) for v in args[i + 1].split(',')]
            i += 2
        elif a == '--remove':
            rem = [int(v) for v in args[i + 1].split(',')]
            i += 2
        elif a == '--reason':
            reason = args[i + 1]
            i += 2
        elif a == '--moves':
            moves = json.load(open(args[i + 1], encoding='utf-8'))
            i += 2
        elif a == '--shrink-frames':
            shrink = True
            i += 1
        elif a == '--center':
            center = True
            i += 1
        elif a == '--no-cue':
            cue = False
            i += 1
        else:
            sys.exit('unknown option ' + a)
    doc = dom.load(src)
    before = doc.copy()
    log = process(doc, sets, moves, shrink, cue, exp, rem, center, reason)
    n, problems = settle(before, doc)
    log += ['%d arrows routed again (the collapse left them invalid)' % n] + ['PROBLEM ' + p for p in problems]
    doc.write(dst)
    print('\n'.join(log) or 'nothing to do')
    print(__import__('push').report(), end='')
    print('wrote', dst)


def _css(doc):
    """The <style> element of the page (draw.defs puts it in <defs>)."""
    return next(iter(doc.root.iter(dom.T('style'))), None)


if __name__ == '__main__':
    main()
