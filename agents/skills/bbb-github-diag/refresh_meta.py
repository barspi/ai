#!/usr/bin/env python3
"""Refresh the metadata of every box in a lineage diagram with ONE GitHub GraphQL call.

usage: refresh_meta.py OWNER/REPO diagram.svg [--apply] [--discover] [--since ISO8601] [--snapshot-out FILE] [--tsv-dir DIR]

- Box numbers come from the `<g id="nNNN">` groups of the SVG.
- The SVG is the only file: each box keeps what GitHub said at the last refresh in its data-github attribute (updatedAt, state,
  title, assignees, opener, comment/review counts, merge commit and commit authors, dates, native relations; svgmeta.py), and the
  metadata block keeps lastRun and the "ignored" list. `updatedAt` changes on ANY edit, comment, label, assignee or state change, so a
  box whose updatedAt is unchanged needs no reading at all.
- Prints only what changed since the last refresh, plus every box whose pill in the SVG disagrees with the live state. Read the full
  text of a box only when it is listed as changed. Then it writes the new records into the SVG: every run edits the file, even without
  --apply (attributes only; nothing visible changes without --apply).
- --snapshot-out also writes the records to a JSON file: a working file for a first picture (graph_from_snapshot.py, mentions.py),
  never kept next to a diagram.
- With --tsv-dir it also writes assignees.tsv (issue<TAB>login,login) and prauthors.tsv (pr<TAB>opener),
  which a build script can read, so nobody types them by hand.
- With --discover it also lists the issues and pull requests created or changed since the last run (or --since)
  that are NOT boxes yet, one line each: kind, state, title, which boxes they name (`#N` in title or body),
  which boxes' texts name them, and the area tags (the `word:` prefixes of titles) they share with boxes.
  Items in the metadata block's "ignored" list (decided "not drawn", svgmeta.py ignore) are counted, not listed.
  Judge the relation from that line; open the item only when the line is not enough.
- A pull request that is open and a draft has the state `draft`; an open one that is ready is `open` (pill `waiting`).
- Needs the `gh` CLI, logged in. Run it outside any sandbox that blocks TLS to api.github.com.
"""
import json, os, re, subprocess, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')   # keep the compiled svg_state.py out of the skill folder
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import box_header, svgmeta

PAGE = 'pageInfo{hasNextPage endCursor}'
FIELDS = """
  __typename
  ... on Issue { title state stateReason createdAt closedAt updatedAt author{login} comments{totalCount}
                 assignees(first:100){%(p)s nodes{login}} labels(first:100){%(p)s nodes{name}}
                 parent{number} subIssues(first:100){%(p)s nodes{number}} blockedBy(first:100){%(p)s nodes{number}}
                 blocking(first:100){%(p)s nodes{number}} closedByPullRequestsReferences(first:100){%(p)s nodes{number}}
                 timelineItems(itemTypes:[CLOSED_EVENT], last:1){nodes{... on ClosedEvent{closer{__typename
                   ... on PullRequest{number merged} ... on Commit{abbreviatedOid}}}}}
                 dup:timelineItems(itemTypes:[MARKED_AS_DUPLICATE_EVENT], last:1){nodes{... on MarkedAsDuplicateEvent{
                   canonical{... on Issue{number} ... on PullRequest{number}}}}} }
  ... on PullRequest { title state isDraft merged mergedAt createdAt closedAt updatedAt author{login} comments{totalCount}
                 labels(first:100){%(p)s nodes{name}}
                 reviews{totalCount} mergeCommit{oid} mergedBy{login} closingIssuesReferences(first:100){%(p)s nodes{number}}
                 commits(first:100){%(p)s nodes{commit{authors(first:5){nodes{name user{login}}}}}} }
""" % {'p': PAGE}
# the connections of FIELDS that can hold more than one page, by type: what one node of each asks for (complete() reads the rest)
PAGED = {'Issue': {'assignees': 'login', 'labels': 'name', 'subIssues': 'number', 'blockedBy': 'number', 'blocking': 'number',
                   'closedByPullRequestsReferences': 'number'},
         'PullRequest': {'labels': 'name', 'closingIssuesReferences': 'number', 'commits': 'commit{authors(first:5){nodes{name user{login}}}}'}}
