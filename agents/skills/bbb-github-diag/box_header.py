#!/usr/bin/env python3
"""The first line of a box (kind tag, number link, assignee or author) in ONE place, as elements of the document (dom.py).

The line is ONE `<text class="kind">` that flows left to right with plain spaces. There is no x or y on its parts, so a longer
tag or name pushes the rest and nothing has to be moved by hand:

  issue        ISSUE #120 -> alice                the arrow is the character U+2192, 15px; the login is 11.5px, weight 600
  umbrella     (umbrella emoji) ISSUE #100 -> alice      the emoji U+2602 U+FE0F is 16.9px, which is 25% over the 13.5px tag
  pull request PR #122 by alice                   no arrow
  not assigned the login is `?`
  label mark   (mark) ISSUE #130 -> alice        a GitHub label the chart's metadata lists in "label_marks" (e.g. {"label": "x",
               "letter": "x", "fill": "#2e7d32"}): a round pill with a white letter, drawn before the tag (and before the
               umbrella emoji). The tag sits in a tspan with dx (MARK_DX; honoured by browsers and rsvg alike), to make room;
               the pill is a `<rect class="mark">` and a `<text class="mark">` just before the kind text. svg_state.py adds and
               removes it at each refresh.

  <text class="kind" x=".." y=".." style="fill:#..">ISSUE <a>#120</a> <tspan ARROW>&#8594;</tspan> <tspan NAME>alice</tspan></text>

A tspan sets letter-spacing:0 so the 0.3px spacing of the `.kind` class is not inherited by the arrow and the name.
The line must end before the pill (6px) and before the red cross (12px). When it does not, the arrow and the name go on a
second `<text class="kind">` 13px lower (never truncated, never smaller than 11.5px).

usage: header(...) -> [text elements], kind_of(box), who_of(box), set_who(box, label), refit(box), set_mark(box, want),
       text_width(kind text element). A box is its <g id="nN"> element (or a pop-up's <g>).
"""
import copy, os, re, sys, tempfile
import xml.etree.ElementTree as ET
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fonts import load
import dom

EMOJI = '☂️'
MARK_D = 19.5                      # the mark's diameter; its letter is MARK_D - 4.5 px
MARK_DX = MARK_D + 5               # room for a label mark: the tag (and umbrella) shifted right by this inside a tspan
ARROW = '→'
KIND_PX, KIND_SPACING = 13.5, 0.3
UMBRELLA_PX = 16.9                 # 25% over the tag
ARROW_PX = 15
NAME_PX = 11.5
ARROW_STYLE = 'font-size:%gpx;letter-spacing:0' % ARROW_PX
NAME_STYLE = 'font-size:%gpx;font-weight:600;letter-spacing:0' % NAME_PX
UMB_STYLE = 'font-size:%gpx' % UMBRELLA_PX
EMOJI_EM, ARROW_EM = 1.02, 1.0     # advance in ems of the emoji and the arrow glyph (font dependent; measured in a browser)


def add_text(el, s):
    """Append text after the last child of el (or to its text when it has none)."""
    kids = list(el)
    if kids:
        kids[-1].tail = (kids[-1].tail or '') + s
    else:
        el.text = (el.text or '') + s


def _start(el, kind, umbrella, gap):
    """Put the tag at the start of the kind text el (in a gap tspan when the box has a label mark), followed by a space."""
    host = el
    if gap:
        host = dom.E('tspan', {'dx': '%g' % MARK_DX}, tail=' ')   # the space outside: a renderer drops it at a tspan's end
        el.append(host)
    if umbrella:
        host.append(dom.E('tspan', {'style': UMB_STYLE}, EMOJI, tail=' ISSUE'))
    else:
        host.text = kind
    if not gap:
        add_text(el, ' ')


def _tail(el, who, pr, with_arrow=True):
    """Append the arrow and the name (or, for a pull request, `by login`) to a kind text."""
    if who is None:
        return
    if not pr and with_arrow:
        el.append(dom.E('tspan', {'style': ARROW_STYLE}, ARROW, tail=' '))
    el.append(dom.E('tspan', {'style': NAME_STYLE}, who, tail=None))


