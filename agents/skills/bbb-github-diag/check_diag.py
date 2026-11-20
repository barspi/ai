#!/usr/bin/env python3
"""Geometry, text and content checks for an issue/PR lineage SVG. No rendering.
usage: check_diag.py new.svg [old.svg] [--keep-new]
As a module: check_diag.check(doc, old_doc=None, keep_new=False) -> (lines, fails, warns), on the documents in memory (dom.Doc):
lineage.py checks the diagram it wrote without reading it again.
FAIL means broken: frames, boxes or labels that overlap (a label over a box, a path or another label), a label layer painted before
the arrows, a box across a frame border, a path through a box, a tip or a tail off its box, an unmarked crossing, two paths on top of
each other, an arrow that leaves the frame its two boxes are in, text past its limit, a label on no arrow, a metadata or content
error. WARN is cosmetic and carries its measure: a label shaft under 20px, a label off centre, parallel lines closer than 13.5px, a
short jog, crossing slots, a far legend. The last two lines are `WARNS n` and `FAILS n`.
With old.svg (the frozen previous revision) the `new` pills must be on exactly the boxes added since and the boxes whose state changed
since the metadata's newSince (new_revision.state_changed); with --keep-new, also on the boxes that had one in old.svg.
Exit code 1 when a check fails. Reads attributes and text content of the elements (dom.py), and path geometry."""
import os, re, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')   # keep the compiled fonts.py out of the skill folder
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fonts import load      # finds Helvetica/Arial/Liberation/DejaVu and Menlo/Consolas/... on macOS, Linux and Windows
import dom

G = 10                      # px: the grid of the largest empty rectangle
_f, _w = {}, {}


def font(cls):
    if cls not in _f:
        style, size = {'ttl': ('regular', 12.5), 'meta': ('regular', 11), 'note': ('italic', 11), 'mono': ('mono', 11), 'bold': ('bolditalic', 11)}[cls]
        _f[cls] = load(style, int(size * 4))
    return _f[cls]


def width(cls, text):
    k = (cls, text)
    if k not in _w:
        _w[k] = font(cls).getlength(text) / 4
    return _w[k]


def _pill_boxes(doc, bx):
    """The boxes that carry a `new` pill (its rotation centre 3px inside their top-left corner)."""
    import new_revision
    got = set()
    for n, b in doc.boxes().items():
        for p in new_revision.new_pills(b):
            m = dom.ROTATE.match(p.get('transform'))
            px, py = bx[n][:2]
            if abs(float(m.group(2)) - (px + 3)) < 2 and abs(float(m.group(3)) - (py + 3)) < 2:
                got.add(n)
    return got


