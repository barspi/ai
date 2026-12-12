#!/usr/bin/env python3
"""Tests of the one-process revision (lineage.py) and the document model (dom.py), with no network and no real repository.

usage: test_lineage.py        prints one line per check; exit 1 when one fails

- dom: a small chart built from scratch (draw.py) and routed (model.route_arrows) keeps its layers, each label names its arrow,
  scripts stay CDATA, a write and a parse give the same document, and the checker finds no FAIL;
- evidence.gather with a fake GitHub (refresh_meta.gql replaced): a box whose updatedAt is unchanged is not read again, a changed
  one is read and is `touched`, a box kept in an older record form is read again but is `stale` (not touched), a number GitHub
  does not have is `missing`;
- the judgments: stable ids, an ack by id settles exactly one question, an --add item is never a candidate, a refresh ack is kept,
  and check_answers stops on placement answers, empty acks and unknown arrow words.
"""
import json, os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dom, draw, model, svgmeta

BAD = []


def check(name, ok, detail=''):
    print('%s %s%s' % ('ok  ' if ok else 'FAIL', name, (': %s' % (detail,)) if not ok else ''))
    if not ok:
        BAD.append(name)


def small_chart():
    """A chart of two frames and three boxes, two arrows routed, in the layers of dom.py."""
    root = dom.E('svg', {'width': '1400', 'height': '900', 'viewBox': '0 0 1400 900'}, text='\n')
    root.append(dom.E('title', {}, 'test'))
    root.append(dom.E('metadata', {'id': 'diagram'}, json.dumps(svgmeta.new_meta('o/r', [1]))))
    root.append(draw.defs())
    root.append(dom.E('rect', {'x': '0', 'y': '0', 'width': '1400', 'height': '900', 'fill': draw.PAGE}))
    doc = dom.Doc(root)                                    # no layers yet: the constructor makes them (an older flat file too)
    doc.frames_g.append(draw.frame(40, 200, 700, 500, 'left work'))
    doc.frames_g.append(draw.frame(800, 200, 520, 500, 'right work'))
    ctx = draw.Ctx('o/r')
    for n, x, y, f in ((1, 80, 260, 'left work'), (2, 420, 420, 'left work'), (3, 860, 300, 'right work')):
        el, _ = draw.box(ctx, {'num': n, 'state': 'open', 'title': 'item %d' % n, 'meta': 'opened 2026-01-0%d · still open' % n,
                               'assignees': ['a'], 'frame': f}, x, y)
        doc.add_box(el)
    root.append(dom.E('script', {'type': 'text/javascript'}, '\nif (1 < 2 && true) {}\n'))
    pend = [model.new_arrow(doc, 1, 2, 'led to'), model.new_arrow(doc, 2, 3, 'blocked by')]
    res = model.route_arrows(doc, pend)
    return doc, res


def test_dom():
    doc, res = small_chart()
    check('dom: both arrows routed', len(res.routed) == 2 and not res.failed, res)
    kids = [dom.tag(e) + ('#' + e.get('id') if e.get('id') else '') for e in doc.root]
    check('dom: the labels layer comes after the arrows layer and the boxes',
          kids.index('g#labels') > kids.index('g#arrows') and kids.index('g#labels') > kids.index('g#n3'), kids)
    named = {lab.get('data-arrow') for lab in doc.labels()}
    check('dom: every label names its arrow', named == {p.get('id') for p in doc.arrows()}, named)
    text = doc.text()
    check('dom: a script stays in a CDATA section', '<![CDATA[\nif (1 < 2 && true) {}\n]]>' in text)
    again = dom.Doc.parse(text)
    check('dom: write then parse gives the same document', again.text() == text)
    import check_diag
    lines, fails, _ = check_diag.check(again)
    check('dom: the checker finds no FAIL on the small chart', fails == 0, [x for x in lines if x.startswith('FAIL')])
    before = dom.box_rect(doc.box(3))
    t = doc.copy()
    t.move_box(3, 40, 10)
    check('dom: a change on a copy leaves the document as it was', dom.box_rect(doc.box(3)) == before and
          dom.box_rect(t.box(3)) == (before[0] + 40, before[1] + 10, before[2], before[3]))


