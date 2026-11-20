#!/usr/bin/env python3
"""The diagram in memory: the SVG read ONCE into an ordered list of typed nodes (a DOM of the elements this skill draws), changed
through the nodes, written ONCE.

    d = doc.Doc(text)                 # the only parse of the file
    d.boxes[3044].move(0, 30)         # a box group, every line of it
    d.arrows[k].set_points(pts)       # a path; its jump arcs go (hops.py draws them again)
    sc, info = d.scene()              # what model.read(text) gives, from the typed fields: no text is parsed again
    out = d.text()                    # the file; a node nobody changed gives back its lines byte for byte

The file is line-oriented (draw.py writes one element per line, a box as a <g> group of lines), and every reader of the skill relies on
that form, so the model keeps it: each node owns its lines; its typed fields (rectangle, points, kind, ...) are read from those lines
when the node is made and again after each change to it, never from the whole text. Node kinds:
  Box     <g id="nN" ...> ... </g>: num, rect (x, y, w, h), collapsed, frame, title, pill (centre of a `new` pill or None), pr
  Pop     <g id="popN" class="pop"> ... </g>: the pop-up of a collapsed box
  Frame   the dotted rectangle (rx 18) and its title line: rect, name
  Label   the label rectangle (rx 4) and its text line(s): rect, n, word, shift
  Arrow   one <path d="M..."> line with an arrowhead: pts (no arcs), hops (the spans of its jump arcs), a, b, kind (data-*)
  Meta    the <metadata id="diagram"> line: meta (svgmeta.read's dict)
  Raw     every other line (styles, markers, header, legend, scripts), kept as it is
Doc keeps the indexes (boxes, pops, frames, labels, arrows, meta, legend) and the order: paths before boxes, labels after paths.
"""
import json, os, re, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collapse, draw

BOX_RE = re.compile(r'<g id="n(\d+)"(?: data-[\w-]+="[^"]*")*>$')
POP_RE = re.compile(r'<g id="pop(\d+)" class="pop">$')
BOX_RECT = re.compile(r'<rect x="(-?[\d.]+)" y="(-?[\d.]+)" width="(\d+)(?:\.0)?" height="([\d.]+)"([^>]*)/?>')
FRAME_RE = re.compile(r'<rect x="([\d.-]+)" y="([\d.-]+)" width="([\d.]+)" height="([\d.]+)" rx="18"[^>]*stroke-dasharray="2 6"')
FTL_RE = re.compile(r'<text class="ftl" x="([\d.-]+)" y="([\d.-]+)">([^<]*)')
LEGEND_RE = re.compile(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)" rx="14" fill="#fbfaf6"')
PILL_RE = re.compile(r'<g transform="rotate\(-45 ([\d.]+) ([\d.]+)\)">')
ARC_RE = re.compile(r'L(-?[\d.]+),(-?[\d.]+) A[\d. ]+? (-?[\d.]+),(-?[\d.]+)(?= L| ")')
PR_RE = re.compile(r'href="https://github.com/[^"/]+/[^"/]+/pull/(\d+)"')
DATA_RE = re.compile(r'\bdata-([\w-]+)="([^"]*)"')
STATS = {'parses': 0}       # whole-text parses (Doc(text)): a run of lineage.py makes one


def _f(v):
    return float(v)


class Node:
    """One element of the diagram: its lines, and its typed fields read from them (read())."""
    kind = 'raw'

    def __init__(self, lines):
        self.lines = list(lines)
        self.read()

    def read(self):
        """Read the typed fields from self.lines (only this node's lines)."""

    def set_lines(self, lines):
        self.lines = list(lines)
        self.read()

    def shift(self, dx, dy):
        """Move every coordinate of the node by dx, dy (collapse.shift_line, line by line)."""
        self.set_lines([collapse.shift_line(ln, dx, dy) for ln in self.lines])


class Raw(Node):
    pass


class Box(Node):
    kind = 'box'

    def read(self):
        g = self.lines[0]
        self.num = int(BOX_RE.match(g).group(1))
        self.data = dict(DATA_RE.findall(g))
        r = BOX_RECT.match(self.lines[1])
        self.rect = (_f(r.group(1)), _f(r.group(2)), _f(r.group(3)), _f(r.group(4)))
        self.collapsed = 'data-collapsed="1"' in self.lines[1]
        grp = '\n'.join(self.lines)
        self.title = re.sub(r'<[^>]+>', '', ' '.join(re.findall(r'class="ttl"[^>]*>(.*?)</text>', grp)))
        p = PILL_RE.search(grp)
        self.pill = (_f(p.group(1)), _f(p.group(2))) if p else None
        self.pr = any(int(m) == self.num for m in PR_RE.findall(grp))
        self.prs = {int(m) for m in PR_RE.findall(grp)}

    move = Node.shift


