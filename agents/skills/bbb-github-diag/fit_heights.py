#!/usr/bin/env python3
"""Shrink every collapsed box to the height its drawn arrows need, keeping its top edge where it is. Nothing else moves.

usage: fit_heights.py IN.svg OUT.svg [--force] [--only N,N]

--only N,N shrinks only these boxes; every other box keeps its height (the user names the boxes to collapse more).

Why: layout.py sizes a box before any arrow is routed, so it reserves room on the sides of a collapsed box for the arrows the router
will add (36px each, see layout.plan). That is an estimate; once the arrows are drawn, the room that was not used is given back here.

For each collapsed box: the new height is the largest of its least collapsed height (collapse.HC, or collapse.HC_TWO when the first line
needed a second line), what each side needs for the arrows that end on it (24px plus 20px per arrow after the first, the rule of
layout.min_height for a collapsed box), and what holds the ends of its straight arrows, which do not move (the layout made them
straight). The end of a bent arrow that falls outside the shorter side moves to the nearest free place on it, and the straight stretch
into it moves with it; an end on the bottom moves up with the bottom edge (its vertical stretch gets longer); an end on the top does
not move. Then, as compact.py does: model.repair() routes again only the arrows
the change left invalid (an end on no box, a run through a box, a run closer than 14px to another arrow), hops.py redoes the jump arcs,
and model.relabel() puts each label back on a good stretch of its own arrow. When the result has more invalid arrows than the input,
nothing is written (exit 1), unless --force. The pop-ups do not change: they are full copies drawn over the picture.

build.py runs fit() after routing, so a new diagram never keeps the reserved room.
"""
import collections, os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collapse, dom, draw, hops, model, svgmeta


ON_ARROW = 12.0          # a label centre this close to an arrow's path sits on it (labels are drawn on their own arrow)


def side_need(k):
    """Least collapsed-box height for k arrow ends on one side (layout.min_height for a collapsed box)."""
    return 24 + 20 * max(k - 1, 0)


def straight(pts):
    """The corner points of an orthogonal path: points on a straight run (left by jump arcs) are dropped."""
    out = []
    for p in pts:
        if len(out) >= 2 and (out[-2][0] == out[-1][0] == p[0] or out[-2][1] == out[-1][1] == p[1]):
            out[-1] = p
        elif not out or p != out[-1]:
            out.append(p)
    return out


MARGIN = 12.0       # an arrow end keeps this far from the top and bottom corners of a side
GAP = 20.0          # and this far from the next end on the same side (layout.attach for a collapsed box)


def shrink(doc, keep=()):
    """Move the arrow ends and shorten the boxes, in doc. Returns ([(box, old height, new height)], [path elements changed]). No
    repair here. A straight arrow (two points) keeps both ends where they are, so it stays straight: the box keeps the height that
    holds them. The end of a bent arrow moves only when it falls outside the shorter side, to the nearest free place (GAP from the
    other ends), and the straight stretch that comes into it moves with it. Boxes in `keep` keep their height."""
    sc, _ = model.read(doc)
    els = doc.arrows()
    ends = collections.defaultdict(list)                    # box -> [(arrow index, 0 or -1, side)]
    for i, p in enumerate(els):
        pts = sc.arrows[i]
        for k in (0, -1):
            for n, r in sc.boxes.items():
                s = model._side(pts[k], r)
                if s:
                    ends[n].append((i, k, s))
                    break
    paths = {}                                              # arrow index -> corner points, as changed so far
    get = lambda i: paths.setdefault(i, straight(sc.arrows[i]))
    changed = []
    groups = doc.boxes()
    for n in sorted(groups):
        g = groups[n]
        if not dom.is_collapsed(g) or n in keep:
            continue
        x, y, _, bh = dom.box_rect(g)
        base = collapse.HC_TWO if collapse.two_lines(g) else collapse.HC
        count = collections.Counter(s for _, _, s in ends[n])
        side = {'L': [], 'R': []}                            # (y of the end, arrow, end, fixed)
        for i, k, s in ends[n]:
            if s in side:
                pts = get(i)
                side[s].append((pts[0 if k == 0 else -1][1], i, k, len(pts) == 2))
        fixed_low = max([ey - y + MARGIN for es in side.values() for ey, _, _, f in es if f] + [0])
        new_h = float(round(max(base, side_need(count['L']), side_need(count['R']), fixed_low)))
        if new_h >= bh - 0.5:
            continue
        lo, hi = y + MARGIN, y + new_h - MARGIN
        for s, es in side.items():
            taken = [ey for ey, _, _, f in es if f or lo <= ey <= hi]
            for ey, i, k, f in sorted(es, key=lambda e: abs(e[0] - (lo + hi) / 2)):
                if f or lo <= ey <= hi:
                    continue
                slots = [lo + 2 * q for q in range(int((hi - lo) / 2) + 1)]
                free = [v for v in slots if all(abs(v - t) >= GAP for t in taken)]
                if not free:
                    new_h += GAP                            # no room left on this side: keep one more slot
                    hi += GAP
                    free = [hi]
                ny = min(free, key=lambda v: abs(v - ey))
                taken.append(ny)
                pts = get(i)
                kk = 0 if k == 0 else len(pts) - 1
                nb = 1 if kk == 0 else len(pts) - 2
                if abs(pts[nb][1] - pts[kk][1]) < 0.5:     # the horizontal stretch into the end moves with it
                    pts[nb] = (pts[nb][0], ny)
                pts[kk] = (pts[kk][0], ny)
        if new_h >= bh - 0.5:
            continue
        for i, k, s in ends[n]:
            if s == 'B':
                pts = get(i)
                kk = 0 if k == 0 else len(pts) - 1
                pts[kk] = (pts[kk][0], y + new_h)
        changed.append((n, bh, new_h))
    for i, pts in paths.items():
        dom.set_points(els[i], straight(pts))
    for n, _, h in changed:
        collapse.set_height(doc, n, h)
    return changed, [els[i] for i in sorted(paths)]