def test_number_order():
    """rules.review number-order: #2 follow-up #1 points back in time. One opener within SAME_WORK_MINUTES: a NOTE; two openers,
    a gap of hours, or a record without openedAt: an ASK that names the two items' own openers and times (not another arrow's)."""
    import rules
    base, _ = small_chart()
    model.route_arrows(base, [model.new_arrow(base, 2, 1, 'follow-up')])

    def run(rec1, rec2):
        doc = base.copy()
        for n, rec in ((1, rec1), (2, rec2), (3, {'opener': 'zed', 'openedAt': '2025-06-01T00:00:00Z', 'createdAt': '2025-06-01'})):
            svgmeta.set_box(doc, n, github=dict(rec, kind='ISSUE', state='open'))
        return [x for x in rules.review_lines(doc) if ' number-order: ' in x]

    one = run({'opener': 'gg', 'openedAt': '2026-11-28T01:09:00Z'}, {'opener': 'gg', 'openedAt': '2026-11-28T01:21:00Z'})
    check('number-order: one opener, 12 minutes apart: a NOTE, no question',
          len(one) == 1 and one[0].startswith('NOTE ') and 'gg opened both 12 minutes apart' in one[0], one)
    two = run({'opener': 'gg', 'openedAt': '2026-11-28T01:09:00Z'}, {'opener': 'hh', 'openedAt': '2026-11-28T01:21:00Z'})
    check('number-order: two openers: an ASK naming both, never the other arrow\'s box',
          len(two) == 1 and two[0].startswith('ASK ') and 'opened by gg and hh, 12 minutes apart' in two[0] and 'zed' not in two[0], two)
    far = run({'opener': 'gg', 'openedAt': '2026-11-28T01:09:00Z'}, {'opener': 'gg', 'openedAt': '2026-11-28T07:09:00Z'})
    check('number-order: one opener, 6 hours apart: an ASK', len(far) == 1 and far[0].startswith('ASK ') and '6 hours' in far[0], far)
    old = run({'opener': 'gg', 'createdAt': '2026-11-27'}, {'opener': 'gg', 'createdAt': '2026-11-28'})
    check('number-order: a record without openedAt: an ASK with the two days',
          len(old) == 1 and old[0].startswith('ASK ') and 'opened 2026-11-27 and 2026-11-28' in old[0], old)


def fake_github(items):
    """A refresh_meta.gql that answers from items {n: (typename, updatedAt)}; it records what it was asked."""
    import refresh_meta
    asked = []

    def node(n):
        tn, up = items[n]
        conn = {'pageInfo': {'hasNextPage': False}, 'nodes': []}
        d = {'__typename': tn, 'title': 't%d' % n, 'state': 'OPEN', 'createdAt': '2026-01-01T00:00:00Z', 'closedAt': None,
             'updatedAt': up, 'author': {'login': 'a'}, 'comments': {'totalCount': 0}, 'labels': conn, 'body': 'b%d' % n,
             'lastc': {'nodes': []}}
        if tn == 'Issue':
            d.update(assignees=conn, parent=None, subIssues=conn, blockedBy=conn, blocking=conn, closedByPullRequestsReferences=conn)
        else:
            d.update(isDraft=False, merged=False, mergedAt=None, reviews={'totalCount': 0}, mergeCommit=None, mergedBy=None,
                     closingIssuesReferences=conn, commits=conn)
        return d

    def gql(q, what='graphql', n=0, variables=None):
        asked.append(what)
        if what.startswith('updatedAt of'):
            nums = [int(x) for x in __import__('re').findall(r'u(\d+):issueOrPullRequest', q)]
            out = {'u%d' % k: ({'updatedAt': items[k][1]} if k in items else None) for k in nums}
            out['head'] = {'name': 'main', 'target': {'oid': 'f' * 40}}
            return {'repository': out}
        if what.startswith('search'):
            return {'search': {'issueCount': 0, 'pageInfo': {'hasNextPage': False}, 'nodes': []}}
        nums = [int(x) for x in __import__('re').findall(r'i(\d+):issueOrPullRequest', q)]
        return {'repository': {'i%d' % k: (node(k) if k in items else None) for k in nums}}
    refresh_meta.gql = gql
    return asked