def mark(x, y, fill, letter, label=''):
    """The label mark of a kind text at (x, y): a round pill and its white letter, centred in the room the gap tspan leaves. The
    label name is a <title> of the letter: a tooltip, and part of the box's text, so the find box matches it. Returns [rect, text]."""
    x, y, r = float(x), float(y), MARK_D / 2
    cy = y - 5                                                    # the middle of the 13.5px capitals
    rect = dom.E('rect', {'class': 'mark', 'x': '%g' % round(x, 1), 'y': '%g' % round(cy - r, 2), 'width': '%g' % MARK_D,
                          'height': '%g' % MARK_D, 'rx': '%g' % r, 'fill': fill})
    t = dom.E('text', {'class': 'mark', 'x': '%g' % round(x + r, 2), 'y': '%g' % round(cy + (MARK_D - 4.5) * 0.35, 1),
                       'text-anchor': 'middle', 'style': 'fill:#ffffff;font:700 %gpx Georgia,serif' % (MARK_D - 4.5)}, letter)
    if label:
        t.append(dom.E('title', {}, 'label: %s' % label, tail=None))
    return [rect, t]


def kind_texts(box):
    """The kind text elements of a box, in order."""
    return [t for t in box if dom.tag(t) == 'text' and t.get('class') == 'kind']


def _gap(t):
    """The gap tspan a kind text starts with (any dx), or None."""
    kids = list(t)
    return kids[0] if kids and dom.tag(kids[0]) == 'tspan' and kids[0].get('dx') and not (t.text or '').strip() else None


def _same(a, b):
    return len(a) == len(b) and all(ET.tostring(x) == ET.tostring(y) for x, y in zip(a, b))


def set_mark(box, want):
    """Put the wanted mark (a dict with letter and fill, or None) on the box's first line, or take it off. Returns changed."""
    kt = kind_texts(box)
    if not kt:
        return False
    t = kt[0]
    g = _gap(t)
    kids = list(box)
    i = kids.index(t)
    old = [k for k in kids[max(0, i - 2):i] if k.get('class') == 'mark']
    new = mark(t.get('x'), t.get('y'), want['fill'], want['letter'], want.get('label', '')) if want else []
    for k in old + new:
        k.tail = '\n'
    if (g is not None) == bool(want) and _same(old, new) and (g is None or g.get('dx') == '%g' % MARK_DX):
        return False
    if want and g is not None:
        g.set('dx', '%g' % MARK_DX)
    elif want:                                                    # the tag (up to the number link) goes into the shifted tspan
        a = t.find(dom.T('a'))
        before = list(t)[:list(t).index(a)] if a is not None else []
        g = dom.E('tspan', {'dx': '%g' % MARK_DX}, (t.text or '').rstrip(' ') or None, tail=' ')
        for k in before:
            t.remove(k)
            g.append(k)
        if before:
            before[-1].tail = (before[-1].tail or '').rstrip(' ') or None
        t.text = None
        t.insert(0, g)
    elif g is not None:                                           # the tag back out of the tspan
        t.remove(g)
        moved = list(g)
        t.text = g.text
        for j, k in enumerate(moved):
            t.insert(j, k)
        if moved:
            moved[-1].tail = (moved[-1].tail or '') + (g.tail or '')
        else:
            t.text = (t.text or '') + (g.tail or '')
    for k in old:
        box.remove(k)
    i = list(box).index(t)
    for j, k in enumerate(new):
        box.insert(i + j, k)
    return True


def _style_of(el):
    s = el.get('style') or ''
    size = float((re.search(r'font-size:([\d.]+)px', s) or [0, KIND_PX])[1])
    sp = float((re.search(r'letter-spacing:([\d.]+)', s) or [0, KIND_SPACING])[1])
    bold = int((re.search(r'font-weight:(\d+)', s) or [0, 700])[1]) >= 600
    return size, sp, bold


def text_width(t):
    """Estimated width in px of a kind text element: each run in the size, spacing and weight of the styled tspan that holds it (the
    class defaults outside one), plus a gap tspan's dx; a tooltip does not count."""
    w = 0.0
    runs = []

    def walk(el):
        nonlocal w
        if dom.tag(el) == 'title':
            return
        if dom.tag(el) == 'tspan' and el.get('dx'):
            w += float(el.get('dx'))
        own = el if (dom.tag(el) == 'tspan' and el.get('style')) else None
        if el.text:
            runs.append((el.text, own))
        for c in el:
            walk(c)
            if c.tail:
                runs.append((c.tail, None))
    walk(t)
    for txt, st in runs:
        size, sp, bold = _style_of(st) if st is not None else (KIND_PX, KIND_SPACING, True)
        f = load('bold' if bold else 'regular', int(size * 4))
        for ch in txt:
            if ch == '️':
                continue
            w += (EMOJI_EM * size if ch == '☂' else ARROW_EM * size if ch == ARROW else f.getlength(ch) / 4) + sp
    return w


