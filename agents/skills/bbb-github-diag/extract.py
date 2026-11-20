#!/usr/bin/env python3
"""Cut an extract out of a finished diagram: keep some boxes where they are, with the arrows between them; drop everything else.

usage: extract.py IN.svg OUT.svg --keep N,N,... [--title TEXT] [--tab-title TEXT] [--compact [ANCHOR]] [--no-legend]

Built by selecting from the finished diagram, never by drawing again (SKILL.md, "Extracts"): every kept box, pop-up, link, label and arrow
route is the one the user saw and approved.
1. Every arrow with an end on a box that is not kept goes, with its label (dom.Doc.remove_arrow). Arrows between kept boxes stay as they are.
2. The boxes that are not kept go, with their pop-ups and hover rules (collapse.remove_boxes).
3. A frame that holds no kept box goes, with its title. A frame that lost boxes shrinks to what it still holds: its kept boxes and the
   arrows that run between two of them, plus the frame's old margins on each side, never beyond its old border (so it cannot run
   into a neighbour). A frame that lost nothing is not touched.
4. Jump arcs and red crosses are redone (hops.py), the canvas shrinks to what is left (the header and the legend stay where they are),
   and the page scripts are the skill's current ones (refresh_scripts.py).
--title replaces the text of the page title (the first line of the header) and of the browser tab (the <title> under the root);
--tab-title gives the tab its own text. --no-legend leaves out the "How to read this graph" block
(the user asked for it when the legend sat over arrows; a handout for someone who knows the work may not need it).
A number in --keep that is not a box of IN is printed and skipped. Run check_diag.py OUT.svg afterwards.
"""
import os, re, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collapse, dom, draw, hops, model, move, refresh_scripts, route, svgmeta


