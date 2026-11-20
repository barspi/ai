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
import os, re, sys


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) != 2:
        sys.exit(__doc__)
    old, new = args
    if os.path.exists(new):
        sys.exit('%s exists: a revision is never overwritten here' % new)
    out, log = make(open(old, encoding='utf-8').read(), '--keep-new' in sys.argv)
    print('%s -> %s: %s' % (old, new, log[0]))
    for ln in log[1:]:
        print(ln)
    open(new, 'w', encoding='utf-8').write(out)
    print('next: refresh_meta.py ... --apply, then check_diag.py %s %s' % (new, old))


PILL = re.compile(r'\n?<g transform="rotate\(-45 [\d.]+ [\d.]+\)">\s*<rect [^>]*fill="#ff2a2a"[^>]*/>\s*<text class="pill"[^>]*>new</text>\s*</g>')


def make(s, keep_new=False):
    """The new revision of the diagram text s, in memory (lineage.py calls it): the `new` pills dropped (kept with keep_new), the page
    scripts and the header as the skill has them now. Returns (text, log lines)."""
    # a `new` pill: <g transform="rotate(-45 cx cy)"> rect + text "new" </g>, inside a box group
    if keep_new:
        out, log = s, ['the %d new pills of the old file are kept' % len(PILL.findall(s))]
    else:
        out, n = PILL.subn('', s)
        log = ['%d new pills dropped' % n]
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import refresh_scripts                                    # the find box and click highlight as the skill has them now
    out = refresh_scripts.refresh(out)
    import draw                                               # no lines on which way arrows run (header, legend)
    out, tidy = draw.set_header(out, None)
    return out, log + list(tidy)


if __name__ == '__main__':
    main()