def test_evidence():
    import evidence, refresh_meta
    doc, _ = small_chart()
    same, changed, old_form = '2026-02-01T00:00:00Z', '2026-02-02T00:00:00Z', '2026-02-03T00:00:00Z'
    svgmeta.set_box(doc, 1, github={'v': refresh_meta.RECORD_V, 'updatedAt': same, 'kind': 'ISSUE', 'state': 'open', 'title': 't1'})
    svgmeta.set_box(doc, 2, github={'v': refresh_meta.RECORD_V, 'updatedAt': '2026-01-15T00:00:00Z', 'kind': 'ISSUE', 'state': 'open'})
    svgmeta.set_box(doc, 3, github={'v': refresh_meta.RECORD_V - 1, 'updatedAt': old_form, 'kind': 'ISSUE', 'state': 'open'})
    meta = svgmeta.read(doc)
    meta['lastRun'] = '2026-02-01T00:00:00Z'
    svgmeta.write(doc, meta)
    keep = refresh_meta.gql
    try:
        asked = fake_github({1: ('Issue', same), 2: ('Issue', changed), 3: ('Issue', old_form)})
        ev = evidence.gather('o/r', doc, [9], '2026-02-04T00:00:00Z')
    finally:
        refresh_meta.gql = keep
    check('evidence: an unchanged box is not read again', '1' not in ev['texts'] and ev['records']['1']['updatedAt'] == same, ev['texts'])
    check('evidence: a changed box is read and touched', ev['touched'] == [2] and '2' in ev['texts'], ev['touched'])
    check('evidence: an old record form is read again but is not touched', ev['stale'] == [3] and '3' in ev['texts'], ev['stale'])
    check('evidence: a number GitHub does not have is missing', ev['missing'] == [9], ev['missing'])
    check('evidence: one stamp query, one search, one full read', [a.split(' ')[0] for a in asked] == ['updatedAt', 'search', 'records'], asked)


def test_judgments():
    import lineage
    cand = [{'id': 'candidate:7', 'kind': 'candidate', 'item': 7, 'line': 'x'}, {'id': 'candidate:8', 'kind': 'candidate', 'item': 8, 'line': 'y'}]
    rep = ['#5: shows ISSUE, the rule says UMBRELLA', 'label near (1,2): WARN: short']
    q = lineage.questions([(4, '#4: no link', [])], cand, rep, [(6, '#6: ASK: a root')], {}, set(), adds=[8])
    ids = [x['id'] for x in q]
    check('judgments: ids are stable, an --add item is no candidate, a layout line is no question',
          ids == ['add:4', 'candidate:7', 'frame:6', lineage.qid('refresh', rep[0])], ids)
    q = lineage.questions([(4, '#4: no link', [])], cand, rep, [(6, '#6: ASK')],
                          {'ack': ['candidate:7'], 'arrows': [{'from': 4, 'to': 1, 'kind': 'led to'}], 'frames': {'6': 'left work'}},
                          {lineage.qid('refresh', rep[0])}, adds=[8])
    check('judgments: an ack by id, an arrow, a frame answer and a kept ack settle exactly their questions', q == [], q)
    for bad in ({'boxes': {}}, {'ack': ['']}, {'ack': ['#3460']}, {'arrows': [{'from': 1, 'to': 2, 'kind': 'friend of'}]}):
        try:
            lineage.check_answers(bad)
            check('answers: %r stops the run' % bad, False)
        except SystemExit:
            check('answers: %r stops the run' % bad, True)


