#!/usr/bin/env python3
"""The geometry of a lineage diagram (dom.Doc: boxes, frames, labels, `new` pills, arrows) as a route.Scene, so the router sees the
diagram as it is, and the routing of arrows in the document.

    sc, info = model.read(doc)
    info: {'titles': {num: title}, 'prs': {num}, 'right': x, 'bottom': y, 'legend': (x, y, w, h) or None}

Every function here reads and changes the document through its elements (dom.py); none takes or returns the file's text.
"""
import contextlib, copy, itertools, math, os, sys, tempfile, time
import xml.etree.ElementTree as ET
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from typing import NamedTuple, Any
import dom, route


class Arrow(NamedTuple):
    """One arrow: its two box numbers and its word. Callers use the names (x.kind), never the position (x[2]): a bare (a, b, kind)
    tuple, documented as (a, kind, b), was formatted in the wrong order by three scripts, each crashing only when an arrow got no
    label."""
    a: int
    b: int
    kind: str


def no_label(x: Arrow) -> str:
    """The PROBLEM text for an arrow that found no place for its label: one wording, written once, for every script."""
    return '#%d %s #%d has no label: no place on it or beside it' % (x.a, x.kind, x.b)


def count_arrows(doc) -> int:
    """Arrows drawn in the picture. move.py and reroute.py compare it before and after their work."""
    return len(doc.arrows())


arrow_points = dom.points


MARKER_KIND = {'h-child': 'child', 'h-closed': 'closed by', 'h-work': 'work done by', 'h-led': 'led to', 'h-blocked': 'blocked by',
               'h-resolved': 'blocked by', 'h-ref': 'related', 'h-cross': 'supersedes', 'h-evid': 'evidence, does not close', 'h-dup': 'duplicate of'}


def _side(p, r, tol=1.5):
    x, y, w, h = r
    if y - 1 <= p[1] <= y + h + 1:
        if abs(p[0] - (x + w)) < tol:
            return 'R'
        if abs(p[0] - x) < tol:
            return 'L'
    if x - 1 <= p[0] <= x + w + 1:
        if abs(p[1] - y) < tol:
            return 'T'
        if abs(p[1] - (y + h)) < tol:
            return 'B'
    return None


SLOT = 'slot:%d'                # the comment that holds a taken-out arrow's place in the arrows layer; never left in a written file
_slots = itertools.count(1)
GROW_STEP = 40                  # px a frame grows by when an arrow between two of its boxes has no path inside it (frames.grow)
GROW_STEPS = 8                  # at most this many steps for one arrow; then it has no path, and the frame keeps its size


class Pending(NamedTuple):
    """An arrow to route: taken out of the picture (take_out) or new (new_arrow). Its path goes where its slot is."""
    a: int
    b: int
    kind: str
    el: Any                     # the path element, out of every document: its attributes are kept, its d is replaced (never changed)
    slot: str                   # the text of the slot comment in the arrows layer
    old: bool                   # it had a path before (take_out); False for a new arrow
    lab: Any = None             # its label element as it was (take_out), put back with the path when it keeps its old markup
    sides: tuple = ('*', '*')   # the sides it must leave a and enter b by (route.route)
    pin: bool = False           # mark the new path as chosen by the user (svgmeta.pin)
    keep: bool = False          # an arrow the caller did not ask to route (a push cut it): with no path it keeps its old markup


class Routed(NamedTuple):
    routed: list                # (a, b, bends, room): room is False when no path of the cheapest had room for the full label
    failed: list                # (a, b, kind, why)
    grown: list                 # (frame title, px) of every frame grown to make room
    unlabelled: list            # [Arrow] still with no label after finish()
    noted: list = []            # (a, b, kind, why): low-importance arrows routed now whose path was crazy: a note on box a instead


NOTED = 'low importance and a crazy path (route.is_crazy): not drawn'   # the start of the `why` of a Routed.noted arrow


def arrow_at(p, boxes=None):
    """The Arrow of a path element: its data-from, data-to and data-kind; for an old file without them, the boxes its two ends touch
    and the word of its arrowhead. None when that cannot be told."""
    k = dom.key(p)
    if k:
        return Arrow(*k)
    if boxes is None:
        return None
    pts = dom.points(p)
    if not pts:
        return None
    ends = [next((n for n, r in boxes.items() if _side(q, r)), None) for q in (pts[0], pts[-1])]
    mk = (p.get('marker-end') or '')[len('url(#'):-1]
    return Arrow(ends[0], ends[1], MARKER_KIND.get(mk, 'related')) if None not in ends else None


def _slot_index(doc, slot):
    return next((i for i, el in enumerate(doc.arrows_g) if not isinstance(el.tag, str) and el.text == slot), None)


def take_out(doc, paths, sides=None, pin=(), keep=()):
    """Take the arrows `paths` (path elements of doc) out of the picture, each with its label: a slot comment stays where the path was.
    They are taken in the order of the arrows layer. Returns [Pending]. sides {(a, b): (sa, sb)} and pin {(a, b)}: what route_arrows
    should keep to for those arrows. keep: the paths a push cut, which nobody asked to route: one that finds no path keeps its old
    markup (check_diag.py then fails it, so the loss is never silent), rather than disappear."""
    boxes = None
    out = []
    keep = {id(p) for p in keep}
    order = {id(el): i for i, el in enumerate(doc.arrows_g)}
    foreign = [p for p in paths if id(p) not in order]
    if foreign:                                           # an element of another document (held across a copy): a bug, never skipped
        raise ValueError('take_out: %d arrow(s) not in this document: %s' % (len(foreign), [dom.key(p) for p in foreign]))
    for p in sorted({id(p): p for p in paths}.values(), key=lambda p: order[id(p)]):
        at = arrow_at(p)
        if at is None:
            boxes = boxes if boxes is not None else doc.box_rects()
            at = arrow_at(p, boxes)
        if at is None:
            continue                                      # ends on no box: the checker reports it; nothing to route
        lab = doc.label_of(p)
        if lab is not None:
            doc.labels_g.remove(lab)
        slot = SLOT % next(_slots)
        i = list(doc.arrows_g).index(p)
        doc.arrows_g.remove(p)
        c = ET.Comment(slot)
        c.tail = '\n'
        doc.arrows_g.insert(i, c)
        out.append(Pending(at.a, at.b, at.kind, p, slot, True, lab, tuple((sides or {}).get(at[:2], ('*', '*'))), at[:2] in pin,
                           id(p) in keep))
    return out