def header(x, y, color, kind, link, who, umbrella=False, limit=None, gap=False):
    """The first line of a box. `link` is the `<a>` element of its number; `who` is the login text (issue) or `by login` (pull
    request), None for a pull request with no author. `x`, `y` are the text origin (box x + 14, box y + 28). `limit` is the x the
    line must end before. Returns ([text] or [text, second text], two_lines)."""
    pr = kind == 'PR'
    attrs = {'class': 'kind', 'x': x, 'y': y, 'style': 'fill:%s' % color}
    one = dom.E('text', attrs)
    _start(one, kind, umbrella, gap)
    one.append(copy.deepcopy(link))
    list(one)[-1].tail = None
    if who is not None:
        add_text(one, ' ')
        _tail(one, who, pr)
    if who is None or limit is None or float(x) + text_width(one) <= limit:
        return [one], False
    first = dom.E('text', attrs)
    _start(first, kind, umbrella, gap)
    first.append(copy.deepcopy(link))
    list(first)[-1].tail = None
    two = dom.E('text', dict(attrs, y='%g' % round(float(y) + 13, 1)))
    _tail(two, who, pr)
    return [first, two], True


def kind_of(box):
    """'ISSUE', 'UMBRELLA', 'PR' (or None) of a box group, from its first kind text."""
    kt = kind_texts(box)
    if not kt:
        return None
    t = kt[0]
    g = _gap(t)
    src = g if g is not None else t
    head = src.text or ''
    for c in src:
        if dom.tag(c) == 'a':
            break
        head += dom.plain(c) + (c.tail or '')
    if g is not None:
        head += ' ' + (t.text or '')
    head = head.strip()
    if head.startswith(EMOJI[0]) or head.startswith('UMBRELLA'):
        return 'UMBRELLA'
    return 'PR' if head.startswith('PR') else 'ISSUE' if head.startswith('ISSUE') else None


def _names(box):
    return [s for t in kind_texts(box) for s in t.iter(dom.T('tspan')) if s.get('style') == NAME_STYLE]


def who_of(box):
    """The login text (or `by login`) of a box drawn in this form, or None."""
    n = _names(box)
    return n[-1].text if n else None


def set_who(box, label):
    """Replace the login text. Returns the old one, or None when the box is not drawn in this form."""
    n = _names(box)
    if not n:
        return None
    old = n[-1].text
    n[-1].text = label
    return old


def _limit(box, x):
    """The x a header must end before: the pill (and the red cross beside it)."""
    pill = next((r for r in box if dom.tag(r) == 'rect' and r.get('height') == '20' and r.get('rx') == '10'), None)
    if pill is None:
        return x + 232
    cross = next((ln for ln in box if dom.tag(ln) == 'line' and ln.get('stroke') == '#ff2a2a'), None)
    return dom.num(cross, 'x1') - 12 if cross is not None else dom.num(pill, 'x') - 6


def refit(box, dry=False):
    """Lay out the first line of a box again after its login changed (set_who swaps only the text): one line when it ends before the
    pill (and cross), else the arrow and the name on a second line 13px lower, as header() draws it. Returns (lines before, lines
    after), or (None, None) when the box is not drawn in this form. Changes the box unless dry."""
    kt = kind_texts(box)
    who = who_of(box)
    if not kt or who is None:
        return None, None
    t = kt[0]
    link = t.find('.//' + dom.T('a'))
    if link is None:
        return None, None
    before = 2 if len(kt) > 1 and kt[1].find(dom.T('a')) is None and any(s.get('style') == NAME_STYLE for s in kt[1].iter(dom.T('tspan'))) else 1
    kind = kind_of(box)
    umb = kind == 'UMBRELLA'
    new, two = header(t.get('x'), t.get('y'), (t.get('style') or 'fill:#000000')[len('fill:'):], 'ISSUE' if umb else kind, link, who,
                      umb, _limit(box, float(t.get('x'))), _gap(t) is not None)
    after = 2 if two else 1
    old = kt[:before]
    for e in new:
        e.tail = '\n'
    if dry or _same(old, new):
        return before, after
    i = list(box).index(t)
    for e in old:
        box.remove(e)
    for j, e in enumerate(new):
        box.insert(i + j, e)
    return before, after
