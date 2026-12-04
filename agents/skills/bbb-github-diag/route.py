#!/usr/bin/env python3
"""Arrow router: finds an orthogonal path for one arrow in the diagram AS IT IS NOW, and a place for its label.

The router reads the current obstacles (boxes, frame borders and frame titles, labels, `new` pills, every arrow already drawn) from a
Scene, so it adapts to the crossings and the free space of the current diagram. Nothing is hard-coded for one diagram.

    sc = Scene(boxes, frames, labels, pills, arrows)      boxes {num: (x, y, w, h)}; the others lists of (x, y, w, h) / point lists
    pts = route(sc, 101, 110, 'R', 'L')                   tail on the right side of #101, tip on the left side of #110; None if no path
    lab = place_label(sc, pts, 'closed by')               (cx, cy) of the label, or None
    sc.add(pts, 'closed by', lab)                         remember both, so the next arrow sees them

Rules it keeps (SKILL.md, "Hard arrows"): a path never goes under a box (26px clear) or a label (7px clear); two horizontal arrows are
never closer than 22px (HARD_H: their 18px labels then fit one above the other with a 4px gap); two vertical arrows never closer than
14px (HARD_V), and closer than 42px (LABEL_ROOM, room for a label between them) only at a cost per step; a frame border keeps 30px; a
line is crossed only at a right angle, 20px or more from either of its ends (END_CLEAR); it leaves and enters its own two boxes
straight: in the TURN_FREE zone round each of them it never turns, in front of a side it only runs straight out of (or into) that
side, and it never passes the zone's corners (end_zone_features), so it can never come back beside its own box. A path that crosses or
runs over itself costs SELF_CROSS_COST (the search cannot see its own path: _route and path_cost add it). Costs: a step 1, a bend 30, a crossing 35, a side other than the facing one 20, a border of a frame that
holds neither end 60, of a frame that holds an end 75 (so leaving such a frame and coming back costs 150); a step outside every
frame costs OUTSIDE_COST instead of 1, per 5px of length (1 now: off). An arrow whose two boxes are in the same frame is searched inside
that frame and nowhere else (None: model.route_arrows grows the frame, frames.grow). An arrow between two frames is searched in the
box round the two frames and the corridor between them (frames_window), then on the whole canvas. It picks the exit and entry
points along the two sides itself, so full sides are avoided. hops.py draws the jump arcs.
The search runs on a 5px lattice. Two searches give the same costs: `vis` (ovg.py, the default), A* on an orthogonal visibility graph
whose nodes are only where a path may need to turn, with dissimilar alternatives for route(accept=...), and `grid` (_route_grid
below), A* over every lattice cell (the cheapest path only), kept to compare. The environment variable BBB_ROUTER=grid|vis picks one.
route_labelled() accepts a path only when its label has room (the cheapest of the K_PATHS cheapest that has). place_label() keeps a
label 7px from every other arrow and LABEL_SHAFT px of shaft from a bend, an end or a jump arc (drawn, or that hops.py will draw).
Label and obstacle questions go to the scene's spatial index (spatial.py), so they read only what is near.
"""
import contextlib, heapq, itertools, math, os, time
from array import array

import draw, spatial

G = 5
BOXM, LABM, FPROX, TURN_FREE, EDGE_MARGIN = 26, 7, 30, 40, 24
OWN_BOXM = 3        # the two boxes of the arrow being routed keep only this much: its ends start and stop 4px outside them
FRAME_WALL = 2      # an `inside` search: everything farther out than this inside the frame's border is blocked
HARD_H = 22         # two horizontal arrows are never closer: their labels (18px tall) then fit one above the other with a 4px gap
HARD_V = 14         # two vertical arrows are never closer (check_diag.py asks 13.5px); their labels go at different heights
LABEL_ROOM = 42     # beside a vertical arrow closer than this there is no room for a label (half a 70px label plus LABM): it may, at
NEAR_COST = 1       # NEAR_COST per 5px step, so a tight but short way still wins over a long detour around the picture
END_CLEAR = 20      # no crossing closer than this to either end of a line (a bend, a tail, a tip): it would look like a touch
SELF_CROSS_COST = 500  # per place where a path crosses, touches or runs over itself: never the cheaper way (a loop is a defect)
TURN_COST, CROSS_COST, SIDE_COST = 30, 35, 20
FRAME_COST = 60     # per border crossed of a frame that holds neither end: going through it costs 120
JOG_COST = 60       # path_cost() only: a middle stretch shorter than 30px (the search cannot see stretch lengths)
FRAME_OWN_COST = 75 # per border crossed of a frame that holds one end or both: leaving it and coming back costs 150
OUTSIDE_COST = 1    # a step outside every frame costs this, a step inside one 1. At 5, crossing the narrow gap between two frames
                    # stays cheap (it is short) and a long trip round a frame does not; OFF (1) while the user weighs it: a long
                    # run outside the frames can be the cleaner path. The heuristics (Manhattan steps at 1) stay a lower bound
LAST_COST = None    # the cost of the last path _route() found
ALT_BENDS = 2       # an alternative has at most this many bends more than the cheapest path, or it is not taken
K_PATHS = 6         # route(accept=...) tries at most this many paths (the cheapest, then alternatives) for one that passes
K_RETRY = 2         # the same for a second chance (model.retry_short, the push.straighten judge): the first routing already tried
                    # K_PATHS; on the v32 replay (bench.py) most second chances ran all six with none passing, each a full A* search
LABEL_SHAFT = 20    # px of straight shaft a label needs on each side (check_diag.py warns below it)
RELAX_SHAFT = 3     # place_label(relaxed=True): px of shaft each side, the label off the middle, this close to other things; it
RELAX_GAP = 2       # still covers nothing: no box, label, pill or other path under it, RELAX_GAP px clear of each and of a jump arc
RELAX_STEP = 2      # px between the places a relaxed label tries along a stretch
WINDOW_MARGIN = 2 * FPROX  # a cross-frame search window: the two frames and what lies between them, and this much around
STATS = {'calls': 0, 'build': 0.0, 'search': 0.0}    # _route() calls and their seconds: obstacle structures, then the search itself
OUT = {'R': 0, 'L': 2, 'B': 1, 'T': 3}               # direction numbers: 0 east, 1 south, 2 west, 3 north
DX, DY = (1, 0, -1, 0), (0, 1, 0, -1)


def _rect_box(r):
    return (r[0], r[1], r[0] + r[2], r[1] + r[3])


# What the label test (_hit) asks the index for, per Scene list: [(bounding box, payload)] of one item.
_HIT_ENTRIES = {
    'boxes': lambda kv: [(_rect_box(kv[1]), kv[1])],
    'labels': lambda r: [(_rect_box(r), r)],
    'pills': lambda r: [(_rect_box(r), r)],
    'hops': lambda hp: [((min(hp[0], hp[2]), min(hp[1], hp[3]), max(hp[0], hp[2]), max(hp[1], hp[3])), hp)],
    'arrows': lambda pts: [(((c, lo, c, hi) if o == 'v' else (lo, c, hi, c)), (pts, (o, c, lo, hi))) for o, c, lo, hi in segments(pts)],
}


class Scene:
    """The obstacles of one diagram. Its lists are spatial.Tracked: append to them freely (an arrow, a label); any other change, or a
    new list assigned, makes the spatial index (near()) index that list again. Items are frozen on the way in: boxes, labels, pills
    and hops as tuples, an arrow as a tuple of points."""
    boxes = spatial.TrackedAttr()
    labels = spatial.TrackedAttr(spatial.freeze_rect)
    pills = spatial.TrackedAttr(spatial.freeze_rect)
    arrows = spatial.TrackedAttr(spatial.freeze_path)
    hops = spatial.TrackedAttr(spatial.freeze_rect)      # jump arcs already in the picture: (x0, y0, x1, y1) of each; labels keep clear

    def __init__(self, boxes, frames=(), labels=(), pills=(), arrows=(), bounds=None):
        self.bounds = bounds                               # (x0, y0, x1, y1): the area arrows may use (not the header, not the legend)
        self.boxes, self.frames = boxes, list(frames)
        self.labels, self.pills, self.arrows, self.hops = labels, pills, arrows, ()
        self._layers = {}
        self.hidden = {}                                   # source -> items near() leaves out for a while (hide())

    def layer(self, key, source, entries):
        """The spatial.Grid of the list named `source`, made by entries(item) -> [(box, payload)], brought up to date."""
        lay = self._layers.get(key)
        if lay is None:
            lay = self._layers[key] = spatial.Layer(entries)
        return lay.sync(getattr(self, source))

    def near(self, source, box):
        """The items of one list (boxes: their rectangles; arrows: (path, segment) per segment) whose bounding box meets box."""
        found = self.layer(source, source, _HIT_ENTRIES[source]).query(box)
        gone = self.hidden.get(source)
        return [x for x in found if x != gone] if gone is not None else found

    @contextlib.contextmanager
    def hide(self, source, item):
        """near() leaves out one item of a list while the block runs (a label tested against everything but itself), with no
        change to the list and so no new index."""
        self.hidden[source] = spatial.freeze_rect(item)
        try:
            yield self
        finally:
            del self.hidden[source]

    def add(self, pts, kind=None, lab=None):
        if pts:
            self.arrows.append(pts)
        if lab:
            w = draw.label_width(kind)
            self.labels.append((lab[0] - w / 2, lab[1] - 9, w, 18))