FLAT = """<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="900" height="600" viewBox="0 0 900 600">
<metadata id="diagram">{"format": 1, "repo": "o/r"}</metadata>
<rect x="0" y="0" width="900" height="600" fill="#ebe5d7"/>
<rect x="20" y="40" width="500" height="300" rx="18" fill="#ffffff" stroke-dasharray="2 6"/>
<rect x="30" y="200" width="10" height="10" fill="#000000"/>
<text class="ftl" x="36" y="64">a frame</text>
<path d="M300,100 L400,100" fill="none" marker-end="url(#h-led)" data-from="1" data-to="2" data-kind="led to"/>
<g id="n1">
<rect x="40" y="70" width="260" height="62" rx="10"/>
</g>
<g id="n2">
<rect x="400" y="70" width="100" height="62" rx="10"/>
</g>
<rect x="325.5" y="91" width="49.1" height="18.0" rx="4" fill="#fffdf7"/>
<text class="lbl" x="350" y="104">led to</text>
<!--legend-->
<rect x="600" y="40" width="250" height="100" rx="14" fill="#fbfaf6"/>
<path d="M620,80 L660,80" fill="none" marker-end="url(#h-led)"/>
<text class="lgb" x="670" y="84">led to</text>
<!--/legend-->
</svg>"""


def test_written_file():
    import tempfile as tf
    doc, _ = small_chart()
    js = 'var b = ["◀", "▶", "✕", "·"]; if (a[b[0]]>0 && 1<2) {}'
    doc.root.find(dom.T('script')).text = js
    path = os.path.join(tf.gettempdir(), 'test_lineage_written.svg')
    doc.write(path)
    again = dom.load(path)
    check('dom: a script with non-ASCII characters and "]]>" reads back the same from the written file',
          again.root.find(dom.T('script')).text == js)
    p = dom.E('path', {'d': 'M0,0 L10,0 A7 7 0 0 1 24,0 L50,0', 'marker-end': 'url(#x)'})
    dom.shift(p, 5, 3)
    check('dom: shift moves a path with its jump arcs', p.get('d') == 'M5,3 L15,3 A7 7 0 0 1 29,3 L55,3', p.get('d'))
    try:
        model.take_out(doc, [dom.E('path', {'d': 'M0,0 L1,0', 'data-from': '1', 'data-to': '2', 'data-kind': 'led to'})])
        check('model: take_out refuses an arrow of another document', False)
    except ValueError:
        check('model: take_out refuses an arrow of another document', True)


def test_migration():
    doc = dom.Doc.parse(FLAT)
    m = doc.migrated
    check('migration: frame with a gap before its title, one arrow, one named label, the legend sample stays in the legend',
          m == {'frames': 1, 'arrows': 1, 'labels': 1, 'boxes': 2, 'labels named': 1, 'loose': 0}
          and len(doc.legend_g.findall(dom.T('path'))) == 1 and dom.frame_name(doc.frames()[0]) == 'a frame', m)
    dup = draw.label('led to', 350, 100, None, None)                   # a second label on the same arrow, naming none
    dom.shift(dup, 0, 0)
    doc.add_label(dup)
    _, failed = model.relabel(doc)
    check('relabel: a second label of an arrow that has its own is removed', len(doc.labels()) == 1
          and any('second label' in why for *_, why in failed), failed)


def test_gql_errors():
    import refresh_meta, subprocess
    keep = subprocess.run

    class R:
        def __init__(self, body):
            self.stdout, self.stderr, self.returncode = json.dumps(body), '', 1
    try:
        subprocess.run = lambda *a, **k: R({'data': {'repository': {'i1': None}}, 'errors': [{'type': 'NOT_FOUND', 'path': ['repository', 'i1']}]})
        data = refresh_meta.gql('q', 'test')
        check('gql: NOT_FOUND beside data is a missing item', data == {'repository': {'i1': None}})
        subprocess.run = lambda *a, **k: R({'data': {'repository': {'i1': None}}, 'errors': [{'type': 'FORBIDDEN', 'message': 'no'}]})
        try:
            refresh_meta.gql('q', 'test')
            check('gql: another per-item error stops the run (never "missing")', False)
        except SystemExit:
            check('gql: another per-item error stops the run (never "missing")', True)
    finally:
        subprocess.run = keep


