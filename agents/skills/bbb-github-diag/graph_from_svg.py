#!/usr/bin/env python3
"""Read a lineage diagram back into the graph.json that build.py reads, so an old diagram can be laid out again with the current builder.

usage: graph_from_svg.py IN.svg graph.json [--date YYYY-MM-DD] [--roots N,N] [--keep-new]

What it reads (the structure draw.py writes; check_diag.py relies on the same):
- every box `<g id="nN">`: kind (ISSUE, umbrella, PR), state (pill word; an issue with the red cross is `handclosed`, a pull request
  with `closed` is `prclosed`), the name after the arrow or `by`, the title, meta, note and mono lines (bold tspans become `**...**`).
  A collapsed box keeps its keywords (`data-keywords`); its full lines are read from its pop-up `#popN`.
- its dotted frame: the smallest frame that contains the box.
- every arrow: its tail and tip boxes, and its kind from its label (the word on it), or from its arrowhead when it has no label.
- what the file keeps about itself (svgmeta.py): a box's data-frame and data-github, an arrow's data-from/data-to/data-kind, and the
  <metadata> block, which wins over the geometry when present and goes into graph.json as "github" and "meta".
- the page title and the repository line.
`new` pills are dropped unless --keep-new. Nothing is judged here: the boxes, frames and arrows are the old diagram's. Then run
`build.py graph.json new.svg` and `check_diag.py new.svg old.svg` (the box and arrow sets must match).
"""
import argparse, json, os, re, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import box_header, dom, draw, model, route, svgmeta

MARK = {'h-child': 'child', 'h-closed': 'closed by', 'h-work': 'work done by', 'h-evid': 'evidence, does not close', 'h-cross': 'supersedes',
        'h-blocked': 'blocked by', 'h-resolved': 'blocked by', 'h-led': 'led to', 'h-ref': 'related', 'h-dup': 'duplicate of'}


def marked(el):
    """The text of one SVG text element as a spec line: bold tspans as **...**, links as their text, no tooltip."""
    out = []

    def walk(e):
        if dom.tag(e) == 'title':
            return
        bold = dom.tag(e) == 'tspan' and 'font-weight:700' in (e.get('style') or '')
        if bold:
            out.append('**')
        out.append(e.text or '')
        for c in e:
            walk(c)
            out.append(c.tail or '')
        if bold:
            out.append('**')
    walk(el)
    return ''.join(out).replace('\u00a0', ' ').strip()


def lines_of(group):
    """(title, meta, notes, mono) of a box or pop-up group."""
    title, meta, notes, mono = [], '', [], ''
    for t in group:
        cls = t.get('class') if dom.tag(t) == 'text' else None
        if cls not in ('ttl', 'meta', 'note', 'mono') or t.get('text-anchor') == 'end':    # not the grey cue of a collapsed box
            continue
        line = marked(t)
        if cls == 'ttl':
            title.append(line)
        elif cls == 'meta':
            meta = line
        elif cls == 'note':
            notes.append(line)
        else:
            mono = line
    return ' '.join(title), meta, notes, mono