def check(doc, old=None, keep_new=False):
    """Every check of the module text on the document. Returns (output lines, fails, warns)."""
    out = []
    count = {'fails': 0, 'warns': 0}

    def fail(msg):
        count['fails'] += 1
        out.append('FAIL ' + msg)

    def warn(msg):
        count['warns'] += 1
        out.append('WARN ' + msg)
    p = out.append
    root = doc.root
    boxes = doc.box_rects()
    labs = doc.labels()
    labels = [dom.label_box(lab) for lab in labs]                       # each label as drawn
    shifts = [dom.label_shift(lab) for lab in labs]
    els = doc.arrows()
    # every point of the path data, the ends of the jump arcs included: an arc cuts a stretch (the shaft a label needs ends there)
    paths = [([(float(a), float(b)) for a, b in dom.PAIR.findall(q.get('d', ''))], 'A' in q.get('d', '')) for q in els]
    ends = [dom.key(q)[:2] if dom.key(q) else None for q in els]
    frames = [dom.frame_rect(f) for f in doc.frames()]
    p('%d boxes %d paths %d labels %d frames' % (len(boxes), len(paths), len(labels), len(frames)))
    # ---- layers: labels are painted over the arrows, the pop-ups over everything (SVG paints what comes later on top)
    kids = list(root)
    if kids.index(doc.labels_g) < kids.index(doc.arrows_g):
        fail('the labels layer comes before the arrows layer: every label is painted under the paths')
    # ---- dotted frames must not overlap each other
    for i, (ax, ay, aw, ah) in enumerate(frames):
        for (bx_, by_, bw_, bh_) in frames[i + 1:]:
            if ax < bx_ + bw_ - 1 and bx_ < ax + aw - 1 and ay < by_ + bh_ - 1 and by_ < ay + ah - 1:
                fail(f'frames at ({ax:.0f},{ay:.0f}) and ({bx_:.0f},{by_:.0f}) overlap')
    # ---- boxes: no two overlap, and none lies across the border of a frame (half in, half out)
    bl = sorted(boxes.items())
    for i, (n, (ax, ay, aw, ah)) in enumerate(bl):
        for m, (bx_, by_, bw_, bh_) in bl[i + 1:]:
            if ax < bx_ + bw_ - 1 and bx_ < ax + aw - 1 and ay < by_ + bh_ - 1 and by_ < ay + ah - 1:
                fail(f'boxes #{n} and #{m} overlap')
        for (fx, fy, fw, fh) in frames:
            inside = fx <= ax and ax + aw <= fx + fw and fy <= ay and ay + ah <= fy + fh
            apart = ax + aw <= fx + 1 or ax >= fx + fw - 1 or ay + ah <= fy + 1 or ay >= fy + fh - 1
            if not inside and not apart:
                fail(f'box #{n} lies across the border of the frame at ({fx:.0f},{fy:.0f})')
    # ---- no line on which way arrows run, in the header or the legend (draw.set_header removes them)
    shown = ' '.join(dom.plain(t) for t in root if dom.tag(t) == 'text') + (dom.plain(doc.legend_g) if doc.legend_g is not None else '')
    if 'Arrows point from the earlier item' in shown or 'Arrows run from the earlier item' in shown:
        warn('the header or the legend still explains which way arrows run: refresh_meta.py --apply (or draw.set_header) removes it')
    # ---- collapsed boxes: keywords fit on one line, the pop-up exists, sits at the same corner, comes before the script and is a
    #      sibling of its box (the hover rule `#nN:hover~#popN` needs siblings)
    css = ' '.join(s.text or '' for s in root.iter(dom.T('style')))
    pops = doc.pops()
    bxs = doc.boxes()
    coll = {n: b for n, b in bxs.items() if dom.is_collapsed(b)}
    script_at = next((i for i, e in enumerate(kids) if dom.tag(e) == 'script'), len(kids))
    for n, b in sorted(coll.items()):
        kw = b.find(dom.T('rect')).get('data-keywords') or ''
        if width('ttl', kw) > 232:
            fail(f'keywords of collapsed #{n} are {width("ttl", kw):.0f}px wide (limit 232): shorten them')
        pop = pops.get(n)
        if pop is None:
            fail(f'collapsed #{n} has no pop-up (g id="pop{n}")')
            continue
        px, py = dom.rect_of(pop.find(dom.T('rect')))[:2]
        if abs(px - boxes[n][0]) > .5 or abs(py - boxes[n][1]) > .5:
            fail(f'pop-up of #{n} is at ({px:g},{py:g}), not at the corner of its box ({boxes[n][0]:.0f},{boxes[n][1]:.0f})')
        if pop not in kids:
            fail(f'pop-up of #{n} is not a sibling of its box: the hover rule needs siblings')
        elif kids.index(pop) > script_at:
            fail(f'pop-up of #{n} comes after the <script>: the find box script would leave it outside the drawing and the hover rule would never match')
        if f'#n{n}:hover~#pop{n}' not in css:
            fail(f'no hover rule for the pop-up of #{n}')
        if b.find('.//' + dom.T('title')) is None:
            fail(f'collapsed #{n} has no <title> tooltip with its full title')
    for n in pops:
        if n not in coll:
            fail(f'pop-up pop{n} has no collapsed box')
    for a, b in re.findall(r'#n(\d+):hover~#pop(\d+)', css):
        if a != b or int(a) not in coll:
            fail(f'hover rule #n{a}:hover~#pop{b} matches no collapsed box with its pop-up')
    # the pop-ups come after every box, arrow, label, cross and the legend; after the first pop-up only pop-ups and scripts follow
    first_pop = next((i for i, e in enumerate(kids) if dom.tag(e) == 'g' and dom.POP_ID.match(e.get('id') or '')), None)
    if coll and first_pop is not None:
        if not re.search(r'\.pop\{visibility:hidden;opacity:0;pointer-events:none', css):
            fail('the CSS rule that hides the pop-ups (.pop{visibility:hidden;opacity:0;pointer-events:none...}) is missing')
        left = [e for e in kids[first_pop:] if isinstance(e.tag, str) and dom.tag(e) not in ('script',)
                and not (dom.tag(e) == 'g' and dom.POP_ID.match(e.get('id') or ''))]
        if left:
            fail(f'{len(left)} drawn element(s) come after the first pop-up and paint over the open pop-ups (first: {dom.tag(left[0])} '
                 f'{left[0].get("id") or left[0].get("class") or ""}); move them before the pop-ups')
    if coll:
        p('%d collapsed boxes' % len(coll))
    # ---- text inside boxes must fit
    for n, b in bxs.items():
        bx, by, bw, bh = boxes[n]
        for t in b:
            cls = t.get('class') if dom.tag(t) == 'text' else None
            if cls not in ('ttl', 'meta', 'note', 'mono'):
                continue
            x, y = dom.num(t, 'x'), dom.num(t, 'y')
            if not (bx <= x <= bx + 20 and by < y < by + bh):    # a line of the text column (not the cue at the right edge)
                continue
            txt = dom.visible(t)
            w = width(cls, txt)
            for s in t.iter(dom.T('tspan')):                 # bold runs are wider
                if s.get('style') == 'font-weight:700':
                    seg = dom.visible(s)
                    w += width('bold', seg) - width(cls, seg)
            if x + w > bx + bw - 12:
                fail(f'text too wide in #{n}: "{txt[:40]}" {w:.0f}px')
    # ---- the first line (tag, number, arrow, name) is one kind text (box_header.py): it must end before the pill (6px) and the red
    #      cross (12px); a second kind text (the arrow and the name on their own line) must end inside the box
    import box_header
    for n, b in bxs.items():
        bx, by, bw, bh = boxes[n]
        texts = box_header.kind_texts(b)
        if not texts or box_header.who_of(b) is None:
            continue
        if not any(dom.tag(r) == 'rect' and r.get('height') == '20' and r.get('rx') == '10' for r in b):
            continue
        limit = box_header._limit(b, 0)
        for i, t in enumerate(texts):
            end = dom.num(t, 'x') + box_header.text_width(t)
            lim = limit if i == 0 else bx + bw - 12
            if end > lim + 0.5:
                fail(f'first line of #{n} ends at {end:.0f}, past {lim:.0f} ({"pill or cross" if i == 0 else "box edge"}): shorten the login or put the arrow and name on a second line')
    # ---- segments
    segs = []
    for i, (pts, arcs) in enumerate(paths):
        for a, c in zip(pts, pts[1:]):
            if abs(a[1] - c[1]) < .01:
                segs.append((i, 'h', a[1], min(a[0], c[0]), max(a[0], c[0]), arcs))
            elif abs(a[0] - c[0]) < .01:
                segs.append((i, 'v', a[0], min(a[1], c[1]), max(a[1], c[1]), arcs))

    def seg_in_box(sg, r, pad=1):
        i, o, c, lo, hi, _ = sg
        x, y, w, h = r
        if o == 'h':
            return y + pad < c < y + h - pad and lo < x + w - pad and hi > x + pad
        return x + pad < c < x + w - pad and lo < y + h - pad and hi > y + pad

    def on_edge(px, py):
        return any((abs(px - bx) < 1.5 or abs(px - (bx + bw)) < 1.5) and by - 1 <= py <= by + bh + 1 or
                   (abs(py - by) < 1.5 or abs(py - (by + bh)) < 1.5) and bx - 1 <= px <= bx + bw + 1
                   for (bx, by, bw, bh) in boxes.values())
    for i, (pts, arcs) in enumerate(paths):                  # arrow tips and tails touch a box edge
        if not pts:
            fail(f'path {i} has no points')
            continue
        if not on_edge(*pts[-1]):
            fail(f'path {i} tip ({pts[-1][0]:g},{pts[-1][1]:g}) does not touch a box')
        if not on_edge(*pts[0]):
            fail(f'path {i} tail ({pts[0][0]:g},{pts[0][1]:g}) does not touch a box')
    for sg in segs:
        for n, r in boxes.items():
            if seg_in_box(sg, r):
                fail(f'path {sg[0]} runs through box #{n}')
    # ---- a jog (a short segment between two bends) shorter than 30px reads as a glitch; a straight arrow or a longer jog is fine
    for i, (pts, arcs) in enumerate(paths):
        if arcs:
            continue
        for k in range(1, len(pts) - 2):
            d = abs(pts[k + 1][0] - pts[k][0]) + abs(pts[k + 1][1] - pts[k][1])
            if 0.5 < d < 30:
                warn(f'path {i} has a {d:.0f}px jog near ({pts[k][0]:.0f},{pts[k][1]:.0f}): make it straight or 30px or more')
    # ---- labels
    for k, (x, y, w, h) in enumerate(labels):
        for n, (bx, by, bw, bh) in boxes.items():
            if bx - 2 < x + w and bx + bw + 2 > x and by - 2 < y + h and by + bh + 2 > y:
                fail(f'label {k} at ({x:.0f},{y:.0f}) overlaps box #{n}')
        for k2 in range(k + 1, len(labels)):
            x2, y2, w2, h2 = labels[k2]
            if x - 2 < x2 + w2 and x + w + 2 > x2 and y - 2 < y2 + h2 and y + h + 2 > y2:
                fail(f'labels {k} and {k2} overlap near ({x:.0f},{y:.0f})')
        own = None
        sx, sy = (x - shifts[k][0], y - shifts[k][1]) if shifts[k] else (x, y)      # a label beside its shaft: its place on the shaft
        for sg in segs:
            i, o, c, lo, hi, _ = sg
            if o == 'h' and sy < c < sy + h and lo < sx + w and hi > sx and abs(c - (sy + h / 2)) < 1:
                own = sg
            elif o == 'v' and sx < c < sx + w and lo < sy + h and hi > sy and abs(c - (sx + w / 2)) < 1:
                own = sg
        for sg in segs:
            i, o, c, lo, hi, _ = sg
            if own is not None and i == own[0] and not shifts[k]:       # a label beside its shaft covers no line, its own included
                continue
            if (o == 'h' and y < c < y + h and lo < x + w and hi > x) or (o == 'v' and x < c < x + w and lo < y + h and hi > y):
                fail(f'label {k} at ({x:.0f},{y:.0f}) covers another path (path {i})')
        if own is None:
            fail(f'label {k} at ({x:.0f},{y:.0f}) is not centered on a straight stretch')
            continue
        if shifts[k]:
            if (abs(shifts[k][0]) > w / 2 + 12) or (abs(shifts[k][1]) > h / 2 + 12):
                fail(f'label {k} at ({x:.0f},{y:.0f}) is drawn more than 12px beside its shaft')
            continue                                                     # beside a short shaft: the 20px shaft rule does not apply
        i, o, c, lo, hi, _ = own
        pts = paths[i][0]
        a, b = (x, x + w) if o == 'h' else (y, y + h)
        first, last = (pts[0][0], pts[-1][0]) if o == 'h' else (pts[0][1], pts[-1][1])
        tail_here = (o == 'h' and abs(pts[0][1] - c) < .5 and lo - .5 <= pts[0][0] <= hi + .5) or (o == 'v' and abs(pts[0][0] - c) < .5 and lo - .5 <= pts[0][1] <= hi + .5)
        tip_here = (o == 'h' and abs(pts[-1][1] - c) < .5 and lo - .5 <= pts[-1][0] <= hi + .5) or (o == 'v' and abs(pts[-1][0] - c) < .5 and lo - .5 <= pts[-1][1] <= hi + .5)
        if tail_here or tip_here:
            # the stretch runs from the tail (or from its far end) to the base of the arrowhead (or to its far end)
            s0 = first if tail_here else (hi if abs(last - lo) < .5 else lo)
            s1 = last - 11 * (1 if abs(last - hi) < .5 else -1) if tip_here else (lo if abs(first - hi) < .5 else hi)
            left, right = sorted((s0, s1))
            above, below = a - left, right - b
            if min(above, below) < 20:
                warn(f'label {k} at ({x:.0f},{y:.0f}) leaves {above:.0f}/{below:.0f}px of straight shaft (want 20)')
            if tail_here and tip_here and abs(above - below) > 12.5:
                warn(f'label {k} at ({x:.0f},{y:.0f}) is off center on its shaft: {above:.0f} vs {below:.0f}px')
    # ---- crossings between plain paths (jumps are drawn with arcs, so arc paths are skipped)
    plain = [s for s in segs if not s[5]]
    cross = 0
    for a in plain:
        for b in plain:
            if a[0] >= b[0] or a[1] == b[1]:
                continue
            h, v = (a, b) if a[1] == 'h' else (b, a)
            if h[3] < v[2] < h[4] and v[3] < h[2] < v[4]:
                cross += 1
                fail(f'unintended crossing of paths {a[0]} and {b[0]} near ({v[2]:.0f},{h[2]:.0f})')
    p('plain crossings %d' % cross)
    # ---- parallel lines: on top of each other is a break (two arrows read as one), but for a fork or a merge (one tail box or one
    #      tip box: a shared trunk); closer than 13.5px is cosmetic
    for a in segs:
        for b in segs:
            if a[0] >= b[0] or a[1] != b[1]:
                continue
            fork = ends[a[0]] and ends[b[0]] and (ends[a[0]][0] == ends[b[0]][0] or ends[a[0]][1] == ends[b[0]][1])
            if min(a[4], b[4]) - max(a[3], b[3]) > 20 and abs(a[2] - b[2]) <= 0.5 and not fork:
                fail(f'paths {a[0]} and {b[0]} run on top of each other for {min(a[4], b[4]) - max(a[3], b[3]):.0f}px near {a[1]}={a[2]:.0f}')
            elif min(a[4], b[4]) - max(a[3], b[3]) > 20 and 0.5 < abs(a[2] - b[2]) < 13.5:
                warn(f'parallel lines of paths {a[0]} and {b[0]} only {abs(a[2] - b[2]):.1f}px apart (want 13.5)')
    # ---- content
    links = set(doc.links())
    for n in sorted(boxes):
        if not any(h and (h.endswith('/issues/%d' % n) or h.endswith('/pull/%d' % n)) for h in links):
            fail(f'#{n} has no link')
    have = _pill_boxes(doc, boxes)
    p('new pills %d' % len(have))
    if old is not None:
        ob, nb = set(old.boxes()), set(boxes)
        if ob != nb:
            p('note: boxes added %s removed %s' % (sorted(nb - ob), sorted(ob - nb)))
        kept = _pill_boxes(old, old.box_rects())
        import new_revision, svgmeta
        since = (svgmeta.read(doc) or {}).get('newSince')
        r0, r1 = svgmeta.boxes(old), svgmeta.boxes(doc)
        changed = {n for n in ob & nb if since and new_revision.state_changed(r0[n]['github'], r1[n]['github'], since)}
        added = nb - ob
        want = added | changed                # added, or its state changed in the window before the run (new_revision.state_changed)
        if keep_new:                  # the user asked to keep the old pills: the pills of the old file stay, and every added box has one
            if not (want <= have and have <= want | kept):
                fail(f'new pills on {sorted(have)}: expected the added and changed boxes {sorted(want)} plus the kept ones {sorted(kept)}')
        elif have != want:
            fail(f'new pills on {sorted(have)}, but the boxes added since the previous revision, or whose state changed since '
                 f'{since}, are {sorted(want)} (a new revision drops the old pills; keep them only when the user asked to)')
    cols = sorted({round(b[0]) for b in boxes.values()})
    p('column gaps %s' % [cols[i + 1] - cols[i] - 260 for i in range(len(cols) - 1)])
    cw, ch = (int(v) for v in doc.size())
    p('canvas %d x %d' % (cw, ch))
    if ch >= 2 * cw or cw >= 2 * ch:
        p('NOTE aspect %.1f:1 (%s): ask the user about the layout before going on' % (max(cw, ch) / min(cw, ch), 'tall' if ch > cw else 'wide'))
    # ---- largest empty rectangle (boxes, frames and the legend count as occupied), 10px grid
    leg = doc.legend_rect()
    occ = list(boxes.values()) + frames + ([leg] if leg else [])
    ncols, nrows = cw // G, ch // G
    grid = [[0] * ncols for _ in range(nrows)]
    for (ox, oy, ow, oh) in occ:
        for gy in range(max(0, int(oy // G)), min(nrows, int((oy + oh) // G) + 1)):
            for gx in range(max(0, int(ox // G)), min(ncols, int((ox + ow) // G) + 1)):
                grid[gy][gx] = 1
    top = min(oy for (_ox, oy, _ow, _oh) in occ)      # the title and header lines sit above the first box or frame
    for gy in range(min(nrows, int(top // G))):
        grid[gy] = [1] * ncols
    best, heights = (0, 0, 0, 0), [0] * ncols
    for gy in range(nrows):
        heights = [0 if grid[gy][gx] else heights[gx] + 1 for gx in range(ncols)]
        stack = []
        for gx in range(ncols + 1):
            h = heights[gx] if gx < ncols else 0
            start = gx
            while stack and stack[-1][1] >= h:
                sx, sh = stack.pop()
                area = sh * (gx - sx)
                if area > best[0]:
                    best = (area, sx, gy - sh + 1, (gx - sx, sh))
                start = sx
            stack.append((start, h))
    if leg:
        lx, ly, lw, lh = leg
        right = max(bx + bw for (bx, by, bw, bh) in list(boxes.values()) + frames)       # the farthest right edge of the nodes
        if ly > 300 or lx + lw < right - 20:
            warn(f'legend right edge {lx + lw:.0f} (top {ly:.0f}) should be in the top row and reach the farthest right node edge {right:.0f}: move it to the top right of the chart')
    if best[0]:
        p(f'largest empty rectangle {best[3][0] * G}x{best[3][1] * G}px at ({best[1] * G},{best[2] * G})')
    # ---- what the file keeps about itself (svgmeta.py): each box's frame and GitHub record, each arrow's two boxes and kind, the block
    import svgmeta
    for lvl, msg in svgmeta.problems(doc):
        (fail if lvl == 'error' else warn)('metadata: ' + msg)
    # ---- a "Blocked by" line names ONE blocker; it is bold while the box and that blocker are open, struck once either is closed
    #      (rules.blocked_notes; refresh_meta.py --apply rewrites them). The states come from the records the file keeps.
    import svg_state as ss
    recs = {n: (r.get('github') or {}) for n, r in svgmeta.boxes(doc).items()}
    is_open = lambda n: (recs[n]['state'] in ('open', 'draft')) if recs.get(n, {}).get('state') else None
    stated = ss.blocks_stated(doc)
    for pop, groups in ((False, bxs), (True, pops)):
        for n, g in groups.items():
            for t in ss.kids(g, 'text', 'note'):
                txt = dom.visible(t).strip()
                if re.match(r'was blocked by\b', txt, re.I):
                    fail('#%d%s: "%s" is the old form: a block that is over is a struck "Blocked by" line (refresh_meta.py --apply)'
                         % (n, ' (pop-up)' if pop else '', txt[:60]))
                    continue
                if not re.match(r'blocked by\b', txt, re.I):
                    continue
                clause = re.split(r'[(:]', txt, maxsplit=1)[0]
                named = [int(x) for x in re.findall(r'#(\d+)', clause)]
                where = '#%d%s: "%s"' % (n, ' (pop-up)' if pop else '', txt[:60])
                if len(named) > 1:
                    fail('%s names %d blockers: one line per blocker (refresh_meta.py --apply)' % (where, len(named)))
                    continue
                styled = [s.get('style') for s in t if dom.tag(s) == 'tspan' and (s.text or '').startswith('Blocked by')]
                bold, struck = 'font-weight:700' in styled, 'text-decoration:line-through' in styled
                bh = ss.blocker_holds(n, named[0], recs, stated) if named else None
                holds = None if bh is None or is_open(n) is None else (is_open(n) and bh)
                if holds is None:
                    continue
                if holds and not bold:
                    fail('%s: the block holds (both open), so the line is bold (refresh_meta.py --apply)' % where)
                elif not holds and not struck:
                    fail('%s: the block is over (%s), so the line is struck, not bold (refresh_meta.py --apply)'
                         % (where, 'the box is closed' if not is_open(n) else '#%d is closed' % named[0] if not is_open(named[0])
                            else 'GitHub no longer links #%d as a blocker and no arrow states it' % named[0]))
    import reroute                     # an arrow between two boxes of one frame stays inside it (route.py; an almost hard rule)
    for a, b in reroute.leaves_frame(doc):
        fail('arrow #%d -> #%d leaves the frame its two boxes are in: reroute.py IN OUT %d>%d routes it inside (the frame grows when it '
             'needs room); when that says "no path", drop the arrow with svgmeta.py drop IN %d %d "reason"' % (a, b, a, b, a, b))
    import rules
    for a, b, k, why in rules.far_low(doc):      # a far low arrow from closed work is not drawn (rules.far_low)
        warn('far low arrow #%d %s #%d: %s; rules.py prune drops it into "nopath"' % (a, k, b, why))
    import ports                       # two arrows of one side of a box that cross each other: never needed (ports.py)
    for e, f in ports.crossing_pairs(doc):
        warn('#%d -> #%d and #%d -> #%d: both on the %s side of #%d, and they cross each other'
             % (e.arrow.a, e.arrow.b, f.arrow.a, f.arrow.b, e.side, e.box))
    for f in rules.review(doc):        # arrows a person should look at again: asked, never failed (rules.py review)
        p('ASK %s: %s' % (f['check'], f['message']))
    p('WARNS %d' % count['warns'])
    p('FAILS %d' % count['fails'])
    return out, count['fails'], count['warns']


if __name__ == '__main__':
    files = [a for a in sys.argv[1:] if not a.startswith('--')]
    if not files:
        sys.exit(__doc__)
    lines, fails, _ = check(dom.load(files[0]), dom.load(files[1]) if len(files) > 1 else None, '--keep-new' in sys.argv)
    print('\n'.join(lines))
    sys.exit(1 if fails else 0)
