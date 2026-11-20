#!/usr/bin/env python3
"""Start a new revision of a lineage diagram: copy the file and drop every `new` pill. The page scripts (find box, click highlight) are
replaced by the skill's current ones (refresh_scripts.py). Nothing else changes.

usage: new_revision.py old.svg new.svg [--keep-new]

- The old file is never touched (a frozen revision stays frozen). The new file must not exist yet.
- `new` pills mark the boxes added since the previous revision. A new revision drops the old ones; add_nodes.py draws a pill on each box
  it adds ("new": true in its spec).
- `--keep-new` keeps the pills the old file has (the user said "build v19.1 and keep the new pills"): the boxes that were new in the old
  revision stay marked, and the boxes added now get theirs too.
- Afterwards: `refresh_meta.py ... --apply` for the state changes, then `check_diag.py new.svg old.svg`.
"""
import os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dom


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) != 2:
        sys.exit(__doc__)
    old, new = args
    if os.path.exists(new):
        sys.exit('%s exists: a revision is never overwritten here' % new)
    doc = dom.load(old)
    log = make(doc, '--keep-new' in sys.argv)
    print('%s -> %s: %s' % (old, new, log[0]))
    for ln in log[1:]:
        print(ln)
    doc.write(new)
    print('next: refresh_meta.py ... --apply, then check_diag.py %s %s' % (new, old))


def new_pills(el):
    """The `new` pills inside a box or pop-up: a <g transform="rotate(-45 ...)"> with a red rect and the text `new`."""
    return [g for g in el if dom.tag(g) == 'g' and (g.get('transform') or '').startswith('rotate(-45 ')
            and any(dom.tag(t) == 'text' and t.text == 'new' for t in g)]


def make(doc, keep_new=False):
    """The new revision of the diagram, in memory (lineage.py calls it): the `new` pills dropped (kept with keep_new), the page
    scripts and the header as the skill has them now. Changes doc; returns log lines."""
    groups = list(doc.boxes().values()) + list(doc.pops().values())
    pills = [(g, p) for g in groups for p in new_pills(g)]
    if keep_new:
        log = ['the %d new pills of the old file are kept' % len(pills)]
    else:
        for g, p in pills:
            g.remove(p)
        log = ['%d new pills dropped' % len(pills)]
    import refresh_scripts                                    # the find box and click highlight as the skill has them now
    refresh_scripts.refresh(doc)
    import draw                                               # no lines on which way arrows run (header, legend)
    return log + list(draw.set_header(doc, None))


if __name__ == '__main__':
    main()
