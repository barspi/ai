#!/usr/bin/env python3
"""The red crosses of closed work, drawn on top of the boxes, and the arrowheads every arrow needs.

usage: xmarks.py IN.svg OUT.svg        (OUT may be IN)
As a module: xmarks.redo(doc) (dom.Doc, changed in place). hops.add_hops() calls it, so every script that writes arrows gets it.

An SVG marker is painted with its path, and the arrows come before the boxes in the file, so a box hides the half of the cross that
lies on it. The cross belongs ON the closed box: it is the mark of what was closed by hand. So each cross is drawn again in its own
layer, `<g id="xmarks">`, right before the legend: after every box, before the pop-ups (a pop-up still covers it).
- an arrow whose head is the cross (`supersedes`: the head is on the closed pull request) gets a cross at its end;
- a `duplicate of` arrow runs from the closed issue to the one that stays: its head is an arrowhead on the one that stays, and the
  cross is at its start, on the closed issue.
The layer is rebuilt from the arrows each time, so a moved or removed arrow leaves no cross behind.
A file drawn before an arrow kind existed may lack its marker in <defs> (an arrow with no head at all): the missing ones are added
from draw.defs().
"""
import os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dom

HALF = 5.5                     # the marker's cross: 11px diagonals, 3px red stroke (draw.defs, h-cross)
CROSS_AT_START = ('duplicate of',)


def cross(x, y):
    return dom.E('path', {'class': 'xmark', 'd': 'M%.1f,%.1f L%.1f,%.1f M%.1f,%.1f L%.1f,%.1f' % (
        x - HALF, y - HALF, x + HALF, y + HALF, x + HALF, y - HALF, x - HALF, y + HALF), 'stroke': '#ff2a2a', 'stroke-width': '3',
        'stroke-linecap': 'round', 'fill': 'none'})


def ensure_markers(doc):
    """Add to the first <defs> every arrow marker draw.defs() knows and the document does not define."""
    import draw
    defs = doc.root.find(dom.T('defs'))
    if defs is None:
        return
    have = {m.get('id') for m in doc.root.iter(dom.T('marker'))}
    for m in draw.defs().iter(dom.T('marker')):
        if m.get('id') not in have:
            m.tail = '\n'
            defs.insert(0, m)


def redo(doc):
    ensure_markers(doc)
    old = doc.root.find(dom.T('g') + "[@id='xmarks']")
    marks = []
    for p in doc.arrows():
        pts = [(float(x), float(y)) for x, y in dom.PAIR.findall(p.get('d', ''))]
        if len(pts) < 2:
            continue
        if p.get('marker-end') == 'url(#h-cross)':
            marks.append(cross(*pts[-1]))
        elif p.get('data-kind') in CROSS_AT_START:
            marks.append(cross(*pts[0]))
    at = list(doc.root).index(old) if old is not None else None
    if old is not None:
        doc.root.remove(old)
    if not marks:
        return
    if at is None:                                   # right before the legend (after every box and label, before the pop-ups)
        at = list(doc.root).index(doc.legend_g) if doc.legend_g is not None else len(doc.root)
    doc.root.insert(at, dom.group({'id': 'xmarks'}, marks))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    d = dom.load(sys.argv[1])
    redo(d)
    d.write(sys.argv[2])
    print('crosses on top:', sum(1 for p in d.root.iter(dom.T('path')) if p.get('class') == 'xmark'))
