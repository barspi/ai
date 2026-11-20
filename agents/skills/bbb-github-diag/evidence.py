#!/usr/bin/env python3
"""Gather the GitHub evidence of one revision ONCE (lineage.py): the records and texts every later step needs, in as few calls as the
data allows, into one JSON file that the rest of the run reads instead of GitHub.

    ev = evidence.gather(repo, svg_text, adds, run_start, full=False)   # {records, texts, touched, search, discover, head, since}

Stamps (STAMP_CHUNK items a query, STAMP_WORKERS at a time; one query for a chart of today's size): the default branch head and the
updatedAt of every box and every --add item. A box whose updatedAt equals the one its data-github keeps, in the current record form
(refresh_meta.RECORD_V), did not change on GitHub: its kept record is used and it is not read again (updatedAt gating; full=True
reads every box).
Search: the items of the repository updated since the last run, oldest first, SEARCH_PAGE a page. GitHub gives at most SEARCH_CAP
results for one search; when it counts more, a new search starts after the last item read, until the window is covered.
Full reads (CHUNK items a query, CHUNK_WORKERS at a time): the record (refresh_meta.FIELDS, every cut connection read to its end:
refresh_meta.complete) and the text (body, last COMMENTS comments) of the items that need them: boxes that changed, have no
record or an old form, --add items, and new items that name a box or are named by one (the discover candidates).
A box kept in an older record form (or every box, full=True) is read again but not counted as changed: only `touched` (updatedAt
moved) has its relations looked at again. A number GitHub does not have comes back as {'missing': True}; it never stops the run (refresh_meta.gql). Every value goes into a
query as a GraphQL variable, never as text.
"""
import concurrent.futures, os, re, sys, tempfile
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refresh_meta, svgmeta