def extract(doc, keep, title=None, no_legend=False, tab_title=None):
    """Cut the extract out of doc (module docstring). Changes doc; returns report lines."""
    report = []
    box0 = doc.box_rects()                                 # the boxes as the full diagram has them (old frame margins)
    missing = sorted(n for n in keep if n not in box0)
    keep = set(keep) - set(missing)
    for n in missing:
        report.append('not in the diagram, skipped: #%d' % n)
    where0 = svgmeta.drawn_frames(doc)
    # 1. arrows with an end outside the kept set, with their labels
    for p in doc.arrows():
        at = dom.key(p)
        if not at or at[0] not in keep or at[1] not in keep:
            doc.remove_arrow(p)
    # 2. boxes
    collapse.remove_boxes(doc, sorted(n for n in box0 if n not in keep))
    # 3. frames
    box = doc.box_rects()
    arrows = [(dom.key(p), route.straight(dom.points(p))) for p in doc.arrows() if dom.key(p)]
    for f in doc.frames():
        name = dom.frame_name(f)
        had = [n for n, nm in where0.items() if nm == name]
        now = [n for n in had if n in keep]
        if not now:
            doc.frames_g.remove(f)
            report.append('frame dropped (no kept box): %s' % name)
            continue
        if len(now) == len(had):
            report.append('frame kept whole: %s (%d boxes)' % (name, len(now)))
            continue
        xs, ys = [], []
        for n in now:
            bx, by, bw, bh = box[n]
            xs += [bx, bx + bw]
            ys += [by, by + bh]
        for at, pts in arrows:
            if at[0] in now and at[1] in now:
                xs += [x for x, _ in pts]
                ys += [y for _, y in pts]
        # the old margins: from the old frame border to its old boxes, each side
        x, y, w, h = dom.frame_rect(f)
        ob = [box0[n] for n in had]
        ml = min(MARGIN, min(b[0] for b in ob) - x)              # capped: an old frame may have kept room for boxes that are gone
        mr = min(MARGIN, x + w - max(b[0] + b[2] for b in ob))
        mt = min(b[1] for b in ob) - y                             # the top margin holds the frame title: kept as it was
        mb = min(MARGIN, y + h - max(b[1] + b[3] for b in ob))
        nx0, ny0 = max(x, min(xs) - ml), max(y, min(ys) - mt)
        nx1, ny1 = min(x + w, max(xs) + mr), min(y + h, max(ys) + mb)
        dom.set_frame_rect(f, (nx0, ny0, nx1 - nx0, ny1 - ny0))
        report.append('frame shrunk: %s (%d of %d boxes)' % (name, len(now), len(had)))
    if no_legend and doc.legend_g is not None:             # the legend group stays (empty), so later steps still find its place
        doc.legend_g[:] = []
        report.append('legend left out')
    report += draw.set_header(doc, None)                   # no lines on which way arrows run (header, legend)
    # 4. arcs, crosses, title, canvas, scripts
    hops.add_hops(doc)
    if title:
        h1 = next((t for t in doc.root if dom.tag(t) == 'text' and t.get('class') == 'h1'), None)
        if h1 is not None:
            h1[:] = []
            h1.text = title
    tab = tab_title or title
    if tab:                                                 # the browser tab: the <title> right under the root <svg>
        tt = doc.root.find(dom.T('title'))
        if tt is not None:
            tt.text = tab
    box = doc.box_rects()
    frames = [dom.frame_rect(f) for f in doc.frames()]
    right = [b[0] + b[2] for b in box.values()] + [f[0] + f[2] for f in frames]
    bottom = [b[1] + b[3] for b in box.values()] + [f[1] + f[3] for f in frames]
    rects = [dom.rect_of(r) for r in doc.legend_g.iter(dom.T('rect'))] if doc.legend_g is not None else []
    if rects:                                               # the legend keeps its top; its right edge moves to the drawing's
        dx = max(right) - max(x + w for x, _, w, _ in rects)
        if dx < 0:
            dom.shift(doc.legend_g, dx, 0)
            rects = [(x + dx, y, w, h) for x, y, w, h in rects]
        right += [x + w for x, _, w, _ in rects]
        bottom += [y + h for _, y, _, h in rects]
    W, H = int(max(right) + 60), int(max(bottom) + 60)
    doc.set_size(W, H)
    meta = svgmeta.read(doc)                                # entries about two boxes need both boxes in the extract
    if meta:
        for key in ('nopath', 'accepted'):
            before = meta.get(key) or []
            meta[key] = [e for e in before if not (isinstance(e, dict) and 'from' in e) or (e['from'] in keep and e.get('to') in keep)]
            if len(meta[key]) < len(before):
                report.append('metadata: %d %s entries name a box outside the extract, dropped' % (len(before) - len(meta[key]), key))
        svgmeta.write(doc, meta)
    report.append('canvas %dx%d, %d boxes, %d arrows' % (W, H, len(box), len(doc.arrows())))
    refresh_scripts.refresh(doc)
    return report


MARGIN = 60          # the most a shrunk frame keeps between its boxes and its left, right and bottom border

# --compact: the anchor frame moves whole to the top-left; the other frames (satellites) are drawn again, compact, right of it and below it
LEFT = 40            # the anchor frame's left edge
GAP = 260            # between the anchor frame and the satellites: the channel for the arrows that join them
FGAP = 60            # between two satellite frames
COLGAP = 200         # between two columns of boxes inside a satellite (SKILL.md: about 200px between neighbours)
ROWGAP = 50          # between two boxes of one column
FTOP, FSIDE, FBOTTOM = 60, 60, 40   # satellite frame margins (the top one holds the title)


def _columns(nums, edges, y_of):
    """Columns of a satellite: the longest chain of its own arrows that reaches each box (layout.py's rule, in small); in a column, boxes
    in the order of y_of (the mean height of the anchor boxes they join, so their arrows cross less)."""
    col = {n: 0 for n in nums}
    for _ in range(len(nums)):
        changed = False
        for a, b in edges:
            if col[b] < col[a] + 1 and col[a] + 1 < len(nums):
                col[b], changed = col[a] + 1, True
        if not changed:
            break
    cols = {}
    for n in nums:
        cols.setdefault(col[n], []).append(n)
    return [sorted(cols[c], key=y_of) for c in sorted(cols)]


