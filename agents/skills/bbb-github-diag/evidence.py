#!/usr/bin/env python3
"""Gather the GitHub evidence of one revision ONCE (lineage.py): the records and texts every later step needs, in as few calls as the
data allows, into one JSON file that the rest of the run reads instead of GitHub.

    ev = evidence.gather(repo, svg_text, adds, run_start)      # {records, texts, touched, search, discover, head, since, gh}

Call 1 (one GraphQL query): the default branch head, the updatedAt of every box and every --add item, and the items of the repository
updated since the last run (search, 100 a page; a further page only when there are more). A box whose updatedAt equals the one its
data-github keeps did not change on GitHub at all: its kept record is used and it is not read again (updatedAt gating).
Call 2 (chunks of CHUNK items, CHUNK_WORKERS at a time): the full record (refresh_meta.FIELDS) and the text (body and last comments)
of the items that need them: boxes that changed or have no record, --add items, and new items the search found that name a box or
are named by one (the discover candidates). Nothing else is read.
"""
import concurrent.futures, os, re, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refresh_meta, svgmeta

CHUNK = 30               # items per full-record query: big queries are the ones GitHub answers with HTTP 502/504
CHUNK_WORKERS = 4        # full-record queries in flight at once
SEARCH_PAGE = 100        # GitHub's largest search page
TEXT = 'body lastc:comments(last:5){nodes{body}}'
SEARCH_NODE = ('__typename ... on Issue{number title body state createdAt closedAt updatedAt author{login}} '
               '... on PullRequest{number title body state merged mergedAt createdAt closedAt updatedAt author{login}}')


def _light(owner, name, nums, since, after=None):
    """Call 1 (or a further search page when after is a cursor): head, updatedAt of nums, the search page."""
    stamp = ' '.join('u%d:issueOrPullRequest(number:%d){... on Issue{updatedAt} ... on PullRequest{updatedAt}}' % (n, n) for n in nums or ())
    q = 'query{%s search(type:ISSUE, first:%d%s, query:"repo:%s/%s updated:>=%s"){issueCount pageInfo{hasNextPage endCursor} nodes{%s}}}' % (
        'repository(owner:"%s",name:"%s"){head:defaultBranchRef{name target{oid}} %s}' % (owner, name, stamp) if nums is not None else '',
        SEARCH_PAGE, ', after:"%s"' % after if after else '', owner, name, since, SEARCH_NODE)
    return refresh_meta.gql(q, 'updatedAt of %d items + search' % len(nums) if nums is not None else 'search, next page', len(nums or ()))


def _item(node):
    """A search node as discover_lines reads it."""
    pr = node.get('__typename') == 'PullRequest'
    return {'number': node['number'], 'title': node.get('title') or '', 'body': node.get('body') or '',
            'state': (node.get('state') or '').lower(), 'pr': pr, 'merged': (node.get('mergedAt') or '') if pr else '',
            'created': node.get('createdAt') or '', 'closed': node.get('closedAt') or '', 'user': (node.get('author') or {}).get('login', '?'),
            'updatedAt': node.get('updatedAt') or ''}


def _full(owner, name, nums):
    """Call 2, one chunk: {n: (record, [body, comment, ...])}."""
    q = 'query{repository(owner:"%s",name:"%s"){%s}}' % (owner, name, ' '.join(
        'i%d:issueOrPullRequest(number:%d){%s ... on Issue{%s} ... on PullRequest{%s}}' % (n, n, refresh_meta.FIELDS, TEXT, TEXT) for n in nums))
    data = refresh_meta.gql(q, 'records and texts of %d items' % len(nums), len(nums))['repository']
    out = {}
    for n in nums:
        d = data.get('i%d' % n)
        texts = [(d or {}).get('body') or ''] + [c.get('body') or '' for c in ((d or {}).get('lastc') or {}).get('nodes', [])]
        out[n] = (refresh_meta.record_of(d), texts if d else [])
    return out


def gather(repo, svg_text, adds, run_start):
    """The evidence of one run (module docstring). adds: the numbers the user asked to add. Returns a dict that json.dump can write."""
    owner, name = repo.split('/')
    boxes = sorted({int(n) for n in re.findall(r'<g id="n(\d+)"', svg_text)})
    kept = {n: r['github'] for n, r in svgmeta.boxes(svg_text).items() if r.get('github')}
    meta = svgmeta.read(svg_text) or {}
    since = meta.get('lastRun') or max([v.get('updatedAt', '') for v in kept.values()] + ['1970-01-01T00:00:00Z'])
    ask = boxes + [n for n in adds if n not in boxes]
    data = _light(owner, name, ask, since)
    repo_d = data.get('repository') or {}
    head = refresh_meta.head_of(repo_d, run_start)
    stamps = {n: ((repo_d.get('u%d' % n) or {}).get('updatedAt')) for n in ask}
    found = [_item(x) for x in data['search']['nodes'] if x.get('number')]
    page = data['search']['pageInfo']
    while page['hasNextPage']:
        more = _light(owner, name, None, since, page['endCursor'])['search']
        found += [_item(x) for x in more['nodes'] if x.get('number')]
        page = more['pageInfo']
    missing = [n for n in ask if stamps[n] is None]
    touched = [n for n in boxes if n not in missing and (kept.get(n) or {}).get('updatedAt') != stamps[n]]
    records = {n: kept[n] for n in boxes if n not in touched and n not in missing}
    records.update({n: {'missing': True} for n in missing})
    # the discover candidates: new, closed or merged since `since`, not boxes, and linked to a box by a #N either way
    disc = refresh_meta.discover_lines(svg_text, {**records, **{n: {} for n in touched}}, since, meta, found)
    linked = [int(m.group(1)) for m in (re.match(r'#(\d+) ', ln) for ln in disc) if m]
    need = sorted(set(touched) | {n for n in adds if n not in boxes and n not in missing} | set(linked))
    texts = {}
    chunks = [need[i:i + CHUNK] for i in range(0, len(need), CHUNK)]
    with concurrent.futures.ThreadPoolExecutor(CHUNK_WORKERS) as pool:
        for part in pool.map(lambda c: _full(owner, name, c), chunks):
            for n, (rec, tx) in part.items():
                records[n] = rec
                texts[n] = tx
    return {'repo': repo, 'run_start': run_start, 'since': since, 'head': head,
            'records': {str(n): v for n, v in records.items()}, 'texts': {str(n): v for n, v in texts.items()},
            'touched': touched, 'candidates': linked, 'search': found, 'discover': disc,
            'gh': [list(c) for c in refresh_meta.GH_CALLS]}


def load(ev):
    """The evidence with integer keys again (JSON keeps strings)."""
    ev = dict(ev)
    ev['records'] = {int(k): v for k, v in ev['records'].items()}
    ev['texts'] = {int(k): v for k, v in ev['texts'].items()}
    return ev