RECORD_V = 3               # the form of a record (record_of); a box that keeps an older one is read again (evidence.py)


def complete(owner, name, n, d):
    """The node d of item n with every connection that GitHub cut at a page (pageInfo.hasNextPage) read to its end, page by page.
    Edits d in place; returns it."""
    if not d:
        return d
    for conn, sub in PAGED.get(d.get('__typename'), {}).items():
        page = (d.get(conn) or {}).get('pageInfo') or {}
        while page.get('hasNextPage'):
            q = ('query($o:String!,$n:String!,$c:String!){repository(owner:$o,name:$n){x:issueOrPullRequest(number:%d){... on %s{'
                 '%s(first:100, after:$c){%s nodes{%s}}}}}}' % (n, d['__typename'], conn, PAGE, sub))
            more = ((gql(q, 'next page of %s of #%d' % (conn, n), 1, {'o': owner, 'n': name, 'c': page['endCursor']})
                     ['repository'].get('x') or {}).get(conn)) or {}
            d[conn]['nodes'] += more.get('nodes') or []
            page = more.get('pageInfo') or {}
    return d


def discover(repo, doc, live, since, meta):
    """Print items created, closed or merged since `since` that are not boxes, only when they link to a box."""
    r = subprocess.run(['gh', 'api', 'repos/%s/issues?state=all&since=%s&per_page=100&sort=updated&direction=desc' % (repo, since),
                        '--paginate', '--jq', '.[]|{number,title,body,state,pr:(.pull_request!=null),merged:(.pull_request.merged_at//""),created:.created_at,closed:(.closed_at//""),user:.user.login}'],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit('gh failed: ' + r.stderr.strip())
    items = [json.loads(l) for l in r.stdout.splitlines() if l.strip()]
    for ln in discover_lines(doc, live, since, meta, items):
        print(ln)


def discover_lines(doc, live, since, meta, items):
    """discover()'s report from items already read ({number, title, body, state, pr, merged, created, closed, user}): one line per
    item created, closed or merged since `since` that is not a box and names a box or is named by one (in the text the box shows);
    then the same-area groups and the counts. lineage.py gets the items from its one GraphQL search."""
    import dom
    out = []
    emit = out.append
    boxset = {n for n in live}
    box_text = {n: dom.visible(b) for n, b in doc.boxes().items()}
    area = {}
    for n, v in live.items():
        for x in (re.match(r'\s*([^:]{2,40}):', v.get('title', '')) or [None, ''])[1].split(','):
            if x.strip():
                area.setdefault(x.strip(), set()).add(n)
    ignored = svgmeta.ignored_nums(meta)
    emit('--- created, closed or merged since %s, not boxes ---' % since)
    n_old = n_ign = n_none = 0
    same_area = {}
    for it in items:
        n = it['number']
        if n in boxset:
            continue
        if not (it['created'] >= since or (it['closed'] and it['closed'] >= since) or (it['merged'] and it['merged'] >= since)):
            n_old += 1          # only commented on or edited: not new, not closed, not merged
            continue
        if n in ignored:
            n_ign += 1
            continue
        txt = (it['title'] or '') + ' ' + (it['body'] or '')
        names = sorted({int(x) for x in re.findall(r'#(\d+)', txt)} & boxset)
        named_by = sorted(b for b, t in box_text.items() if re.search(r'#%d\b' % n, t))
        tags = [x.strip() for x in ((re.match(r'\s*([^:]{2,40}):', it['title'] or '') or [None, ''])[1]).split(',')]
        shared = [t for t in tags if t in area]
        st = 'merged' if it['merged'] else it['state']
        if names or named_by:
            emit('#%d %s %s by %s: %s | names boxes %s | named by boxes %s' % (
                n, 'PR' if it['pr'] else 'ISSUE', st, it['user'], (it['title'] or '')[:90], names or '-', named_by or '-'))
        elif shared:
            for t in shared:
                same_area.setdefault(t, []).append(n)
        else:
            n_none += 1
    for t, ns in sorted(same_area.items()):
        emit('same area only (%s, no link): %s' % (t, ' '.join('#%d' % x for x in sorted(ns))))
    emit('%d unrelated, %d only commented/edited, %d ignored (decided not drawn).' % (n_none, n_old, n_ign))
    return out

def fetch_texts(owner, name, nums):
    """ONE GraphQL call: the text of each item in nums, {n: [body, last 5 comments ...]} ({} when nums is empty)."""
    if not nums:
        return {}
    q = 'query($o:String!,$n:String!){repository(owner:$o,name:$n){%s}}' % ' '.join(
        'i%d:issueOrPullRequest(number:%d){... on Issue{body comments(last:5){nodes{body}}} ... on PullRequest{body comments(last:5){nodes{body}}}}' % (n, n) for n in nums)
    d = gql(q, 'texts', len(nums), {'o': owner, 'n': name})['repository']
    return {n: [(d.get('i%d' % n) or {}).get('body') or ''] + [c.get('body') or '' for c in ((d.get('i%d' % n) or {}).get('comments') or {}).get('nodes', [])]
            for n in nums}


def local_day(ts):
    """YYYY-MM-DD of a GitHub timestamp (UTC, `...Z`) in the reader's time zone: this machine's, or the TZ environment variable.
    Cutting the UTC string gives the next day for anything done in the evening west of Greenwich."""
    if not ts:
        return ''
    import datetime
    return datetime.datetime.fromisoformat(ts.replace('Z', '+00:00')).astimezone().date().isoformat()


GH_CALLS = []              # (what, seconds, items) of every GitHub call this process made: lineage.py reports them
GH_ERRORS = []             # (what, error type, path) of the per-item errors GitHub returned beside its data (NOT_FOUND ...)
GH_TIMEOUT = 120           # s: one GitHub call that takes longer is stopped (a hung call once held a run for 44 min)
GH_RETRIES = 3             # a call that failed for a reason that passes (timeout, HTTP 5xx, rate limit) is tried this many more times
GH_BACKOFF = 2.0           # s before the first retry; doubled each time
PASSING = re.compile(r'timed? ?out|no answer|HTTP 5\d\d|\b50[234]\b|rate limit|abuse|something went wrong|connection reset|EOF', re.I)


def gql(q, what='graphql', items=0, variables=None):
    """One GitHub GraphQL call through gh: the `data` of the answer. variables {name: string} go as GraphQL variables (-f), never
    into the query text. An answer with data and per-item errors (a number that does not exist: NOT_FOUND) is used: those items
    are null in the data, and the errors go to GH_ERRORS; gh exits 1 for it, which is not a failure. A call with no data is
    retried only when the reason passes (PASSING: timeout, HTTP 5xx, rate limit), GH_RETRIES times with a growing pause; any other
    failure stops the process with gh's message. Each call is timed into GH_CALLS."""
    import time
    err, pause = '', GH_BACKOFF
    args = ['gh', 'api', 'graphql', '-f', 'query=' + q]
    for k, v in (variables or {}).items():
        args += ['-f', '%s=%s' % (k, v)]
    for attempt in range(GH_RETRIES + 1):
        t = time.perf_counter()
        body = None
        try:
            out = subprocess.run(args, capture_output=True, text=True, timeout=GH_TIMEOUT)
            err = out.stderr.strip()
            try:
                body = json.loads(out.stdout) if out.stdout.strip() else None
            except ValueError:
                body = None
        except subprocess.TimeoutExpired:
            err = 'no answer in %ds' % GH_TIMEOUT
        GH_CALLS.append((what + ('' if not attempt else ' (try %d)' % (attempt + 1)), time.perf_counter() - t, items))
        other = [e for e in (body or {}).get('errors') or [] if e.get('type') != 'NOT_FOUND']
        if body and body.get('data') is not None and not other:
            for e in body.get('errors') or []:             # NOT_FOUND only: a number GitHub does not have is "missing"
                GH_ERRORS.append((what, e.get('type', '?'), '/'.join(str(x) for x in e.get('path') or [])))
            return body['data']
        if other:                                          # any other error (forbidden, rate limit, timeout of a part): never "missing"
            err = '; '.join('%s %s' % (e.get('type', '?'), e.get('message', '?')) for e in other)
        elif body and body.get('errors'):
            err = '; '.join(e.get('message', '?') for e in body['errors'])
        if attempt < GH_RETRIES and PASSING.search(err):
            time.sleep(pause)
            pause *= 2
            continue
        break
    sys.exit('gh failed (%s): %s' % (what, err))


def record_of(d):
    """The record a box keeps in data-github, from one issueOrPullRequest node with FIELDS; {'missing': True} for none."""
    if not d:
        return {'missing': True}
    pr = d['__typename'] == 'PullRequest'
    authors = []
    if pr:
        for c in d['commits']['nodes']:
            for a in c['commit']['authors']['nodes']:
                who = (a['user'] or {}).get('login') or a.get('name')      # no GitHub login: the git author's name
                if who and who not in authors:
                    authors.append(who)
    nums_of = lambda key: sorted(x['number'] for x in d[key]['nodes']) if d.get(key) else []
    rel = {'closes': nums_of('closingIssuesReferences')} if pr else {
        'parent': (d['parent'] or {}).get('number'), 'children': nums_of('subIssues'), 'blockedBy': nums_of('blockedBy'),
        'blocking': nums_of('blocking'), 'closedBy': nums_of('closedByPullRequestsReferences')}
    rec = {
        'v': RECORD_V,
        'rel': rel,
        'kind': 'PR' if pr else 'ISSUE', 'title': d['title'], 'updatedAt': d['updatedAt'],
        'state': 'merged' if pr and d['merged'] else 'draft' if pr and d['state'] == 'OPEN' and d['isDraft'] else d['state'].lower(),
        'opener': (d['author'] or {}).get('login', '?'),
        'assignees': [] if pr else [a['login'] for a in d['assignees']['nodes']],
        'labels': [x['name'] for x in (d.get('labels') or {}).get('nodes', [])],      # searchable in the find box (find-box.js)
        'comments': d['comments']['totalCount'], 'reviews': d['reviews']['totalCount'] if pr else 0,
        'mergeSha': d['mergeCommit']['oid'][:9] if pr and d.get('mergeCommit') else '',
        'mergedBy': (d.get('mergedBy') or {}).get('login', '') if pr else '',
        'authors': authors,
        'createdAt': local_day(d.get('createdAt')),
        'closedAt': local_day(d.get('closedAt')), 'mergedAt': local_day(d.get('mergedAt')) if pr else '',
        'stateAt': (d.get('mergedAt') if pr and d['merged'] else d.get('closedAt') if d['state'] == 'CLOSED' else None) or '',
    }                                              # stateAt: when it was closed or merged, to the second (UTC): the `new` pill rule
    if not pr and d['state'] == 'CLOSED':          # why it was closed: GitHub's reason and what closed it (rules.close_verdict)
        ev = ((d.get('timelineItems') or {}).get('nodes') or [{}])[-1] or {}
        c = ev.get('closer') or {}
        rec['stateReason'] = d.get('stateReason') or ''
        rec['closer'] = ({'pr': c['number'], 'merged': c['merged']} if c.get('__typename') == 'PullRequest' else
                             {'commit': c['abbreviatedOid']} if c.get('__typename') == 'Commit' else {})
        canon = ((((d.get('dup') or {}).get('nodes') or [{}])[-1] or {}).get('canonical') or {}).get('number')
        if canon:                                  # GitHub's own "marked as duplicate of #N"
            rec['duplicateOf'] = canon
    return rec


def head_of(data, run_start):
    """{sha, branch, read} of the default branch's head from a query's `head:defaultBranchRef{name target{oid}}`, or None."""
    hb = data.get('head') or {}
    return {'sha': hb['target']['oid'], 'branch': hb['name'], 'read': run_start} if hb.get('target') else None


def fetch_records(owner, name, nums, run_start=None):
    """ONE GraphQL call: the record of each item in nums (what a box keeps in data-github) and the default branch head.
    Returns (live {n: record, or {'missing': True}}, head {sha, branch, read} or None)."""
    q = 'query($o:String!,$n:String!){repository(owner:$o,name:$n){head:defaultBranchRef{name target{oid}} %s}}' % (
        ' '.join('i%d:issueOrPullRequest(number:%d){%s}' % (n, n, FIELDS) for n in nums))
    data = gql(q, 'records', len(nums), {'o': owner, 'n': name})['repository']
    return {n: record_of(complete(owner, name, n, data.get('i%d' % n))) for n in nums}, head_of(data, run_start)


def enrich(live, texts, decided, nums):
    """What the texts settle in the records: why a closed issue was closed (rules.close_verdict), what replaced a closed PR, a
    duplicate named in the text. Edits live in place."""
    import rules
    for n in nums:
        v, why = rules.close_verdict(live[n], texts.get(n), decided.get(n))
        if v:
            live[n]['closeVerdict'] = [v, why]
        if n in texts and rules.replaced_by(texts[n]):
            live[n]['replacedBy'] = rules.replaced_by(texts[n])
        if n in texts and not live[n].get('duplicateOf') and rules.duplicate_of(texts[n]):
            live[n]['duplicateOf'] = rules.duplicate_of(texts[n])


def apply_live(doc, live, texts, touched, old0, head, repo):
    """refresh_meta.py --apply on a diagram in memory: pills, colours, notes, the header (svg_state.apply, draw.set_header), arrows
    GitHub no longer has taken out and the relations a box GitHub changed (touched) now has drawn (relate.py; add_nodes.add in this
    process), labels placed again on arrows a taller box made shorter. old0 {n: record at the last refresh}. Changes doc; returns
    (log, lines that need a human)."""
    import add_nodes, contextlib, io
    import svg_state
    before = doc.box_rects()
    log, rep = svg_state.apply(doc, live, repo)
    import draw             # the header says which commit of which branch the facts were read against; no lines on arrow direction
    log += draw.set_header(doc, repo, (head or {}).get('sha'), (head or {}).get('branch'))
    # a box whose updatedAt changed may have new relations on GitHub: the ones with a box at the other end are drawn (relate.py)
    import relate
    tt = {n: texts[n] for n in touched if n in texts}
    out = relate.dropped(doc, old0, live, touched, tt, repo)           # a link GitHub no longer has ("unblocked"): its arrow goes
    if out:
        import hops
        for p in doc.arrows():
            if svgmeta.arrow_of(p) in out:
                doc.remove_arrow(p)
        hops.add_hops(doc)
        log += ['arrow taken out: #%d %s #%d (GitHub no longer has that link, and the text does not say it)' % (a, k, b) for a, b, k in out]
    want, rrep = relate.missing(doc, live, touched, tt, repo)
    from_text = {ln for ln in rrep if ln.startswith('drawn from the text: ')}
    rep += [ln for ln in rrep if ln not in from_text]            # the rest needs a human (another word drawn, nopath, a mention)
    if want:                                       # drawn in this process: add_nodes.add on the document in memory
        buf = io.StringIO()
        trial = doc.copy()
        try:
            with contextlib.redirect_stdout(buf):
                add_nodes.add(trial, {'repo': repo, 'boxes': [], 'arrows': [{'from': a, 'to': b, 'kind': k} for a, b, k in want]})
        except SystemExit as e:
            rep.append('new relations not drawn (add_nodes.add stopped): %s' % e)
        else:
            doc.take(trial)
            said = {re.match(r'drawn from the text: #(\d+) (.+?) #(\d+) \((.*)\)$', ln).groups(): ln for ln in from_text}
            said = {(int(f), int(t), k): why for (f, k, t, why) in said}
            log += ['arrow drawn: #%d %s #%d (%s)' % (a, k, b, said.get((a, b, k), 'a new link on GitHub')) for a, b, k in want]
            rep += [ln[len('PROBLEM '):] for ln in buf.getvalue().splitlines() if ln.startswith('PROBLEM')]
    grown = {n for n, r in doc.box_rects().items() if n in before and r[3] > before[n][3] + .5}
    if grown:                       # a box grew: the arrows at its bottom got shorter; their labels are placed again, and where one
        import model                # has no room the boxes are pushed apart for it (model.finish: push.make_room for these arrows)
        moved, _ = model.relabel(doc, hop_pad=20)
        pairs = [k[:2] for k in (svgmeta.arrow_of(p) for p in doc.arrows()) if k and set(k[:2]) & grown]
        none = model.finish(doc, pairs)
        _, bad = model.relabel(doc, hop_pad=20)               # what still has no good place, after the pushes
        if moved:
            log.append('labels placed again on arrows a taller box made shorter: %d' % moved)
        rep += ['label near (%d,%d): %s' % b for b in bad]
        rep += [model.no_label(x) for x in none]
    return log, rep


def main():
    import argparse, dom
    ap = argparse.ArgumentParser()
    ap.add_argument('repo'); ap.add_argument('svg'); ap.add_argument('old_snapshot', nargs='?', help=argparse.SUPPRESS)
    ap.add_argument('--snapshot-out', help='also write the records to this JSON file (a working file for a first picture)')
    ap.add_argument('--tsv-dir'); ap.add_argument('--discover', action='store_true'); ap.add_argument('--since')
    ap.add_argument('--umbrellas', action='store_true', help='for an umbrella by title without sub-issues, list the issues its body names')
    ap.add_argument('--relations', action='store_true', help='print every GitHub-native relation between two boxes')
    ap.add_argument('--apply', action='store_true', help='edit the SVG in place: pills, colours, date line, merge line, assignee label, "Closed by PR" note (svg_state.py). Run check_diag.py after it')
    opts = ap.parse_args()
    if opts.old_snapshot:
        sys.exit('refresh_meta.py no longer takes a snapshot file: the SVG keeps the records (svgmeta.py). For an old diagram, run '
                 '"svgmeta.py migrate OLD.svg NEW.svg --snapshot %s" once; for a first picture use --snapshot-out FILE.' % opts.old_snapshot)
    repo, svg, tsv_dir = opts.repo, opts.svg, opts.tsv_dir
    import datetime
    run_start = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    owner, name = repo.split('/')
    doc = dom.load(svg)
    nums = sorted(doc.boxes())
    pills, kinds = _pills_kinds(doc)

    live, head = fetch_records(owner, name, nums, run_start)

    # why each closed issue was closed (rules.close_verdict): the user's recorded answer, GitHub's reason and closer, then the last
    # comments, read in ONE extra call and only for the issues the record alone does not settle
    import rules
    decided = {x['num']: x for x in ((svgmeta.read(doc) or {}).get('closed') or [])}
    unsettled = [n for n in nums if n not in decided and rules.needs_text(live[n])]
    unsettled += [n for n in nums if live[n].get('kind') == 'PR' and live[n].get('state') == 'closed']    # what replaced a closed PR
    # the boxes GitHub changed since the last refresh (updatedAt): their text is read in the same call, for new relations (relate.py)
    old0 = {n: r['github'] for n, r in svgmeta.boxes(doc).items() if r.get('github')}
    touched = [n for n in nums if not live[n].get('missing') and (old0.get(n) or {}).get('updatedAt') != live[n].get('updatedAt')]
    unsettled += [n for n in touched if n not in unsettled]
    texts = fetch_texts(owner, name, unsettled)
    enrich(live, texts, decided, nums)

    if opts.apply:          # edits of the boxes' elements (see svg_state.py); no layout work, no rebuild
        log, rep = apply_live(doc, live, texts, touched, old0, head, repo)
        print('--- applied to %s (%d edits) ---' % (svg, len(log)))
        for ln in log:
            print('  ' + ln)
        for ln in rep:
            print('  NEEDS A HUMAN: ' + ln)
        pills, kinds = _pills_kinds(doc)

    kept = svgmeta.boxes(doc)
    old = {n: kept[n]['github'] for n in nums if kept.get(n, {}).get('github')}
    changed = 0
    for n in nums:
        o, l = old.get(n), live[n]
        if o is None:
            print('#%d  NO RECORD YET (%s, %s): stored now' % (n, l.get('kind'), l.get('state'))) if old else None
            continue
        if o.get('updatedAt') == l.get('updatedAt'):
            continue
        diffs = ['%s: %r -> %r' % (k, o.get(k), l.get(k)) for k in
                 ('state', 'title', 'assignees', 'comments', 'reviews', 'mergeSha', 'opener', 'rel') if o.get(k) != l.get(k)]
        print('#%d  updated %s  %s' % (n, l['updatedAt'], '; '.join(diffs) or 'body or label edit (read it)'))
        if l['state'] == 'merged' and o.get('state') != 'merged':
            print('     merge %s (%s)  merged by %s' % (l['mergeSha'], ', '.join(l['authors']), l['mergedBy']))
        changed += 1
    # an open issue is `open`; an open pull request is `waiting` (ready) or `draft`; the live state says which
    stale = [n for n in nums if not live[n].get('missing') and
             pills.get(n) not in (live[n]['state'], 'waiting' if live[n]['state'] == 'open' and live[n]['kind'] == 'PR' else None)]
    for n in nums:      # the label rule: an issue with sub-issues, or "umbrella" in its title, is an UMBRELLA
        l = live[n]
        if l.get('kind') == 'ISSUE':
            want = 'UMBRELLA' if (l['rel']['children'] or re.search('umbrella', l['title'], re.I)) else 'ISSUE'
            if kinds.get(n) != want:
                print('#%d  LABEL MISMATCH: diagram shows %s, the rule says %s (%d sub-issues; title %r)' % (n, kinds.get(n), want, len(l['rel']['children']), l['title'][:50]))
    for n in stale:
        print('#%d  PILL MISMATCH: diagram shows %s, GitHub says %s' % (n, pills.get(n), live[n]['state']))
    for n in nums:
        if live[n].get('missing'):
            print('#%d  NOT FOUND on GitHub' % n)
    print('%d boxes checked, %d changed since the last refresh, %d pill mismatches.%s' % (len(nums), changed, len(stale),
          '' if old else ' (first refresh of this file: no records to compare with)'))

    if opts.relations:       # GitHub's own relations, as arrows between two boxes (compare with the diagram)
        S = set(nums)
        print('--- GitHub-native relations between boxes ---')
        for n in nums:
            rel = live[n].get('rel') or {}
            for c in rel.get('children', []):
                if c in S: print('#%d child #%d   (sub-issue)' % (n, c))
            for c in rel.get('blockedBy', []):
                if c in S: print('#%d blocked by #%d' % (n, c))
            for c in rel.get('closedBy', []):
                if c in S: print('#%d closed by PR #%d' % (n, c))
            for c in rel.get('closes', []):
                if c in S: print('PR #%d closes #%d' % (n, c))
        print('(parent/children counts not shown here are issues outside the diagram)')

    if opts.umbrellas:       # umbrella by title, no sub-issues: its children can only be inferred from its text
        ub = [n for n in nums if live[n].get('kind') == 'ISSUE' and not live[n]['rel']['children'] and re.search('umbrella', live[n]['title'], re.I)]
        if ub:
            bodies = gql('query($o:String!,$n:String!){repository(owner:$o,name:$n){%s}}' % ' '.join(
                'i%d:issue(number:%d){body}' % (n, n) for n in ub), 'umbrella bodies', len(ub), {'o': owner, 'n': name})['repository'] or {}
            print('--- umbrellas by title without sub-issues: issues their body names (infer the children from this and the text) ---')
            S = set(nums)
            for n in ub:
                body = (bodies.get('i%d' % n) or {}).get('body') or ''
                task = sorted({int(x) for ln in body.splitlines() if re.match(r'\s*[-*]\s*\[[ xX]\]', ln) for x in re.findall(r'#(\d+)', ln)} - {n})
                other = sorted({int(x) for x in re.findall(r'#(\d+)', body)} - {n} - set(task))
                print('#%d  task list names %s | other mentions %s | boxes among them: %s' % (
                    n, task or '-', other or '-', sorted((set(task) | set(other)) & S) or '-'))

    meta = svgmeta.read(doc)
    if opts.discover:
        discover(repo, doc, live, opts.since or (meta or {}).get('lastRun') or max(v['updatedAt'] for v in live.values() if 'updatedAt' in v), meta or {})
    for n in nums:              # the records go back into the boxes they describe
        if not live[n].get('missing'):
            svgmeta.set_box(doc, n, github=live[n])
    if meta is not None:
        if not opts.since:      # an explicit window is a look-back, it must not hide candidates from the next run
            meta['lastRun'] = run_start
        if head:                # the default branch's head when the facts were read (the header's "Facts as of")
            meta['asOf'] = head
        svgmeta.write(doc, meta)
    else:
        print('NOTE: %s has no metadata block, so lastRun is not kept: run svgmeta.py migrate on the next revision' % svg)
    if opts.apply:              # with the states written: a `blocked by` arrow whose blocker closed or merged goes grey (and back)
        import svg_state
        grey = svg_state.grey_resolved(doc)
        print('blocked by arrows greyed (blocker closed or merged): %d%s' % (len(grey), ''.join(' #%d->#%d' % ab for ab in grey)))
    doc.write(svg)
    if opts.snapshot_out:
        out_snap = {str(n): live[n] for n in nums}
        out_snap['_meta'] = {'lastRun': run_start, 'ignored': (meta or {}).get('ignored', []), 'asOf': head}
        json.dump(out_snap, open(opts.snapshot_out, 'w'), indent=1, sort_keys=True)
    if tsv_dir:
        with open(os.path.join(tsv_dir, 'assignees.tsv'), 'w') as f:
            for n in nums:
                if live[n].get('kind') == 'ISSUE':
                    f.write('%d\t%s\n' % (n, ','.join(live[n]['assignees'])))
        with open(os.path.join(tsv_dir, 'prauthors.tsv'), 'w') as f:
            for n in nums:
                if live[n].get('kind') == 'PR':
                    f.write('%d\t%s\n' % (n, live[n]['opener']))

def _pills_kinds(doc):
    import svg_state
    bx = doc.boxes()
    return ({n: svg_state.pill_of(b) or '?' for n, b in bx.items()}, {n: box_header.kind_of(b) or '?' for n, b in bx.items()})


if __name__ == '__main__':
    main()