def new_arrow(doc, a, b, kind, sides=('*', '*')):
    """A slot for a new arrow, at the end of the arrows layer. Returns a Pending."""
    import draw
    slot = SLOT % next(_slots)
    c = ET.Comment(slot)
    c.tail = '\n'
    doc.arrows_g.append(c)
    return Pending(a, b, kind, draw.arrow([(0, 0), (0, 0)], kind, a, b), slot, False, None, tuple(sides))


def _put(doc, p, el, lab):
    """The slot of p holds el (a path element) again, and lab joins the labels; with el None the slot goes."""
    i = _slot_index(doc, p.slot)
    if i is None:
        if el is None:
            return                                        # a slot dropped already (route_arrows drops this call's leftovers)
        raise ValueError('the slot of #%d %s #%d is not in this document: the arrow would be lost' % (p.a, p.kind, p.b))
    doc.arrows_g.remove(doc.arrows_g[i])
    if el is not None:
        el.tail = '\n'
        doc.arrows_g.insert(i, el)
        if lab is not None:
            doc.add_label(lab)


def put_back(doc, p):
    """Put a taken-out arrow back as it was, with its label."""
    if p.old:
        _put(doc, p, copy.deepcopy(p.el), copy.deepcopy(p.lab) if p.lab is not None else None)


def drop_slot(doc, p):
    _put(doc, p, None, None)


START = {}                  # (a, b, kind) -> the arrow's path when the run began (start_paths); empty: the path before each reroute
REPORT_CRAZIER = True       # _fill prints a PROBLEM for each reroute that is crazier; lineage.py turns it off and compares final paths


def start_paths(doc, new_only=False):
    """Remember the path of every arrow as the run begins (lineage.py: one process, one run). An arrow routed again is then compared
    with that path, not with the one the step before left, so a run of pushes cannot make it crazier step by step. new_only: add
    only the arrows START does not have yet (lineage.py, after a step that drew new arrows: their first committed path)."""
    if not new_only:
        START.clear()
    for p in doc.arrows():
        if dom.key(p) and dom.key(p) not in START:
            START[dom.key(p)] = dom.points(p)


def crazier_than_start(doc):
    """[(a, b, kind, now (overshoot, turns back), start)] of the arrows whose final path is crazier than their path in START."""
    out = []
    for p in doc.arrows():
        k = dom.key(p)
        if k in START and route.crazier(dom.points(p), START[k]):
            out.append(k + (route.crazy(dom.points(p)), route.crazy(START[k])))
    return out


def _old_path(p):
    """The path to compare a Pending arrow routed again with: its path when the run began (START), else the one it had before it was
    taken out; None for a new arrow."""
    if not p.old:
        return None
    return START.get((p.a, p.b, p.kind)) or dom.points(p.el)


ROUTE_TIME = {}             # (a, b) -> [searches, seconds]: what each arrow cost the router in this process (lineage.py reports it)
TIMES = {}                  # phase -> [calls, seconds] of the work after routing (finish, settle): lineage.py reports it


@contextlib.contextmanager
def timed(name):
    t = time.perf_counter()
    try:
        yield
    finally:
        v = TIMES.setdefault(name, [0, 0.0])
        v[0] += 1
        v[1] += time.perf_counter() - t


def _route_one(sc, p, k=None):
    """route.route_labelled for one Pending, or None (no path, or a box that is not drawn). An arrow routed again is never made
    crazier than its old path while a calmer candidate exists (route_labelled's old). k: route_labelled's k."""
    if p.a not in sc.boxes or p.b not in sc.boxes:
        return None
    import time
    t = time.perf_counter()
    try:
        return route.route_labelled(sc, p.a, p.b, p.kind, *p.sides, old=_old_path(p), k=k)
    finally:
        rt = ROUTE_TIME.setdefault((p.a, p.b), [0, 0.0])
        rt[0] += 1
        rt[1] += time.perf_counter() - t


def _by_importance(items, sc):
    """Pending arrows, the most important first (draw.IMPORTANCE), then the shortest (box centres)."""
    import draw
    centre = lambda n: (sc.boxes[n][0] + sc.boxes[n][2] / 2, sc.boxes[n][1] + sc.boxes[n][3] / 2) if n in sc.boxes else (0, 0)
    return sorted(items, key=lambda p: (-draw.IMPORTANCE.get(p.kind, 2), sum(abs(u - v) for u, v in zip(centre(p.a), centre(p.b)))))


STRETCH = (0.05, 0.1, 0.15, 0.2, 0.25, 0.3)            # what a frame grows by, as a share of its size, in the stretches _plans tries
GROW_MAX = GROW_STEP * GROW_STEPS                        # px a frame may grow on one side for one arrow


