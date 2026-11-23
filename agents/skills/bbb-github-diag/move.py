#!/usr/bin/env python3
"""Move boxes to places the user chose, grow a frame, and route again every arrow of a moved box. Other boxes do not move.

usage: move.py IN.svg OUT.svg [N@X,Y ...] [--grow NAME:SIDE:PX ...] [--reroute A>B ...] [--force]

N@X,Y        the new top-left corner of box N (its pop-up moves with it). X or Y may be `=` to keep it, or start with `+`/`-`
             (relative: 3133@=,+124 moves #3133 down 124px).
--grow       moves one side of the frame whose visible title is NAME outward by PX (SIDE: left, right, top, bottom; a negative PX
             moves it inward). The frame title moves with a left or top side. A bottom side grown outward is frames.grow: every
             frame and box below that overlaps it horizontally moves down as much. The other sides move no neighbour: an overlap
             they make is printed as a PROBLEM.
--reroute    an arrow to route again although neither of its boxes moved (A>B, as reroute.py).
--sides      A>B=SA,SB: the sides (R, L, T, B, or * for any) this arrow must leave A and enter B by, when the user chose a channel
             (3240>3238=R,R: up the right side of a column). Without it the search picks the sides.
--keep-out   X,Y,W,H: a rectangle the arrows routed here keep out of, as if it were a box, when the user chose the corridor (go
             below a row, not over it). Nothing is drawn there; the other arrows are not touched.

Steps, in order:
1. the boxes move and the --grow frames grow; each moved box gets the data-frame of the smallest frame that now holds it
   (svgmeta.py). A moved box that sticks out below the frame it was in makes that frame grow (frames.grow: what lies below moves down
   by as much, and the arrows that ran through it are routed again);
2. every arrow with an end on a moved box, every --reroute arrow and every arrow a push cut is taken out with its label;
3. model.route_arrows routes them in the picture as it now is, the most important first (draw.IMPORTANCE), then the shortest; an
   arrow between two boxes of one frame never leaves it: when the frame has no room, it grows down; each path leaves room for its
   label where it can (the cheapest of the k cheapest that does), and the label goes there;
4. model.settle routes again any other arrow the move left invalid (a box moved onto it), redoes the jump arcs and places again
   every label that now sits badly. Nothing is left for a later step.
A moved box that overlaps another box (28px) or crosses a frame border is printed as a PROBLEM; an arrow with no path is left out,
listed in the metadata ("nopath") and printed. Nothing is written when the result has more invalid arrows than the input (exit 1),
unless --force.
"""
import os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dom, draw, hops, model, route, svgmeta

GAP = 28.0


def place(old, spec):
    if spec == '=':
        return old
    if spec[0] in '+-':
        return old + float(spec)
    return float(spec)


def move_and_grow(doc, moves, grows):
    """moves {n: (x, y)}, grows [(frame name, side, px)]. Changes doc."""
    rects = doc.box_rects()
    for n, (x, y) in moves.items():
        doc.move_box(n, x - rects[n][0], y - rects[n][1])
    for name, side, px in grows:
        hit = [f for f in doc.frames() if dom.frame_name(f) == name]
        if len(hit) != 1:
            raise SystemExit('no frame titled %r' % name)
        f = hit[0]
        x, y, w, h = dom.frame_rect(f)
        if side == 'right':
            w += px
        elif side == 'bottom':
            h += px
        elif side == 'left':
            x, w = x - px, w + px
        elif side == 'top':
            y, h = y - px, h + px
        else:
            raise SystemExit('side must be left, right, top or bottom')
        dom.set_frame_rect(f, (x, y, w, h))                # the title moves with a left or top side
    where = svgmeta.drawn_frames(doc)
    for n in moves:
        svgmeta.set_box(doc, n, frame=where.get(n))


def problems_of_place(doc, moved):
    boxes = doc.box_rects()
    frames = [(dom.frame_rect(f), dom.frame_name(f)) for f in doc.frames()]
    out = []
    for n in moved:
        bx, by, bw, bh = boxes[n]
        for m, (ox, oy, ow, oh) in boxes.items():
            if m != n and ox < bx + bw + GAP and ox + ow + GAP > bx and oy < by + bh + GAP and oy + oh + GAP > by:
                out.append('#%d is closer than %dpx to #%d' % (n, GAP, m))
        for (fx, fy, fw, fh), name in frames:
            inside = fx <= bx and bx + bw <= fx + fw and fy <= by and by + bh <= fy + fh
            apart = bx + bw < fx or bx > fx + fw or by + bh < fy or by > fy + fh
            if not inside and not apart:
                out.append('#%d crosses the border of frame %r' % (n, name))
    return out