def test_one_pr_follow_up():
    import revise
    rec = lambda n, k, t: {'kind': k, 'state': 'open', 'title': t, 'createdAt': '2026-11-19', 'rel': {}}
    live = {20: rec(20, 'ISSUE', 'filed from a review'), 21: rec(21, 'ISSUE', 'names two pull requests'),
            22: rec(22, 'ISSUE', 'names an issue only')}
    texts = {20: ['#10 asked for it; #11 delivers the events and leaves this case open.'],
             21: ['After #11 and #12 this stays open.'], 22: ['See #10.']}
    kinds = {10: 'ISSUE', 11: 'PR', 12: 'PR'}
    spec, need, notes = revise.spec_for('o/r', live, [20, 21, 22], {10, 11, 12}, {}, texts, kinds)
    check('an issue naming one pull-request box is its follow-up', {'from': 11, 'to': 20, 'kind': 'follow-up'} in spec['arrows'],
          spec['arrows'])
    check('the follow-up arrow is reported', any('#11' in v and 'follow-up' in v for v in notes.values()), notes)
    check('two pull requests named: a question, naming both', any(x.startswith('#21') and '#11, #12' in x for x in need), need)
    check('only an issue named: a question', any(x.startswith('#22') and 'names #10' in x for x in need), need)
    spec, _, _ = revise.spec_for('o/r', live, [20], {10, 11, 12}, {'arrows': [{'from': 20, 'to': 10, 'kind': 'related'}]}, texts, kinds)
    check('an answer arrow adds to the follow-up, it does not replace it',
          {'from': 11, 'to': 20, 'kind': 'follow-up'} in spec['arrows'] and {'from': 20, 'to': 10, 'kind': 'related'} in spec['arrows'],
          spec['arrows'])
    live[9] = rec(9, 'ISSUE', 'older than the pull request it names')
    texts[9] = ['It also covers what #11 left.']
    spec, need, _ = revise.spec_for('o/r', live, [9], {10, 11, 12}, {}, texts, kinds)
    check('an issue older than the one pull request it names is not its follow-up', not spec['arrows'] and need, spec['arrows'])
    live[30] = rec(30, 'PR', 'added in the same run')
    live[31] = rec(31, 'ISSUE', 'names an old and a newly added pull request')
    texts[31] = ['See #30; #11 did the same.']
    spec, need, _ = revise.spec_for('o/r', live, [30, 31], {10, 11, 12}, {}, texts, {**kinds, 30: 'PR'})
    check('a pull request added in the same run counts: two named, no follow-up of the old one',
          {'from': 11, 'to': 31, 'kind': 'follow-up'} not in spec['arrows'] and any(x.startswith('#31') for x in need), spec['arrows'])


def test_merge_text():
    import svg_state
    from check_diag import width
    full = 'merge 1a2b3c4d5 (alice-maintainer, bo)'
    check('merge line: both authors when they fit', svg_state.merge_text('1a2b3c4d5', ['alice-maintainer', 'bo'], 400) == full)
    t = svg_state.merge_text('1a2b3c4d5', ['alice-maintainer', 'bo'], width('mono', full) - 1)
    check('merge line: no et al. that is wider than both authors', t == 'merge 1a2b3c4d5', t)
    two = 'merge 9f8e7d6c5 (dana-devops, alice-maintainer)'
    t = svg_state.merge_text('9f8e7d6c5', ['dana-devops', 'alice-maintainer'], width('mono', two) - 1)
    check('merge line: the first et al. when both do not fit', t == 'merge 9f8e7d6c5 (dana-devops et al.)', t)
    t = svg_state.merge_text('9f8e7d6c5', ['dana-devops', 'a', 'b'], width('mono', 'merge 9f8e7d6c5') + 1)
    check('merge line: the hash alone when no author fits', t == 'merge 9f8e7d6c5', t)


def test_move_with_grow():
    import move
    doc, _ = small_chart()
    try:
        move.move(doc, {2: (300, 520)}, [('left work', 'right', 40)])       # still inside its frame: fit_frames follows it
        f = next(f for f in doc.frames() if dom.frame_name(f) == 'left work')
        check('move.py: a moved box and --grow right of its own frame in one call', dom.frame_rect(f)[2] == 740, dom.frame_rect(f))
    except Exception as e:
        check('move.py: a moved box and --grow right of its own frame in one call', False, repr(e))