def _plans(sc, p, frame):
    """The inflations to try for an arrow p with no path inside `frame`, in order: [(grow_by {side: px}, profile)] for
    frames.inflate. Where the arrow fits best is its path with the frame as a soft limit (route.route_soft): the sides that path
    goes past get the overshoot plus the border clearance (route.FPROX and two lattice steps), stretched graded toward them, then
    linear, then with no stretch (profile edge: the room opens at the border) once, 1.5 and 2 times the overshoot, at most GROW_MAX.
    Then, and first when no such path exists (the arrow is walled in by other arrows, not by the border), the stretches that open
    lanes everywhere in the frame, the smallest growth first (left and top count 1.5 times): graded toward one side, linear along
    one axis, a balloon on both, each by STRETCH of the frame's size; no side grows more than GROW_MAX."""
    soft = route.route_soft(sc, p.a, p.b, frame, *p.sides)
    x, y, w, h = frame
    need = {}
    if soft:
        over = {'left': x - min(q[0] for q in soft), 'right': max(q[0] for q in soft) - x - w,
                'top': y - min(q[1] for q in soft), 'bottom': max(q[1] for q in soft) - y - h}
        need = {sd: min(GROW_MAX, 10 * math.ceil((v + route.FPROX + 2 * route.G) / 10)) for sd, v in over.items() if v > 0}
    plans = [(need, pr) for pr in ('graded', 'linear')] if need else []
    plans += [({sd: min(GROW_MAX, 10 * math.ceil(v * f / 10)) for sd, v in need.items()}, 'edge') for f in (1, 1.5, 2)] if need else []
    size = {'left': w, 'right': w, 'top': h, 'bottom': h}
    shapes = [({sd: 1.0}, 'graded') for sd in ('top', 'bottom', 'left', 'right')] + \
             [({'top': .5, 'bottom': .5}, 'linear'), ({'left': .5, 'right': .5}, 'linear'),
              ({'left': .5, 'right': .5, 'top': .5, 'bottom': .5}, 'linear')]
    stretch = [({sd: v * f * size[sd] for sd, v in sh.items()}, pr) for f in STRETCH for sh, pr in shapes]
    stretch = [pl for pl in stretch if max(pl[0].values()) <= GROW_MAX]
    # the least growth first; growing left or up costs half as much again, since it moves the frame out of its column (or the
    # whole picture, past the top or the left edge)
    return plans + sorted(stretch, key=lambda pl: sum(v * (1.5 if sd in ('left', 'top') else 1) for sd, v in pl[0].items()))


def _grow_for(doc, p, frame, keep_out):
    """Grow `frame` for the arrow p, which has no path inside it, by the first of _plans after which p has a path inside it
    (frames.inflate: the frame's area grows, its content is stretched, its neighbours move rigidly; nothing is routed but p, and an
    arrow whose corridor step found no room, which must find a path too: a growth is taken whole or not at all). Each plan is tried
    on a copy of the document. A cut arrow that was already invalid before (an input fault) does not veto it: with no path it keeps
    its old markup. Returns (the copy with all of them drawn, its scene, [(Pending, route_labelled result)], description), or None."""
    was_bad = {(arrow_at(q) or (0, 0))[:2] for q in invalid(doc)}
    fm = frames_mod()
    for grow_by, profile in _plans(scene(doc, keep_out), p, frame):
        t = doc.copy()
        push = fm.inflate(t, frame, grow_by, profile)
        broken = [q for q in invalid(t) if (arrow_at(q) or (0, 0))[:2] not in was_bad]   # what the inflation left invalid
        cut = take_out(t, list(push.cut) + broken)
        sc = scene(t, keep_out)
        if _route_one(sc, p) is None:                     # p first, alone: most plans fail here, at the cost of one search
            continue
        drawn = []
        for q in [p] + _by_importance(cut, sc):
            res = _route_one(sc, q)
            if res is None and q is not p and (q.a, q.b) in was_bad:
                put_back(t, q)
                sc = scene(t, keep_out)
                continue
            if res is None:
                break
            _fill(t, sc, q, res)
            drawn.append((q, res))
        else:
            moved = '; '.join('%s %s' % (_frame_title(t, nw)[:24], _shift_text(old, nw)) for old, nw in push.frames)
            desc = '%s %s; frames: %s; corridor steps: %d; routed again besides it: %d' % (
                profile, ', '.join('%s %dpx' % (sd, round(v)) for sd, v in grow_by.items() if v > 0), moved,
                fm.STATS.get('jogs', 0), len(drawn) - 1)
            return t, sc, drawn, desc
    return None


def _shift_text(old, new):
    """How a frame changed: grown (w, h) and moved (x, y), in px."""
    parts = ['%s %+d' % (k, round(b - a)) for k, a, b in (('x', old[0], new[0]), ('y', old[1], new[1]), ('w', old[2], new[2]),
                                                           ('h', old[3], new[3])) if abs(b - a) > .5]
    return '(%s)' % ' '.join(parts)


def frames_mod():
    import frames                                         # here: frames.py imports model.py
    return frames


def scene(doc, keep_out=()):
    """read(doc)[0], with the keep-out rectangles as boxes under keys no box has (-1, -2, ...)."""
    sc, _ = read(doc)
    for k, r in enumerate(keep_out):
        sc.boxes[-1 - k] = tuple(r)
    return sc