class Pop(Node):
    kind = 'pop'

    def read(self):
        self.num = int(POP_RE.match(self.lines[0]).group(1))
        grp = '\n'.join(self.lines)
        self.prs = {int(m) for m in PR_RE.findall(grp)}
        p = PILL_RE.search(grp)
        self.pill = (_f(p.group(1)), _f(p.group(2))) if p else None


class Frame(Node):
    kind = 'frame'

    def read(self):
        m = FRAME_RE.match(self.lines[0])
        self.rect = tuple(_f(v) for v in m.groups())
        t = FTL_RE.match(self.lines[1])
        self.title_at = (_f(t.group(1)), _f(t.group(2)), t.group(3)) if t else None
        self.name = re.sub(r'<[^>]+>', '', self.lines[1]).replace('&#8212;', '—')

    def set_rect(self, r):
        """The frame's rectangle; its title moves with the top left corner."""
        import frames
        old = self.rect
        rl = frames._set_rect(self.lines[0], r)
        tl = collapse.shift_line(self.lines[1], r[0] - old[0], r[1] - old[1])
        self.set_lines([rl, tl] + self.lines[2:])


class Label(Node):
    kind = 'label'

    def read(self):
        lab = draw.label_at(self.lines, 0)
        self.rect = lab[:4]
        self.n, self.word = lab[4], lab[5]
        m = draw.LABEL_SHIFT.search(self.lines[0])
        self.shift_by = (_f(m.group(1)), _f(m.group(2))) if m else None
        self.box = draw.label_box(self.lines, 0)        # as drawn, beside its shaft too (route.Scene.labels)

    def move_to(self, cx, cy, shift=None):
        lines = list(self.lines)
        draw.move_label(lines, 0, cx, cy, shift)
        self.set_lines(lines)


class Arrow(Node):
    kind = 'arrow'

    def read(self):
        ln = self.lines[0]
        d = ln.split('"')[1]
        self.pts = [(_f(a), _f(b)) for a, b in re.findall(r'(-?[\d.]+),(-?[\d.]+)', re.sub(r'A[^L]*', '', d))]
        self.hops = [tuple(_f(v) for v in m.groups()) for m in ARC_RE.finditer(d)] if ' A' in ln else []
        self.data = dict(DATA_RE.findall(ln))
        self.a = int(self.data['from']) if self.data.get('from', '').isdigit() else None
        self.b = int(self.data['to']) if self.data.get('to', '').isdigit() else None
        self.word = self.data.get('kind')

    def set_points(self, pts):
        """A new path: the points written as M x,y L x,y ...; the jump arcs go (hops.py draws them again)."""
        d = self.lines[0].split('"')[1]
        nd = 'M' + ' L'.join('%s,%s' % (draw.fmt(x), draw.fmt(y)) for x, y in pts)
        self.set_lines([self.lines[0].replace('d="%s"' % d, 'd="%s"' % nd, 1)] + self.lines[1:])


class Meta(Node):
    kind = 'meta'

    def read(self):
        import svgmeta
        self.meta = svgmeta.read(self.lines[0])

    def set_meta(self, meta):
        import svgmeta
        self.set_lines([svgmeta.write(self.lines[0], meta)])


