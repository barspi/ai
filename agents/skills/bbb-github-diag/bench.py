#!/usr/bin/env python3
"""Measure where the Place step spends its time, on a replayed run or on a fixed case. Changes no file of a real run.

usage: bench.py OLD.svg NEW.svg --answers answers.json [--add N,N] [--repo owner/name] [--save F.json] [--baseline F.json]
       bench.py OLD.svg --spec CASE.json [--save F.json] [--baseline F.json]

A replay (NEW and --answers): NEW names the real run. Its kept evidence and questions ($TMPDIR/NEW.evidence.json,
NEW.questions.json) are copied into a new bench folder under $TMPDIR, and the replay reads and writes only there (the new file,
its report). So the replay reads GitHub only where the real run would read it again, and the same answers give the same
judgments: what differs between two replays is the code. It needs the kept files, which a cleanup of $TMPDIR takes away.

A fixed case (--spec): add_nodes.add with CASE.json (add_nodes.py's SPEC format: boxes and arrows, invented numbers allowed) on
OLD. No GitHub, no kept files: the Place step alone, the same input every time. Keep the cases next to the diagrams they use.

It prints, per caller (the routing of an add, add_nodes.make_room, push.settle, model.repair, model.retry_short, push.straighten,
push.make_room) and per search window (inside one frame, the frames_window of two frames, the whole canvas): the route._route
calls, the A* runs (ovg._astar) and their seconds; the calls that ran every alternative their k allowed; the Place step; the
checker's FAILS and WARNS; the PROBLEM lines.
--save keeps those numbers and, per arrow drawn, its bends and length. --baseline compares this run with a saved one: what got
faster, the arrows whose path changed, the PROBLEM lines that came or went.

The counts come from wrappers put round route._route, ovg._astar and the callers for the length of the run (the code measured is
not changed for measuring)."""
import argparse, collections, contextlib, io, json, os, shutil, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
CALLERS = (('add_nodes', 'make_room'), ('push', 'settle'), ('model', 'repair'), ('model', 'retry_short'),
           ('push', 'straighten'), ('push', 'make_room'))     # (module, function): the innermost one is the caller a search counts for


def _window_kind(pad, inside):
    if inside:
        return 'inside'
    if pad == 10 ** 6:
        return 'canvas'
    return 'window' if isinstance(pad, tuple) else 'pad'


def instrument():
    """Wrap the router for the run. Returns the rows list the wrappers fill: one dict per route._route call."""
    import importlib, ovg, route
    rows, ctx, astar = [], ['add'], [0]
    for modname, fname in CALLERS:
        mod = importlib.import_module(modname)
        f = getattr(mod, fname)

        def w(*a, _f=f, _n='%s.%s' % (modname, fname), **k):
            ctx.append(_n)
            try:
                return _f(*a, **k)
            finally:
                ctx.pop()
        setattr(mod, fname, w)
    a0 = ovg._astar

    def astar_w(*a, **k):
        astar[0] += 1
        return a0(*a, **k)
    ovg._astar = astar_w
    r0 = route._route

    def route_w(sc, a, b, sa, sb, pad, natural=None, inside=None, prove_none=False, span_a=None, span_b=None, accept=None, **kw):
        n0, t0 = astar[0], time.perf_counter()
        found = r0(sc, a, b, sa, sb, pad, natural, inside, prove_none, span_a, span_b, accept, **kw)
        rows.append({'caller': ctx[-1], 'window': _window_kind(pad, inside), 'arrow': '%d>%d' % (a, b),
                     'astar': astar[0] - n0, 'secs': time.perf_counter() - t0, 'found': found is not None,
                     'k': (kw.get('k') or route.K_PATHS) if accept is not None else 1})
        return found
    route._route = route_w
    return rows


def arrows_of(path):
    """{"A>B kind": [bends, length]} of every arrow drawn in a file."""
    import dom, route
    out = {}
    for p in dom.load(path).arrows():
        k, pts = dom.key(p), dom.points(p)
        if k and pts:
            s = route.straight([tuple(q) for q in pts])
            out['%d>%d %s' % k] = [len(s) - 2, round(sum(abs(u[0] - v[0]) + abs(u[1] - v[1]) for u, v in zip(s, s[1:])))]
    return out