def route_arrows(doc, pending, keep_out=(), keep_old=False, k=None):
    """Route every Pending arrow in the picture as it is, the most important first (draw.IMPORTANCE), then the shortest, each in the
    picture with the ones before it. Each path must leave room for its label (route.route_labelled: the cheapest of a few cheapest
    that has room, else the cheapest). An arrow between two boxes of one frame stays in that frame: when the frame has no room for
    it, the frame is inflated (_grow_for, on a copy: frames.inflate, which pushes away what lies around and cuts the arrows that ran
    through it; they are routed in the same step, and the growth is kept only when all of them find a path).
    An arrow with no path is left out. keep_old: the arrows are routed one at a time with the others still drawn as they were, and
    one with no path keeps the markup it had (so an old path is never put back into channels that others took while it was out).
    A new path is made only where it is worth it: a low-importance arrow (draw.IMPORTANCE 1: related, mentioned) that the caller asked
    to route (new, or routed again now; not one a push cut, Pending.keep) and whose best path is crazy (route.is_crazy) is not drawn.
    It becomes a note on its tail box ("Related: #N.", draw.LOW_NOTE; svg_state.add_note, where there is room) and goes into the
    metadata's "nopath" with the reason (Routed.noted). An arrow that is drawn and not routed now is never touched by this.
    Then the arrows that had no room for their label are tried once more in the finished picture (retry_short), and finish():
    jump arcs, labels. Changes doc; returns a Routed. The document holds no slot of this call afterwards.
    k: the candidates per arrow in place of route.K_PATHS (a second chance passes route.K_RETRY)."""
    import draw
    sc = scene(doc, keep_out)
    queue = _by_importance(pending, sc)
    if keep_old:                                          # everything back as it was; each arrow is taken out on its turn
        for p in queue:
            put_back(doc, p)
        sc = scene(doc, keep_out)
    results, failed, grown, noted = {}, [], [], []
    while queue:
        p = queue.pop(0)
        key = (p.a, p.b, p.kind)
        if key in results:
            continue                                      # already routed again by a growth that cut it
        if keep_old:
            el = doc.arrow(key)
            if el is None:
                continue
            got = take_out(doc, [el])
            p = got[0]._replace(sides=p.sides, pin=p.pin, keep=p.keep)
            sc = scene(doc, keep_out)
        res = _route_one(sc, p, k)
        if res and not p.keep and draw.IMPORTANCE.get(p.kind, 2) == 1 and route.is_crazy(res[0]):
            noted.append((p.a, p.b, p.kind))              # not worth a crazy path: a note instead (docstring)
            drop_slot(doc, p)
            continue
        drawn = [(p, res)] if res else []
        fr = route.common_frame(sc, p.a, p.b) if res is None and p.a in sc.boxes and p.b in sc.boxes else None
        if fr:
            title = _frame_title(doc, fr)
            more = _grow_for(doc, p, fr, keep_out)
            if more:
                t, sc, drawn, how = more
                doc.take(t)
                grown.append((title, '#%d -> #%d: %s' % (p.a, p.b, how)))
        if not drawn:
            why = 'a box is not in the diagram' if p.a not in sc.boxes or p.b not in sc.boxes else \
                'no path inside its frame, even inflated (soft-limit sides to %dpx, stretches to %d%% of its size)' % (GROW_MAX, 100 * STRETCH[-1]) \
                if fr else 'no path'
            failed.append((p.a, p.b, p.kind, why))
            if (keep_old or p.keep) and p.old:
                put_back(doc, p)
                sc = scene(doc, keep_out)
            else:
                drop_slot(doc, p)
            continue
        if not fr:
            _fill(doc, sc, p, res)
        for q, r in drawn:
            results[(q.a, q.b, q.kind)] = (len(r[0]) - 2, r[2])
    noted = _note_instead(doc, noted)
    for p in pending:                                     # only this call's slots: a caller may still hold others (add_nodes, settle)
        drop_slot(doc, p)
    routed = [(a, b, bends, room) for (a, b, _), (bends, room) in results.items()]
    kinds = {(a, b): k for a, b, k in results}
    finish(doc, list(kinds), room=False)
    routed = retry_short(doc, routed, keep_out, kinds)
    unlabelled = finish(doc, list(kinds))                 # with room: no arrow is left without a label
    return Routed(routed, failed, grown, unlabelled, noted)


def _note_instead(doc, noted):
    """route_arrows' low-importance arrows with a crazy path: a note on the tail box and a "nopath" record each. Returns
    [(a, b, kind, why)]."""
    import draw, svg_state, svgmeta
    out = []
    for a, b, kind in noted:
        why = svg_state.add_note(doc, a, '%s #%d.' % (draw.LOW_NOTE.get(kind, 'See'), b))
        reason = NOTED + ('; a note on #%d instead' % a if why is None else '; no note on #%d (%s): name it there by hand' % (a, why))
        meta = svgmeta.read(doc)
        if meta is not None:
            svgmeta.add_nopath(meta, a, b, kind, reason)
            svgmeta.write(doc, meta)
        out.append((a, b, kind, reason))
    return out


def svgmeta_arrow(p):
    """(a, b, kind) of an arrow path that carries them, else None."""
    return dom.key(p)


def retry_short(doc, routed, keep_out=(), kinds=None):
    """Rip-up and retry of the arrows that had no room for their label (routed: [(a, b, bends, room)]; kinds {(a, b): kind}): each
    was routed before the arrows after it were drawn; in the finished picture one of its cheapest paths may have room. A new path is
    kept only when it has. Returns routed."""
    routed = list(routed)
    for k, (a, b, bends, room) in enumerate(routed):
        if room:
            continue
        want = (kinds or {}).get((a, b))
        el = next((q for q in doc.arrows() if (dom.key(q) or ())[:2] == (a, b) and want in (None, dom.key(q)[2])), None)
        if el is None:
            continue
        got = take_out(doc, [el])
        sc = scene(doc, keep_out)
        res = _route_one(sc, got[0], route.K_RETRY) if got else None    # a second chance: K_RETRY candidates
        if res and res[2]:
            _fill(doc, sc, got[0], res)
            routed[k] = (a, b, len(res[0]) - 2, True)
        elif got:
            put_back(doc, got[0])
    return routed


