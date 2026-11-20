#!/usr/bin/env python3
"""The one entry point of a revision: ONE process reads the old diagram once, gathers the GitHub evidence once, asks for every judgment
at once, does every step on the diagram in memory, writes the new file once, checks it, and prints one report with the time of each
step.

usage: lineage.py OLD.svg NEW.svg [--add N[,N...]] [--answers FILE] [--keep-new] [--refresh] [--repo OWNER/NAME]

1. evidence (evidence.py): one GitHub call for the updatedAt of every box and --add item plus the items updated since the last run,
   then the full records and texts of only what changed or is new (chunks in parallel). Kept in TMP/NEW.evidence.json: a run with
   --answers reads it instead of GitHub (--refresh reads GitHub again).
2. judgments: everything the rules cannot settle, in ONE list, written to TMP/NEW.questions.json and printed: --add items nothing links
   to a box, discover candidates (new on GitHub, naming a box or named by one), refresh lines that need a human. When one is open the
   run stops (exit 3) and writes no diagram. The answers come back in one file (--answers, the format of revise.py: arrows, boxes,
   skip, ack, and "add": candidates to draw), so a model is asked at most once per revision. Placement is never a judgment: frame
   and place come from the arrows (rules.frame_for, rules.near_for, add_nodes.py).
3. the work, in this process, on the text in memory: new revision (new_revision.make), refresh (refresh_meta.apply_live), the new boxes
   and their arrows (add_nodes.add), the relations their texts state (relate.missing), the records and the metadata block, grey
   blocked-by arrows. The file is written once.
4. check_diag.py on the file written, in this process.
5. the report: what changed, PROBLEM lines, the checker's counts, and the seconds of every step, GitHub call, routing and the
   parses of the SVG text, plus the time the answers took (from the questions file to the answers file).
Exit 0 when nothing needs a judgment and the checker has no FAIL; 3 with open judgments (no diagram written); 1 with FAILs.
"""
import argparse, contextlib, io, json, os, re, runpy, sys, tempfile, time
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import collapse, model, svgmeta

T0 = time.perf_counter()
STEPS = []                  # (step, seconds)
PARSES = {}                 # 'module.function' -> [calls, seconds]: how often the SVG text is parsed again
ROUTE_TOP = 8               # the arrows that cost the router most, listed in the report


@contextlib.contextmanager
def step(name):
    t = time.perf_counter()
    yield
    STEPS.append((name, time.perf_counter() - t))


def _count(mod, fn):
    """Count the calls and the seconds of mod.fn (a parse of the SVG text) for the report."""
    orig = getattr(mod, fn)
    key = '%s.%s' % (mod.__name__, fn)
    PARSES[key] = [0, 0.0]

    def wrapped(*a, **k):
        t = time.perf_counter()
        try:
            return orig(*a, **k)
        finally:
            PARSES[key][0] += 1
            PARSES[key][1] += time.perf_counter() - t
    setattr(mod, fn, wrapped)


for _m, _f in ((collapse, 'parse'), (model, 'read'), (svgmeta, 'read'), (svgmeta, 'boxes')):
    _count(_m, _f)