def main():
    import new_revision
    ap = argparse.ArgumentParser()
    ap.add_argument('svg'); ap.add_argument('out')
    ap.add_argument('--date', default=''); ap.add_argument('--roots', default=''); ap.add_argument('--keep-new', action='store_true')
    o = ap.parse_args()
    doc = dom.load(o.svg)
    sc, info = model.read(doc)
    kept = svgmeta.boxes(doc)
    diagram = svgmeta.read(doc)
    pops = doc.pops()
    frames = [(dom.frame_rect(f), dom.frame_name(f)) for f in doc.frames()]
    nodes = []
    for n, g in doc.boxes().items():
        full = pops.get(n, g)
        kind = box_header.kind_of(g)
        pr = kind == 'PR'
        umb = kind == 'UMBRELLA'
        import svg_state
        word = svg_state.pill_of(g)
        cross = any(dom.tag(ln) == 'line' and ln.get('stroke') == '#ff2a2a' for ln in g)
        if pr:
            state = {'merged': 'merged', 'waiting': 'waiting', 'draft': 'draft', 'closed': 'prclosed'}[word]
        else:
            state = 'open' if word == 'open' else ('handclosed' if cross else 'closed')
        who = box_header.who_of(g)
        who = who.strip() if who else None
        title, meta, notes, mono = lines_of(full)
        node = {'num': n, 'state': state, 'title': title, 'meta': meta, 'notes': notes}
        if mono:
            node['mono'] = mono
        if pr:
            node['author'] = re.sub(r'^by\s+', '', who) if who else None
        else:
            if not who or who == '?':
                node['assignees'] = []
            else:
                m = re.match(r'(.+?)\s*\+(\d+)$', who)
                node['assignees'] = [m.group(1)] + ['?'] * int(m.group(2)) if m else [who]
            if umb:
                node['umbrella'] = True
        kw = g.find(dom.T('rect')).get('data-keywords')
        if kw is not None:
            node['collapsed'] = kw
        if o.keep_new and new_revision.new_pills(g):
            node['new'] = True
        x, y, w, h = sc.boxes[n]
        inside = [(r, nm) for r, nm in frames if r[0] <= x and x + w <= r[0] + r[2] and r[1] <= y and y + h <= r[1] + r[3]]
        if inside:
            node['frame'] = min(inside, key=lambda f: f[0][2] * f[0][3])[1]          # the visible title (no tooltip text)
        if kept.get(n, {}).get('frame'):
            node['frame'] = kept[n]['frame']
        if kept.get(n, {}).get('github'):
            node['github'] = kept[n]['github']
        nodes.append(node)

    # arrows: tail and tip boxes; the kind from data-kind, else the label on the arrow, else the arrowhead
    labels = [dom.label_centre(lab) + (dom.label_word(lab),) for lab in doc.labels()]
    edges, unknown = [], 0
    for p, pts in zip(doc.arrows(), sc.arrows):
        at = dom.key(p)
        if at:
            edges.append({'from': at[0], 'to': at[1], 'kind': at[2]})
            continue
        ends = [next((n for n, r in sc.boxes.items() if model._side(q, r)), None) for q in (pts[0], pts[-1])] if pts else [None, None]
        if None in ends or ends[0] == ends[1]:
            unknown += 1
            continue
        kind = None
        for cx, cy, wd in labels:
            if any((o2 == 'h' and abs(c - cy) < 1 and lo - 1 <= cx <= hi + 1) or (o2 == 'v' and abs(c - cx) < 1 and lo - 1 <= cy <= hi + 1)
                   for o2, c, lo, hi in route.segments(pts)):
                kind = wd if wd in draw.EDGE else kind
        if kind is None:
            kind = MARK.get((p.get('marker-end') or '')[len('url(#'):-1], 'related')
        edges.append({'from': ends[0], 'to': ends[1], 'kind': kind})
    h1 = next((t for t in doc.root if dom.tag(t) == 'text' and t.get('class') == 'h1'), None)
    rep = next((dom.plain(t)[len('Repository: '):].strip() for t in doc.root if dom.tag(t) == 'text' and dom.plain(t).startswith('Repository: ')), None)
    link = next((h for h in doc.links() if h and h.startswith('https://github.com/')), '')
    spec = {'repo': (diagram or {}).get('repo') or rep or '/'.join(link.split('/')[3:5]),
            'title': marked(h1) if h1 is not None else 'Lineage diagram', 'date': o.date,
            'roots': [int(r) for r in o.roots.replace('#', '').split(',') if r.strip()] or (diagram or {}).get('roots', []), 'nodes': nodes, 'edges': edges}
    if diagram:
        spec['meta'] = {k: v for k, v in diagram.items() if k not in ('format', 'repo', 'roots')}
        if diagram.get('asOf'):
            spec['asOf'] = diagram['asOf']      # the header's "Facts as of <commit> / <branch>" (draw.facts)
    json.dump(spec, open(o.out, 'w', encoding='utf-8'), indent=1, ensure_ascii=False)
    print('%d boxes (%d collapsed, %d in frames), %d arrows%s' % (len(nodes), sum(1 for n in nodes if n.get('collapsed')),
          sum(1 for n in nodes if n.get('frame')), len(edges), ('; %d paths with no box at either end were left out (an old legend draws its sample arrows as paths)' % unknown) if unknown else ''))


if __name__ == '__main__':
    main()
