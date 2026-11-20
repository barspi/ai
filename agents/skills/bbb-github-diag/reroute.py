#!/usr/bin/env python3
"""Route again some arrows of a diagram, in the diagram as it is. Boxes and the other arrows do not move.

usage: reroute.py IN.svg OUT.svg (A>B ...|--frame-leavers|--in-frame WORDS|--improve [N]) [--force]

--in-frame WORDS takes every arrow whose two boxes lie inside the one dotted frame whose title contains WORDS (case is ignored; more
than one such frame is an error). Use it after a frame was compacted, to route its inner arrows again. With --improve, only the
arrows named (A>B, --in-frame, --frame-leavers) are tried, so the rest of the picture keeps its routes.
--improve [N] takes every drawn arrow (or only the named ones), the most costly first (route.path_cost: steps, bends, crossings, frame borders, in the picture
with the other arrows), and keeps a new path only when it costs less than the old one and is not crazier (route.crazy); N passes (default 2: an arrow that improved can
free a channel for one tried before it). Use it after the routing rules change, or after boxes moved, to let every arrow take the
routes that opened up. It never makes an arrow worse by that measure, and it never touches a pinned arrow.
--pin A>B ... / --unpin A>B ...: mark (or unmark) arrows whose route the user chose (`data-pinned="1"` on the path, svgmeta.pin);
nothing is routed. move.py pins every arrow named in its --sides or --reroute.
A>B names one drawn arrow by its two boxes (its data-from and data-to, svgmeta.py). --frame-leavers takes every arrow whose two boxes are
in the same frame but whose path leaves that frame (check_diag.py fails them). They are taken out with their labels and
model.route_arrows routes them again in the picture as it is now: an arrow inside one frame never leaves it (the frame grows down when
it has no room, frames.grow), and each path leaves room for its label where one of the cheapest paths can. Then the jump arcs and every
label that sits badly are redone (model.finish). An arrow that finds no path keeps its old one and is printed. Nothing is written when the result has more invalid arrows than the input (exit 1), unless --force.
The diagram is read once into a document (dom.py), changed in memory and written once.
"""
import copy, os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dom, draw, hops, model, route, svgmeta


def leaves_frame(doc):
    """(a, b) of every drawn arrow whose two boxes share a frame while some point of its path is outside that frame."""
    sc, _ = model.read(doc)
    out = []
    for p, pts in zip(doc.arrows(), sc.arrows):
        at = dom.key(p)
        if not at or at[0] not in sc.boxes or at[1] not in sc.boxes:
            continue
        fr = route.common_frame(sc, at[0], at[1])
        if fr and any(not (fr[0] - 1 <= x <= fr[0] + fr[2] + 1 and fr[1] - 1 <= y <= fr[1] + fr[3] + 1) for x, y in pts):
            out.append(at[:2])
    return out


def in_frame(doc, words):
    """(a, b) of every drawn arrow whose two boxes lie inside the dotted frame whose title contains `words`."""
    hit = [f for f in doc.frames() if words.lower() in dom.frame_name(f).lower()]
    if len(hit) != 1:
        sys.exit('--in-frame %r: %d frames have it in their title: %s' % (words, len(hit), '; '.join(dom.frame_name(f)[:60] for f in hit)))
    fx, fy, fw, fh = dom.frame_rect(hit[0])
    boxes = doc.box_rects()

    def inside(n):
        b = boxes.get(n)
        return b and fx <= b[0] and b[0] + b[2] <= fx + fw and fy <= b[1] and b[1] + b[3] <= fy + fh
    out = []
    for p in doc.arrows():
        at = dom.key(p)
        if at and inside(at[0]) and inside(at[1]) and at[:2] not in out:
            out.append(at[:2])
    return out


def costs(doc):
    """{(a, b): path_cost} of every drawn arrow whose two boxes are drawn, each measured against the other arrows."""
    sc, _ = model.read(doc)
    out = {}
    for p, pts in zip(doc.arrows(), sc.arrows):
        at = dom.key(p)
        if at and at[0] in sc.boxes and at[1] in sc.boxes:
            out[at[:2]] = route.path_cost(sc, pts, at[0], at[1])
    return out


def bends_of(doc):
    """{(a, b): (bends, corner points)} of every drawn arrow."""
    out = {}
    for p in doc.arrows():
        at = dom.key(p)
        if at:
            q = route.straight(dom.points(p))
            out[at[:2]] = (len(q) - 2, tuple(q))
    return out


def _arrows_of(doc, pairs):
    """{(a, b): [path elements]} of the drawn arrows with these ends."""
    out = {tuple(p): [] for p in pairs}
    boxes = None
    for p in doc.arrows():
        at = model.arrow_at(p)
        if at is None:
            boxes = boxes if boxes is not None else doc.box_rects()
            at = model.arrow_at(p, boxes)
        if at and at[:2] in out:
            out[at[:2]].append(p)
    return out


crazier = route.crazier          # --improve never keeps a path that is crazy and crazier than the old one (route.crazier)