STAMP_CHUNK = 400        # updatedAt stamps per query (about 30 nodes of cost each 100; far under GitHub's limits)
STAMP_WORKERS = 4
CHUNK = 30               # items per full-record query: big queries are the ones GitHub answers with HTTP 502/504
CHUNK_WORKERS = 4        # full-record queries in flight at once
SEARCH_PAGE = 100        # GitHub's largest search page
SEARCH_CAP = 1000        # GitHub gives no more results than this for one search
COMMENTS = 20            # last comments read with a body: what changed between two runs is in them
REPO_RE = re.compile(r'^[\w.-]+/[\w.-]+$')
TIME_RE = re.compile(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
TEXT = 'body lastc:comments(last:%d){nodes{body}}' % COMMENTS
SEARCH_NODE = ('__typename ... on Issue{number title body state createdAt closedAt updatedAt author{login}} '
               '... on PullRequest{number title body state merged mergedAt createdAt closedAt updatedAt author{login}}')
VARS = 'query($o:String!,$n:String!){repository(owner:$o,name:$n){%s}}'


def _stamps(owner, name, nums, with_head):
    """One stamp query: {n: updatedAt or None}, and the head when with_head."""
    body = ' '.join('u%d:issueOrPullRequest(number:%d){... on Issue{updatedAt} ... on PullRequest{updatedAt}}' % (n, n) for n in nums)
    data = refresh_meta.gql(VARS % (('head:defaultBranchRef{name target{oid}} ' if with_head else '') + body),
                            'updatedAt of %d items' % len(nums), len(nums), {'o': owner, 'n': name})['repository'] or {}
    return {n: (data.get('u%d' % n) or {}).get('updatedAt') for n in nums}, data


def _search(owner, name, since):
    """Every item updated at or after `since`, oldest first, past the SEARCH_CAP of one search (module docstring)."""
    q = ('query($q:String!,$c:String){search(type:ISSUE, first:%d, after:$c, query:$q){issueCount pageInfo{hasNextPage endCursor} '
         'nodes{%s}}}' % (SEARCH_PAGE, SEARCH_NODE))
    found, start = {}, since
    while True:
        cursor, got, total = None, 0, 0
        while True:
            v = {'q': 'repo:%s/%s updated:>=%s sort:updated-asc' % (owner, name, start)}
            if cursor:
                v['c'] = cursor
            s = refresh_meta.gql(q, 'search since %s' % start, 0, v)['search']
            total = s['issueCount']
            for x in s['nodes']:
                if x.get('number'):
                    found[x['number']] = _item(x)
                    got += 1
            if not s['pageInfo']['hasNextPage']:
                break
            cursor = s['pageInfo']['endCursor']
        if total <= got or not found:
            return sorted(found.values(), key=lambda it: (it['updatedAt'], it['number']))
        last = max(it['updatedAt'] for it in found.values())
        if last == start:                                  # more than SEARCH_CAP items at one second: nothing narrower to ask
            return sorted(found.values(), key=lambda it: (it['updatedAt'], it['number']))
        start = last


def _item(node):
    """A search node as discover_lines reads it."""
    pr = node.get('__typename') == 'PullRequest'
    return {'number': node['number'], 'title': node.get('title') or '', 'body': node.get('body') or '',
            'state': (node.get('state') or '').lower(), 'pr': pr, 'merged': (node.get('mergedAt') or '') if pr else '',
            'created': node.get('createdAt') or '', 'closed': node.get('closedAt') or '', 'user': (node.get('author') or {}).get('login', '?'),
            'updatedAt': node.get('updatedAt') or ''}


def _full(owner, name, nums):
    """One full-record query: {n: (record, [body, comment, ...])}; a number GitHub does not have: ({'missing': True}, [])."""
    q = VARS % ' '.join('i%d:issueOrPullRequest(number:%d){%s ... on Issue{%s} ... on PullRequest{%s}}' % (
        n, n, refresh_meta.FIELDS, TEXT, TEXT) for n in nums)
    data = refresh_meta.gql(q, 'records and texts of %d items' % len(nums), len(nums), {'o': owner, 'n': name})['repository'] or {}
    out = {}
    for n in nums:
        d = refresh_meta.complete(owner, name, n, data.get('i%d' % n))
        texts = [(d or {}).get('body') or ''] + [c.get('body') or '' for c in ((d or {}).get('lastc') or {}).get('nodes', [])]
        out[n] = (refresh_meta.record_of(d), texts if d else [])
    return out


def read_full(owner, name, nums):
    """The full reads of nums, CHUNK a query, CHUNK_WORKERS at a time: {n: (record, texts)}."""
    out = {}
    chunks = [nums[i:i + CHUNK] for i in range(0, len(nums), CHUNK)]
    with concurrent.futures.ThreadPoolExecutor(CHUNK_WORKERS) as pool:
        for part in pool.map(lambda c: _full(owner, name, c), chunks):
            out.update(part)
    return out


def gather(repo, svg_text, adds, run_start, full=False):
    """The evidence of one run (module docstring). adds: the numbers the user asked to add. Returns a dict that json.dump can write."""
    if not REPO_RE.match(repo or ''):
        sys.exit('not a repository name: %r' % repo)
    owner, name = repo.split('/')
    boxes = sorted({int(n) for n in re.findall(r'<g id="n(\d+)"', svg_text)})
    kept = {n: r['github'] for n, r in svgmeta.boxes(svg_text).items() if r.get('github')}
    meta = svgmeta.read(svg_text) or {}
    since = meta.get('lastRun') or max([v.get('updatedAt', '') for v in kept.values()] + ['1970-01-01T00:00:00Z'])
    if not TIME_RE.match(since):
        sys.exit('the metadata block keeps a lastRun that is not a GitHub time: %r' % since)
    ask = boxes + [n for n in adds if n not in boxes]
    stamps, head_data = {}, {}
    parts = [ask[i:i + STAMP_CHUNK] for i in range(0, len(ask), STAMP_CHUNK)]
    with concurrent.futures.ThreadPoolExecutor(STAMP_WORKERS) as pool:
        for k, (st, data) in enumerate(pool.map(lambda kc: _stamps(owner, name, kc[1], kc[0] == 0), enumerate(parts))):
            stamps.update(st)
            if k == 0:
                head_data = data
    head = refresh_meta.head_of(head_data, run_start)
    found = _search(owner, name, since)
    missing = [n for n in ask if stamps.get(n) is None]
    # touched: changed on GitHub (or never read); its relations are looked at again. stale: kept in an older record form, or --full:
    # read again for its fields only, never treated as changed
    touched = [n for n in boxes if n not in missing and (kept.get(n) or {}).get('updatedAt') != stamps[n]]
    stale = [n for n in boxes if n not in missing and n not in touched and (full or (kept.get(n) or {}).get('v') != refresh_meta.RECORD_V)]
    records = {n: kept[n] for n in boxes if n not in touched and n not in stale and n not in missing}
    records.update({n: {'missing': True} for n in missing})
    # the discover candidates: new, closed or merged since `since`, not boxes, and linked to a box by a #N either way
    disc = refresh_meta.discover_lines(svg_text, {**records, **{n: {} for n in touched + stale}}, since, meta, found)
    linked = [int(m.group(1)) for m in (re.match(r'#(\d+) ', ln) for ln in disc) if m]
    need = sorted(set(touched) | set(stale) | {n for n in adds if n not in boxes and n not in missing} | set(linked))
    texts = {}
    for n, (rec, tx) in read_full(owner, name, need).items():
        records[n] = rec
        texts[n] = tx
    return {'repo': repo, 'run_start': run_start, 'since': since, 'head': head,
            'records': {str(n): v for n, v in records.items()}, 'texts': {str(n): v for n, v in texts.items()},
            'touched': touched, 'stale': stale, 'missing': missing, 'candidates': linked, 'search': found, 'discover': disc,
            'gh': [list(c) for c in refresh_meta.GH_CALLS], 'gh_errors': [list(e) for e in refresh_meta.GH_ERRORS]}


def load(ev):
    """The evidence with integer keys again (JSON keeps strings)."""
    ev = dict(ev)
    ev['records'] = {int(k): v for k, v in ev['records'].items()}
    ev['texts'] = {int(k): v for k, v in ev['texts'].items()}
    return ev