def replay(o):
    src = tempfile.gettempdir()
    base = os.path.basename(o.new)
    bench = tempfile.mkdtemp(prefix='bench-', dir=src)
    for ext in ('.evidence.json', '.questions.json'):
        if os.path.exists(os.path.join(src, base + ext)):
            shutil.copy(os.path.join(src, base + ext), bench)
    tempfile.tempdir = bench                              # lineage.py keeps its files in tempfile.gettempdir()
    os.environ['TMPDIR'] = bench
    rows = instrument()
    import lineage
    new = os.path.join(bench, base)
    opts = argparse.Namespace(old=o.old, new=new, add=o.add, answers=o.answers, keep_new=True, refresh=False, repo=o.repo, full=False)
    st: dict = {'code': 2, 'done': [], 'problems': [], 'log_ref': [], 'log_rev': []}
    t0 = time.perf_counter()
    try:
        lineage.main(opts, st)
    except SystemExit as e:
        if e.code not in (None, 0):
            st['error'] = str(e.code)
    total = time.perf_counter() - t0
    lineage.report(opts, st, new + '.report.txt')
    place = sum(s for n, s in lineage.STEPS if n.startswith('add boxes and arrows'))
    counts = st.get('counts', {})
    return {'total': total, 'place': place, 'fails': counts.get('FAILS'), 'warns': counts.get('WARNS'), 'rows': rows,
            'problems': list(st['problems']), 'arrows': arrows_of(new) if os.path.exists(new) else {}, 'bench': bench,
            'error': st.get('error')}


def fixed_case(o):
    """add_nodes.add of the case on OLD, in a new bench folder; the new file is written there."""
    bench = tempfile.mkdtemp(prefix='bench-', dir=tempfile.gettempdir())
    rows = instrument()
    import add_nodes, check_diag, dom
    doc, old = dom.load(o.old), dom.load(o.old)
    printed, error = io.StringIO(), None
    t0 = time.perf_counter()
    try:
        with contextlib.redirect_stdout(printed):
            add_nodes.add(doc, json.load(open(o.spec, encoding='utf-8')), {}, o.old)
    except SystemExit as e:
        error = str(e.code)
    place = time.perf_counter() - t0
    new = os.path.join(bench, os.path.basename(o.old))
    doc.write(new)
    _, fails, warns = check_diag.check(doc, old, True)
    problems = [ln.strip() for ln in printed.getvalue().splitlines() if 'PROBLEM' in ln]
    return {'total': place, 'place': place, 'fails': fails, 'warns': warns, 'rows': rows, 'problems': problems,
            'arrows': arrows_of(new), 'bench': bench, 'error': error}


def summary(res):
    rows = res['rows']
    g = collections.defaultdict(lambda: [0, 0, 0.0, 0])
    for r in rows:
        v = g[(r['caller'], r['window'])]
        v[0] += 1; v[1] += r['astar']; v[2] += r['secs']; v[3] += r['astar'] >= r['k'] > 1
    out = ['%-20s %-7s %5s %6s %8s %9s' % ('caller', 'window', 'calls', 'A*', 'secs', 'all k run')]
    for (c, w), (n, s, t, x) in sorted(g.items(), key=lambda kv: -kv[1][2]):
        out.append('%-20s %-7s %5d %6d %8.2f %9d' % (c, w, n, s, t, x))
    out.append('route._route: %d calls, %d A* runs, %.2f s' % (len(rows), sum(r['astar'] for r in rows), sum(r['secs'] for r in rows)))
    out.append('Place step %.2f s, run %.2f s; check FAILS %s, WARNS %s; PROBLEM lines %d'
               % (res['place'], res['total'], res['fails'], res['warns'], len(res['problems'])))
    if res.get('error'):
        out.append('STOPPED: %s' % res['error'])
    out.append('bench folder: %s' % res['bench'])
    return out


def compare(res, base):
    out = ['-- against the baseline',
           'Place step %.2f s -> %.2f s; A* runs %d -> %d; FAILS %s -> %s; WARNS %s -> %s'
           % (base['place'], res['place'], sum(r['astar'] for r in base['rows']), sum(r['astar'] for r in res['rows']),
              base['fails'], res['fails'], base['warns'], res['warns'])]
    a0, a1 = base['arrows'], res['arrows']
    changed = [k for k in sorted(set(a0) | set(a1)) if a0.get(k) != a1.get(k)]
    out.append('arrows whose path changed: %d' % len(changed))
    for k in changed:
        out.append('  arrow %-28s bends, length %s -> %s' % (k, a0.get(k), a1.get(k)))
    for p in base['problems']:
        if p not in res['problems']:
            out.append('  PROBLEM gone: %s' % p)
    for p in res['problems']:
        if p not in base['problems']:
            out.append('  PROBLEM new:  %s' % p)
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('old'); ap.add_argument('new', nargs='?')
    ap.add_argument('--answers'); ap.add_argument('--spec'); ap.add_argument('--add', default=''); ap.add_argument('--repo')
    ap.add_argument('--save'); ap.add_argument('--baseline')
    o = ap.parse_args()
    if bool(o.spec) == bool(o.new and o.answers):
        sys.exit('give either NEW and --answers (a replay) or --spec CASE.json (a fixed case)')
    res = fixed_case(o) if o.spec else replay(o)
    lines = summary(res)
    if o.baseline:
        lines += compare(res, json.load(open(o.baseline)))
    print('\n'.join(lines))
    if o.save:
        json.dump(res, open(o.save, 'w'), indent=1)