def quiet(fn, *a, **k):
    """fn(*a, **k) with what it prints captured: (result, printed lines)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        res = fn(*a, **k)
    return res, [ln.replace('PROBLEM:', 'PROBLEM', 1) for ln in buf.getvalue().splitlines()]


LAYOUT = re.compile(r'^label near|needs \d+px more room')     # a refresh line about room, not a judgment: reported as a PROBLEM


def questions(need, cand, rep, adds, answers):
    """The open judgments: [(id, line)], ack and answers taken out."""
    ack = answers.get('ack', [])
    settled = set(adds) | set(answers.get('skip', [])) | set(answers.get('add', [])) | \
        {int(k) for k in answers.get('boxes', {})} | {a[e] for a in answers.get('arrows', []) for e in ('from', 'to')}
    out = [('add', x) for x in need]
    out += [('candidate', 'new on GitHub, not a box: %s -> add it ("add" and an arrow), or leave it out ("ack")' % c)
            for c in cand if int(re.match(r'#(\d+)', c).group(1)) not in settled]
    out += [('refresh', x) for x in rep if not LAYOUT.search(x)]
    return [(k, x) for k, x in dict.fromkeys(out) if not any(a in x for a in ack)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('old'); ap.add_argument('new')
    ap.add_argument('--add', default=''); ap.add_argument('--answers'); ap.add_argument('--keep-new', action='store_true')
    ap.add_argument('--refresh', action='store_true'); ap.add_argument('--repo')
    o = ap.parse_args()
    import add_nodes, draw, evidence, new_revision, refresh_meta, relate, revise, route, frames, svg_state
    run_start = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    tmp = tempfile.gettempdir()
    base = os.path.join(tmp, os.path.basename(o.new))
    ev_path, q_path, rep_path = base + '.evidence.json', base + '.questions.json', base + '.report.txt'
    answers = json.load(open(o.answers)) if o.answers else {}
    adds = [int(x.lstrip('#')) for x in re.split(r'[,\s]+', o.add) if x.strip()] + [int(x) for x in answers.get('add', [])]
    adds = [n for n in dict.fromkeys(adds) if n not in answers.get('skip', [])]
    if os.path.exists(o.new):
        sys.exit('%s exists: a revision is never overwritten (give a new name)' % o.new)

    with step('read the old diagram'):
        old_text = open(o.old, encoding='utf-8').read()
    with step('new revision (pills, page scripts, header)'):
        text, log_rev = new_revision.make(old_text, o.keep_new)
    link = re.search(r'https://github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/\d+', text)
    if not (o.repo or link):
        sys.exit('%s holds no GitHub issue or PR link: give the repository with --repo OWNER/NAME' % o.old)
    repo = o.repo or link.group(1)
    owner, name = repo.split('/')

    with step('the start paths of the arrows (the never-crazier test compares with them)'):
        model.start_paths(text)
    with step('GitHub evidence'):
        if os.path.exists(ev_path) and not o.refresh:
            ev = evidence.load(json.load(open(ev_path)))
            ev_from = 'kept file %s (read %s)' % (ev_path, ev['run_start'])
            more = [n for n in adds if n not in ev['records']]
            if more:                                              # an item the answers add and the first run did not read
                for n, (rec, tx) in evidence._full(owner, name, more).items():
                    ev['records'][n], ev['texts'][n] = rec, tx
                ev['gh'] = ev.get('gh', []) + [list(c) for c in refresh_meta.GH_CALLS]
        else:
            ev = evidence.load(evidence.gather(repo, text, adds, run_start))
            ev_from = 'GitHub'
            json.dump({**ev, 'records': {str(k): v for k, v in ev['records'].items()},
                       'texts': {str(k): v for k, v in ev['texts'].items()}}, open(ev_path, 'w'))
    live, texts, touched = ev['records'], ev['texts'], ev['touched']
    boxes = sorted({int(x) for x in re.findall(r'<g id="n(\d+)"', text)})
    adds = [n for n in adds if n not in boxes]

    with step('rules on the texts (close verdicts, replaced by, duplicates)'):
        meta0 = svgmeta.read(text) or {}
        decided = {x['num']: x for x in (meta0.get('closed') or [])}
        refresh_meta.enrich(live, texts, decided, [n for n in boxes if n in texts])
        old0 = {n: r['github'] for n, r in svgmeta.boxes(text).items() if r.get('github')}

    with step('refresh: states, notes, header, GitHub relations (in memory)'):
        (text, log_ref, rep), printed = quiet(refresh_meta.apply_live, text, {n: live[n] for n in boxes}, texts, touched, old0,
                                              ev['head'], repo)
        rep += [ln[len('PROBLEM'):].strip(' :') for ln in printed if ln.startswith('PROBLEM')]

    with step('judgments: the spec of the added items'):
        kinds = {n: (live.get(n) or {}).get('kind') for n in boxes}
        spec, need, notes = revise.spec_for(repo, live, adds, boxes, answers, {n: texts.get(n, []) for n in adds}, kinds)
    cand = [c for c in ev['discover'] if re.match(r'#\d+ ', c)]
    open_q = questions(need, cand, rep, adds, answers)
    llm = None
    if o.answers and os.path.exists(q_path):                      # the time between the questions and the answers
        llm = os.path.getmtime(o.answers) - json.load(open(q_path)).get('written', os.path.getmtime(o.answers))
    if open_q:
        json.dump({'written': time.time(), 'old': o.old, 'new': o.new,
                   'questions': [{'id': i + 1, 'kind': k, 'line': x} for i, (k, x) in enumerate(open_q)],
                   'answers_format': {'add': [0], 'arrows': [{'from': 0, 'to': 0, 'kind': 'follow-up'}],
                                      'boxes': {'0': {'frame': '...', 'near': 0}}, 'skip': [0], 'ack': ['a part of the line']}},
                  open(q_path, 'w'), indent=1)
        report(o, ev, ev_from, log_rev, log_ref, [], [], open_q, None, llm, rep_path, wrote=False)
        sys.exit(3)

    problems, done = [x for x in rep if LAYOUT.search(x)], []
    if spec['boxes'] or spec['arrows']:
        with step('add boxes and arrows (place, push, route, labels)'):
            records = {str(n): live[n] for n in adds if n in live}
            try:
                text, printed = quiet(add_nodes.add, text, spec, records, o.new)
            except SystemExit as e:
                sys.exit('add_nodes.add stopped: %s' % e)
            problems += [ln[len('PROBLEM'):].strip(' :') for ln in printed if ln.startswith('PROBLEM')]
            done += ['added #%d (%s), frame by %s' % (b['num'], b['state'], 'answer' if 'frame' in b else 'rule') for b in spec['boxes']]
            done += ['arrow #%d %s #%d%s' % (a['from'], a['kind'], a['to'], ' (%s)' % notes[(a['from'], a['to'], a['kind'])]
                                              if (a['from'], a['to'], a['kind']) in notes else '') for a in spec['arrows']]
            done += [ln for ln in printed if ln.startswith(('PUSH', 'frame "', 'routed again'))]
        with step('relations the texts state, with the new boxes in place'):
            nums = [n for n in adds + touched if n in live]
            want, rrep = relate.missing(text, live, nums, {n: texts[n] for n in nums if n in texts}, repo)
            if want:
                text, printed = quiet(add_nodes.add, text, {'repo': repo, 'boxes': [],
                                                            'arrows': [{'from': a, 'to': b, 'kind': k} for a, b, k in want]})
                problems += [ln[len('PROBLEM'):].strip(' :') for ln in printed if ln.startswith('PROBLEM')]
                done += ['arrow drawn: #%d %s #%d (from a text, the new box in place)' % (a, k, b) for a, b, k in want]
            problems += [x for x in rrep if not x.startswith('drawn from the text: ') and not any(a in x for a in answers.get('ack', []))]

    with step('records, metadata block, grey blocked-by arrows'):
        allboxes = sorted({int(x) for x in re.findall(r'<g id="n(\d+)"', text)})
        for n in allboxes:
            if n in live and not live[n].get('missing'):
                text = svgmeta.set_box(text, n, github=live[n])
        meta = svgmeta.read(text)
        if meta is not None:
            meta['lastRun'] = ev['run_start']
            if ev.get('head'):
                meta['asOf'] = ev['head']
            text = svgmeta.write(text, meta)
        text, grey = svg_state.grey_resolved(text)
    with step('write the new diagram (once)'):
        open(o.new, 'w', encoding='utf-8').write(text)

    with step('check_diag.py (in this process)'):
        argv = sys.argv
        sys.argv = ['check_diag.py', o.new, o.old] + (['--keep-new'] if o.keep_new else [])
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                runpy.run_path(os.path.join(HERE, 'check_diag.py'), run_name='__main__')
        except SystemExit:
            pass
        finally:
            sys.argv = argv
        chk = buf.getvalue().splitlines()
    fails = [ln for ln in chk if ln.startswith('FAIL ')]
    counts = {k: int(ln.split()[1]) for ln in chk for k in ('WARNS', 'FAILS') if ln.startswith(k + ' ')}
    report(o, ev, ev_from, log_rev, log_ref, done, problems, [], (fails, counts, grey), llm, rep_path, wrote=True)
    sys.exit(1 if fails else 0)


def report(o, ev, ev_from, log_rev, log_ref, done, problems, open_q, check, llm, path, wrote):
    """The one report of the run, printed and kept in path."""
    import route, frames, push
    out = []
    p = out.append
    total = time.perf_counter() - T0
    p('== %s -> %s  (%.1f s in this process)%s' % (os.path.basename(o.old), os.path.basename(o.new), total,
                                                     '' if wrote else '  NOTHING WRITTEN: judgments are open'))
    p('evidence: %s; %d boxes changed on GitHub since %s; %d records and texts read' % (
        ev_from, len(ev['touched']), ev['since'], len(ev['texts'])))
    p('-- done')
    for x in log_rev + log_ref + done:
        p('  ' + x)
    if open_q:
        p('-- JUDGMENTS (%d), one answers file for all of them (questions in %s):' % (
            len(open_q), os.path.join(tempfile.gettempdir(), os.path.basename(o.new) + '.questions.json')))
        for i, (k, x) in enumerate(open_q, 1):
            p('  %d. [%s] %s' % (i, k, x))
    if problems:
        p('-- PROBLEM (%d)' % len(dict.fromkeys(problems)))
        for x in dict.fromkeys(problems):
            p('  ' + x)
    if check:
        fails, counts, grey = check
        p('-- check: FAILS %s, WARNS %s; grey blocked-by arrows %d' % (counts.get('FAILS', '?'), counts.get('WARNS', '?'), len(grey)))
        for x in fails:
            p('  ' + x)
    p('-- time (s)')
    for name, secs in STEPS:
        p('  %7.2f  %s' % (secs, name))
    for what, secs, n in ev.get('gh', []):
        p('  %7.2f    GitHub call: %s' % (secs, what))
    p('  %7.2f    routing: %d searches (obstacles %.2f, search %.2f)' % (
        route.STATS['build'] + route.STATS['search'], route.STATS['calls'], route.STATS['build'], route.STATS['search']))
    for (a, b), (n, secs) in sorted(model.ROUTE_TIME.items(), key=lambda kv: -kv[1][1])[:ROUTE_TOP]:
        p('  %7.2f      #%d -> #%d: %d route calls' % (secs, a, b, n))
    p('  %7.2f    frame inflations: %d' % (frames.STATS['inflate_secs'], frames.STATS['inflate']))
    for k, (n, secs) in sorted(PARSES.items()):
        p('  %7.2f    parses of the SVG text: %s x%d' % (secs, k, n))
    p('  %7.2f  total in this process' % total)
    if llm is not None:
        p('  %7.2f  the answers (from the questions file to the answers file: the model or the person)' % llm)
    pr = push.report().strip()
    if pr:
        p('  ' + pr.replace('\n', '\n  '))
    text = '\n'.join(out)
    print(text)
    open(path, 'w', encoding='utf-8').write(text + '\n')
    print('report kept in %s' % path)


if __name__ == '__main__':
    main()
