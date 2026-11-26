#!/usr/bin/env python3
"""The spec of the items a revision adds (spec_for), for lineage.py: what GitHub and the items' texts say, never a placement.

The revision itself is lineage.py (one process, one parse, one write): this module keeps only the spec. An item with no link to a box
(on GitHub or in its text, by the phrase rules of rules.py) is not added: it is a judgment (an arrow in the answers, or skip it).
"""
import os, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

PR_STATE = {'draft': 'draft', 'open': 'waiting', 'merged': 'merged', 'closed': 'prclosed'}


def spec_for(repo, live, adds, boxes, answers, texts=None, kinds=None):
    """The add_nodes.py spec for the items in adds (records in live), the decisions for the ones nothing links to a box, and a note
    for each arrow taken from a text. A link is GitHub's own (relate.native) or a phrase of the item's text (texts {n: [body,
    comment, ...]}; relate.from_text with the phrase rules of rules.py, "Follow-up to #N", "Blocked by #N", ...); a weak word
    (relate.WEAK: related, references, mentioned) is a passing mention and is not a link. kinds {n: 'ISSUE'|'PR'} of the boxes."""
    import relate, rules
    rank = {k: i for i, k in enumerate(rules.RANK)}
    ends = set(boxes) | set(adds)
    extra = answers.get('arrows', [])
    kinds = dict(kinds or {})
    kinds.update({n: (live.get(n) or {}).get('kind') for n in adds})
    out_boxes, arrows, need, notes, seen = [], [], [], {}, set()
    for n in adds:
        rec = live.get(n) or {}
        if rec.get('missing'):
            need.append('#%d: not found on GitHub: skip it' % n)
            continue
        rels = [r for r in relate.native(n, rec) if (r[1] if r[0] == n else r[0]) in ends and r[0] != r[1]]
        if (texts or {}).get(n):
            for k, f, t, rule, a, s in relate.from_text({n: texts[n]}, [n], ends, kinds, repo):
                if k not in relate.WEAK:
                    rels.append((f, t, k))
                    notes.setdefault((f, t, k), 'the text of #%d says: %s' % (a, s[:100]))
        if not rels and rec.get('kind') == 'ISSUE':   # before the answers: an answer adds an arrow, it does not replace this one
            pr = one_pr_named(n, texts, ends, kinds, repo)   # ends: a pull request added in this run counts as a box too
            if pr and pr < n:                         # an issue filed after (GitHub numbers in order) from a pull request's review
                rels.append((pr, n, 'follow-up'))
                notes[(pr, n, 'follow-up')] = ('#%d names one pull-request box, #%d, and no phrase rule links them: '
                                               'drawn as its follow-up' % (n, pr))
        rels = sorted(rels, key=lambda r: rank.get(r[2], 99))
        rels += [(a['from'], a['to'], a['kind']) for a in extra if n in (a['from'], a['to'])]
        if not rels:
            named = sorted({b for body in (texts or {}).get(n, []) for b in _refs(body, repo) if b in boxes and b != n})
            need.append('#%d (%s, %s): %s. Give it an arrow in --answers ("arrows"), or "skip" it'
                        % (n, rec.get('kind'), rec.get('title', '')[:80],
                           ('names %s, but no rule draws an arrow' % ', '.join('#%d' % b for b in named)) if named
                           else 'no link to a box, on GitHub or in its text'))
            continue
        pr = rec['kind'] == 'PR'
        st = rec['state']
        if pr:
            state = PR_STATE.get(st, st)
        else:
            v = rules.close_verdict(rec, None, None)[0] if st == 'closed' else None
            state = 'handclosed' if v == 'hand' else st
        end = ('merged ' + rec['mergedAt']) if st == 'merged' else ('closed ' + rec['closedAt']) if st == 'closed' else 'still open'
        b = {'num': n, 'state': state, 'title': rec['title'], 'meta': 'opened %s · %s' % (rec['createdAt'], end), 'new': True}
        if pr:
            b['author'] = rec.get('opener', '?')
            if st == 'merged' and rec.get('mergeSha'):
                from svg_state import authors_text
                b['mono'] = 'merge %s (%s)' % (rec['mergeSha'], authors_text(rec.get('authors') or [rec.get('opener', '?')]))
        else:
            b['assignees'] = rec.get('assignees', [])
            if (rec.get('rel') or {}).get('children'):
                b['umbrella'] = True
        out_boxes.append(b)
        for a, c, k in rels:
            if frozenset((a, c)) not in seen:
                seen.add(frozenset((a, c)))
                arrows.append({'from': a, 'to': c, 'kind': k})
    for a in extra:                                   # arrows between boxes already drawn
        if a['from'] not in adds and a['to'] not in adds and frozenset((a['from'], a['to'])) not in seen:
            arrows.append({'from': a['from'], 'to': a['to'], 'kind': a['kind']})
    return {'repo': repo, 'boxes': out_boxes, 'arrows': arrows}, need, notes


def _refs(body, repo):
    import mentions
    owner, name = repo.split('/')
    return {b for s in mentions.sentences(body or '') for b in mentions.refs(s, owner, name)}


def one_pr_named(n, texts, boxes, kinds, repo):
    """The one pull-request box that the text of issue n names (body and last comments), when it names exactly one; else None. An issue
    with no phrase link that names one pull request was filed from that pull request's work or review: a follow-up of it, when the
    issue is the newer one (spec_for checks the numbers; an older issue that names a later pull request is a question)."""
    prs = {b for body in (texts or {}).get(n, []) for b in _refs(body, repo)
           if b in boxes and b != n and (kinds or {}).get(b) == 'PR'}
    return prs.pop() if len(prs) == 1 else None


if __name__ == '__main__':
    sys.exit('revise.py is now lineage.py: lineage.py OLD.svg NEW.svg [--add N,N] [--answers FILE]')