def reroute(doc, pairs, improve=False):
    """Changes doc; returns (done [(a, b, bends, short label, old bends)], failed [(a, b, why)]).
    Without improve: the arrows are taken out with their labels and model.route_arrows routes them again (an arrow inside one frame
    never leaves it; the frame grows when it has no room); an arrow with no path keeps its old markup.
    improve: one arrow at a time, a new path is kept only when route.path_cost says it costs less than the old one and it is not
    crazier (crazier()); frames never grow."""
    found = _arrows_of(doc, pairs)
    failed = [(a, b, '%d drawn arrows with these ends' % len(v)) for (a, b), v in found.items() if len(v) != 1]
    one = [(p, v[0]) for p, v in found.items() if len(v) == 1]
    if not improve:
        bends0 = {p: len(route.straight(dom.points(el))) - 2 for p, el in one}
        pend = model.take_out(doc, [el for _, el in one])
        res = model.route_arrows(doc, pend, keep_old=True)
        failed += [(a, b, why + ': the old one stays') for a, b, _, why in res.failed]
        failed += [(a, b, why) for a, b, _, why in res.noted]       # not drawn, in "nopath" already (model.route_arrows)
        for g in res.grown:
            print('frame "%s" inflated (%s) to make room for an arrow' % g)
        return [(a, b, bends, not room, bends0.get((a, b), 0)) for a, b, bends, room in res.routed], failed
    done = []
    for (a, b), _ in one:
        el = _arrows_of(doc, [(a, b)])[(a, b)][0]
        if svgmeta.is_pinned(el):                          # the user chose this route
            continue
        old_pts = dom.points(el)
        (p,) = model.take_out(doc, [el])
        sc = model.scene(doc)
        res = route.route_labelled(sc, a, b, p.kind, *p.sides)
        if not res or route.path_cost(sc, res[0], a, b) >= route.path_cost(sc, old_pts, a, b) - 1 or crazier(res[0], old_pts):
            model.put_back(doc, p)
            continue
        pts, lab, room = res
        new = copy.deepcopy(p.el)
        dom.set_points(new, pts)
        model._put(doc, p, new, draw.label(p.kind, lab[0], lab[1], lab[2], new.get('id')) if lab else None)
        done.append((a, b, len(pts) - 2, not room, len(route.straight(old_pts)) - 2))
    return done, failed


def main():
    argv, passes, words = sys.argv[1:], 0, None
    if '--in-frame' in argv:
        k = argv.index('--in-frame')
        if k + 1 >= len(argv):
            sys.exit(__doc__)
        words = argv.pop(k + 1)
    if '--improve' in argv:
        k = argv.index('--improve')
        passes = 2
        if k + 1 < len(argv) and argv[k + 1].isdigit():
            passes = int(argv.pop(k + 1))
    args = [a for a in argv if not a.startswith('--')]
    if len(args) < 2:
        sys.exit(__doc__)
    src, out = args[0], args[1]
    doc = dom.load(src)
    pairs = [tuple(int(x.lstrip('#')) for x in p.split('>')) for p in args[2:]]
    if '--pin' in argv or '--unpin' in argv:                 # mark routes the user chose; nothing is routed
        for p in doc.arrows():
            at = dom.key(p)
            if at and at[:2] in pairs:
                svgmeta.pin(p, '--pin' in argv)
                print('#%d -> #%d %s' % (at[0], at[1], 'pinned' if '--pin' in argv else 'unpinned'))
        doc.write(out)
        return
    if '--frame-leavers' in sys.argv:
        pairs += [p for p in leaves_frame(doc) if p not in pairs]
    if words:
        pairs += [p for p in in_frame(doc, words) if p not in pairs]
        print('%d arrows inside the frame "%s"' % (len(pairs), words))
    if not pairs and not passes:
        print('nothing to route again')
        doc.write(out)
        return
    start = doc.copy()
    before = model.repair(doc, count_only=True)[0]
    if passes:
        done, failed = [], []
        total0 = sum(costs(doc).values())
        for _ in range(passes):
            cost = costs(doc)
            order = sorted((p for p in cost if not pairs or p in pairs), key=lambda p: -cost[p])
            d, _ = reroute(doc, order, improve=True)
            hops.add_hops(doc, marks=False)                # fresh arcs before the next pass reads the picture
            done += d
            if not d:
                break
        print('total path cost %.0f -> %.0f' % (total0, sum(costs(doc).values())))
    else:
        done, failed = reroute(doc, pairs)
    nolab = model.finish(doc, [(d[0], d[1]) for d in done])    # jump arcs, labels: nothing left for a later step
    after = model.repair(doc, count_only=True)[0]
    if after > before and '--force' not in sys.argv:
        print('REFUSED: %d arrows invalid after, %d before. Nothing written.' % (after, before))
        sys.exit(1)
    noted = sum(1 for f in failed if f[2].startswith(model.NOTED))
    want, got = model.count_arrows(start) - noted, model.count_arrows(doc)   # a failed arrow keeps its old path; only a noted one goes
    if got != want:
        print('REFUSED: %d arrows after, %d before. Nothing written.' % (got, want))
        sys.exit(1)
    doc.write(out)
    for x in nolab:
        print('PROBLEM', model.no_label(x))
    for a, b, bends, short, old_bends in done:
        print('#%d -> #%d: %d bends (was %d)%s' % (a, b, bends, old_bends, ' (WARN: no path of the cheapest had room for the full label)' if short else ''))
    if passes:                                             # what the user should look at: the arrows that took more bends
        b0, b1 = bends_of(start), bends_of(doc)
        changed = [p for p in b1 if p in b0 and b0[p][1] != b1[p][1]]
        more = sorted((p for p in changed if b1[p][0] > b0[p][0]), key=lambda p: b0[p][0] - b1[p][0])
        print('%d arrows changed: %d with fewer bends, %d with as many, %d with more (each traded bends for crossings, frame borders or '
              'length: show these to the user, and pin a route the user prefers before the next --improve):'
              % (len(changed), sum(1 for p in changed if b1[p][0] < b0[p][0]), sum(1 for p in changed if b1[p][0] == b0[p][0]), len(more)))
        for p in more:
            print('  MORE BENDS #%d -> #%d: %d (was %d)' % (p[0], p[1], b1[p][0], b0[p][0]))
    for a, b, why in failed:
        print('PROBLEM #%d -> #%d: %s' % (a, b, why))
    print(__import__('push').report(), end='')
    print('next: check_diag.py %s' % out)


if __name__ == '__main__':
    main()