def _fill(doc, sc, p, res):
    """Put the path and label of a route_labelled result in p's slot, and add both to the scene. An arrow routed again whose new
    path is crazier than its old one (no calmer candidate existed) is reported on stderr as a PROBLEM."""
    import draw, svgmeta
    pts, lab, _ = res
    old = _old_path(p)
    if REPORT_CRAZIER and old and route.crazier(pts, old):
        print('PROBLEM: #%d -> #%d (%s) routed again is crazier than before: overshoot %dpx, %d turns back (before: %dpx, %d)'
              % ((p.a, p.b, p.kind) + tuple(round(v) for v in route.crazy(pts) + route.crazy(old))), file=sys.stderr)
    el = copy.deepcopy(p.el)
    dom.set_points(el, pts)
    if el.get('data-from'):
        el.set('id', dom.arrow_id(p.a, p.b, p.kind))
    if p.pin:
        svgmeta.pin(el, True)
    label = draw.label(p.kind, lab[0], lab[1], lab[2], el.get('id')) if lab else None
    _put(doc, p, el, label)
    sc.arrows.append(pts)
    if lab:
        w = draw.label_width(p.kind)
        dx, dy = lab[2] or (0, 0)
        sc.labels.append((lab[0] + dx - w / 2, lab[1] + dy - 9, w, 18.0))


def _frame_title(doc, rect):
    f = doc.frame_at(rect)
    return dom.frame_name(f) if f is not None else '?'


def finish(doc, pairs, room=True):
    """What every script does after it routed arrows, so that nothing is left for a later step: the jump arcs of the whole diagram
    (hops.py) and the red crosses, every label that now sits badly placed again (relabel, with the checker's 20px of shaft from a
    jump), and a label for every arrow that still has none (label_missing: no arrow is left without a label). Then, with room (the
    default; never inside a push's own routing), for the arrows the caller routed in this call (`pairs`, (a, b) each: new arrows,
    arrows routed on request, arrows a push or a repair routed again; None: every arrow, only for an explicit whole-chart run,
    tidy()): push.make_room for each that still has no label, or whose label still covers something (its end boxes move apart,
    push.py), and push.straighten for each that is crazy where a small push can save it. An old arrow the call did not route is
    never straightened or pushed for. Last, svg_state.grey_resolved: a `blocked by` arrow whose blocker is closed or merged is grey
    again after it was drawn anew (and normal again once the blocker reopens). Labels are painted over paths by their layer
    (dom.py). Returns [Arrow] with no label."""
    import hops

    def marks():
        with timed('jump arcs and crosses (hops)'):
            hops.add_hops(doc)
        with timed('labels placed again (relabel)'):
            relabel(doc, hop_pad=route.LABEL_SHAFT)
        with timed('labels for arrows with none (label_missing)'):
            return label_missing(doc, None)[1]
    none = marks()
    import push                                           # push.DEPTH, not a global here: model.py may run as __main__ too
    if room and not push.DEPTH['n'] and os.environ.get('BBB_NO_PUSH') != '1':
        push.DEPTH['n'] += 1                              # finish() inside a push's own routing makes no room again
        try:
            only = None if pairs is None else {tuple(p[:2]) for p in pairs}
            with timed('room for labels (push.make_room)'):
                push.make_room(doc, only)
            with timed('crazy paths made short (push.straighten)'):
                push.straighten(doc, only)
        finally:
            push.DEPTH['n'] -= 1
        none = marks()
    import svg_state
    with timed('grey blocked-by arrows'):
        svg_state.grey_resolved(doc)
    return none


def invalid(doc, only=None):
    """{path element: why} of every arrow that is not valid as drawn, in the order of the arrows layer: an end that touches no box, a
    run that leaves the frame its two boxes are in, a run through a box, or a run closer than 14px beside another arrow or on top of
    it (the later one of the two; on top of an arrow that shares its tail box or its tip box is a fork's trunk, and valid).
    only: a set of path elements; then only those are judged, each against every arrow (of a too-close pair, the one in `only`),
    for a caller that changed just them (push.keep_shapes)."""
    sc, _ = read(doc)
    arrows = [(p, dom.points(p)) for p in doc.arrows()]
    judged = None if only is None else {id(p) for p in only}
    out, box_ends = {}, {}
    for p, pts in arrows:
        if judged is not None and id(p) not in judged:
            box_ends[id(p)] = [next((n for n, r in sc.boxes.items() if _side(q, r)), None) for q in (pts[0], pts[-1])] if pts else [None, None]
            continue
        if not pts:
            out[p] = 'an end touches no box'
            box_ends[id(p)] = [None, None]
            continue
        ends = [next((n for n, r in sc.boxes.items() if _side(q, r)), None) for q in (pts[0], pts[-1])]
        box_ends[id(p)] = ends
        if None in ends:
            out[p] = 'an end touches no box'
            continue
        fr = route.common_frame(sc, *ends)
        if fr and any(not (fr[0] - 1 <= x <= fr[0] + fr[2] + 1 and fr[1] - 1 <= y <= fr[1] + fr[3] + 1) for x, y in pts):
            out[p] = 'leaves the frame its two boxes are in'
            continue
        q = (min(x for x, _ in pts), min(y for _, y in pts), max(x for x, _ in pts), max(y for _, y in pts))
        for (x, y, w, h) in sc.near('boxes', q):
            if any((o == 'h' and y + 1 < c < y + h - 1 and lo < x + w - 1 and hi > x + 1) or
                   (o == 'v' and x + 1 < c < x + w - 1 and lo < y + h - 1 and hi > y + 1) for o, c, lo, hi in route.segments(pts)):
                out[p] = 'runs through a box'
                break
    def close(p, q, sg, sg2):
        o, c, lo, hi = sg
        o2, c2, lo2, hi2 = sg2
        fork = None not in box_ends[id(p)] and (box_ends[id(p)][0] == box_ends[q][0] or box_ends[id(p)][1] == box_ends[q][1])
        return o == o2 and min(hi, hi2) - max(lo, lo2) > 20 and abs(c - c2) < 13.5 and (abs(c - c2) > 0.5 or not fork)
    why = 'runs closer than 14px beside another arrow, or on top of it'
    if judged is not None:                                 # each judged arrow against every other: judged x all, not all x all
        segs = [(id(q), route.segments(qs)) for q, qs in arrows]
        for p, pts in arrows:
            if id(p) in judged and p not in out and any(close(p, q, sg, sg2) for sg in route.segments(pts)
                                                        for q, s2 in segs if q != id(p) for sg2 in s2):
                out[p] = why
    else:
        seen = []
        for p, pts in arrows:
            for sg in route.segments(pts):
                for k, sg2 in seen:
                    if close(p, k, sg, sg2):
                        out.setdefault(p, why)
            seen += [(id(p), sg) for sg in route.segments(pts)]
    order = {id(p): i for i, (p, _) in enumerate(arrows)}
    return dict(sorted(out.items(), key=lambda kv: order[id(kv[0])]))