def compact(doc, anchor=None):
    """Run on an extract (after extract()): the anchor frame moves whole to the top left, the other frames are drawn again compact
    beside and below it, and their arrows are routed again. Changes doc; returns report lines."""
    report = []
    box = doc.box_rects()
    where = svgmeta.drawn_frames(doc)
    frames = doc.frames()
    members = {dom.frame_name(f): [n for n in box if where.get(n) == dom.frame_name(f)] for f in frames}
    held = [f for f in frames if members[dom.frame_name(f)]]
    if not held:
        return ['--compact: no frame holds a kept box, so there is no anchor frame; the extract is left as cut']
    A = next((f for f in held if anchor and dom.frame_name(f).startswith(anchor)), None) or max(held, key=lambda f: len(members[dom.frame_name(f)]))
    an = dom.frame_name(A)
    ax, ay, aw, ah = dom.frame_rect(A)
    inside = set(members[an])
    arrows = [(p, dom.key(p)) for p in doc.arrows() if dom.key(p)]
    # 1. the anchor frame and all it holds (boxes, pop-ups, its own arrows and their labels) move as one piece
    hdr = [dom.num(t, 'y') for t in doc.root if dom.tag(t) == 'text' and t.get('class') in ('h1', 'h2')]
    dx, dy = LEFT - ax, (max(hdr) if hdr else 0) + 50 - ay
    dom.shift(A, dx, dy)
    for n in inside:
        doc.move_box(n, dx, dy)
    for p, at in arrows:
        if at[0] in inside and at[1] in inside:
            dom.shift(p, dx, dy)
            lab = doc.label_of(p)
            if lab is not None:
                dom.shift(lab, dx, dy)
    ax0, ay0, ax1, ay1 = LEFT, ay + dy, LEFT + aw, ay + dy + ah
    report.append('anchor frame moved whole to (%d, %d): %s (%d boxes)' % (ax0, ay0, an, len(inside)))
    # 2. the satellites, drawn again: a compact layout of each, then the frames right of the anchor, then below it
    box = doc.box_rects()
    ycentre = {n: box[n][1] + box[n][3] / 2 for n in inside}
    sats = []
    free = [n for n in box if not where.get(n)]                # boxes in no frame: a group like a satellite, drawn without a frame
    for f, nums in [(f, members[dom.frame_name(f)]) for f in held if f is not A] + ([(None, free)] if free else []):
        own = [(a, b) for _, (a, b, _) in arrows if a in nums and b in nums]
        link = {n: [ycentre[o] for _, (a, b, _) in arrows for o in ((b,) if a == n else (a,) if b == n else ()) if o in ycentre] for n in nums}
        cols = _columns(nums, own, lambda n: (sum(link[n]) / len(link[n]) if link[n] else 1e9, box[n][1]))
        pos, x = {}, FSIDE
        for c in cols:
            y = FTOP
            for n in c:
                pos[n] = (x, y)
                y += box[n][3] + ROWGAP
            x += max(box[n][2] for n in c) + COLGAP
        w = max(x - COLGAP + FSIDE, (collapse.tw(dom.frame_name(f), 15) + 2 * FSIDE) if f is not None else 0)   # never narrower than its title
        h = max(pos[n][1] + box[n][3] for n in nums) + FBOTTOM
        weight = sum(len(link[n]) for n in nums)
        sats.append(dict(f=f, pos=pos, w=w, h=h, weight=weight))
    sats.sort(key=lambda s: -s['weight'])                     # the most joined to the anchor go nearest its top-right
    # the legend first, at the top of the right column
    leg = None
    rr = [dom.rect_of(r) for r in doc.legend_g.iter(dom.T('rect'))] if doc.legend_g is not None else []
    if rr:
        lx, ly = min(r[0] for r in rr), min(r[1] for r in rr)
        leg = (lx, ly, max(r[0] + r[2] for r in rr) - lx, max(r[1] + r[3] for r in rr) - ly)
    rx, ry = ax1 + GAP, ay0
    if leg:
        dom.shift(doc.legend_g, rx - leg[0], ry - leg[1])
        ry += leg[3] + FGAP
    bx, by = ax0, ay1 + GAP
    moves, col_right = {}, rx
    for s in sats:
        f = s['f']
        if ry + s['h'] <= ay1 + GAP / 2:                      # the right column, as far down as the anchor frame reaches
            fx, fy = rx, ry
            ry += s['h'] + FGAP
            col_right = max(col_right, rx + s['w'])
        else:                                                  # then the row below
            fx, fy = bx, by
            bx += s['w'] + FGAP
        if f is not None:
            dom.set_frame_rect(f, (fx, fy, s['w'], s['h']))
        for n, (px, py) in s['pos'].items():
            moves[n] = (fx + px, fy + py)
        report.append('satellite drawn again at (%d, %d), %dx%d: %s (%d boxes)' % (fx, fy, s['w'], s['h'], dom.frame_name(f) if f is not None
                                                                                    else '(boxes in no frame)', len(s['pos'])))
    if leg and col_right > rx + leg[2]:                        # the legend's right edge on the right column's (check_diag.py: top right)
        dom.shift(doc.legend_g, col_right - rx - leg[2], 0)
        rx = col_right - leg[2]
    # 3. every arrow with an end on a satellite box is routed again in the new picture (move.py: the most important first), then
    #    one improve pass over them (reroute.py: a cheaper path, a jog under 30px counts against a path)
    routed, failed, _ = move.move(doc, moves)
    import reroute
    hops.add_hops(doc, marks=False)
    better, _ = reroute.reroute(doc, [(a, b) for a, b, _, _ in routed], improve=True)
    if better:
        report.append('%d of them improved by a second pass' % len(better))
    hops.add_hops(doc)
    _, bad = model.relabel(doc, hop_pad=20)
    report.append('%d arrows routed again, %d with no path (left out, in nopath)' % (len(routed), len(failed)))
    for a, b, why in failed:
        report.append('NO PATH #%d -> #%d: %s' % (a, b, why))
    for x, y, why in bad:
        report.append('label near (%d,%d): %s' % (x, y, why))
    box = doc.box_rects()
    frames = [dom.frame_rect(f) for f in doc.frames()]
    right = [b[0] + b[2] for b in box.values()] + [f[0] + f[2] for f in frames] + ([rx + leg[2]] if leg else [])
    bottom = [b[1] + b[3] for b in box.values()] + [f[1] + f[3] for f in frames] + ([ay0 + leg[3]] if leg else [])
    for p in doc.arrows():
        pts = dom.points(p)
        right += [x for x, _ in pts]
        bottom += [y for _, y in pts]
    W, H = int(max(right) + 60), int(max(bottom) + 60)
    report.append('canvas %dx%d' % (W, H))
    doc.set_size(W, H)
    refresh_scripts.refresh(doc)
    return report


def main():
    argv = sys.argv[1:]
    if '--keep' not in argv or len(argv) < 4:
        sys.exit(__doc__)
    keep = [int(x.lstrip('#')) for x in re.split(r'[,\s]+', argv[argv.index('--keep') + 1]) if x]
    title = argv[argv.index('--title') + 1] if '--title' in argv else None
    anchor = argv[argv.index('--compact') + 1] if '--compact' in argv and argv.index('--compact') + 1 < len(argv) \
        and not argv[argv.index('--compact') + 1].startswith('--') else None
    pos = [a for i, a in enumerate(argv) if not a.startswith('--') and (i == 0 or argv[i - 1] not in ('--keep', '--title', '--compact', '--tab-title'))]
    src, out = pos[0], pos[1]
    doc = dom.load(src)
    tab = argv[argv.index('--tab-title') + 1] if '--tab-title' in argv else None
    report = extract(doc, keep, title, '--no-legend' in argv, tab)
    if '--compact' in argv:
        report += compact(doc, anchor)
    doc.write(out)
    for r in report:
        print(r)
    print('next: check_diag.py %s' % out)


if __name__ == '__main__':
    main()