def segments(pts):
    out = []
    for p, q in zip(pts, pts[1:]):
        if abs(p[1] - q[1]) < .01 and abs(p[0] - q[0]) > .01:
            out.append(('h', p[1], min(p[0], q[0]), max(p[0], q[0])))
        elif abs(p[0] - q[0]) < .01 and abs(p[1] - q[1]) > .01:
            out.append(('v', p[0], min(p[1], q[1]), max(p[1], q[1])))
    return out


def _side_cells(r, side, lo_margin):
    """Positions along a side of a box where an arrow may attach (every 5px, keeping `lo_margin` from the corners)."""
    x, y, w, h = r
    if side in 'RL':
        a, b = y + lo_margin, y + h - lo_margin
        if b < a:
            a = b = y + h / 2
        return a, b
    a, b = x + 24, x + w - 24
    return a, b


def _reachable(goals, starts, blk, noh, nov, nt, NX, NY):
    """Can the search reach a goal at all? A breadth-first walk BACK from the goal states (cell and direction) over the same moves the
    search makes (a cell it may enter, no step along a line it must keep away from, a bend only where bending is allowed), with no costs
    and no queue order. When it reaches no start state there is no path, and the A* search, which would visit every reachable state
    before it gives up, is skipped. A failure is usually local (no room to bend before a box), so the walk back ends quickly."""
    n = NX * NY
    goal_cells = {j * NX + i for i, j in goals}
    want = {(j * NX + i) * 4 + OUT[s] for i, j, _, s in starts}
    seen = bytearray(n * 4)
    todo = [(j * NX + i) * 4 + d for (i, j), ds in goals.items() for d in ds]
    for s in todo:
        seen[s] = 1
    back = (-1, -NX, 1, NX)                      # a step in direction d (east, south, west, north) came from k + back[d]
    while todo:
        s = todo.pop()
        if s in want:
            return True
        k, nd = s >> 2, s & 3
        if (blk[k] and k not in goal_cells) or (nov if nd & 1 else noh)[k]:
            continue                             # the search never steps into k this way
        k0 = k + back[nd]
        if k0 < 0 or k0 >= n or (not nd & 1 and k0 // NX != k // NX):
            continue
        for d in (0, 1, 2, 3):                   # the state before: at k0, going d; it turned to nd unless d == nd
            if d == (nd + 2) & 3 or (d != nd and nt[k0]):
                continue
            p = k0 * 4 + d
            if not seen[p]:
                seen[p] = 1
                todo.append(p)
    return False


def _paths(sc, a, b, sa, sb, pad, natural=None, inside=None, prove_none=False, span_a=None, span_b=None):
    """The paths of one search window, cheapest first, as a generator of (points, cost), by the router the environment variable
    BBB_ROUTER names: `vis` (ovg.search_paths, the default: the cheapest, then
    dissimilar alternatives) or `grid` (_route_grid: the cheapest only)."""
    which = os.environ.get('BBB_ROUTER', 'vis')
    STATS['calls'] += 1
    if which == 'vis':
        import ovg                                               # here, not at the top: ovg imports this module
        yield from ovg.search_paths(sc, a, b, sa, sb, pad, natural, inside, prove_none, span_a, span_b)
    elif which == 'grid':
        found = _route_grid(sc, a, b, sa, sb, pad, natural, inside, prove_none, span_a, span_b)
        if found:
            yield found
    else:
        raise ValueError('BBB_ROUTER=%r: use grid or vis' % which)


def end_zone_features(ra, rb):
    """[(kind, (x0, y0, x1, y1))] of the TURN_FREE zone round each of the arrow's own two boxes, in the lattice's strictly-inside
    sense: the whole zone is no-turn ('nt'); in front of a left or right side only horizontal steps ('nov': no vertical step), in front
    of a top or bottom side only vertical ones ('noh'); the four corner squares are blocked ('blk'). A path therefore leaves a side
    straight, runs TURN_FREE px out before its first bend, and can never come back to run beside its own box: a no-turn ring alone let
    a path go out, round the ring's corner and back down beside the box, a loop. Both searches (_route_grid and
    ovg) take these."""
    t = TURN_FREE
    out = []
    for x, y, w, h in (ra, rb):
        out.append(('nt', (x - t, y - t, x + w + t, y + h + t)))
        out += [('nov', (x - t, y, x, y + h)), ('nov', (x + w, y, x + w + t, y + h)),
                ('noh', (x, y - t, x + w, y)), ('noh', (x, y + h, x + w, y + h + t))]
        out += [('blk', (cx, cy, cx + t, cy + t)) for cx in (x - t, x + w) for cy in (y - t, y + h)]
    return out


def self_crossings(pts):
    """The places where a path crosses, touches or runs over itself: pairs of stretches that are not neighbours and meet (a vertical
    across a horizontal, or two collinear stretches that overlap). The search sees only (point, direction), never its own path, so it
    cannot price this: _route and path_cost charge SELF_CROSS_COST for each."""
    segs = []
    for p, q in zip(pts, pts[1:]):
        if abs(p[1] - q[1]) < .01 and abs(p[0] - q[0]) > .01:
            segs.append(('h', p[1], min(p[0], q[0]), max(p[0], q[0])))
        elif abs(p[0] - q[0]) < .01 and abs(p[1] - q[1]) > .01:
            segs.append(('v', p[0], min(p[1], q[1]), max(p[1], q[1])))
    n = 0
    for i, (o1, c1, lo1, hi1) in enumerate(segs):
        for o2, c2, lo2, hi2 in segs[i + 2:]:
            if o1 != o2:
                n += lo1 - .01 <= c2 <= hi1 + .01 and lo2 - .01 <= c1 <= hi2 + .01
            else:
                n += abs(c1 - c2) < .01 and min(hi1, hi2) > max(lo1, lo2)
    return n


def _route(sc, a, b, sa, sb, pad, natural=None, inside=None, prove_none=False, span_a=None, span_b=None, accept=None, k=None):
    """One search window: the cheapest path, or with `accept` (a test on the points) the first of K_PATHS (the cheapest, then alternatives) that passes
    it and has at most ALT_BENDS bends more than the cheapest, else the cheapest (the caller learns that from accept itself). None when the window holds no path. The cost goes to
    LAST_COST. k: the number of paths to try in place of K_PATHS.
    A path that crosses itself pays SELF_CROSS_COST per place (self_crossings): when the cheapest does, K_PATHS paths are read and
    taken in the order of their cost with that charge (the cheapest of them is the fallback); else they come one at a time, as found,
    and a later one that crosses itself is passed over."""
    global LAST_COST
    n = k or K_PATHS
    gen = _paths(sc, a, b, sa, sb, pad, natural, inside, prove_none, span_a, span_b)
    head = next(gen, None)
    if head is None:
        return None
    crossed = self_crossings(head[0])
    if crossed:                                                  # the search's cheapest runs over itself: read the alternatives too
        found = [(head[0], head[1] + SELF_CROSS_COST * crossed)]
        found += [(p, c + SELF_CROSS_COST * self_crossings(p)) for p, c in itertools.islice(gen, n - 1)]
        seq = iter(sorted(found, key=lambda pc: pc[1]))          # stable: equal costs keep the order of the search
    else:
        seq = itertools.chain([head], itertools.islice(gen, 0 if accept is None else n - 1))
    first = None
    for pts, cost in seq:
        if first is not None and not crossed and self_crossings(pts):
            continue                                             # an alternative over itself is never worth taking
        if first is None:
            first = pts, cost
        if len(straight(pts)) > len(straight(first[0])) + ALT_BENDS:
            continue                                             # a detour: room for a label is not worth more bends than that
        if accept is None or accept(pts):
            LAST_COST = cost
            return pts
    if first is None:
        return None
    LAST_COST = first[1]
    return first[0]


def _window(sc, ra, rb, pad, inside):
    """(x0, y0, x1, y1, NX, NY): the search window and its lattice. The window is the frame `inside` (with two lattice steps around
    it), else `pad` px around boxes ra and rb, or `pad` itself when it is a box (x0, y0, x1, y1); always within the scene's bounds.
    The lattice point (i, j) is (x0 + i * G, y0 + j * G); NX and NY points across and down."""
    bx0, by0, bx1, by1 = (int(v) for v in (sc.bounds or (0, 0, 10 ** 6, 10 ** 6)))
    if inside:
        x0, y0, x1, y1 = int(inside[0]) - 2 * G, int(inside[1]) - 2 * G, int(inside[0] + inside[2]) + 2 * G, int(inside[1] + inside[3]) + 2 * G
    elif isinstance(pad, tuple):
        x0, y0, x1, y1 = (int(v) for v in pad)
        x0, y0, x1, y1 = max(bx0, x0), max(by0, y0), min(bx1, x1), min(by1, y1)
    else:
        x0 = max(bx0, int(min(ra[0], rb[0]) - pad))
        y0 = max(by0, int(min(ra[1], rb[1]) - pad))
        x1 = min(bx1, int(max(ra[0] + ra[2], rb[0] + rb[2]) + pad))
        y1 = min(by1, int(max(ra[1] + ra[3], rb[1] + rb[3]) + pad))
    return x0, y0, x1, y1, (x1 - x0) // G + 1, (y1 - y0) // G + 1


def _ends(ra, rb, sa, sb, nat, span_a, span_b, x0, y0, NX, NY, free):
    """The lattice points where a path may start and end. free(i, j): no box, label, pill or line end blocks the point.
    Returns (starts, goals): starts [(i, j, offset from the middle of the side in px, side)]; goals {(i, j): {direction: side cost}},
    the direction being the one that enters the box. sa and sb may name several sides ('RLTB'): one search then finds the best path
    over all of them. `nat` (the side pair that faces the other box) costs nothing; another side costs SIDE_COST, so it wins only when
    it saves a bend or a crossing."""
    def side_set(r, side, span):
        """Lattice points just outside one side of a box, 20px from its corners, and inside span (lo, hi) of the side when given."""
        x, y, w, h = r
        lo, hi = _side_cells(r, side, 20)
        out = []
        if side in 'RL':
            cx = (x + w + 4) if side == 'R' else (x - 4)
            i = int(math.ceil((cx - x0) / G)) if side == 'R' else int(math.floor((cx - x0) / G))
            for j in range(int(math.ceil((lo - y0) / G)), int(math.floor((hi - y0) / G)) + 1):
                if 0 <= i < NX and 0 <= j < NY and free(i, j):
                    out.append((i, j, abs((y0 + j * G) - (y + h / 2))))
        else:
            cy = (y + h + 4) if side == 'B' else (y - 4)
            j = int(math.ceil((cy - y0) / G)) if side == 'B' else int(math.floor((cy - y0) / G))
            for i in range(int(math.ceil((lo - x0) / G)), int(math.floor((hi - x0) / G)) + 1):
                if 0 <= i < NX and 0 <= j < NY and free(i, j):
                    out.append((i, j, abs((x0 + i * G) - (x + w / 2))))
        if span is None:
            return out
        pos = (lambda c: y0 + c[1] * G) if side in 'RL' else (lambda c: x0 + c[0] * G)
        return [c for c in out if span[0] <= pos(c) <= span[1]]
    starts = [(i, j, off, s) for s in sa for i, j, off in side_set(ra, s, span_a)]
    goals: dict = {}
    for s in sb:
        for i, j, _ in side_set(rb, s, span_b):
            goals.setdefault((i, j), {})[(OUT[s] + 2) % 4] = 0 if s == nat[1] else SIDE_COST   # entered against the side's outward way
    return starts, goals


def _finish(states, NY, x0, y0, ra, rb):
    """The points of a path found on the lattice: states are its search states, (i * NY + j) * 4 + direction, from the start to the
    goal, at least at every bend. The corners stay; the first and the last point go onto the box edges (the sides the search chose);
    unjog() follows."""
    path = [((s >> 2) // NY, (s >> 2) % NY, s & 3) for s in states]
    pts = [(x0 + path[0][0] * G, y0 + path[0][1] * G)]
    for k in range(1, len(path) - 1):
        if path[k + 1][2] != path[k][2]:
            pts.append((x0 + path[k][0] * G, y0 + path[k][1] * G))
    pts.append((x0 + path[-1][0] * G, y0 + path[-1][1] * G))
    side_of = {v: k for k, v in OUT.items()}
    sa = side_of[path[0][2]]
    sb = side_of[(path[-1][2] + 2) % 4]
    px, py, w, h = ra
    if sa == 'R':
        pts[0] = (px + w, pts[0][1])
    elif sa == 'L':
        pts[0] = (px, pts[0][1])
    elif sa == 'B':
        pts[0] = (pts[0][0], py + h)
    else:
        pts[0] = (pts[0][0], py)
    px, py, w, h = rb
    if sb == 'L':
        pts[-1] = (px, pts[-1][1])
    elif sb == 'R':
        pts[-1] = (px + w, pts[-1][1])
    elif sb == 'T':
        pts[-1] = (pts[-1][0], py)
    else:
        pts[-1] = (pts[-1][0], py + h)
    return unjog(pts, ra, rb, sa, sb)


def _route_grid(sc, a, b, sa, sb, pad, natural=None, inside=None, prove_none=False, span_a=None, span_b=None):
    """A* over every cell of the 5px lattice of the window: the router before ovg.py, kept to compare (BBB_ROUTER=grid)."""
    t0 = time.perf_counter()
    ra, rb = sc.boxes[a], sc.boxes[b]
    x0, y0, x1, y1, NX, NY = _window(sc, ra, rb, pad, inside)
    size = NX * NY
    blk, noh, nov, nt, crh, crv, sv, frh, frv, inf = (bytearray(size) for _ in range(10))

    def rng(lo, hi, o, n):                       # grid indices with lo < coordinate < hi
        i1 = max(0, int(math.floor((lo - o) / G)) + 1)
        i2 = min(n - 1, int(math.ceil((hi - o) / G)) - 1)
        return i1, i2

    def mark(arr, xa, ya, xb, yb):
        i1, i2 = rng(xa, xb, x0, NX)
        j1, j2 = rng(ya, yb, y0, NY)
        if i2 < i1:
            return
        ones = b'\x01' * (i2 - i1 + 1)
        for j in range(j1, j2 + 1):
            arr[j * NX + i1:j * NX + i2 + 1] = ones

    for n, (x, y, w, h) in sc.boxes.items():
        m = OWN_BOXM if n in (a, b) else BOXM
        mark(blk, x - m, y - m, x + w + m, y + h + m)
    for (x, y, w, h) in sc.labels:
        mark(blk, x - LABM, y - LABM, x + w + LABM, y + h + LABM)
    for (x, y, w, h) in sc.pills:
        mark(blk, x, y, x + w, y + h)

    def line(arr, o, c, lo, hi, v=1):
        """Mark the one row (o 'h') or column (o 'v') of cells nearest the line at c, from lo to hi: a step across it crosses it once."""
        if o == 'h':
            j = int(round((c - y0) / G))
            i1, i2 = rng(lo, hi, x0, NX)
            if 0 <= j < NY and i1 <= i2:
                arr[j * NX + i1:j * NX + i2 + 1] = bytes([v]) * (i2 - i1 + 1)
        else:
            i = int(round((c - x0) / G))
            j1, j2 = rng(lo, hi, y0, NY)
            if 0 <= i < NX:
                for j in range(max(j1, 0), j2 + 1):
                    arr[j * NX + i] = v

    for pts in sc.arrows:
        for o, c, lo, hi in segments(pts):
            if o == 'h':                         # another horizontal keeps HARD_H: two labels fit one above the other
                mark(noh, lo - HARD_H, c - HARD_H, hi + HARD_H, c + HARD_H)
                mark(nt, lo - HARD_H, c - HARD_H, hi + HARD_H, c + HARD_H)
            else:                                # another vertical keeps HARD_V; closer than LABEL_ROOM costs per step
                mark(nov, c - HARD_V, lo - HARD_V, c + HARD_V, hi + HARD_V)
                mark(nt, c - HARD_V, lo - HARD_V, c + HARD_V, hi + HARD_V)
                mark(sv, c - LABEL_ROOM, lo, c + LABEL_ROOM, hi)
            line(crh if o == 'h' else crv, o, c, lo, hi)
            line(blk, o, c, lo - END_CLEAR, lo + END_CLEAR)        # no crossing near either end of the line
            line(blk, o, c, hi - END_CLEAR, hi + END_CLEAR)

    for f in sc.frames:
        x, y, w, h = f
        # A frame that holds one end is crossed an odd number of times, one that holds both an even number: any extra crossings come in
        # pairs, so FRAME_OWN_COST per crossing makes each excursion out of such a frame and back cost 2 * FRAME_OWN_COST. The constant
        # part (the one crossing a path must make) is the same for every path and changes nothing.
        fc = FRAME_OWN_COST if holds(f, ra) or holds(f, rb) else FRAME_COST
        for o, c, lo, hi in (('h', y, x, x + w), ('h', y + h, x, x + w), ('v', x, y, y + h), ('v', x + w, y, y + h)):
            if o == 'h':                         # a frame border keeps its full 30px: no running along it, no turning near it
                mark(noh, lo - FPROX, c - FPROX, hi + FPROX, c + FPROX)
                mark(nt, lo - FPROX, c - FPROX, hi + FPROX, c + FPROX)
            else:
                mark(nov, c - FPROX, lo - FPROX, c + FPROX, hi + FPROX)
                mark(nt, c - FPROX, lo - FPROX, c + FPROX, hi + FPROX)
            line(frh if o == 'h' else frv, o, c, lo, hi, fc)
        for cx, cy in ((x, y), (x + w, y), (x, y + h), (x + w, y + h)):
            mark(blk, cx - FPROX, cy - FPROX, cx + FPROX, cy + FPROX)
        mark(inf, x, y, x + w, y + h)                            # inside a frame: a step costs 1; elsewhere OUTSIDE_COST
    if inside:                                                   # stay in the common frame: everything outside it is blocked
        fx, fy, fw, fh = inside
        mark(blk, x0 - G, y0 - G, fx + FRAME_WALL, y1 + G)
        mark(blk, fx + fw - FRAME_WALL, y0 - G, x1 + G, y1 + G)
        mark(blk, x0 - G, y0 - G, x1 + G, fy + FRAME_WALL)
        mark(blk, x0 - G, fy + fh - FRAME_WALL, x1 + G, y1 + G)
    for kind, (fx0, fy0, fx1, fy1) in end_zone_features(ra, rb):   # leave and enter a box straight
        mark({'nt': nt, 'nov': nov, 'noh': noh, 'blk': blk}[kind], fx0, fy0, fx1, fy1)

    nat = natural or (sa[0], sb[0])
    starts, goals = _ends(ra, rb, sa, sb, nat, span_a, span_b, x0, y0, NX, NY, lambda i, j: not blk[j * NX + i])
    t1 = time.perf_counter()
    STATS['build'] += t1 - t0
    if not starts or not goals:
        return None
    if prove_none and not _reachable(goals, starts, blk, noh, nov, nt, NX, NY):
        STATS['search'] += time.perf_counter() - t1
        return None
    gis = [i for i, j in goals]
    gjs = [j for i, j in goals]
    gi_lo, gi_hi, gj_lo, gj_hi = min(gis), max(gis), min(gjs), max(gjs)

    # The search state is one int, (i * NY + j) * 4 + direction (it sorts like the tuple (i, j, d), so ties break the same way), and the
    # costs and back links are flat arrays indexed by it: no tuple is built or hashed per step. The obstacle layers are flat bytearrays
    # indexed by the cell j * NX + i.
    heappush, heappop = heapq.heappush, heapq.heappop
    dist = array('d', [math.inf]) * (size * 4)
    prev = array('i', [-1]) * (size * 4)
    goal_extra = {(i * NY + j) * 4 + d: extra for (i, j), ds in goals.items() for d, extra in ds.items()}   # goal state -> side cost
    goal_cells = {j * NX + i for i, j in goals}
    pq = []
    for i, j, off, s in starts:
        st = (i * NY + j) * 4 + OUT[s]
        c0 = off * 0.15 + (0 if s == nat[0] else SIDE_COST)
        if c0 < dist[st]:
            dist[st] = c0
            heappush(pq, (c0 + max(0, gi_lo - i, i - gi_hi) + max(0, gj_lo - j, j - gj_hi), c0, st))
    end = None
    done_goal = set()                                            # a goal state's cost includes its side cost: settle it when popped
    while pq:
        f, cst, st = heappop(pq)
        if cst > dist[st]:
            continue
        if st in goal_extra:
            if st in done_goal:
                end = st
                break
            done_goal.add(st)
            extra = goal_extra[st]
            if extra:
                heappush(pq, (f + extra, cst + extra, st))
                dist[st] = cst + extra
                continue
            end = st
            break
        d = st & 3
        i, j = divmod(st >> 2, NY)
        k0 = j * NX + i
        may_turn = not nt[k0]
        for nd in (0, 1, 2, 3):
            if nd == (d + 2) & 3 or (nd != d and not may_turn):
                continue
            ni, nj = i + DX[nd], j + DY[nd]
            if ni < 0 or nj < 0 or ni >= NX or nj >= NY:
                continue
            k = nj * NX + ni
            if blk[k] and k not in goal_cells:
                continue
            c2 = cst + (1 if inf[k] else OUTSIDE_COST)
            if nd & 1:                                           # a vertical step (south, north)
                if nov[k]:
                    continue
                if crh[k]:
                    c2 += CROSS_COST
                if sv[k]:
                    c2 += NEAR_COST
                c2 += frh[k]                                     # the cost of the horizontal frame border it crosses here (0: none)
            else:                                                # a horizontal step (east, west)
                if noh[k]:
                    continue
                if crv[k]:
                    c2 += CROSS_COST
                c2 += frv[k]
            if nd != d:
                c2 += TURN_COST
            s2 = (ni * NY + nj) * 4 + nd
            if c2 < dist[s2]:
                dist[s2] = c2
                prev[s2] = st
                heappush(pq, (c2 + max(0, gi_lo - ni, ni - gi_hi) + max(0, gj_lo - nj, nj - gj_hi), c2, s2))
    STATS['search'] += time.perf_counter() - t1
    if end is None:
        return None
    path = [end]
    while prev[path[-1]] >= 0:
        path.append(prev[path[-1]])
    return _finish(path[::-1], NY, x0, y0, ra, rb), dist[end]              # dist[end]: what this path cost the search (selftest() reads it)


def unjog(pts, ra, rb, sa, sb, short=2 * G):
    """Remove a jog shorter than `short` next to either end (the grid can leave a 5px step before a goal cell): the end point moves onto
    the line of the stretch before the jog, when that point is still on the same side of its box, 20px from its corners."""
    def on_side(r, side, v):
        lo, hi = _side_cells(r, side, 20)
        return lo - .01 <= v <= hi + .01
    for end in (-1, 0):
        if len(pts) < 4:
            break
        k = len(pts) - 1 if end == -1 else 0
        j, i = (k - 1, k - 2) if end == -1 else (k + 1, k + 2)       # the jog runs from pts[i] to pts[j]; pts[j] to pts[k] enters the box
        side, r = (sb, rb) if end == -1 else (sa, ra)
        if side in 'LR' and abs(pts[j][0] - pts[i][0]) < .01 and 0 < abs(pts[j][1] - pts[i][1]) < short and on_side(r, side, pts[i][1]):
            pts[k] = (pts[k][0], pts[i][1])
            del pts[j]
            if end == -1:
                del pts[-2]
            else:
                del pts[1]
        elif side in 'TB' and abs(pts[j][1] - pts[i][1]) < .01 and 0 < abs(pts[j][0] - pts[i][0]) < short and on_side(r, side, pts[i][0]):
            pts[k] = (pts[i][0], pts[k][1])
            del pts[j]
            if end == -1:
                del pts[-2]
            else:
                del pts[1]
    return pts


def sides_for(ra, rb):
    """The natural pair of sides for an arrow from box ra to box rb first, then the others. route(sc, a, b, '*', '*') uses only the
    first, as the preferred pair; do not loop over this list and take the first pair with a path: that is not the cheapest path."""
    if rb[0] >= ra[0] + ra[2]:
        first = ('R', 'L')
    elif rb[0] + rb[2] <= ra[0]:
        first = ('L', 'R')
    else:
        first = ('B', 'T') if rb[1] > ra[1] else ('T', 'B')
    rest = [('R', 'L'), ('L', 'R'), ('B', 'T'), ('T', 'B'), ('R', 'T'), ('R', 'B'), ('L', 'T'), ('L', 'B'), ('B', 'L'), ('T', 'L')]
    return [first] + [s for s in rest if s != first]


def holds(f, r):
    """Does frame f hold box r?"""
    return f[0] <= r[0] and r[0] + r[2] <= f[0] + f[2] and f[1] <= r[1] and r[1] + r[3] <= f[1] + f[3]


def frame_of(sc, n):
    """The smallest frame that holds box n, or None."""
    r = sc.boxes[n]
    return min((f for f in sc.frames if holds(f, r)), key=lambda f: f[2] * f[3], default=None)


def common_frame(sc, a, b):
    """The smallest frame that holds both boxes, or None."""
    ra, rb = sc.boxes[a], sc.boxes[b]
    both = [f for f in sc.frames if holds(f, ra) and holds(f, rb)]
    return min(both, key=lambda f: f[2] * f[3]) if both else None


def frames_window(sc, a, b):
    """The search window of an arrow between two frames: the frame of each box (the box itself when no frame holds it), the corridor
    between them (the box round both), and WINDOW_MARGIN around that."""
    rs = [frame_of(sc, n) or sc.boxes[n] for n in (a, b)]
    m = WINDOW_MARGIN
    return (min(r[0] for r in rs) - m, min(r[1] for r in rs) - m, max(r[0] + r[2] for r in rs) + m, max(r[1] + r[3] for r in rs) + m)


def route(sc, a, b, sa='R', sb='L', pad=None, span_a=None, span_b=None, accept=None, k=None):
    """Path from side `sa` of box a to side `sb` of box b (sides R, L, T, B), or None when there is no path that keeps the rules.
    sa='*' and sb='*' let the search pick the sides: the pair that faces the other box is preferred, any other side is taken when it
    saves a bend or a crossing (an arrow to a box up and to the right leaves from the top, not from the bottom and around).
    span_a, span_b: (lo, hi), the part of that end's side the search may use (y on R or L, x on T or B); None: all of it.
    accept(points) -> bool: a test a path must pass (route_labelled() asks for room for the label); the K_PATHS cheapest paths of
    the window are tried in cost order, and the cheapest is returned when none passes. k: that many in place of K_PATHS.

    Where it searches. Two boxes in one frame: inside that frame, its border a hard limit, and nowhere else: None means the frame
    has no room (model.route_arrows then grows it, frames.grow). Boxes in two frames: in frames_window() (the two frames and the
    corridor between them), then, when that holds no path, the whole canvas. pad (a number) replaces frames_window by a window that
    many px around the two boxes, for callers that want a small one."""
    natural = None
    if sa == '*' or sb == '*':
        natural = sides_for(sc.boxes[a], sc.boxes[b])[0]
        sa, sb = ('RLTB' if sa == '*' else sa), ('RLTB' if sb == '*' else sb)
    pin = dict(span_a=span_a, span_b=span_b, accept=accept, k=k)
    fr = common_frame(sc, a, b)
    if fr:
        return _route(sc, a, b, sa, sb, 10 ** 6, natural, inside=fr, **pin)
    pts = _route(sc, a, b, sa, sb, frames_window(sc, a, b) if pad is None else pad, natural, **pin)
    if pts:
        return pts
    # After a search that found nothing, the whole canvas, walking back from the target too (prove_none): when the target is walled
    # in, that ends the search at once, where it would visit the whole canvas. It never changes a result.
    return _route(sc, a, b, sa, sb, 10 ** 6, natural, prove_none=True, **pin)


MIN_JOG = 30         # px: a stretch between two bends shorter than this reads as a glitch (check_diag.py warns)


def has_jog(pts):
    """Has the path a stretch between two bends shorter than MIN_JOG? An alternative path with one is never accepted in place of the
    cheapest (route_labelled)."""
    return any(hi - lo < MIN_JOG for _, _, lo, hi in segments(straight([tuple(p) for p in pts]))[1:-1])


SOFT_MARGIN = 300    # px round a frame that route_soft() may use


def route_soft(sc, a, b, frame, sa='*', sb='*'):
    """The path of an arrow between two boxes of `frame` with the frame border as a soft limit, as main's router had it: the window is
    the frame and SOFT_MARGIN around it (then the whole canvas), and each border crossing costs FRAME_OWN_COST. Where it goes past
    the border is where the frame should grow (model._plans). None when there is no path even there."""
    natural = sides_for(sc.boxes[a], sc.boxes[b])[0] if '*' in (sa, sb) else None
    x, y, w, h = frame
    m = SOFT_MARGIN
    sides = ('RLTB' if sa == '*' else sa, 'RLTB' if sb == '*' else sb)
    return _route(sc, a, b, *sides, (x - m, y - m, x + w + m, y + h + m), natural) or \
        _route(sc, a, b, *sides, 10 ** 6, natural, prove_none=True)


def route_labelled(sc, a, b, kind, sa='*', sb='*', w=None, h=18.0, span_a=None, span_b=None, old=None, k=None):
    """route() whose path must leave room for the arrow's label: one straight stretch with the label's length plus LABEL_SHAFT px of
    shaft on each side, where the label touches no box, label, pill or other arrow (place_label with shaft=LABEL_SHAFT), and no jog
    shorter than MIN_JOG. The candidates are the cheapest path, then its alternatives (ovg.search_paths, the penalty method). Returns
    (points, label, room): label as place_label_any gives it, (cx, cy, shift, short), at the place the test found; room is False when
    no path of the K_PATHS cheapest had room, so the cheapest was taken and its label placed as well as it goes (or None). None when
    there is no path.
    old: the path the arrow had (one routed again, not a new one). A candidate must also not be crazier than it (crazier()); when
    none passes every test, the cheapest candidate with no jog that is not crazier wins over room for the label, and only when no
    candidate is that calm is the cheapest kept (model._fill reports it as a PROBLEM). k: the candidates in place of K_PATHS."""
    room = lambda pts: place_label(sc, pts, kind, w, h, shaft=LABEL_SHAFT)
    seen = []

    def accept(p):
        seen.append(p)
        return not has_jog(p) and room(p) is not None and (old is None or not crazier(p, old))
    pts = route(sc, a, b, sa, sb, span_a=span_a, span_b=span_b, accept=accept, k=k)
    if pts is None:
        return None
    if old is not None and crazier(pts, old):
        pts = next((p for p in seen if not has_jog(p) and not crazier(p, old)), pts)
    lab = room(pts)
    if lab:
        return pts, (lab[0], lab[1], None, False), True
    return pts, place_label_any(sc, pts, kind, w, h), False


def _hit(rect, sc, own=None, pad=2, hop_pad=20, g=LABM):
    """Does a label at rect touch a box, a label, a pill (pad), a jump arc (hop_pad) or come closer than g to another arrow? Asks the
    scene's spatial index for what lies within the largest of those margins, so only nearby items are tested."""
    x, y, w, h = rect
    m = max(pad, hop_pad, g)
    q = (x - m, y - m, x + w + m, y + h + m)
    for (bx, by, bw, bh) in itertools.chain(sc.near('boxes', q), sc.near('labels', q), sc.near('pills', q)):
        if bx - pad < x + w and bx + bw + pad > x and by - pad < y + h and by + bh + pad > y:
            return True
    for (x0, y0, x1, y1) in sc.near('hops', q):                 # a jump arc breaks the straight stretch: keep hop_pad px clear of it
        if min(x0, x1) - hop_pad < x + w and max(x0, x1) + hop_pad > x and min(y0, y1) - hop_pad < y + h and max(y0, y1) + hop_pad > y:
            return True
    mine = spatial.freeze_path(own) if own is not None else None
    for pts, (o, c, lo, hi) in sc.near('arrows', q):
        if pts == mine:
            continue
        if (o == 'h' and y - g < c < y + h + g and lo < x + w + g and hi > x - g) or \
                (o == 'v' and x - g < c < x + w + g and lo < y + h + g and hi > y - g):
            return True
    return False                                                 # (a label is opaque: it may sit over the dotted border of a frame)


HOP_R = 7            # hops.py: the radius of a jump arc
HOP_END = 12         # hops.py: no arc within this of either end of a run


def _future_hops(sc, y, lo, hi, own):
    """The jump arcs hops.py will draw on a horizontal stretch at y from lo to hi (the horizontal arrow hops over every vertical one
    that crosses it, HOP_END px or more from the ends of the run): [(x0, x1)] of each, from the arrows in the scene but `own`."""
    mine = spatial.freeze_path(own)
    return [(c - HOP_R, c + HOP_R) for pts, (o, c, lo2, hi2) in sc.near('arrows', (lo, y, hi, y))
            if o == 'v' and pts != mine and lo + HOP_END < c < hi - HOP_END and lo2 + 3 < y < hi2 - 3]


def place_label(sc, pts, kind, w=None, h=18.0, strict=True, shaft=None, relaxed=False):
    """Centre of the label for an arrow: the middle of a straight stretch where the label touches nothing. The stretch that ends in the
    arrowhead counts up to the base of the head (11px). Returns None when no stretch is long enough. A new label has the width of its word
    and 18px; an existing label of another size (a two-line one is 30px tall) passes its own w and h. The label keeps px of shaft on
    each side: `shaft` on every stretch when given; else LABEL_SHAFT at the tail, the tip and a jump (8 when not strict), 8 elsewhere.
    A jump cuts a stretch like a bend: one already drawn (sc.hops), and on a horizontal stretch one hops.py will draw where a vertical
    arrow crosses it (_future_hops), so a label never ends up next to an arc drawn after it.
    relaxed: the last try before an arrow is left with no label (the soft rules give way, the hard one does not): RELAX_SHAFT px of
    shaft on every stretch, any place along it (the middle is preferred, not required), RELAX_GAP px from a box, a label, a pill, a
    jump arc and every other arrow (LABM is the soft distance), so the label still covers nothing."""
    if relaxed:
        shaft, strict = RELAX_SHAFT, False
    w = w if w is not None else draw.label_width(kind)
    best = None
    own_pts = pts
    pts = straight([tuple(x) for x in pts])                     # the points a removed jump arc left inside a straight run go
    n = len(pts) - 1
    for k in range(n):
        p, q = pts[k], pts[k + 1]
        horiz = abs(p[1] - q[1]) < .01
        a, b = (p[0], q[0]) if horiz else (p[1], q[1])
        if k == n - 1:
            b -= 11 * (1 if b > a else -1)                       # the shaft ends at the base of the arrowhead
        lo, hi = min(a, b), max(a, b)
        ext = w if horiz else h
        # a jump arc on this stretch breaks it in two, like a bend: the label goes on one piece, never over the arc
        on = lambda hp: (abs(hp[1] - p[1]) < 1 and abs(hp[3] - p[1]) < 1) if horiz else (abs(hp[0] - p[0]) < 1 and abs(hp[2] - p[0]) < 1)
        cuts = sorted([(min(hp[0], hp[2]), max(hp[0], hp[2])) if horiz else (min(hp[1], hp[3]), max(hp[1], hp[3]))
                       for hp in getattr(sc, 'hops', ()) if on(hp)] + (_future_hops(sc, p[1], lo, hi, own_pts) if horiz else []))
        cuts = [c for c in cuts if c[1] > lo and c[0] < hi]
        pieces, s = [], lo
        for c0, c1 in cuts:
            pieces.append((s, c0))
            s = c1
        pieces.append((s, hi))
        edge_seg = k in (0, n - 1) or bool(cuts)                 # a stretch at the tail, the tip or a jump needs 20px of shaft each side
        margin = shaft if shaft is not None else (LABEL_SHAFT if strict else 8) if edge_seg else 8
        whole = n == 1                                           # a straight arrow: its label belongs in the middle of the shaft
        hit = (lambda r: _hit(r, sc, own=own_pts, pad=RELAX_GAP, hop_pad=RELAX_GAP, g=RELAX_GAP)) if relaxed else \
            (lambda r: _hit(r, sc, own=own_pts, hop_pad=LABEL_SHAFT if strict or shaft else 8))
        for plo, phi in pieces:
            if phi - plo < ext + 2 * margin:
                continue
            mid = (plo + phi) / 2
            near = min(max((lo + hi) / 2, plo + ext / 2 + margin), phi - ext / 2 - margin)   # the place in this piece nearest that middle
            slide = [mid, near]
            if not (whole and not cuts) or relaxed:
                t = plo + ext / 2 + margin
                while t <= phi - ext / 2 - margin:
                    slide.append(t)
                    t += RELAX_STEP if relaxed else 10
                slide += [phi - ext / 2 - margin] if relaxed else []
            for pos in slide:
                cx, cy = (pos, p[1]) if horiz else (p[0], pos)
                rect = (cx - w / 2, cy - h / 2, w, h)
                if hit(rect):
                    continue
                if whole:                                        # check_diag.py fails a straight arrow's label off its middle
                    score = -abs(pos - (lo + hi) / 2)
                else:
                    score = (phi - plo) + (30 if k == n - 1 else 0) - abs(pos - mid) * 0.5
                if best is None or score > best[0]:
                    best = (score, (cx, cy))
    return best[1] if best else None


def place_label_any(sc, pts, kind, w=None, h=18.0):
    """The label of an arrow, in the one order every script uses: on a stretch with LABEL_SHAFT px of shaft each side; else with
    that much at the tail, the tip and a jump only; else with 8px (a short arrow: check_diag.py warns with the measure); else beside
    its shaft (place_label_beside); else relaxed (place_label relaxed=True: the soft rules give way, the label still covers nothing).
    Returns (cx, cy, shift, short): shift is None on the shaft and (dx, dy) beside it (draw.label shift); short is True when less
    than LABEL_SHAFT px of shaft is left. None when there is no place at all."""
    lab = place_label(sc, pts, kind, w, h, shaft=LABEL_SHAFT) or place_label(sc, pts, kind, w, h)
    if lab:
        return lab[0], lab[1], None, False
    lab = place_label(sc, pts, kind, w, h, strict=False)
    if lab:
        return lab[0], lab[1], None, True
    bs = place_label_beside(sc, pts, kind, w, h)
    if bs:
        return bs[0], bs[1], bs[2:], False
    lab = place_label(sc, pts, kind, w, h, relaxed=True)
    return (lab[0], lab[1], None, True) if lab else None


BESIDE_GAP = 5.0


def place_label_beside(sc, pts, kind, w=None, h=18.0):
    """For an arrow whose shaft is too short to carry its label (place_label finds no place, not even with 8px of shaft): the label
    BESIDE the middle of its longest stretch, BESIDE_GAP px from the line: right of a vertical stretch (else left), above a horizontal
    one (else below), where it touches nothing (_hit). Returns (cx, cy, dx, dy): the centre on the shaft, and the shift to where it is
    drawn (draw.label shift), or None."""
    w = w if w is not None else draw.label_width(kind)
    p = straight([tuple(x) for x in pts])
    n = len(p) - 1
    stretches = []
    for k in range(n):
        a, b = p[k], p[k + 1]
        horiz = abs(a[1] - b[1]) < .01
        lo, hi = (a[0], b[0]) if horiz else (a[1], b[1])
        if k == n - 1:
            hi -= 11 * (1 if hi > lo else -1)                    # the shaft ends at the base of the arrowhead
        stretches.append((abs(hi - lo), horiz, (lo + hi) / 2, a[1] if horiz else a[0]))
    if any(length >= (w if horiz else h) + 16 for length, horiz, _, _ in stretches):
        return None                                              # only a SHORT arrow: a long stretch that is blocked is a routing problem
    for length, horiz, mid, c in sorted(stretches, reverse=True):
        if length <= 0:
            continue
        cx, cy = (mid, c) if horiz else (c, mid)
        sides = ((0, -(h / 2 + BESIDE_GAP)), (0, h / 2 + BESIDE_GAP)) if horiz else ((w / 2 + BESIDE_GAP, 0), (-(w / 2 + BESIDE_GAP), 0))
        for dx, dy in sides:
            if not _hit((cx + dx - w / 2, cy + dy - h / 2, w, h), sc, own=pts):
                return cx, cy, dx, dy
    return None


def straight(pts):
    """The corners of a path: points inside a straight run (the ends of a removed jump arc) are dropped."""
    out = [pts[0]]
    for p, q in zip(pts[1:], pts[2:]):
        o = out[-1]
        if (abs(o[0] - p[0]) < .01 and abs(p[0] - q[0]) < .01) or (abs(o[1] - p[1]) < .01 and abs(p[1] - q[1]) < .01):
            continue
        out.append(p)
    return out + [pts[-1]] if len(pts) > 1 else out


def _crossings(segs, other):
    n = 0
    for o, c, lo, hi in segs:
        for o2, c2, lo2, hi2 in other:
            if o != o2 and lo + .5 < c2 < hi - .5 and lo2 + .5 < c < hi2 - .5:
                n += 1
    return n


def outside_length(pts, frames):
    """px of the path that lie outside every frame (strictly inside one counts as inside, as the searches have it)."""
    out = 0.0
    for o, c, lo, hi in segments(straight([tuple(x) for x in pts])):
        cover = []
        for x, y, w, h in frames:
            (a0, a1, b0, b1) = (y, y + h, x, x + w) if o == 'h' else (x, x + w, y, y + h)
            if a0 < c < a1 and b1 > lo and b0 < hi:
                cover.append((max(lo, b0), min(hi, b1)))
        inside, end = 0.0, lo
        for s0, s1 in sorted(cover):
            if s1 > end:
                inside += s1 - max(s0, end)
                end = s1
        out += hi - lo - inside
    return out


# A crazy path goes round the world to come back near where it started (crazy(), is_crazy()). Length alone is not crazy: a long
# path that stays in the rectangle of its two ends goes where it has to. Outside travel is not part of it (OUTSIDE_COST, the search).
CRAZY_OVERSHOOT = 300        # px beyond the rectangle of its ends: past this the eye sees a loop round something, whatever else
CRAZY_OVERSHOOT_MULTI = 100  # px beyond it that is crazy already when the path also turns back twice or more (square curves)
CRAZY_REVERSALS = 2          # that many turns back (on one axis) or more make the smaller overshoot crazy
CRAZY_RUN_MIN = 30           # px: a run shorter than this (a port jog, a step round a box corner) is no turn back


def crazy(pts):
    """(overshoot, reversals) of a path. overshoot: the px it goes beyond the rectangle spanned by its two end points, the largest of
    the four sides (a monotone path: 0). reversals: how many times it turns back on one axis (a run right, later a run left; down,
    later up), runs shorter than CRAZY_RUN_MIN not counted."""
    p = straight([tuple(x) for x in pts])
    if len(p) < 2:
        return 0.0, 0
    (x0, y0), (x1, y1) = p[0], p[-1]
    lo_x, hi_x, lo_y, hi_y = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
    over = max([0.0] + [max(lo_x - x, x - hi_x, lo_y - y, y - hi_y) for x, y in p])
    turns, last = 0, [0, 0]                      # per axis (x, y): the sign of the last run that counted
    for u, v in zip(p, p[1:]):
        for k in (0, 1):
            d = v[k] - u[k]
            if abs(d) >= CRAZY_RUN_MIN:
                sg = 1 if d > 0 else -1
                turns += last[k] == -sg
                last[k] = sg
    return over, turns


def is_crazy(pts):
    """Is the path crazy: overshoot over CRAZY_OVERSHOOT, or CRAZY_REVERSALS turns back or more with overshoot over
    CRAZY_OVERSHOOT_MULTI? push.straighten opens a short way for such an arrow; model.route_arrows does not draw a low-importance
    arrow it routes now whose path is one (a note on its tail box instead)."""
    over, turns = crazy(pts)
    return over > CRAZY_OVERSHOOT or (turns >= CRAZY_REVERSALS and over > CRAZY_OVERSHOOT_MULTI)


def crazier(new, old):
    """Is the new path crazy (is_crazy) and crazier than the old one on either of crazy()'s numbers? An arrow routed again (to improve
    it, or because a push or a repair cut it) is never made crazier while a calmer path exists (route_labelled's old)."""
    if not is_crazy(new):
        return False
    return any(n > o for n, o in zip(crazy(new), crazy(old)))


def path_cost(sc, pts, a, b):
    """What the search charges for a drawn path, without the per-step closeness and side costs: 1 per 5px inside a frame and
    OUTSIDE_COST outside every frame, TURN_COST per bend, CROSS_COST per crossing with another arrow of sc, and the frame border
    costs; JOG_COST per jog shorter than 30px; SELF_CROSS_COST per place where it crosses itself. Used to compare an old path with a
    new one."""
    p = straight([tuple(x) for x in pts])
    segs = segments(p)
    cost = sum(hi - lo for _, _, lo, hi in segs) / G + TURN_COST * (len(p) - 2)
    cost += (OUTSIDE_COST - 1) * outside_length(p, sc.frames) / G
    cost += JOG_COST * sum(1 for _, _, lo, hi in segs[1:-1] if hi - lo < 30)      # a jog shorter than 30px (SKILL.md: never leave one)
    cost += SELF_CROSS_COST * self_crossings(p)                                 # a loop: never the cheaper path
    for q in sc.arrows:
        if straight([tuple(x) for x in q]) != p:
            cost += CROSS_COST * _crossings(segs, segments(straight([tuple(x) for x in q])))
    ra, rb = sc.boxes[a], sc.boxes[b]
    for f in sc.frames:
        x, y, w, h = f
        own = any(f[0] <= r[0] and r[0] + r[2] <= f[0] + f[2] and f[1] <= r[1] and r[1] + r[3] <= f[1] + f[3] for r in (ra, rb))
        border = [('h', y, x, x + w), ('h', y + h, x, x + w), ('v', x, y, y + h), ('v', x + w, y, y + h)]
        cost += (FRAME_OWN_COST if own else FRAME_COST) * _crossings(segs, border)
    return cost


def selftest():
    """Small fixed scenes, one per rule, so a rule that silently stops working fails here. (The frame border cost once never applied,
    because each step looked at the wrong axis, and nothing measured it.) Prints one line per check; exits 1 on a failure."""
    import sys, time
    import svgmeta
    bad = []
    BOUNDS = (-600, -600, 3000, 3000)                            # a real diagram always has bounds: the canvas

    def Sc(boxes, frames=(), arrows=()):
        return Scene(boxes, frames, arrows=arrows, bounds=BOUNDS)

    def check(name, ok, detail=''):
        print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, (': ' + detail) if detail and not ok else ''))
        if not ok:
            bad.append(name)

    A, B = (0, 200, 100, 60), (800, 200, 100, 60)
    # 1. a frame between the two boxes costs FRAME_COST per border; a frame that holds an end costs FRAME_OWN_COST per border
    wall = (400, -2000, 100, 4200)
    p = _route(Sc({1: A, 2: B}, [wall]), 1, 2, 'R', 'L', 260)
    check('a frame that holds neither end costs 2 x FRAME_COST to go through', p is not None and LAST_COST >= 2 * FRAME_COST + 100,
          'cost %s' % LAST_COST)
    base = LAST_COST
    own = (-100, 100, 450, 200)
    p = _route(Sc({1: A, 2: B}, [wall, own]), 1, 2, 'R', 'L', 260)
    cheaper = (OUTSIDE_COST - 1) * (outside_length(p or [], [wall]) - outside_length(p or [], [wall, own])) / G   # its steps inside it
    check('a frame that holds one end costs FRAME_OWN_COST to leave', p is not None and abs(LAST_COST - base - FRAME_OWN_COST + cheaper) < 10,
          'cost %s, without that frame %s, %s cheaper inside it' % (LAST_COST, base, cheaper))
    # 2. two horizontal arrows keep HARD_H apart
    A2, B2 = (0, 0, 100, 60), (800, 400, 100, 60)
    other = [(150, 200), (750, 200)]
    p = route(Sc({1: A2, 2: B2}, arrows=[other]), 1, 2, '*', '*')
    near = [s for s in segments(p or []) if s[0] == 'h' and abs(s[1] - 200) < HARD_H and s[2] < 750 and s[3] > 150]
    check('a horizontal keeps %dpx from another horizontal' % HARD_H, p is not None and not near, 'path %s' % p)
    # 3. no crossing within END_CLEAR of the end of another line
    stub = [(450, -100), (450, 215)]
    p = route(Sc({1: A, 2: B}, arrows=[stub]), 1, 2, 'R', 'L')
    close = [s for s in segments(p or []) if s[0] == 'h' and s[2] < 450 < s[3] and 215 - END_CLEAR < s[1] < 215 + END_CLEAR]
    check('no crossing within %dpx of a line end' % END_CLEAR, p is not None and not close, 'path %s' % p)
    # 4. a box walled in: no path, and the walk back proves it at once (the whole-canvas search would visit every state)
    ring = {1: (500, 500, 100, 60), 2: (2000, 500, 100, 60), 3: (380, 380, 340, 60), 4: (380, 620, 340, 60), 5: (380, 380, 60, 300),
            6: (660, 380, 60, 300)}
    t = time.time()
    p = route(Sc(ring), 1, 2, '*', '*')
    check('no path is proved fast', p is None and time.time() - t < 5, 'path %s, %.1fs' % (p, time.time() - t))
    t = time.time()                              # the same ring round the target: the walk back proves it (the search would not)
    p = route(Sc(ring), 2, 1, '*', '*')
    check('no path into a walled-in box is proved fast', p is None and time.time() - t < 5, 'path %s, %.1fs' % (p, time.time() - t))
    # 5. a straight arrow's label sits in the middle of its shaft
    sc = Sc({1: A, 2: B})
    pts = [(100, 230), (800, 230)]
    lab = place_label(sc, pts, 'follow-up')
    check('a straight arrow has its label in the middle', lab is not None and abs(lab[0] - (100 + 800 - 11) / 2) < 1, 'label %s' % (lab,))
    # 6. a pinned arrow is still an arrow to every script
    pl = draw.arrow([(1, 2), (3, 2)], 'led to', 1, 2)
    svgmeta.pin(pl)
    pinned = svgmeta.is_pinned(pl) and svgmeta.arrow_of(pl) == (1, 2, 'led to')
    svgmeta.pin(pl, False)
    check('pin keeps the arrow readable', pinned and not svgmeta.is_pinned(pl) and svgmeta.arrow_of(pl) == (1, 2, 'led to'))
    # 7. path_cost: a jog shorter than 30px costs JOG_COST
    c1 = path_cost(Sc({1: A, 2: B}), [(100, 230), (400, 230), (400, 245), (800, 245)], 1, 2)
    c2 = path_cost(Sc({1: A, 2: B}), [(100, 230), (400, 230), (400, 275), (800, 275)], 1, 2)
    check('a short jog costs JOG_COST', abs((c1 - c2) - (JOG_COST - OUTSIDE_COST * 30 / G)) < .01, '%s vs %s' % (c1, c2))   # 15px jog
    # vs 45px, outside every frame
    # 8. a short vertical arrow (38px between two boxes): no place on its shaft, its label is drawn beside it; a long one never is
    up = [(50, 238), (50, 200)]
    s8 = Sc({1: (0, 100, 100, 100), 2: (0, 238, 100, 60)}, arrows=[up])
    bs = place_label_beside(s8, up, 'follow-up')
    check('a short arrow has its label beside its shaft', place_label(s8, up, 'follow-up', strict=False) is None and bs is not None
          and bs[:2] == (50, 224.5) and bs[2] > 0 and bs[3] == 0, str(bs))      # the shaft runs 238 to 211 (the head is 11px)
    check('a long arrow never has its label beside its shaft', place_label_beside(Sc({1: A, 2: B}), [(100, 230), (800, 230)], 'led to') is None)
    # 9. a box two places down the same column: the arrow leaves one side and runs down beside the column into the SAME side (2 bends).
    #    The first pair of sides_for() that has a path (bottom to top is blocked, so right to left) is a detour round the far side.
    col = Sc({1: (0, 0, 200, 60), 3: (0, 120, 200, 60), 2: (0, 240, 200, 60)})
    p = route(col, 1, 2, '*', '*')
    sp = straight(p or [(0, 0)])
    check('an arrow down its own column leaves and enters the same side with 2 bends', p is not None and len(sp) == 4
          and abs(sp[0][0] - sp[-1][0]) < .01, 'path %s' % (p,))
    # 10. OUTSIDE_COST: two frames side by side, five lines down the 100px gap between them. Through the gap the arrow crosses the
    #     five (5 x CROSS_COST); round under the frames it crosses none and is short enough to win at a step cost of 1 everywhere.
    #     With a step outside the frames at 5 (OUTSIDE_COST when on), the arrow takes the gap (its only stretch outside a frame).
    f1, f2 = (0, 0, 400, 400), (500, 0, 400, 400)
    lines = [[(x, 20), (x, 380)] for x in (420, 435, 450, 465, 480)]
    s10 = {1: (250, 300, 100, 60), 2: (550, 300, 100, 60)}
    import route as me                                           # the searches read the module's constant (selftest runs as route)
    keep = me.OUTSIDE_COST
    try:
        me.OUTSIDE_COST = 1
        round_ = route(Sc(s10, [f1, f2], arrows=lines), 1, 2, '*', '*')
        me.OUTSIDE_COST = 5
        p = route(Sc(s10, [f1, f2], arrows=lines), 1, 2, '*', '*')
    finally:
        me.OUTSIDE_COST = keep
    check('a step outside every frame at OUTSIDE_COST 5: the arrow takes the gap between two frames, not the way round them',
          round_ is not None and max(q[1] for q in round_) > 400 and p is not None and max(q[1] for q in p) < 400
          and outside_length(p, [f1, f2]) <= 100, 'at cost 1: %s; at 5: %s' % (round_, p))
    # 11. crazy(): overshoot past the rectangle of the two ends, and turns back on one axis
    stair = [(0, 0), (400, 0), (400, 300), (800, 300), (800, 600), (1200, 600), (1200, 900), (2000, 900)]
    bulge = [(0, 0), (0, -250), (600, -250), (600, 0)]                         # out 250 above both ends, and back down
    loop = [(0, 0), (-400, 0), (-400, 500), (300, 500)]                        # 400 left of both ends before it heads right
    zigzag = [(0, 0), (300, 0), (300, 60), (-150, 60), (-150, 120), (300, 120), (300, 180), (200, 180)]
    jog = [(0, 0), (100, 0), (100, 20), (80, 20), (80, 200)]                   # a 20px step back: a jog, not a turn back
    check('crazy(): a monotone staircase has no overshoot and no turn back', crazy(stair) == (0, 0) and not is_crazy(stair),
          str(crazy(stair)))
    check('crazy(): one bulge: the overshoot is its depth, one turn back (down after up); not crazy under %dpx' % CRAZY_OVERSHOOT,
          crazy(bulge) == (250, 1) and not is_crazy(bulge), str(crazy(bulge)))
    check('crazy(): a loop round the far side is crazy', crazy(loop) == (400, 1) and is_crazy(loop), str(crazy(loop)))
    check('crazy(): a zigzag back and forth turns back twice or more and is crazy past %dpx' % CRAZY_OVERSHOOT_MULTI,
          crazy(zigzag)[1] >= CRAZY_REVERSALS and crazy(zigzag)[0] > CRAZY_OVERSHOOT_MULTI and is_crazy(zigzag), str(crazy(zigzag)))
    check('crazy(): a run shorter than CRAZY_RUN_MIN is no turn back', crazy(jog)[1] == 0, str(crazy(jog)))
    # 12. a path over itself: out left, up round a corner, right, and back down across its own first stretch (the loop of 2026-12-04)
    over = [(100, 230), (58, 230), (58, 165), (68, 165), (68, 1000), (400, 1000)]
    calm = [(100, 230), (68, 230), (68, 1000), (400, 1000)]
    check('self_crossings: the loop crosses its own first stretch once, a calm path never', self_crossings(over) == 1
          and self_crossings(calm) == 0, '%s %s' % (self_crossings(over), self_crossings(calm)))
    s12 = Sc({1: (100, 200, 200, 100), 2: (400, 950, 200, 100)})
    check('path_cost: a path over itself costs SELF_CROSS_COST more', path_cost(s12, over, 1, 2) - path_cost(s12, calm, 1, 2)
          >= SELF_CROSS_COST, '%s vs %s' % (path_cost(s12, over, 1, 2), path_cost(s12, calm, 1, 2)))
    # 13. the zone round the own box: another arrow enters the left side of box 1 with a step close to it, so its only crossing
    #     place clear of both its ends lies in front of box 1. The path must not run down beside box 1 to reach it (nor loop to it):
    #     it goes out to the edge of the zone and straight down, crossing the other arrow END_CLEAR from its step (2 bends). Under
    #     the old rules (END_CLEAR 30, a no-turn ring only) it went up round the top of box 1 and down its far side (4 bends).
    A13, C13 = (500, 500, 200, 100), (500, 1000, 200, 100)
    other = [(200, 580), (440, 580), (440, 560), (500, 560)]
    p = route(Sc({1: A13, 2: C13}, arrows=[other]), 1, 2, 'L', '*')
    hug = [s for s in segments(p or []) if s[0] == 'v' and A13[0] - TURN_FREE < s[1] < A13[0] and s[2] < A13[1] + A13[3]
           and s[3] > A13[1]]
    check('out to the edge of the zone and straight down: 2 bends, never beside its own box inside the zone, never over itself',
          p is not None and not hug and self_crossings(p) == 0 and len(straight(p)) == 4, 'path %s' % (p,))
    print('route self-test %s' % ('OK' if not bad else 'FAILED: %d' % len(bad)))
    if bad:
        sys.exit(1)


if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['selftest']:
        import importlib                         # run the module that ovg.py imports, so that LAST_COST and STATS are one
        importlib.import_module('route').selftest()
    else:
        sys.exit('usage: route.py selftest   (as a module: see the docstring)')
