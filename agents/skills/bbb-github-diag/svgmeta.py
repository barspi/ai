#!/usr/bin/env python3
"""The facts a lineage SVG keeps about itself, beside what it draws. The SVG holds every fact of a diagram: no snapshot file. The one
other file a diagram may have is its optional instructions for the agent, NAME_INSTRUCTIONS.md (SKILL.md, "Diagram instructions").
Optional steps keep their settings here too (assigned.py: keys "assign", "assigned", "groups").

Every script reads and writes these facts through this module; nobody edits them by hand. Browsers ignore them, so the picture, the find
box and the pop-ups are unchanged.

On each box group, `<g id="nN" data-frame="..." data-github="{...}">`:
  data-frame   the visible title of the dotted frame the box belongs to (absent: outside every frame). The checker fails when the box
               does not sit inside that frame, or sits inside another one.
  data-github  what GitHub said at the last refresh (refresh_meta.py): updatedAt, kind, state, title, assignees, opener, comment and
               review counts, merge commit and its authors, dates and the native relations, as compact JSON. The next refresh compares
               the live data with it, so a box whose updatedAt is unchanged needs no reading. A box and its record cannot come apart.
On each arrow path, `data-from="A" data-to="B" data-kind="led to"` (read: A, kind, B). The kind is never guessed from an arrowhead, which
several kinds share.
One `<metadata id="diagram">` block after `<desc>`, one line of JSON, for the facts that have no box or arrow of their own:
  {"format": 1, "repo": "owner/name", "roots": [N], "lastRun": "ISO time of the last refresh",
   "ignored":   [{"num": N, "reason": "..."}],               items looked at and left out (refresh_meta.py --discover counts, not lists, them)
   "nopath":    [{"from": A, "to": B, "kind": "...", "reason": "..."}],   arrows that are true but not drawn (no clean path, or dropped)
   "decisions": ["YYYY-MM-DD who: what was decided and why"],             choices the drawing alone does not explain
   "notes":     "markdown: scope, revision naming, rules for this diagram (example/NOTES_template.md is the outline)",
   "accepted":  [{"from": A, "to": B, "check": "stale-far", "reason": "...", "date": "..."}],   review findings answered "keep" (rules.py)
   "closed":    [{"num": N, "verdict": "hand|done", "reason": "...", "date": "..."}]}   why an issue was closed, as the user said (rules.py)
Every key is written, empty when unused, so a reader sees the whole shape. A box record may also hold closeVerdict, replacedBy and
duplicateOf (refresh_meta.py).
Everything here travels with the file: facts and neutral reasons only, never remarks about people.

usage:
  svgmeta.py show IN.svg                                  the block, and counts of boxes and arrows with and without their attributes
  svgmeta.py check IN.svg                                 the checks check_diag.py runs (exit 1 on an error)
  svgmeta.py decide IN.svg "text" [--by NAME] [--date D]  add a dated decision
  svgmeta.py ignore IN.svg N "reason" | --remove N        an item looked at and left out
  svgmeta.py nopath IN.svg A B KIND "reason" | --remove A B   an arrow that is true but not drawn
  svgmeta.py notes IN.svg [--from FILE]                   print the notes, or replace them with the text of FILE
  svgmeta.py drop IN.svg A B "reason"                     remove the drawn arrow A -> B and its label, and record it in "nopath"
  svgmeta.py kind IN.svg A B KIND                         set the kind of the drawn arrow A -> B (same arrowhead only: a kind with
                                                          another arrowhead or a label must be drawn again)
  svgmeta.py migrate IN.svg OUT.svg [--repo R] [--roots N,N] [--snapshot snap.json] [--notes NOTES.md]
                                                          bring a file drawn before this module up to date (see migrate())
The commands that change a file edit IN.svg in place, like refresh_meta.py --apply.
Every function takes the document in memory (dom.Doc) and reads or sets attributes and the metadata element's text.
"""
import datetime, json, os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dom

FORMAT = 1
KEYS = ('format', 'repo', 'roots', 'lastRun', 'ignored', 'nopath', 'decisions', 'notes', 'accepted', 'closed')