def repair(doc, count_only=False, only=None):
    """Route again every arrow that is invalid (invalid()): a move or a collapse left an end off its box, a run through a box, or a
    run too close beside another arrow. only: a set of (a, b); then only those arrows are looked at. The others stay as they are.
    An arrow with no path keeps its old markup. Returns (rerouted, problems)."""
    bad = invalid(doc)
    if only is not None:
        bad = {p: why for p, why in bad.items() if (arrow_at(p) or (None, None))[:2] in only}
    if count_only:
        return len(bad), []
    if not bad:
        return 0, []
    known = [p for p in bad if arrow_at(p)]               # an arrow off its box is still known by its data-from and data-to
    problems = ['an arrow near (%d,%d) ends on no box and carries no data-from/data-to: draw it again with add_nodes.py'
                % (dom.points(p)[0] if dom.points(p) else (0, 0)) for p in bad if p not in known]
    pend = take_out(doc, known, keep=known)               # an operation broke them; nobody asked to route them (no note)
    res = route_arrows(doc, pend, keep_old=True)
    problems += ['NO PATH for the arrow #%s -> #%s (%s): it stays as it was' % (a, b, why) for a, b, _, why in res.failed]
    problems += ['frame "%s" inflated (%s) to make room' % g for g in res.grown]
    problems += [no_label(x) for x in res.unlabelled]
    return len(res.routed), problems


def settle(before, doc, touched=()):
    """After an operation changed box geometry (collapse.py, move.py, a push): route again every arrow it left invalid (invalid()
    now, and valid in `before`, a copy of the document taken before it, or in touched {(a, b)}), with its label, then finish(). So
    nothing is left for a later step to repair. Returns (rerouted, problems)."""
    touched = set(touched)
    was = {arrow_at(p) for p in invalid(before)}
    now = [p for p in invalid(doc) if arrow_at(p) not in was or (arrow_at(p) or (0, 0))[:2] in touched]
    if not now:
        none = finish(doc, list(touched))
        return 0, [no_label(x) for x in none]
    return repair(doc, only={(arrow_at(p) or (0, 0))[:2] for p in now})


def off_middle(pts, cx, cy, tol=6):
    """Is the label at (cx, cy) more than tol px from the middle of a straight arrow's shaft (tail to the base of the head)? check_diag.py
    fails 12.5px. An arrow with a bend is never off its middle here."""
    p = route.straight([tuple(x) for x in pts])
    if len(p) != 2:
        return False
    (x0, y0), (x1, y1) = p
    if abs(y0 - y1) < .01:
        return abs(cx - (x0 + x1 - 11 * (1 if x1 > x0 else -1)) / 2) > tol
    return abs(cy - (y0 + y1 - 11 * (1 if y1 > y0 else -1)) / 2) > tol


def _on(pts, cx, cy):
    return any((o == 'h' and abs(c - cy) < 1 and lo <= cx <= hi) or (o == 'v' and abs(c - cx) < 1 and lo <= cy <= hi)
               for o, c, lo, hi in route.segments(pts))


def _distance(pts, cx, cy):
    if not route.segments(pts):                           # an arrow of no length has no stretch to carry a label
        return 1e18
    return min((abs(c - cy) + max(0, lo - cx, cx - hi)) if o == 'h' else (abs(c - cx) + max(0, lo - cy, cy - hi))
               for o, c, lo, hi in route.segments(pts))


def kind_of(p):
    """An arrow's word: its data-kind, else the word of its arrowhead."""
    k = dom.key(p)
    return k[2] if k else MARKER_KIND.get((p.get('marker-end') or '')[len('url(#'):-1])