def fit_frames(doc, homes, titles=None):
    """Grow each frame that a moved box now reaches below, by frames.grow (what lies below moves down; the box itself is a member of
    the frame and stays where it was asked to go), so that the box keeps frames.BOTTOM_PAD px above the bottom border. homes {box:
    frame rect it was in before the move}; a box moved into another frame belongs to that one now (data-frame follows) and is not
    followed; one moved out of its frame sideways or above it is not followed either (problems_of_place reports it). All the moved
    boxes of one frame are members of one growth, so none is pushed by another's. Changes doc; returns ([path elements the pushes
    cut], [(frame title, px)])."""
    import frames
    cut, grown = [], []
    boxes = doc.box_rects()
    rects = [dom.frame_rect(f) for f in doc.frames()]
    by_home = {}                                           # frame rect -> the moved boxes it follows
    for n, home in homes.items():
        r = boxes[n]
        other = [f for f in rects if route.holds(f, r) and not route.holds(f, home)]
        if home[0] <= r[0] and r[0] + r[2] <= home[0] + home[2] and home[1] <= r[1] and not other:
            by_home.setdefault(home, []).append(n)          # still in, or under, its own frame and not moved into another one
    names = {home: (titles or {}).get(home) or frames.name_of(doc, home) for home in by_home}    # a frame is found again by its title
                                                                  # (taken before a --grow changed its rectangle)
    for home, ns in by_home.items():                       # one growth per frame, for all its moved boxes at once
        boxes = doc.box_rects()
        f = frames.by_name(doc, names[home])
        need = max(boxes[n][1] + boxes[n][3] for n in ns) + frames.BOTTOM_PAD - (f[1] + f[3])
        if need > 0:
            push = frames.grow(doc, f, need, members=set(ns))
            cut += [p for p in push.cut if p not in cut]
            grown.append((names[home], need))
    return cut, grown


def grow_bottoms(doc, grows):
    """The --grow requests that move a bottom border down: frames.grow, the one operation that makes room (what lies below moves down
    by as much). Changes doc; returns ([path elements the pushes cut], the other requests)."""
    import frames
    cut, rest = [], []
    for name, side, px in grows:
        hit = [f for f in doc.frames() if dom.frame_name(f) == name]
        if side == 'bottom' and px > 0 and len(hit) == 1:
            push = frames.grow(doc, dom.frame_rect(hit[0]), px)
            cut += [p for p in push.cut if p not in cut]
        else:
            rest.append((name, side, px))
    return cut, rest


def move(doc, moves, grows=(), extra=(), sides=None, keep_out=()):
    """Returns (routed [(a, b, bends, room)], failed [(a, b, why)], place problems); changes doc. Every arrow of a moved box, every
    arrow named in extra, and every arrow a frame push cut is routed again (model.route_arrows); then model.settle routes again any
    other arrow the move left invalid (a box moved onto it). Nothing is left for a later step."""
    before = doc.copy()
    todo = [p for p in doc.arrows() if (lambda at: at and (at.a in moves or at.b in moves or at[:2] in extra))(model.arrow_at(p))]
    sc0, _ = model.read(doc)
    homes = {n: route.frame_of(sc0, n) for n in moves if n in sc0.boxes}
    import frames
    titles = {r: frames.name_of(doc, r) for r in set(homes.values()) if r}   # before any frame grows
    cut0, grows = grow_bottoms(doc, grows)
    move_and_grow(doc, moves, grows)
    cut, grown = fit_frames(doc, {n: r for n, r in homes.items() if r}, titles)
    where_now = svgmeta.drawn_frames(doc)                 # after every growth: the frame each moved box is in now
    for n in moves:
        svgmeta.set_box(doc, n, frame=where_now.get(n))
    pushed = [p for p in cut0 + cut if p not in todo]      # cut by a push, not asked for: kept as it was when it finds no path
    pend = model.take_out(doc, todo + pushed, sides, pin=set(sides or {}) | set(extra), keep=pushed)
    hops.add_hops(doc)                                     # the jump arcs over the arrows just taken out go before routing
    where = problems_of_place(doc, moves) + ['frame "%s" grown %dpx (what lies below moved down)' % g for g in grown]
    frs = model.read(doc)[0].frames                       # a left, right or top --grow, or a shrink, moves no neighbour
    where += ['frames at (%d,%d) and (%d,%d) overlap after --grow: grow the bottom side instead (what lies below moves down)'
              % (a[0], a[1], b[0], b[1]) for k, a in enumerate(frs) for b in frs[k + 1:]
              if a[0] < b[0] + b[2] - 1 and b[0] < a[0] + a[2] - 1 and a[1] < b[1] + b[3] - 1 and b[1] < a[1] + a[3] - 1]
    res = model.route_arrows(doc, pend, keep_out)
    where += ['frame "%s" inflated (%s) to make room for an arrow' % g for g in res.grown]
    _, more = model.settle(before, doc, [(p.a, p.b) for p in pend])
    where += more
    kept = {(p.a, p.b) for p in pend if p.keep}
    failed = [(a, b, why + (': its old path stays (a frame push cut it)' if (a, b) in kept else '')) for a, b, _, why in res.failed]
    failed += [(a, b, why) for a, b, _, why in res.noted]           # not drawn, in "nopath" already (model.route_arrows)
    if failed:
        meta = svgmeta.read(doc)
        for a, b, kind, _ in (f for f in res.failed if f[:2] not in kept):
            svgmeta.add_nopath(meta, a, b, kind, 'no path after move.py')
        svgmeta.write(doc, meta)
    return res.routed, failed, where + [model.no_label(x) for x in res.unlabelled]


