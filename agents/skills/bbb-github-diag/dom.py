#!/usr/bin/env python3
"""The diagram in memory: the SVG is parsed ONCE into an ElementTree DOM, every step changes elements and attributes, and the file is
written ONCE. No step reads or edits the markup as text.

    doc = dom.load(path)          # parse once (an older flat file is put into layers here, once)
    ...                           # boxes, arrows, labels, frames: found by id and attribute, changed with get/set/append/remove
    doc.write(path)               # serialize once

Layers: the direct children of <svg>, in paint order (SVG paints what comes later on top):
    title, desc, metadata#diagram, metadata#provenance, defs, the page rect, the header texts (text.h1, text.h2)
    <g id="frames">   one <g class="frame"> per dotted frame: its rect (rx 18) and its title (text.ftl)
    <g id="arrows">   the arrow paths; each has id="a-<from>-<to>-<kind>", data-from, data-to, data-kind
    g#nN ...          the boxes: direct children of the root, because the hover rule `#nN:hover~#popN` needs a box and its pop-up
                      to be siblings
    <g id="labels">   one <g class="label" data-arrow="<arrow id>"> per arrow label: its rect (rx 4) and its text.lbl lines
    g#xmarks, <g id="legend">, the collapse note, the pop-ups g#popN (last: a pop-up paints over everything), the page scripts
A label names its arrow (data-arrow), so nothing depends on where an element sits in the file. Geometry is read from attributes
(rect x/y/width/height, path d) and changed by setting them; shift() moves an element and everything in it.
"""
import copy, os, re, sys, tempfile
import xml.etree.ElementTree as ET
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')

SVG = 'http://www.w3.org/2000/svg'
XLINK = 'http://www.w3.org/1999/xlink'
ET.register_namespace('', SVG)
ET.register_namespace('xlink', XLINK)
HREF = '{%s}href' % XLINK
PARSES = {'n': 0}           # how often a file was parsed in this process (lineage.py reports it: 1 is the goal)
CDATA = '\x00cdata:%d\x00'  # the place of a script's text while the tree is serialized (write keeps scripts in CDATA sections)


def T(tag):
    """The qualified tag of an SVG element."""
    return '{%s}%s' % (SVG, tag)


def tag(el):
    """The local tag of an element ('rect', 'g', ...); '' for a comment."""
    return el.tag.split('}')[-1] if isinstance(el.tag, str) else ''


def fmt(v):
    """A coordinate as the files write it: one decimal at most, no trailing zero."""
    return ('%.1f' % v).rstrip('0').rstrip('.')


def num(el, k, default=0.0):
    v = el.get(k)
    return float(v) if v not in (None, '') else default


def E(name, attrs=None, text=None, tail='\n', children=()):
    """A new SVG element: E('rect', {'x': '1'}) . Attribute values are strings or numbers (numbers go through fmt)."""
    el = ET.Element(T(name) if ':' not in name and '{' not in name else name)
    for k, v in (attrs or {}).items():
        if v is not None:
            el.set(k, fmt(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v))
    el.text, el.tail = text, tail
    for c in children:
        el.append(c)
    return el


def group(attrs, children):
    """A <g> whose children each sit on their own line in the file."""
    g = E('g', attrs, text='\n')
    for c in children:
        c.tail = '\n'
        g.append(c)
    return g


def plain(el):
    """The text of an element and everything in it, with no markup (an element's itertext)."""
    return ''.join(el.itertext())


def visible(el):
    """The text of an element as the page shows it: a tooltip (<title>) inside it is not part of it."""
    out = el.text or ''
    for c in el:
        if tag(c) != 'title':
            out += visible(c)
        out += c.tail or ''
    return out


# ---------------------------------------------------------------------------------------------------- geometry of one element
X_ATTRS = ('x', 'x1', 'x2', 'cx')
Y_ATTRS = ('y', 'y1', 'y2', 'cy')
ROTATE = re.compile(r'rotate\((-?[\d.]+) (-?[\d.]+) (-?[\d.]+)\)')     # an attribute value, not markup: the `new` pill's turn
PAIR = re.compile(r'(-?[\d.]+),(-?[\d.]+)')