def relabel(doc, hop_pad=0, redo=()):
    """Put every label that does not sit well on its arrow (it covers another arrow, a box or a label, or is off its arrow) on a better
    straight stretch. Returns (fixed, failed): the number of labels moved, and (x, y, reason) for each label that found no good place.
    A label's arrow is the one it names (data-arrow); a label that names none, or an arrow that is gone, goes to the nearest arrow of
    its word that has no label. hop_pad: a label nearer than this to a jump arc counts as badly placed (0: only one that covers an arc;
    build.py passes 20, the shaft the checker asks for). redo: path elements whose labels are placed again even when they sit well
    (fit_heights.py passes the arrows it changed)."""
    sc, _ = read(doc)
    paths = doc.arrows()
    pts_of = {id(p): sc.arrows[k] for k, p in enumerate(paths)}
    by_id = {p.get('id'): p for p in paths if p.get('id')}
    redo = {id(p) for p in redo}
    fixed, failed = 0, []
    labelled = {id(by_id[lab.get('data-arrow')]) for lab in doc.labels() if lab.get('data-arrow') in by_id}
    for lab in doc.labels():
        word = dom.label_word(lab)
        x, y, w, h = dom.label_rect(lab)
        rect = dom.label_box(lab)                          # as drawn: a label beside its shaft is shifted
        shift = dom.label_shift(lab)
        cx, cy = x + w / 2, y + h / 2                      # on the shaft, for every label
        own = by_id.get(lab.get('data-arrow'))
        orphan = own is None
        if own is None:                                    # it names no arrow (or one that is gone): the nearest arrow of its word
            free = [p for p in paths if kind_of(p) == word and id(p) not in labelled]   # that has no label
            if free:
                own = min(free, key=lambda p: _distance(pts_of[id(p)], cx, cy))
                labelled.add(id(own))
                if own.get('id'):
                    lab.set('data-arrow', own.get('id'))
        own_pts = pts_of[id(own)] if own is not None else None
        with sc.hide('labels', rect) as others:            # the label is tested against everything but itself
            if own is not None and not orphan and _on(own_pts, cx, cy) and id(own) not in redo \
                    and not route._hit(rect, others, own=own_pts, hop_pad=hop_pad) \
                    and (not off_middle(own_pts, cx, cy) if not shift else route.place_label(others, own_pts, word, w, h, strict=False) is None):
                continue                                    # sits well (a label beside its shaft: while the shaft is still too short)
            if own is None or word not in route.draw.EDGE:
                dup = next((p for p in paths if kind_of(p) == word and doc.label_of(p) is not None and _on(pts_of[id(p)], cx, cy)), None)
                if dup is not None:                         # a second label of an arrow that has its own: left from an older revision
                    doc.labels_g.remove(lab)
                    sc.labels.remove(tuple(rect))
                    failed.append((round(cx), round(cy), 'WARN: a second label of #%d %s #%d (it has its own): removed' % (dom.key(dup)[0], dom.key(dup)[2], dom.key(dup)[1])))
                    continue
                if orphan and not any(_on(pts_of[id(p)], cx, cy) for p in paths):   # it names no arrow and lies on none: it labels nothing
                    doc.labels_g.remove(lab)
                    sc.labels.remove(tuple(rect))
                    failed.append((round(cx), round(cy), 'WARN: a %s label on no arrow (its arrow is gone): removed' % word))
                    continue
                failed.append((round(cx), round(cy), 'no arrow of this word to attach the label to'))
                continue
            new, nshift = route.place_label(others, own_pts, word, w, h, shaft=route.LABEL_SHAFT) or \
                route.place_label(others, own_pts, word, w, h), None
            if not new:                                     # no place with the full 20px of shaft: take the best place with 8px and say so
                new = route.place_label(others, own_pts, word, w, h, strict=False)
                if new:
                    failed.append((round(new[0]), round(new[1]), 'WARN: the label has less than 20px of shaft (a short arrow)'))
                else:                                       # a shaft too short for any label: beside it
                    bs = route.place_label_beside(others, own_pts, word, w, h)
                    rx = None if bs else route.place_label(others, own_pts, word, w, h, relaxed=True)
                    if bs:
                        new, nshift = bs[:2], bs[2:]
                    elif rx:                                # the soft rules give way; the label still covers nothing
                        new = rx
                        failed.append((round(new[0]), round(new[1]), 'WARN: the label has less than 20px of shaft (relaxed)'))
                    else:
                        failed.append((round(cx), round(cy), 'no straight stretch long enough for this label'))
                        continue
        dom.move_label(lab, new[0], new[1], nshift)
        dx, dy = nshift or (0, 0)
        sc.labels.remove(tuple(rect))                      # the one change to the labels: only a label that moved costs a new index
        sc.labels.append((new[0] + dx - w / 2, new[1] + dy - h / 2, w, h))
        fixed += 1
    return fixed, failed


def label_missing(doc, pairs):
    """Give a label to each arrow between the pairs [(a, b)] (None: every arrow) that has none, in the picture as it is now
    (route.place_label_any, down to its relaxed try). A script that routes an arrow places its label before hops.py draws the jump
    arcs, and a straight arrow's label may only sit at its middle: when a crossing line is there, the label found no place and was
    left off; with the arcs drawn, the arrow is cut in two pieces and one of them may carry it. Run it after hops.py and relabel().
    An arrow has a label when one names it, or when a label of its word sits on it (the shared trunk of a fork carries one).
    Returns (labels added, [Arrow] still with none)."""
    import draw
    sc, _ = read(doc)
    want = None if pairs is None else {tuple(p) for p in pairs}
    centres = [dom.label_centre(lab) for lab in doc.labels()]
    named = {lab.get('data-arrow') for lab in doc.labels()}
    added = 0
    none = []
    for p in doc.arrows():
        at = dom.key(p)
        if not at or (want is not None and (at[0], at[1]) not in want) or at[2] not in draw.EDGE:
            continue
        pts = dom.points(p)
        segs = route.segments(route.straight([tuple(q) for q in pts]))
        if p.get('id') in named or any((o == 'h' and abs(c - cy) < 1 and lo <= cx <= hi) or (o == 'v' and abs(c - cx) < 1 and lo <= cy <= hi)
                                       for o, c, lo, hi in segs for cx, cy in centres):
            continue
        lab = route.place_label_any(sc, pts, at[2])
        if not lab:
            none.append(Arrow(*at))
            continue
        w = draw.label_width(at[2])
        dx, dy = lab[2] or (0, 0)
        sc.labels.append((lab[0] + dx - w / 2, lab[1] + dy - 9, w, 18))
        doc.add_label(draw.label(at[2], lab[0], lab[1], lab[2], p.get('id')))
        added += 1
    return added, none