def fit(doc, tries=4, only=None):
    """shrink(), then repair, jump arcs and labels, on a copy of doc per try. When a moved arrow is left with no stretch for its label
    (20px of shaft each side), the boxes at its two ends keep their height and the whole step runs again from the input, at most
    `tries` times. The last try is kept in doc. `only`: the boxes that may shrink (None: all). Returns (changed, rerouted, problems,
    invalid before, invalid after, kept)."""
    import route
    before = model.repair(doc, count_only=True)[0]
    keep = set() if only is None else set(doc.boxes()) - set(only)
    t, changed, rerouted, bad, failed = doc, [], 0, [], []
    for _ in range(tries):
        t = doc.copy()
        changed, moved = shrink(t, keep)
        if not changed:
            return [], 0, [], before, before, keep
        hops.add_hops(t)
        rerouted, bad = model.repair(t)
        hops.add_hops(t)
        moved = [p for p in moved if p in t.arrows()]
        _, failed = model.relabel(t, hop_pad=20, redo=moved)     # the labels of the arrows that moved, placed again
        dist = lambda p, x, y: min([abs(c - (y if o == 'h' else x)) + max(0, lo - (x if o == 'h' else y), (x if o == 'h' else y) - hi)
                                    for o, c, lo, hi in route.segments(dom.points(p))] or [1e18])
        short = [(x, y) for x, y, why in failed if ('shaft' in why or 'straight stretch' in why)   # relabel reports every label;
                 and min([dist(p, x, y) for p in moved] or [1e18]) <= ON_ARROW]                    # only those on a moved arrow count
        if not short:
            break
        sc, _ = model.read(t)
        shortened = {c[0] for c in changed}
        words = {(round(cx), round(cy)): dom.label_word(lab) for lab in t.labels() for cx, cy in [dom.label_centre(lab)]}
        grown = set()
        for x, y in short:                                  # the moved arrow of that label's word nearest to it; the shortened box at its ends
            word = min(words.items(), key=lambda kv: abs(kv[0][0] - x) + abs(kv[0][1] - y))[1] if words else None
            mine = [p for p in moved if (dom.key(p) or (0, 0, word))[2] == word] or list(moved)
            if not mine:
                continue
            pts = dom.points(min(mine, key=lambda p: dist(p, x, y)))
            grown |= {n for q in (pts[0], pts[-1]) for n, r in sc.boxes.items() if model._side(q, r)} & shortened
        if not grown - keep:
            break
        keep |= grown
    doc.take(t)
    after = model.repair(doc, count_only=True)[0]
    return changed, rerouted, bad + ['label near (%d,%d): %s' % f for f in failed], before, after, keep


def main():
    argv = sys.argv[1:]
    only = None
    if '--only' in argv:
        k = argv.index('--only')
        only = {int(n) for n in argv[k + 1].split(',')}
        del argv[k:k + 2]
    args = [a for a in argv if not a.startswith('--')]
    if len(args) != 2:
        sys.exit(__doc__)
    doc = dom.load(args[0])
    changed, rerouted, problems, before, after, kept = fit(doc, only=only)
    kept -= set(doc.boxes()) - only if only else set()      # report only the named boxes that kept their height for a label
    if after > before and '--force' not in sys.argv:
        print('REFUSED: fitting would leave %d arrows invalid (%d before). Nothing written.' % (after, before))
        for p in problems:
            print('PROBLEM', p)
        sys.exit(1)
    doc.write(args[1])
    print('%d collapsed boxes shortened by %.0fpx in all; %d arrows routed again%s' % (len(changed), sum(o - h for _, o, h in changed), rerouted,
          '; kept their height for a label: %s' % ' '.join('#%d' % n for n in sorted(kept)) if kept else ''))
    for n, o, h in changed:
        print('  #%d: %.0f -> %.0f' % (n, o, h))
    for p in problems:
        print('PROBLEM', p)
    print('next: check_diag.py %s' % args[1])


if __name__ == '__main__':
    main()
