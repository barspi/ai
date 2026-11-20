#!/usr/bin/env python3
"""Put this skill's current page scripts into a diagram: the find box (find-box.js), the click highlight (click-highlight.js) and the
Shift + scroll zoom (shift-zoom.js).

usage: refresh_scripts.py IN.svg OUT.svg        (OUT may be IN)
As a module: refresh_scripts.refresh(doc) (dom.Doc, changed in place: the script elements' text). build.py and new_revision.py call it, so a new picture and every new
revision carry the scripts as the skill has them now; run the command only on a file made some other way.

- The find box script is the first <script> of the file; its body is replaced (it is added before </svg> when there is none). It must
  stay after the pop-ups (collapse.py puts them before the first <script>).
- The click highlight script <script id="click-highlight"> comes right after the find box script, and the Shift + scroll zoom script
  <script id="shift-zoom"> right after it; they are replaced or added. They run after the find box script has moved the drawing into an
  inner <svg>.
Nothing else in the file changes. Running it twice gives the same file.
"""
import os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dom


def script(name, sid=None):
    """A <script> element with the body of the skill's file `name` (dom.Doc.text writes it in a CDATA section)."""
    body = open(os.path.join(HERE, name), encoding='utf-8').read().rstrip('\n')
    return dom.E('script', {'type': 'text/javascript', 'id': sid}, '\n%s\n' % body)


def refresh(doc):
    """Put the skill's current scripts into the document (module docstring). Returns whether anything changed."""
    r = doc.root
    before = [(s.get('id'), s.text) for s in r.iter(dom.T('script'))]
    for s in [s for s in r if dom.tag(s) == 'script' and s.get('id') in ('click-highlight', 'shift-zoom')]:
        r.remove(s)
    find = next((s for s in r if dom.tag(s) == 'script' and not s.get('id')), None)
    new = script('find-box.js')
    if find is not None:
        find.text = new.text
    else:
        find = new
        r.append(find)
    i = list(r).index(find)
    r.insert(i + 1, script('click-highlight.js', 'click-highlight'))
    r.insert(i + 2, script('shift-zoom.js', 'shift-zoom'))
    return before != [(s.get('id'), s.text) for s in r.iter(dom.T('script'))]


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    d = dom.load(sys.argv[1])
    changed = refresh(d)
    d.write(sys.argv[2])
    print('scripts: find box, click highlight and Shift + scroll zoom (%s)' % ('updated' if changed else 'unchanged'))
