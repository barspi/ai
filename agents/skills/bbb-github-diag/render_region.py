#!/usr/bin/env python3
"""Render one region of a diagram to PNG, to look at what changed. Never render the whole canvas to look at a part of it.

usage: render_region.py IN.svg OUT.png X Y W H [--scale S]
       render_region.py IN.svg OUT.png --box N [--margin PX] [--scale S]

X Y W H is the region in diagram coordinates; --box N takes box #N and --margin px around it (default 500). --scale S (default 1)
multiplies the pixel size. The find box script is left out (it would move the nodes into an inner <svg>). Needs rsvg-convert.
A whole 7000px canvas takes about 20s to render; a 1600x1000 region of it takes a few seconds (rsvg-convert still parses the whole
file). To compare two revisions, render the same region of each.
"""
import os, subprocess, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dom


def crop(doc, x, y, w, h, scale=1.0):
    """The document's text with its root size and viewBox set to the region, and without the scripts (on a copy of doc)."""
    t = doc.copy()
    t.root.set('width', '%d' % (w * scale))
    t.root.set('height', '%d' % (h * scale))
    t.root.set('viewBox', '%g %g %g %g' % (x, y, w, h))
    for s in [s for s in t.root if dom.tag(s) == 'script']:
        t.root.remove(s)
    return t.text()


def main():
    argv = sys.argv[1:]
    opt = lambda name, d: float(argv[argv.index(name) + 1]) if name in argv else d
    scale, margin = opt('--scale', 1.0), opt('--margin', 500.0)
    pos = [a for i, a in enumerate(argv) if not a.startswith('--') and (i == 0 or not argv[i - 1].startswith('--'))]
    if len(pos) < 2:
        sys.exit(__doc__)
    src, out = pos[0], pos[1]
    doc = dom.load(src)
    if '--box' in argv:
        n = int(argv[argv.index('--box') + 1].lstrip('#'))
        bx, by, bw, bh = doc.box_rects()[n]
        x, y, w, h = bx - margin, by - margin, bw + 2 * margin, bh + 2 * margin
    elif len(pos) >= 6:
        x, y, w, h = (float(v) for v in pos[2:6])
    else:
        sys.exit(__doc__)
    fd, tmp = tempfile.mkstemp(suffix='.svg')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(crop(doc, x, y, w, h, scale))
    try:
        subprocess.run(['rsvg-convert', tmp, '-o', out], check=True)
    finally:
        os.unlink(tmp)
    print('%s: region %g,%g %gx%g' % (out, x, y, w, h))


if __name__ == '__main__':
    main()