def main():
    argv = sys.argv[1:]
    args, grows, extra, sides, keep_out = [], [], [], {}, []
    k = 0
    while k < len(argv):
        a = argv[k]
        if a == '--keep-out':
            keep_out.append(tuple(float(v) for v in argv[k + 1].split(',')))
            k += 2
        elif a == '--sides':
            pair, ss = argv[k + 1].split('=')
            sides[tuple(int(x.lstrip('#')) for x in pair.split('>'))] = tuple(ss.split(','))
            k += 2
        elif a == '--grow':
            name, side, px = argv[k + 1].rsplit(':', 2)
            grows.append((name, side, float(px)))
            k += 2
        elif a == '--reroute':
            extra.append(tuple(int(x.lstrip('#')) for x in argv[k + 1].split('>')))
            k += 2
        elif a.startswith('--'):
            k += 1
        else:
            args.append(a)
            k += 1
    if len(args) < 2:
        sys.exit(__doc__)
    src, out = args[0], args[1]
    doc = dom.load(src)
    boxes = doc.box_rects()
    moves = {}
    for m in args[2:]:
        ns, xy = m.split('@')
        sx, sy = xy.split(',')
        n = int(ns.lstrip('#'))
        moves[n] = (place(boxes[n][0], sx), place(boxes[n][1], sy))
    before = model.repair(doc, count_only=True)[0]
    n0 = model.count_arrows(doc)
    routed, failed, where = move(doc, moves, grows, extra, sides, keep_out)
    after = model.repair(doc, count_only=True)[0]
    if after > before and '--force' not in sys.argv:
        print('REFUSED: %d arrows invalid after, %d before. Nothing written.' % (after, before))
        sys.exit(1)
    lost = sum(1 for f in failed if 'its old path stays' not in f[2])
    want, got = n0 - lost, model.count_arrows(doc)         # a failed arrow is left out (nopath); no other may go
    if got != want:
        print('REFUSED: %d arrows after, %d expected (%d before, %d left out). Nothing written.' % (got, want, want + lost, lost))
        sys.exit(1)
    doc.write(out)
    for n, (x, y) in moves.items():
        print('#%d: x %s y %s' % (n, dom.fmt(x), dom.fmt(y)))
    for a, b, bends, room in routed:
        print('#%d -> #%d: %d bends%s' % (a, b, bends, '' if room else ' (WARN: no path of the cheapest had room for the full label)'))
    for p in where:
        print('PROBLEM', p)
    for a, b, why in failed:
        print('PROBLEM #%d -> #%d: %s' % (a, b, why))
    import frames
    print('inflate: %d calls, %.3f s' % (frames.STATS['inflate'], frames.STATS['inflate_secs']))
    print(__import__('push').report(), end='')
    print('next: check_diag.py %s' % out)


if __name__ == '__main__':
    main()