def test_fit_only():
    import collapse, fit_heights
    doc, _ = small_chart()
    collapse.process(doc, {1: 'one', 3: 'three'})
    for n in (1, 3):
        collapse.set_height(doc, n, 200)
    fit_heights.fit(doc, only={1})
    h1, h3 = dom.box_rect(doc.box(1))[3], dom.box_rect(doc.box(3))[3]
    check('fit_heights --only: the named box shrinks, the other keeps its height', h1 < 200 and h3 == 200, (h1, h3))


def test_push_hidden_change():
    import push
    doc, _ = small_chart()
    key = (1, 2, 'led to')
    cands = lambda: [push._apply(doc, [(2, 'bottom', 10)])]

    def far(t, _p):                                        # settle() grew a frame: a box the push did not name moved 500px
        t.move_box(3, 0, 500)
        return t
    check('push: a push whose re-routing moves the layout more than it declared is not kept',
          push._best(doc, key, cands(), far) is None)
    p = push._best(doc, key, cands(), lambda t, _p: t)
    check('push: the same push with no undeclared change is kept, hidden 0', p is not None and push.HIDDEN.get(id(p), 0) < 1, p and push.HIDDEN.get(id(p)))


def test_legend_reach():
    import frames
    doc, _ = small_chart()                                 # frames at y 200-700, right edges 740 and 1320
    reach = lambda leg: frames.legend_reach(doc, leg, 60)
    check('legend: boxes and frames far below its rows do not push it', reach((1000, 0, 100, 100)) is None)
    check('legend: a frame in its rows does', reach((1000, 200, 100, 100)) == 1320, reach((1000, 200, 100, 100)))


def test_collect():
    """evidence.collect on a fake GitHub: the seeds' links added, the #N of the seeds' and changed boxes' texts asked, two reads."""
    import evidence
    issue = lambda **r: {'kind': 'ISSUE', 'rel': {'parent': None, 'children': [], 'blockedBy': [], 'blocking': [], 'closedBy': [], **r}}
    gh = {10: (issue(parent=20, closedBy=[11]), ['Seed. Found while reading #30 and #1; see https://github.com/o/r/issues/31.']),
          20: (issue(children=[10, 21]), ['Umbrella; see #50.']),
          21: (issue(), ['A sibling.']),
          11: ({'kind': 'PR', 'rel': {'closes': [10, 12]}}, ['Closes #10 and #12.']),
          12: (issue(), ['Two links away.']),
          30: (issue(), ['Named only.']), 31: (issue(), ['Named by URL.']), 40: (issue(), ['Acked.']), 50: (issue(), ['Two away.'])}
    reads = []
    real = evidence.read_full
    def fake(_o, _n, nums):
        reads.append(sorted(nums))
        return {m: gh.get(m, ({'missing': True}, [])) for m in nums}
    evidence.read_full = fake
    try:
        records, texts = {1: issue(blocking=[12])}, {1: ['Box text, now naming #40 and #30.']}
        hard, named, over = evidence.collect('o', 'r', [10], [1], records, texts, scan=[1], skip={40})
        check('collect: the other end of each GitHub link of a seed is added', sorted(hard) == [11, 20], hard)
        check('collect: nothing two links away (no third read)', not {12, 21, 50} & (set(hard) | set(named)), (hard, named))
        check('collect: a #N or URL in a seed or changed box is asked, with who names it',
              named.get(30) == [10, 1] and named.get(31) == [10], named)
        check('collect: a skipped (acked) item is not asked again', 40 not in named, named)
        check('collect: two reads, the second has every new item', reads == [[10], [11, 20, 30, 31]], reads)
        hard, named, over = evidence.collect('o', 'r', [10], [1], {}, {}, cap=1)
        check('collect: past the cap a hard link is a candidate', len(hard) == 1 and len(over) == 1, (hard, over))
    finally:
        evidence.read_full = real


if __name__ == '__main__':
    test_collect()
    test_dom()
    test_number_order()
    test_evidence()
    test_judgments()
    test_written_file()
    test_migration()
    test_gql_errors()
    test_one_pr_follow_up()
    test_merge_text()
    test_move_with_grow()
    test_fit_only()
    test_push_hidden_change()
    test_legend_reach()
    print('test_lineage: %s' % ('OK' if not BAD else 'FAILED: ' + '; '.join(BAD)))
    sys.exit(1 if BAD else 0)