class Doc:
    """The diagram as nodes (module docstring)."""

    def __init__(self, text):
        STATS['parses'] += 1
        lines = text.split('\n')
        self.nodes = []
        i = 0
        while i < len(lines):
            ln = lines[i]
            if BOX_RE.match(ln) or POP_RE.match(ln):
                j = collapse.group_end(lines, i)
                self.nodes.append((Box if ln.startswith('<g id="n') else Pop)(lines[i:j + 1]))
                i = j + 1
            elif FRAME_RE.match(ln) and i + 1 < len(lines) and lines[i + 1].startswith('<text class="ftl"'):
                self.nodes.append(Frame(lines[i:i + 2]))
                i += 2
            elif draw.LABEL_RECT.match(ln) and draw.label_at(lines, i):
                n = draw.label_at(lines, i)[4]
                self.nodes.append(Label(lines[i:i + 1 + n]))
                i += 1 + n
            elif ln.startswith('<path d="M') and 'marker-end' in ln:
                self.nodes.append(Arrow([ln]))
                i += 1
            elif ln.startswith('<metadata id="diagram">'):
                self.nodes.append(Meta([ln]))
                i += 1
            else:
                self.nodes.append(Raw([ln]))
                i += 1

    # ---- indexes, read from the nodes (cheap: no text)
    def of(self, kind):
        return [n for n in self.nodes if n.kind == kind]

    @property
    def boxes(self):
        return {n.num: n for n in self.nodes if n.kind == 'box'}

    @property
    def pops(self):
        return {n.num: n for n in self.nodes if n.kind == 'pop'}

    @property
    def frames(self):
        return self.of('frame')

    @property
    def labels(self):
        return self.of('label')

    @property
    def arrows(self):
        return self.of('arrow')

    @property
    def meta(self):
        m = next((n for n in self.nodes if n.kind == 'meta'), None)
        return m.meta if m else None

    @property
    def legend(self):
        for n in self.nodes:
            if n.kind == 'raw':
                m = LEGEND_RE.search(n.lines[0])
                if m:
                    return tuple(_f(v) for v in m.groups())
        return None

    # ---- changes of the order
    def index(self, node):
        return next(k for k, n in enumerate(self.nodes) if n is node)

    def insert(self, k, node):
        self.nodes.insert(k, node)
        return node

    def remove(self, node):
        del self.nodes[self.index(node)]

    # ---- the file
    def text(self):
        return '\n'.join(ln for n in self.nodes for ln in n.lines)

    def scene(self, bounds=None):
        """(route.Scene, info) as model.read(text) gives them, from the typed fields."""
        import route
        boxes = {b.num: b.rect for b in self.nodes if b.kind == 'box'}
        frames = [f.rect for f in self.frames]
        labels = []
        for n in self.nodes:
            if n.kind == 'label':
                labels.append(n.box)
            elif n.kind == 'frame' and n.title_at:
                x, y, t = n.title_at
                labels.append((x - 4, y - 20, 8.5 * len(t) + 40, 30.0))
        pills = [(x - 26, y - 26, 52.0, 52.0) for n in self.nodes if n.kind in ('box', 'pop') and n.pill for x, y in [n.pill]]
        arrows = [a.pts for a in self.arrows]
        titles = {b.num: b.title for b in self.nodes if b.kind == 'box'}
        prs = set().union(*[n.prs for n in self.nodes if n.kind in ('box', 'pop')] or [set()])
        prs |= {int(m) for n in self.nodes if n.kind == 'raw' for m in PR_RE.findall(n.lines[0])}
        legend = self.legend
        right = max([b[0] + b[2] for b in boxes.values()] + [f[0] + f[2] for f in frames] + [0])
        bottom = max([b[1] + b[3] for b in boxes.values()] + [f[1] + f[3] for f in frames] + [0])
        if bounds is None:
            bounds = (30, 165, (legend[0] - 25) if legend and legend[0] > right else right + 400, bottom + 400)
        sc = route.Scene(boxes, frames, labels, pills, arrows, bounds)
        for a in self.arrows:
            sc.hops.extend(a.hops)
        return sc, dict(titles=titles, prs=prs, right=right, bottom=bottom, legend=legend)


def selftest(paths):
    """Each file: the round trip is byte for byte, and the scene equals model.read's."""
    import model
    bad = []
    for p in paths:
        text = open(p, encoding='utf-8').read()
        d = Doc(text)
        if d.text() != text:
            bad.append('%s: the round trip changes the text' % os.path.basename(p))
        sc1, i1 = model.read(text)
        sc2, i2 = d.scene()
        for k in ('boxes', 'frames', 'labels', 'pills', 'arrows', 'hops'):
            a, b = getattr(sc1, k), getattr(sc2, k)
            a, b = (dict(a), dict(b)) if k == 'boxes' else (sorted(map(tuple, a)), sorted(map(tuple, b)))
            if a != b:
                bad.append('%s: scene.%s differs' % (os.path.basename(p), k))
        for k in ('titles', 'prs', 'right', 'bottom', 'legend'):
            if i1[k] != i2[k]:
                bad.append('%s: info.%s differs' % (os.path.basename(p), k))
        if sc1.bounds != sc2.bounds:
            bad.append('%s: bounds differ' % os.path.basename(p))
    print('doc self-test: %s' % ('OK' if not bad else 'FAILED: ' + '; '.join(bad)))
    return not bad


if __name__ == '__main__':
    if sys.argv[1:2] == ['selftest']:
        sys.exit(0 if selftest(sys.argv[2:]) else 1)
    sys.exit(__doc__)