def dumps(v):
    return json.dumps(v, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


# ---------------------------------------------------------------- boxes

def box_attrs(num, frame=None, github=None):
    """The attributes of a new box group (draw.box)."""
    a = {'id': 'n%s' % num}
    if frame:
        a['data-frame'] = frame
    if github:
        a['data-github'] = dumps(github)
    return a


def boxes(doc):
    """num -> {'frame': name or None, 'github': record or None}."""
    out = {}
    for n, b in doc.boxes().items():
        gh = b.get('data-github')
        out[n] = {'frame': b.get('data-frame'), 'github': json.loads(gh) if gh else None}
    return out


_KEEP = object()


def set_box(doc, num, frame=_KEEP, github=_KEEP):
    """Set or remove (None) the frame and record attributes of box `num`; others stay."""
    b = doc.box(num)
    if b is None:
        raise KeyError('no box #%d' % num)
    for k, v in (('data-frame', frame), ('data-github', github)):
        if v is _KEEP:
            continue
        if v:
            b.set(k, v if k == 'data-frame' else dumps(v))
        elif k in b.attrib:
            del b.attrib[k]


# ---------------------------------------------------------------- arrows

def arrow_attrs(a, b, kind):
    return {'data-from': str(a), 'data-to': str(b), 'data-kind': kind}


def arrow_of(p):
    """(from, to, kind) of an arrow path element, or None when it has no attributes."""
    return dom.key(p)


def set_arrow(p, a, b, kind):
    for k, v in arrow_attrs(a, b, kind).items():
        p.set(k, v)
    p.set('id', dom.arrow_id(a, b, kind))


def is_pinned(p):
    """An arrow whose route the user chose (`data-pinned="1"`): reroute.py --improve leaves it alone."""
    return p.get('data-pinned') == '1'


def pin(p, on=True):
    """Set (on) or remove data-pinned on an arrow path element."""
    if on:
        p.set('data-pinned', '1')
    elif 'data-pinned' in p.attrib:
        del p.attrib['data-pinned']


# ---------------------------------------------------------------- the diagram block

def new_meta(repo='', roots=()):
    return {'format': FORMAT, 'repo': repo, 'roots': [int(r) for r in roots], 'lastRun': None, 'ignored': [], 'nopath': [],
            'decisions': [], 'notes': '', 'accepted': [], 'closed': []}


def read(doc):
    """The block as a dict (every key present), or None when the file has none (drawn before this module)."""
    el = doc.meta_el()
    if el is None:
        return None
    meta = new_meta()
    meta.update(json.loads(el.text or '{}'))
    meta['ignored'] = [x if isinstance(x, dict) else {'num': int(x), 'reason': ''} for x in meta['ignored']]
    return meta


def write(doc, meta):
    """Put the block in the document: the text of <metadata id="diagram">, made after <desc> (else after <title>) when absent."""
    data = {k: meta[k] for k in KEYS if k in meta}
    data.update({k: v for k, v in meta.items() if k not in KEYS})
    el = doc.meta_el()
    if el is None:
        el = dom.E('metadata', {'id': 'diagram'})
        kids = list(doc.root)
        at = next((i + 1 for i, c in enumerate(kids) if dom.tag(c) == 'desc'),
                  next((i + 1 for i, c in enumerate(kids) if dom.tag(c) == 'title'), 0))
        doc.root.insert(at, el)
    el.text = json.dumps(data, sort_keys=True, ensure_ascii=False)


def ignored_nums(meta):
    return {x['num'] for x in (meta or {}).get('ignored', [])}


def add_nopath(meta, a, b, kind, reason):
    meta['nopath'] = [x for x in meta['nopath'] if (x['from'], x['to']) != (a, b)] + [{'from': a, 'to': b, 'kind': kind, 'reason': reason}]


# ---------------------------------------------------------------- what the drawing shows (used by migrate and the checks)

def drawn_frames(doc):
    """num -> the name of the smallest frame that contains the box, for every box inside one."""
    frames = [(dom.frame_rect(f), dom.frame_name(f)) for f in doc.frames()]
    out = {}
    for n, (x, y, w, h) in doc.box_rects().items():
        inside = [(r, nm) for r, nm in frames if r[0] <= x and x + w <= r[0] + r[2] and r[1] <= y and y + h <= r[1] + r[3]]
        if inside:
            out[n] = min(inside, key=lambda f: f[0][2] * f[0][3])[1]
    return out


def drawn_arrows(doc):
    """One entry per arrow path: (path element, tail box, tip box, label word or None, marker id). A box end is None when the end
    touches no box. Geometry only (and the label that sits on it); the data attributes are not read."""
    import draw, model, route
    sc, _ = model.read(doc)
    labels = [dom.label_centre(lab) + (dom.label_word(lab),) for lab in doc.labels()]
    out = []
    for p, pts in zip(doc.arrows(), sc.arrows):
        ends = [next((n for n, r in sc.boxes.items() if model._side(q, r)), None) for q in (pts[0], pts[-1])] if pts else [None, None]
        word = None
        for cx, cy, wd in labels:
            if wd in draw.EDGE and any((o == 'h' and abs(c - cy) < 1 and lo - 1 <= cx <= hi + 1) or (o == 'v' and abs(c - cx) < 1 and lo - 1 <= cy <= hi + 1)
                                       for o, c, lo, hi in route.segments(pts)):
                word = wd
        mk = (p.get('marker-end') or '')[len('url(#'):-1] or None
        out.append((p, ends[0], ends[1], word, mk))
    return out


def kinds_of_marker(marker):
    import draw
    return [k for k, v in draw.EDGE.items() if v[2] == draw.base_marker(marker)]


# ---------------------------------------------------------------- checks

def problems(doc):
    """[(level, message)], level 'error' or 'warn'. A file with no block is an old file: one warning, nothing else is checked."""
    meta = read(doc)
    if meta is None:
        return [('warn', 'no <metadata id="diagram">: a file drawn before svgmeta.py; run svgmeta.py migrate on the next revision')]
    out = []
    if meta.get('format') != FORMAT:
        out.append(('error', 'metadata format %r, this skill reads %d' % (meta.get('format'), FORMAT)))
    if not meta.get('repo'):
        out.append(('error', 'metadata has no "repo"'))
    bx = boxes(doc)
    geo = drawn_frames(doc)
    for n in sorted(bx):
        want, got = bx[n]['frame'], geo.get(n)
        if want != got:
            out.append(('error', '#%d: data-frame %r, but the box sits %s' % (n, want, ('inside %r' % got) if got else 'outside every frame')))
    no_gh = sorted(n for n in bx if not bx[n]['github'])
    if no_gh:
        out.append(('warn', '%d boxes have no data-github yet (run refresh_meta.py): %s' % (len(no_gh), ' '.join('#%d' % n for n in no_gh[:12]) + (' ...' if len(no_gh) > 12 else ''))))
    import draw
    pairs = set()
    for k, (p, a, b, word, marker) in enumerate(drawn_arrows(doc)):
        at = arrow_of(p)
        if at is None:
            out.append(('error', 'arrow #%s -> #%s (arrow %d of the layer) has no data-from/data-to/data-kind' % (a, b, k + 1)))
            continue
        fa, fb, kind = at
        pairs.add((fa, fb))
        if kind not in draw.EDGE:
            out.append(('error', 'arrow #%d -> #%d: unknown kind %r' % (fa, fb, kind)))
            continue
        if (a, b) != (fa, fb):
            out.append(('error', 'arrow data says #%d -> #%d, but it is drawn from %s to %s' % (fa, fb, '#%s' % a if a else 'no box', '#%s' % b if b else 'no box')))
        if draw.EDGE[kind][2] != draw.base_marker(marker):
            out.append(('error', 'arrow #%d %s #%d: data-kind %r, but its arrowhead is %s' % (fa, kind, fb, kind, marker)))
        if word and word != kind:
            out.append(('error', 'arrow #%d -> #%d: data-kind %r, but its label says %r' % (fa, fb, kind, word)))
    for x in meta['nopath']:
        if x['from'] not in bx or x['to'] not in bx:
            out.append(('warn', 'nopath #%s -> #%s names a box that is not in the diagram' % (x['from'], x['to'])))
        if (x['from'], x['to']) in pairs:
            out.append(('error', 'nopath #%s -> #%s, but that arrow is drawn: remove it from nopath' % (x['from'], x['to'])))
    for n in sorted(ignored_nums(meta) & set(bx)):
        out.append(('error', '#%d is in "ignored" but it is a box' % n))
    return out


# ---------------------------------------------------------------- drop a drawn arrow

def drop(doc, a, b, reason):
    """Remove the drawn arrow a -> b (its path and its label), record it in "nopath" with the reason, and redo the jump arcs (an arc
    that hopped over it now hops over nothing). The boxes and the other arrows do not move."""
    import hops
    hit = [p for p in doc.arrows() if (arrow_of(p) or (None, None))[:2] == (a, b)]
    if len(hit) != 1:
        raise KeyError('%d drawn arrows #%d -> #%d with data-from/data-to' % (len(hit), a, b))
    kind = arrow_of(hit[0])[2]
    doc.remove_arrow(hit[0])
    hops.add_hops(doc)
    meta = read(doc)
    if meta is not None:
        add_nopath(meta, a, b, kind, reason)
        write(doc, meta)


# ---------------------------------------------------------------- migrate

def migrate(doc, repo=None, roots=(), snapshot=None, notes=None):
    """Bring a file drawn before this module up to date. Returns report lines.
    - each arrow gets data-from/data-to from its geometry and data-kind from its label; with no label, from its arrowhead, and when that
      arrowhead is shared by several kinds it gets that arrowhead's general word (led to, related) and is listed as AMBIGUOUS: read
      GitHub and fix it with `svgmeta.py kind`;
    - each box inside a frame gets data-frame (the smallest frame around it);
    - with --snapshot, each box gets data-github from the old snapshot file, and its `_meta` (lastRun, ignored) goes into the block;
    - with --notes, the text of the old NOTES file becomes "notes".
    An arrow that touches no box at one end is reported and left without attributes."""
    import model
    rep = []
    for k, (p, a, b, word, marker) in enumerate(drawn_arrows(doc)):
        if a is None or b is None or a == b:
            rep.append('arrow %d of the layer: no box at %s: left as it is' % (k + 1, 'its tail' if a is None else 'its tip'))
            continue
        if word:
            kind = word
        else:
            ks = kinds_of_marker(marker)
            kind = model.MARKER_KIND.get(marker, 'related')       # the general word of that arrowhead
            if len(ks) > 1:
                rep.append('AMBIGUOUS #%d -> #%d: no label, arrowhead %s is one of %s; set to %r' % (a, b, marker, ', '.join(ks), kind))
        set_arrow(p, a, b, kind)
    doc._attach_labels()
    for n, f in drawn_frames(doc).items():
        set_box(doc, n, frame=f)
    meta = read(doc) or new_meta()
    if not meta['repo']:
        links = [h for h in doc.links() if h and h.startswith('https://github.com/')]
        meta['repo'] = repo or ('/'.join(links[0].split('/')[3:5]) if links else '')
    if repo:
        meta['repo'] = repo
    if roots:
        meta['roots'] = [int(r) for r in roots]
    if snapshot:
        snap = json.load(open(snapshot, encoding='utf-8'))
        sm = snap.get('_meta', {})
        if sm.get('lastRun'):
            meta['lastRun'] = sm['lastRun']
        known = ignored_nums(meta)
        meta['ignored'] += [{'num': int(x), 'reason': ''} for x in sm.get('ignored', []) if int(x) not in known]
        have = boxes(doc)
        put = 0
        for k, v in snap.items():
            if k != '_meta' and isinstance(v, dict) and int(k) in have:
                set_box(doc, int(k), github=v)
                put += 1
        rep.append('data-github from the snapshot on %d of %d boxes' % (put, len(have)))
    if notes:
        meta['notes'] = open(notes, encoding='utf-8').read()
    write(doc, meta)
    return rep


# ---------------------------------------------------------------- command line

def main():
    a = sys.argv[1:]
    if len(a) < 2:
        sys.exit(__doc__)
    cmd, path = a[0], a[1]
    rest = a[2:]
    doc = dom.load(path)

    def opt(name, default=None):
        if name in rest:
            i = rest.index(name)
            v = rest[i + 1]
            del rest[i:i + 2]
            return v
        return default

    def save():
        doc.write(path)

    if cmd == 'show':
        meta = read(doc)
        print(json.dumps(meta, indent=1, ensure_ascii=False) if meta else 'no <metadata id="diagram"> (an old file: svgmeta.py migrate)')
        bx = boxes(doc)
        arrows = doc.arrows()
        print('%d boxes: %d with data-frame, %d with data-github; %d arrows, %d with data-kind' % (
            len(bx), sum(1 for v in bx.values() if v['frame']), sum(1 for v in bx.values() if v['github']), len(arrows),
            sum(1 for p in arrows if arrow_of(p))))
    elif cmd == 'check':
        ps = problems(doc)
        for lvl, msg in ps:
            print(lvl.upper(), msg)
        print('metadata: %d errors, %d warnings' % (sum(1 for p in ps if p[0] == 'error'), sum(1 for p in ps if p[0] == 'warn')))
        sys.exit(1 if any(p[0] == 'error' for p in ps) else 0)
    elif cmd == 'drop':
        if len(rest) != 3:
            sys.exit(__doc__)
        fa, fb = int(rest[0].lstrip('#')), int(rest[1].lstrip('#'))
        try:
            drop(doc, fa, fb, rest[2])
        except KeyError as e:
            sys.exit(str(e))
        save()
        print('updated %s: #%d -> #%d dropped and kept in "nopath"' % (path, fa, fb))
    elif cmd == 'kind':
        if len(rest) != 3:
            sys.exit(__doc__)
        import draw
        fa, fb, kind = int(rest[0].lstrip('#')), int(rest[1].lstrip('#')), rest[2]
        if kind not in draw.EDGE:
            sys.exit('unknown kind %r: use one of %s' % (kind, ', '.join(draw.EDGE)))
        hit = [p for p in doc.arrows() if (arrow_of(p) or (None, None))[:2] == (fa, fb)]
        if len(hit) != 1:
            sys.exit('%d drawn arrows #%d -> #%d with data-from/data-to' % (len(hit), fa, fb))
        mk = (hit[0].get('marker-end') or '')[len('url(#'):-1]
        if draw.EDGE[kind][2] != draw.base_marker(mk):
            sys.exit('#%d -> #%d has the arrowhead %s; %r needs %s: draw the arrow again' % (fa, fb, mk, kind, draw.EDGE[kind][2]))
        lab = doc.label_of(hit[0])
        if lab is not None and dom.label_word(lab) != kind:
            sys.exit('#%d -> #%d carries the label %r: draw the arrow again to change it' % (fa, fb, dom.label_word(lab)))
        set_arrow(hit[0], fa, fb, kind)
        if lab is not None:
            lab.set('data-arrow', hit[0].get('id'))
        save()
        print('updated %s: #%d %s #%d' % (path, fa, kind, fb))
    elif cmd in ('decide', 'ignore', 'nopath', 'notes'):
        meta = read(doc)
        if meta is None:
            sys.exit('%s has no metadata block: run svgmeta.py migrate first' % path)
        if cmd == 'decide':
            by, day = opt('--by', ''), opt('--date', datetime.date.today().isoformat())
            if len(rest) != 1:
                sys.exit(__doc__)
            meta['decisions'].append('%s%s: %s' % (day, ' ' + by if by else '', rest[0]))
        elif cmd == 'ignore':
            rm = opt('--remove')
            if rm:
                meta['ignored'] = [x for x in meta['ignored'] if x['num'] != int(rm.lstrip('#'))]
            elif len(rest) == 2:
                n = int(rest[0].lstrip('#'))
                meta['ignored'] = [x for x in meta['ignored'] if x['num'] != n] + [{'num': n, 'reason': rest[1]}]
            else:
                sys.exit(__doc__)
        elif cmd == 'nopath':
            if '--remove' in rest:
                rest.remove('--remove')
                fa, fb = (int(x.lstrip('#')) for x in rest[:2])
                meta['nopath'] = [x for x in meta['nopath'] if (x['from'], x['to']) != (fa, fb)]
            elif len(rest) == 4:
                add_nopath(meta, int(rest[0].lstrip('#')), int(rest[1].lstrip('#')), rest[2], rest[3])
            else:
                sys.exit(__doc__)
        else:
            src = opt('--from')
            if not src:
                print(meta['notes'])
                return
            meta['notes'] = open(src, encoding='utf-8').read()
        write(doc, meta)
        save()
        print('updated %s' % path)
    elif cmd == 'migrate':
        if not rest:
            sys.exit(__doc__)
        out = rest.pop(0)
        roots = opt('--roots', '')
        rep = migrate(doc, opt('--repo'), [r for r in roots.replace('#', '').split(',') if r.strip()], opt('--snapshot'), opt('--notes'))
        if os.path.exists(out) and os.path.abspath(out) != os.path.abspath(path):
            sys.exit('%s exists: give a new name (a migrated file is a new revision)' % out)
        doc.write(out)
        for r in rep:
            print(r)
        ps = problems(doc)
        print('wrote %s; metadata: %d errors, %d warnings (svgmeta.py check %s)' % (out, sum(1 for p in ps if p[0] == 'error'), sum(1 for p in ps if p[0] == 'warn'), out))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