def shift(el, dx, dy):
    """Move an element and everything in it by dx, dy: the x/y attributes, a rotation centre, polygon points and path data (a
    label's translate is relative to it and stays)."""
    if not dx and not dy:
        return
    for e in el.iter():
        if not isinstance(e.tag, str):
            continue
        for k in X_ATTRS:
            if k in e.attrib and dx:
                e.set(k, fmt(float(e.get(k)) + dx))
        for k in Y_ATTRS:
            if k in e.attrib and dy:
                e.set(k, fmt(float(e.get(k)) + dy))
        tr = e.get('transform')
        if tr and tr.startswith('rotate('):
            e.set('transform', ROTATE.sub(lambda m: 'rotate(%s %s %s)' % (m.group(1), fmt(float(m.group(2)) + dx),
                                                                          fmt(float(m.group(3)) + dy)), tr))
        if 'points' in e.attrib:
            e.set('points', PAIR.sub(lambda m: '%s,%s' % (fmt(float(m.group(1)) + dx), fmt(float(m.group(2)) + dy)), e.get('points')))
        if tag(e) == 'path' and e.get('d'):           # every x,y pair of the path data, its jump arcs with it (an arc's flags have no comma)
            e.set('d', PAIR.sub(lambda m: '%s,%s' % (fmt(float(m.group(1)) + dx), fmt(float(m.group(2)) + dy)), e.get('d')))


def shift_below(el, y0, d):
    """Move by d every y coordinate at or below y0 of an element and everything in it: y/y1/y2 attributes, the points of a path or a
    polygon, a rotation centre (band.py)."""
    f = lambda v: float(v) + d if float(v) >= y0 else float(v)
    for e in el.iter():
        if not isinstance(e.tag, str):
            continue
        for k in Y_ATTRS[:3]:
            if k in e.attrib and float(e.get(k)) >= y0:
                e.set(k, fmt(f(e.get(k))))
        for k in ('d', 'points'):
            if k in e.attrib:
                e.set(k, PAIR.sub(lambda m: '%s,%s' % (m.group(1), fmt(f(m.group(2)))), e.get(k)))
        tr = e.get('transform')
        if tr and tr.startswith('rotate('):
            e.set('transform', ROTATE.sub(lambda m: 'rotate(%s %s %s)' % (m.group(1), m.group(2), fmt(f(m.group(3)))), tr))


def rect_of(el):
    """(x, y, w, h) of a rect element."""
    return num(el, 'x'), num(el, 'y'), num(el, 'width'), num(el, 'height')


def set_rect(el, r):
    for k, v in zip(('x', 'y', 'width', 'height'), r):
        el.set(k, fmt(v))


# ---------------------------------------------------------------------------------------------------- paths
ARC = re.compile(r'A[^L]*')


def points(p):
    """The corner points of an arrow path, without its jump arcs (hops.py draws them over the stretches; they are not corners)."""
    return [(float(a), float(b)) for a, b in PAIR.findall(ARC.sub('', p.get('d', '')))]


def set_points(p, pts):
    """Write an arrow's path as its corner points (the jump arcs go; hops.py draws them again)."""
    p.set('d', 'M' + ' L'.join('%s,%s' % (fmt(x), fmt(y)) for x, y in pts))


HOP = re.compile(r'L(-?[\d.]+),(-?[\d.]+) A[\d. ]+? (-?[\d.]+),(-?[\d.]+)(?= L|$)')


def hops(p):
    """The jump arcs of a path: (x1, y1, x2, y2) of each, from its d attribute."""
    return [tuple(float(v) for v in m.groups()) for m in HOP.finditer(p.get('d', ''))]


def arrow_id(a, b, kind):
    return 'a-%d-%d-%s' % (a, b, re.sub(r'\W+', '_', kind).strip('_'))


def key(p):
    """(a, b, kind) of an arrow path, or None when it does not carry them."""
    a, b, k = p.get('data-from'), p.get('data-to'), p.get('data-kind')
    return (int(a), int(b), k) if a and b and k else None


# ---------------------------------------------------------------------------------------------------- labels
def label_parts(lab):
    """(rect, [text.lbl]) of a label group."""
    r = next((c for c in lab if tag(c) == 'rect'), None)
    return r, [c for c in lab if tag(c) == 'text']


def label_word(lab):
    return ' '.join(plain(t) for t in label_parts(lab)[1])


def label_shift(lab):
    """(dx, dy) of a label drawn beside its shaft, else None."""
    r = label_parts(lab)[0]
    m = re.match(r'translate\((-?[\d.]+),(-?[\d.]+)\)', (r.get('transform') or '') if r is not None else '')
    return (float(m.group(1)), float(m.group(2))) if m else None


def label_rect(lab):
    """(x, y, w, h) of a label on its shaft (where its arrow is)."""
    return rect_of(label_parts(lab)[0])