def read(doc, bounds=None):
    """The route.Scene of the document, and facts about it (module docstring). Reads attributes only."""
    boxes = doc.box_rects()
    frames = [dom.frame_rect(f) for f in doc.frames()]
    labels = [dom.label_box(lab) for lab in doc.labels()]  # as drawn (beside its shaft too); the real height: a two-line label is 30px
    for f in doc.frames():                                 # a frame's title: the room its words take
        t = f[1]
        labels.append((dom.num(t, 'x') - 4, dom.num(t, 'y') - 20, 8.5 * len(dom.visible(t)) + 40, 30.0))
    pills = [(float(m.group(2)) - 26, float(m.group(3)) - 26, 52.0, 52.0)
             for g in doc.root.iter(dom.T('g')) for m in [dom.ROTATE.match(g.get('transform') or '')] if m and m.group(1) == '-45']
    paths = doc.arrows()
    arrows = [dom.points(p) for p in paths]
    bx = doc.boxes()
    titles = {n: ' '.join(dom.plain(t) for t in b.iter(dom.T('text')) if t.get('class') == 'ttl') for n, b in bx.items()}
    prs = set()
    for href in doc.links():
        parts = (href or '').split('/')
        if len(parts) >= 7 and parts[2] == 'github.com' and parts[5] == 'pull' and parts[6].isdigit():
            prs.add(int(parts[6]))
    legend = doc.legend_rect()
    right = max([b[0] + b[2] for b in boxes.values()] + [f[0] + f[2] for f in frames] + [0])
    bottom = max([b[1] + b[3] for b in boxes.values()] + [f[1] + f[3] for f in frames] + [0])
    if bounds is None:
        bounds = (30, 165, (legend[0] - 25) if legend and legend[0] > right else right + 400, bottom + 400)
    sc = route.Scene(boxes, frames, labels, pills, arrows, bounds)
    for p in paths:                                         # jump arcs: "L x,y A r r 0 0 1 x2,y2" (the arc spans x..x2 on one run)
        sc.hops.extend(dom.hops(p))
    return sc, dict(titles=titles, prs=prs, right=right, bottom=bottom, legend=legend)


USAGE = """usage: model.py relabel IN.svg OUT.svg     put every badly placed label back on a good straight stretch of its own arrow
       model.py repair IN.svg OUT.svg      route again every arrow that is invalid (an end on no box, a run through a box)
       model.py tidy IN.svg OUT.svg        repair, then finish() over the whole chart: jump arcs, labels, room for every label
                                         (push.make_room), short paths for long detours (push.straighten)
Run check_diag.py afterwards."""


def tidy(doc):
    """repair(), then finish() on every arrow (the room pass included). Returns (rerouted, problems)."""
    n, notes = repair(doc)
    none = finish(doc, None)
    return n, notes + [no_label(x) for x in none]


def replace_labels(doc, paths):
    """After arrows changed shape: the label of each arrow in `paths` (path elements; its label names it) is placed again on its new
    path with route.place_label_any (20px of shaft; else the best place with less, reported; with no place it is left off). Returns
    problems."""
    import draw
    sc, _ = read(doc)
    problems = []
    for p in paths:
        at = dom.key(p)
        lab = doc.label_of(p)
        if not at or lab is None:
            continue
        rect = dom.label_box(lab)
        with sc.hide('labels', rect) as others:
            got = route.place_label_any(others, dom.points(p), at[2])
        if not got or got[3]:
            problems.append('label of #%d %s #%d: %s' % (at[0], at[2], at[1], 'WARN: less than 20px of shaft' if got else
                                                          'no straight stretch: it is left off'))
        if got:
            dom.move_label(lab, got[0], got[1], got[2])
            w = draw.label_width(at[2])
            dx, dy = got[2] or (0, 0)
            sc.labels.remove(tuple(rect))
            sc.labels.append((got[0] + dx - w / 2, got[1] + dy - 9, w, 18))
        else:
            doc.labels_g.remove(lab)
            sc.labels.remove(tuple(rect))
    return problems


if __name__ == '__main__':
    if len(sys.argv) != 4 or sys.argv[1] not in ('relabel', 'repair', 'tidy'):
        sys.exit(USAGE)
    d = dom.load(sys.argv[2])
    if sys.argv[1] == 'relabel':
        n, notes = relabel(d)
        print('%d labels moved' % n)
    elif sys.argv[1] == 'tidy':
        n, notes = tidy(d)
        print('%d arrows routed again' % n)
    else:
        n, notes = repair(d)
        print('%d arrows routed again' % n)
    for p in notes:
        print('PROBLEM', '%s near (%d,%d)' % (p[2], p[0], p[1]) if isinstance(p, tuple) else p)
    print(__import__('push').report(), end='')
    d.write(sys.argv[3])
