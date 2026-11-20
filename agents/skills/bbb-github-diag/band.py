#!/usr/bin/env python3
"""Insert a horizontal band of free space: everything at or below a line y moves down by d px, the way a row is inserted in a grid.

usage: band.py IN.svg OUT.svg --at Y --by D        (OUT may be IN)
       band.py IN.svg --free LO HI                 print the first y in [LO, HI) where a band can go, or nothing

What moves, for every y >= Y (the rest stays):
  - a box group and its pop-up, as one piece, when the box's top is at or below Y;
  - a frame whose top is at or below Y; a frame that crosses Y grows by d (its bottom moves);
  - every point of an arrow at or below Y (a vertical stretch that crosses Y gets longer; arrows stay valid);
  - labels, jump arcs, crosses and legend lines at or below Y; the canvas grows by d.
A band may not cross a box, a label or a jump arc (they would be cut): insert() refuses such a Y, and free_y() finds a Y that crosses
none. Used by svg_state.py when a box must grow and has no room below it: the band goes just under the box, so nothing else changes
shape. The document (dom.Doc) is changed in place; scripts, defs and metadata are never touched.
"""
import os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dom


def fmt(v):
    return dom.fmt(v)


def blockers(doc, y):
    """What a band at y would cut: boxes and labels that cross it, legend blocks, and jump arcs that straddle it. [] when y is free."""
    cut = ['box #%d' % n for n, (_, t, _, h) in doc.box_rects().items() if t < y < t + h]
    for lab in doc.labels():
        _, ly, _, lh = dom.label_rect(lab)
        if ly < y < ly + lh:
            cut.append('label at y %s' % fmt(ly))
    if doc.legend_g is not None:
        for r in doc.legend_g.iter(dom.T('rect')):
            ry, rh = dom.num(r, 'y'), dom.num(r, 'height')
            if ry < y < ry + rh:
                cut.append('legend or other block at y %s' % fmt(ry))
    for p in doc.arrows():
        for x1, y1, x2, y2 in dom.hops(p):
            if min(y1, y2) < y < max(y1, y2):
                cut.append('jump arc near y %s' % fmt(y1))
    return cut


def free_y(doc, lo, hi):
    """The first y in [lo, hi) where a band cuts nothing (whole pixels and halves), or None."""
    y = float(int(lo))
    while y < hi:
        if y >= lo and not blockers(doc, y):
            return y
        y += 0.5
    return None


def insert(doc, y, d):
    """Put a band of d px at y into the document (see the module text). Raises ValueError when the band would cut something."""
    cut = blockers(doc, y)
    if cut:
        raise ValueError('a band at y %s would cut: %s' % (fmt(y), ', '.join(cut[:6])))
    pops = doc.pops()
    for n, b in doc.boxes().items():                       # a box and its pop-up move as one piece, or not at all
        if dom.box_rect(b)[1] >= y:
            dom.shift(b, 0, d)
            if n in pops:
                dom.shift(pops[n], 0, d)
    for f in doc.frames():
        fx, fy, fw, fh = dom.frame_rect(f)
        if fy < y < fy + fh:
            f[0].set('height', fmt(fh + d))                # a frame across Y grows
        else:
            dom.shift_below(f, y, d)
    for layer in (doc.arrows_g, doc.labels_g, doc.legend_g, doc.root.find(dom.T('g') + "[@id='xmarks']")):
        if layer is not None:
            dom.shift_below(layer, y, d)
    w, h = doc.size()
    doc.set_size(None, h + d)
    import model                                           # a stretched straight arrow: its label goes back to the middle
    model.relabel(doc)


def main():
    a = sys.argv[1:]
    if len(a) == 4 and a[1] == '--free':
        y = free_y(dom.load(a[0]), float(a[2]), float(a[3]))
        if y is not None:
            print(fmt(y))
        return
    if len(a) != 6 or a[2] != '--at' or a[4] != '--by':
        sys.exit(__doc__)
    doc = dom.load(a[0])
    try:
        insert(doc, float(a[3]), float(a[5]))
    except ValueError as e:
        sys.exit(str(e))
    doc.write(a[1])
    print('band of %spx at y %s' % (a[5], a[3]))


if __name__ == '__main__':
    main()