def label_box(lab):
    """(x, y, w, h) of a label as drawn (moved by its shift): what it covers."""
    x, y, w, h = label_rect(lab)
    dx, dy = label_shift(lab) or (0.0, 0.0)
    return x + dx, y + dy, w, h


def label_centre(lab):
    x, y, w, h = label_rect(lab)
    return x + w / 2, y + h / 2


def move_label(lab, cx, cy, shift_xy=None):
    """Put a label's centre (on the shaft) at cx, cy; shift_xy: drawn beside the shaft by that much (None: on it)."""
    x, y, w, h = label_rect(lab)
    dx, dy = cx - w / 2 - x, cy - h / 2 - y
    r, texts = label_parts(lab)
    for c in [r] + texts:
        c.set('x', '%.1f' % (num(c, 'x') + dx))
        c.set('y', '%.1f' % (num(c, 'y') + dy))
        if shift_xy:
            c.set('transform', 'translate(%.1f,%.1f)' % tuple(shift_xy))
        elif 'transform' in c.attrib:
            del c.attrib['transform']


# ---------------------------------------------------------------------------------------------------- frames
def frame_rect(f):
    return rect_of(f[0])


def frame_name(f):
    return f.get('data-name') or visible(f[1]).strip()


def set_frame_rect(f, r):
    """Give a frame a new rectangle; its title moves with its top-left corner."""
    ox, oy, _, _ = frame_rect(f)
    set_rect(f[0], r)
    shift(f[1], r[0] - ox, r[1] - oy)


# ---------------------------------------------------------------------------------------------------- boxes
BOX_ID = re.compile(r'^n(\d+)$')
POP_ID = re.compile(r'^pop(\d+)$')


def box_rect(b):
    """(x, y, w, h) of a box group: its first rect."""
    return rect_of(b.find(T('rect')))


def is_collapsed(b):
    return b.find(T('rect')).get('data-collapsed') == '1'


