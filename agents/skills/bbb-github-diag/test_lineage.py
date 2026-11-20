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


if __name__ == '__main__':
    test_dom()
    test_evidence()
    test_judgments()
    print('test_lineage: %s' % ('OK' if not BAD else 'FAILED: ' + '; '.join(BAD)))
    sys.exit(1 if BAD else 0)