class Doc:
    """One diagram in memory (module docstring)."""

    def __init__(self, root):
        self.root = root
        root.tail = None                                  # nothing after </svg> but the one newline text() writes
        self._layers()

    # ------------------------------------------------------------------ in and out
    @classmethod
    def parse(cls, text):
        PARSES['n'] += 1
        return cls(ET.fromstring(text, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))))

    def copy(self):
        """A deep copy: a change that may be thrown away (a trial inflation) is made on one."""
        d = Doc.__new__(Doc)
        d.root = copy.deepcopy(self.root)
        d.migrated = None
        d._index()
        return d

    def take(self, other):
        """Keep the state of `other` (a copy that was kept) as this document's."""
        self.root = other.root
        self._index()

    def text(self):
        """The file's text: every non-ASCII character outside a script is a character reference; a script stays in a CDATA section
        with its own characters (a reference there would be literal text), and a `]]>` in it is split across two sections."""
        scripts = [s for s in self.root.iter(T('script'))]
        held = []
        for i, s in enumerate(scripts):
            held.append(s.text or '')
            s.text = CDATA % i
        try:
            out = ET.tostring(self.root, encoding='unicode', short_empty_elements=True)
        finally:
            for s, t in zip(scripts, held):
                s.text = t
        out = out.encode('ascii', 'xmlcharrefreplace').decode('ascii')
        for i, t in enumerate(held):
            out = out.replace(CDATA % i, '<![CDATA[%s]]>' % t.replace(']]>', ']]]]><![CDATA[>'), 1)
        return out + '\n'

    def write(self, path):
        with open(path, 'w', encoding='utf-8') as f:
            f.write(self.text())

    # ------------------------------------------------------------------ layers
    def _index(self):
        r = self.root
        self.frames_g = r.find(T('g') + "[@id='frames']")
        self.arrows_g = r.find(T('g') + "[@id='arrows']")
        self.labels_g = r.find(T('g') + "[@id='labels']")
        self.legend_g = r.find(T('g') + "[@id='legend']")

    def _layers(self):
        """Put an older flat file into layers (module docstring), once. self.migrated says what was moved (None: already layered)."""
        self._index()
        self.migrated = None
        if self.arrows_g is not None:
            return
        r = self.root
        kids = list(r)
        # the legend first: the elements between <!--legend--> and <!--/legend--> (its sample lines are not arrows)
        a = next((i for i, el in enumerate(kids) if not isinstance(el.tag, str) and (el.text or '').strip() == 'legend'), None)
        z = next((i for i, el in enumerate(kids) if not isinstance(el.tag, str) and (el.text or '').strip() == '/legend'), None)
        if a is not None and z is not None and a < z:
            leg = E('g', {'id': 'legend'}, text='\n')
            for el in kids[a + 1:z]:
                r.remove(el)
                leg.append(el)
            r.remove(kids[a])
            r.remove(kids[z])
            r.insert(a, leg)
            kids = list(r)
        # frames: a dotted rect (rx 18) and its title, the next text.ftl after it that no frame has taken
        frames, used = [], set()
        for i, el in enumerate(kids):
            if tag(el) == 'rect' and el.get('rx') == '18':
                t = next((k for k in kids[i + 1:] if tag(k) == 'text' and k.get('class') == 'ftl' and id(k) not in used), None)
                if t is not None:
                    used.add(id(t))
                    frames.append((el, t))
        paths = [el for el in kids if tag(el) == 'path' and el.get('marker-end')]
        labels = []
        for i, el in enumerate(kids):
            if tag(el) == 'rect' and el.get('rx') == '4' and el.get('fill') == '#fffdf7':
                k = i + 1
                while k < len(kids) and tag(kids[k]) == 'text' and kids[k].get('class') == 'lbl':
                    k += 1
                if k > i + 1:
                    labels.append(kids[i:k])
        first_box = next((el for el in kids if tag(el) == 'g' and BOX_ID.match(el.get('id') or '')), None)
        anchor = frames[0][0] if frames else (paths[0] if paths else first_box)
        at = list(r).index(anchor) if anchor is not None else len(kids)
        fg, ag, lg = E('g', {'id': 'frames'}, text='\n'), E('g', {'id': 'arrows'}, text='\n'), E('g', {'id': 'labels'}, text='\n')
        for rect, title in frames:
            r.remove(rect)
            r.remove(title)
            fg.append(group({'class': 'frame', 'data-name': visible(title).strip()}, [rect, title]))
        for p in paths:
            r.remove(p)
            p.tail = '\n'
            ag.append(p)
        for parts in labels:
            for el in parts:
                r.remove(el)
            lg.append(group({'class': 'label'}, parts))
        at = min(at, len(r))
        r.insert(at, fg)
        r.insert(at + 1, ag)
        boxes = [el for el in r if tag(el) == 'g' and BOX_ID.match(el.get('id') or '')]
        for b in boxes:                                   # the boxes together, right after the arrows
            r.remove(b)
        k = list(r).index(ag) + 1
        for j, b in enumerate(boxes):
            r.insert(k + j, b)
        r.insert(k + len(boxes), lg)
        self._index()
        self._attach_labels()
        loose = [el for el in r if tag(el) == 'rect' and el.get('rx') in ('18', '4')] + \
                [el for el in r if tag(el) == 'text' and el.get('class') in ('ftl', 'lbl')]
        self.migrated = {'frames': len(frames), 'arrows': len(paths), 'labels': len(labels), 'boxes': len(boxes),
                         'labels named': sum(1 for lab in self.labels() if lab.get('data-arrow')), 'loose': len(loose)}

    def _attach_labels(self):
        """Name the arrow of every label that has none: an arrow of its word with a stretch through the label's centre (the one
        place an older file said which arrow a label belongs to)."""
        taken = {lab.get('data-arrow') for lab in self.labels() if lab.get('data-arrow')}
        for p in self.arrows():
            if not p.get('id') and key(p):
                p.set('id', arrow_id(*key(p)))
        for lab in self.labels():
            if lab.get('data-arrow'):
                continue
            cx, cy = label_centre(lab)
            word = label_word(lab)
            for p in self.arrows():
                if p.get('id') in taken or (key(p) and key(p)[2] != word):
                    continue
                if on_path(points(p), cx, cy, 1):
                    if p.get('id'):
                        lab.set('data-arrow', p.get('id'))
                        taken.add(p.get('id'))
                    break

    # ------------------------------------------------------------------ boxes
    def boxes(self):
        """{n: box group}, in file order."""
        out = {}
        for el in self.root:
            m = tag(el) == 'g' and BOX_ID.match(el.get('id') or '')
            if m:
                out[int(m.group(1))] = el
        return out

    def box(self, n):
        return self.root.find(T('g') + "[@id='n%d']" % n)

    def pops(self):
        out = {}
        for el in self.root:
            m = tag(el) == 'g' and POP_ID.match(el.get('id') or '')
            if m:
                out[int(m.group(1))] = el
        return out

    def pop(self, n):
        return self.root.find(T('g') + "[@id='pop%d']" % n)

    def box_rects(self):
        return {n: box_rect(b) for n, b in self.boxes().items()}

    def add_box(self, b):
        """A new box group, after the last box (under the labels)."""
        b.tail = '\n'
        self.root.insert(list(self.root).index(self.labels_g), b)

    def add_pop(self, p):
        """A pop-up group, after the last one (before the scripts)."""
        p.tail = '\n'
        kids = list(self.root)
        last = max((i for i, el in enumerate(kids) if tag(el) == 'g' and POP_ID.match(el.get('id') or '')), default=None)
        if last is None:
            last = next((i for i, el in enumerate(kids) if tag(el) == 'script'), len(kids)) - 1
        self.root.insert(last + 1, p)

    def move_box(self, n, dx, dy):
        """Move box n and its pop-up."""
        for el in (self.box(n), self.pop(n)):
            if el is not None:
                shift(el, dx, dy)

    # ------------------------------------------------------------------ frames
    def frames(self):
        return [f for f in self.frames_g if tag(f) == 'g']

    def frame_at(self, rect, tol=.5):
        return next((f for f in self.frames() if all(abs(a - b) < tol for a, b in zip(frame_rect(f), rect))), None)

    def frame_named(self, name):
        return next((f for f in self.frames() if frame_name(f) == name), None)

    # ------------------------------------------------------------------ arrows and labels
    def arrows(self):
        return [p for p in self.arrows_g if tag(p) == 'path']

    def arrow(self, k):
        return self.arrows_g.find(T('path') + "[@id='%s']" % arrow_id(*k))

    def add_arrow(self, p):
        p.tail = '\n'
        if key(p):
            p.set('id', arrow_id(*key(p)))
        self.arrows_g.append(p)

    def labels(self):
        return [g for g in self.labels_g if tag(g) == 'g']

    def label_of(self, p):
        i = p.get('id')
        return self.labels_g.find(T('g') + "[@data-arrow='%s']" % i) if i else None

    def add_label(self, lab):
        lab.tail = '\n'
        self.labels_g.append(lab)

    def remove_arrow(self, p):
        """Take an arrow out with its label."""
        lab = self.label_of(p)
        if lab is not None:
            self.labels_g.remove(lab)
        self.arrows_g.remove(p)

    # ------------------------------------------------------------------ page
    def size(self):
        return num(self.root, 'width'), num(self.root, 'height')

    def page_rect(self):
        return next((el for el in self.root if tag(el) == 'rect' and el.get('x') == '0' and el.get('y') == '0'), None)

    def set_size(self, w=None, h=None):
        """Canvas width and height: the svg element, its viewBox and the page rect."""
        ow, oh = self.size()
        w = ow if w is None else w
        h = oh if h is None else h
        self.root.set('width', '%d' % round(w))
        self.root.set('height', '%d' % round(h))
        self.root.set('viewBox', '0 0 %d %d' % (round(w), round(h)))
        pg = self.page_rect()
        if pg is not None:
            pg.set('width', '%d' % round(w))
            pg.set('height', '%d' % round(h))

    def legend_rect(self):
        if self.legend_g is None:
            return None
        r = next((c for c in self.legend_g if tag(c) == 'rect' and c.get('rx') == '14'), None)
        return rect_of(r) if r is not None else None

    def meta_el(self, which='diagram'):
        return self.root.find(T('metadata') + "[@id='%s']" % which)

    def links(self):
        """The href of every link in the diagram."""
        return [a.get('href') or a.get(HREF) for a in self.root.iter(T('a'))]


def on_path(pts, cx, cy, tol=1.0):
    """Does a point lie on one of the stretches of a path (within tol of it, and between its ends)?"""
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if abs(y0 - y1) < .01 and abs(cy - y0) < tol and min(x0, x1) - tol <= cx <= max(x0, x1) + tol:
            return True
        if abs(x0 - x1) < .01 and abs(cx - x0) < tol and min(y0, y1) - tol <= cy <= max(y0, y1) + tol:
            return True
    return False


def load(path):
    with open(path, encoding='utf-8') as f:
        return Doc.parse(f.read())


if __name__ == '__main__':
    d = load(sys.argv[1])
    print('boxes %d, pops %d, frames %d, arrows %d, labels %d (with an arrow %d)' % (
        len(d.boxes()), len(d.pops()), len(d.frames()), len(d.arrows()), len(d.labels()),
        sum(1 for lab in d.labels() if lab.get('data-arrow'))))
    if len(sys.argv) > 2:
        d.write(sys.argv[2])
