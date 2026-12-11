#!/usr/bin/env python3
"""Self-test of the skill's scripts. Run it after every change to a .py file here; it must print `selftest: OK` (exit 0).

usage: selftest.py [--no-static]

1. Static checks (skipped with a note when `uvx` is not installed; --no-static skips them):
   - ruff, the pyflakes rules (F) less three dead-code ones (F401 unused import, F841 unused variable, F402 import shadowed by a loop
     variable): an undefined name, a `%` format with the wrong number of arguments.
   - mypy --check-untyped-defs with the codes that need annotations this code does not carry turned off. What stays on catches a
     record formatted in the wrong order (`'%d %s %d' % arrow` when the fields are a, b, kind), a call with too many arguments, an
     attribute a value does not have.
2. rules.selftest(): the phrase, close and blocked-note rules. route.selftest(): one small scene per routing rule, with the router
   BBB_ROUTER names. ovg.selftest(): both routers on random scenes, the same cost for every arrow.
3. The failure paths, run on a copy of example/sample-lineage.svg: every line that only prints when something goes wrong runs at least
   once, and no script may lose an arrow it did not report:
   - move.py with every label refused (route.place_label and place_label_beside patched to find nothing): each moved arrow prints its "has no label" PROBLEM;
   - move.py again on that output, moving the box back: the arrows that had no label get one, and none may disappear;
   - move.py onto another box (a place PROBLEM), and inside a keep-out area (each arrow of the box finds no path, goes to nopath);
   - reroute.py with every label refused;
   - ports.py: #103's two arrows of one side drawn in the wrong order cross; check_diag.py warns; ports.py (B, then A) routes every
     arrow again and leaves no two arrows of one side crossing, every arrow kept, FAILS 0;
   - check_diag.py on the picture with the overlapping box: it must print FAIL lines, not a traceback.
4. by_construction(): one case per rule of the by-construction work (SKILL.md, "Check"): no script renders; an arrow
   between two boxes of one frame never leaves it, the frame grows and the frame below moves as much (frames.grow); add_nodes.py in
   a full frame puts the box inside it, beside `near`; route_labelled takes the next cheapest path when the cheapest has no room for
   the label, and no label goes where a jump arc will be; the spatial index answers like a full scan; collapse.py and move.py leave
   no invalid arrow; a short label shaft is a WARN, two boxes on top of each other a FAIL.
   room_cases() E: a detour round two frames whose gap holds no lane is opened by moving one frame rigidly (push.blockers with
   frames, push_box on a frame). route.selftest() has the crazy() shapes and OUTSIDE_COST (the gap between two frames, not the way
   round them).
5. low_note_cases(): a low-importance arrow routed now whose path is crazy becomes a note on its tail box and a "nopath" record;
   a stronger kind, or one a push cut, is drawn.
6. next_to_cases(): add_nodes.py puts a box joined by a strong arrow (a closing pull request) next to its `near` after a small push.
6b. assigned_cases(): assigned.py's facts (who assigned, when, the place and group rules of the settings, none without rules), and a
   group placed on the example: side by side in its frame, the pills in the settings' word, FAILS 0; a second run moves nothing;
   clear() gives the pills back.
7. finish_scope_cases(): model.finish's room and straighten passes take only the arrows the call routed.
8. resolved_cases(): a `blocked by` arrow whose blocker is closed or merged is grey (svg_state.grey_resolved), and normal again
   once the blocker reopens; the checker accepts it.
The in-process runs call each script's main() with sys.argv set, so a crash shows its traceback here. Every test input is made from
the example by element and attribute edits of its document (dom.py), never by editing its text.
"""
import contextlib, io, os, re, shutil, subprocess, sys, tempfile, traceback
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import add_nodes, collapse, dom, draw, model, move, ovg, ports, reroute, route, rules, svgmeta

EXAMPLE = os.path.join(HERE, 'example', 'sample-lineage.svg')
RUFF_IGNORE = 'F401,F841,F402'                   # dead code only; every other pyflakes rule is an error
MYPY_OFF = ['var-annotated', 'assignment', 'operator', 'index', 'union-attr', 'misc', 'dict-item', 'call-overload', 'arg-type']
# MYPY_OFF: codes that fire on untyped code by design (a variable reused with another type, a Match that may be None after a regex
# the caller already checked). Turn one on and fix what it finds, never the reverse.

fails = []


def check(ok, what):
    print('%s %s' % ('ok  ' if ok else 'FAIL', what))
    if not ok:
        fails.append(what)


def static():
    if not shutil.which('uvx'):
        print('SKIP static checks: uvx is not installed (https://docs.astral.sh/uv/)')
        return
    env = dict(os.environ, NO_COLOR='1', MYPYPATH=HERE)
    py = sorted(f for f in os.listdir(HERE) if f.endswith('.py'))
    r = subprocess.run(['uvx', 'ruff', 'check', '--no-cache', '--output-format', 'concise', '--select', 'F', '--ignore', RUFF_IGNORE]
                       + py, cwd=HERE, capture_output=True, text=True, env=env)
    check(r.returncode == 0, 'ruff (pyflakes rules)' + ('' if r.returncode == 0 else ':\n' + r.stdout + r.stderr))
    cache = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-mypy')
    r = subprocess.run(['uvx', 'mypy', '--ignore-missing-imports', '--check-untyped-defs', '--no-color-output', '--cache-dir', cache]
                       + ['--disable-error-code=' + c for c in MYPY_OFF] + py, cwd=HERE, capture_output=True, text=True, env=env)
    out = '\n'.join(l for l in r.stdout.splitlines() if ': note:' not in l)
    check(r.returncode == 0, 'mypy' + ('' if r.returncode == 0 else ':\n' + out + r.stderr))


def call(mod, argv, no_labels=False):
    """(exit code, stdout) of mod.main() with sys.argv = argv. no_labels: route.place_label and route.place_label_beside find no
    place for any label (so neither does anything built on them)."""
    old_argv, old_place = sys.argv, (route.place_label, route.place_label_beside)
    sys.argv = [mod.__file__] + argv
    if no_labels:
        route.place_label = route.place_label_beside = lambda *a, **k: None
    buf, code = io.StringIO(), 0
    try:
        with contextlib.redirect_stdout(buf):
            mod.main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
    except Exception:
        code = 'crash'
        buf.write(traceback.format_exc())
    finally:
        sys.argv, (route.place_label, route.place_label_beside) = old_argv, old_place
    return code, buf.getvalue()


def load(path):
    return dom.load(path)


def arrows(path):
    return model.count_arrows(dom.load(path))


def failure_paths(tmp):
    src = os.path.join(tmp, 'in.svg')
    shutil.copy(EXAMPLE, src)
    n0 = arrows(src)
    box = 100                                    # four `child` arrows leave it, so a move of it reroutes four arrows
    x, y = 80, 251.5                             # its place in the example

    a = os.path.join(tmp, 'nolabel.svg')
    code, out = call(move, [src, a, '%d@%s,+40' % (box, x)], no_labels=True)
    check(code == 0, 'move.py with no label anywhere ends normally' + ('' if code == 0 else ' (%s):\n%s' % (code, out)))
    check('has no label' in out, 'move.py prints the "has no label" PROBLEM')
    check(os.path.exists(a) and arrows(a) == n0, 'move.py keeps every arrow (%s of %d)' % (os.path.exists(a) and arrows(a), n0))

    b = os.path.join(tmp, 'back.svg')
    code, out = call(move, [a, b, '%d@%s,%s' % (box, x, y)])
    check(code == 0, 'move.py back, labels found again, ends normally' + ('' if code == 0 else ' (%s):\n%s' % (code, out)))
    check(os.path.exists(b) and arrows(b) == n0, 'an arrow that had no label and gets one is kept (%s of %d)' % (os.path.exists(b) and arrows(b), n0))

    c = os.path.join(tmp, 'overlap.svg')
    code, out = call(move, [src, c, '%d@514,365.5' % box])           # on top of another box of the example
    check(code == 0 and 'PROBLEM' in out, 'move.py onto another box prints a PROBLEM' + ('' if code == 0 else ' (%s):\n%s' % (code, out)))

    d = os.path.join(tmp, 'keepout.svg')
    code, out = call(move, [src, d, '%d@%s,%s' % (box, x, y + 40), '--keep-out', '0,0,4000,4000'])   # nothing can be routed
    lost = len(re.findall(r'^PROBLEM #\d+ -> #\d+: no path', out, re.M))
    check(code == 0 and lost > 0, 'move.py in a keep-out area reports arrows with no path (%d)' % lost
          + ('' if code == 0 else ' (%s):\n%s' % (code, out)))
    if os.path.exists(d):
        check(arrows(d) == n0 - lost, 'only the arrows reported with no path are left out (%d of %d)' % (arrows(d), n0 - lost))
        check(len(svgmeta.read(load(d)).get('nopath', [])) >= lost, 'they are listed in nopath')

    e = os.path.join(tmp, 'reroute.svg')
    code, out = call(reroute, [src, e, '101>110', '102>111'], no_labels=True)
    check(code == 0, 'reroute.py with no label anywhere ends normally' + ('' if code == 0 else ' (%s):\n%s' % (code, out)))
    check('has no label' in out, 'reroute.py prints the "has no label" PROBLEM')
    check(os.path.exists(e) and arrows(e) == n0, 'reroute.py keeps every arrow')

    crossed = os.path.join(tmp, 'crossed.svg')                         # #103's two arrows on its right side, in the wrong order
    t = load(src)
    side = ports.groups(t)[(103, 'R')]
    (ports.reorder(t, side, key=lambda e: [-v for v in ports.far_key(e)]) or t).write(crossed)
    check(len(ports.crossing_pairs(load(crossed))) == 1, 'ports.reorder in the wrong order makes them cross')
    r = subprocess.run([sys.executable, os.path.join(HERE, 'check_diag.py'), crossed], capture_output=True, text=True)
    check(re.search(r'^WARN #103 -> #11\d and #103 -> #11\d: both on the R side of #103', r.stdout, re.M) is not None,
          'check_diag.py warns about two arrows of one side that cross')
    fixed = os.path.join(tmp, 'fixed.svg')
    code, out = call(ports, [crossed, fixed])
    check(code == 0 and os.path.exists(fixed) and not ports.crossing_pairs(load(fixed)),
          'ports.py (B, then A) leaves no two arrows of one side crossing' + ('' if code == 0 else ' (%s):\n%s' % (code, out)))
    check(os.path.exists(fixed) and arrows(fixed) == n0, 'ports.py keeps every arrow')
    if os.path.exists(fixed):
        r = subprocess.run([sys.executable, os.path.join(HERE, 'check_diag.py'), fixed], capture_output=True, text=True)
        check(re.search(r'^FAILS 0$', r.stdout, re.M) is not None, 'check_diag.py after ports.py: FAILS 0'
              + ('' if 'FAILS 0' in r.stdout else ':\n' + '\n'.join(l for l in r.stdout.splitlines() if l.startswith('FAIL'))))

    r = subprocess.run([sys.executable, os.path.join(HERE, 'check_diag.py'), c], capture_output=True, text=True)
    m = re.search(r'^FAILS (\d+)', r.stdout, re.M)
    check('Traceback' not in r.stderr and m is not None and int(m.group(1)) > 0,
          'check_diag.py on an overlapping box prints FAIL lines' + ('' if 'Traceback' not in r.stderr else ':\n' + r.stderr))
    r = subprocess.run([sys.executable, os.path.join(HERE, 'check_diag.py'), EXAMPLE], capture_output=True, text=True)
    check(r.returncode == 0 and re.search(r'^FAILS 0$', r.stdout, re.M) is not None, 'check_diag.py on the example: FAILS 0')


def checked(doc, tmp, name):
    """(FAILS, WARNS, stdout) of check_diag.py on the document, written to a file and checked by the command."""
    path = os.path.join(tmp, name)
    doc.write(path)
    r = subprocess.run([sys.executable, os.path.join(HERE, 'check_diag.py'), path], capture_output=True, text=True)
    num = lambda w: int(m.group(1)) if (m := re.search(r'^%s (\d+)$' % w, r.stdout, re.M)) else -1
    return num('FAILS'), num('WARNS'), r.stdout + r.stderr


def two_frames():
    """The example with its frame made tight (6px under #104) and a second frame, "returns", 72px under it: the scene of the grow and
    push tests. Returns (document, rect of the tight frame)."""
    doc = load(EXAMPLE)
    f = doc.frames()[0]
    x, y, w, h = dom.frame_rect(f)
    f[0].set('height', '433.5')
    below = dom.copy.deepcopy(f)
    dom.set_frame_rect(below, (x, 1100, w, 120))
    below[1].text = (below[1].text or '').replace('guest checkout', 'returns')
    below.set('data-name', 'returns')
    doc.frames_g.insert(list(doc.frames_g).index(f) + 1, below)
    return doc, (x, y, w, 433.5)


def by_construction(tmp):
    """One case per rule of the by-construction work: no render unless asked, same-frame arrows never leave their frame (the frame
    grows and pushes), add_nodes in a full frame, label room when a route is accepted, the spatial index, no stale state, the
    checker's FAIL and WARN."""
    import frames, spatial
    # 1. no script renders: render_region.py (and rsvg-convert) are called by nothing but render_region.py itself
    callers = [f for f in os.listdir(HERE) if f.endswith('.py') and f not in ('render_region.py', 'selftest.py')
               and re.search(r"'render_region\.py'|'rsvg-convert'", open(os.path.join(HERE, f), encoding='utf-8').read())]
    check(callers == [], '1. no script renders (%s)' % callers)
    # 2. an arrow between two boxes of one frame never leaves it; with no room the frame grows and the frame below moves as much
    doc, tight = two_frames()
    sc = model.scene(doc)
    check(route.route(sc, 104, 112, 'B', 'B') is None, '2. route() gives no path rather than leave the frame')
    d2 = doc.copy()
    p = model.new_arrow(d2, 104, 112, 'related', ('B', 'B'))
    res = model.route_arrows(d2, [p])
    sc2 = model.scene(d2)
    grown = sc2.frames[0][3] - tight[3]
    check(res.routed and grown > 0 and not reroute.leaves_frame(d2) and 'bottom' in str(res.grown),
          '2. an arrow walled in at the bottom edge: the frame grew %dpx on that side and the arrow stays inside it (%s)' % (grown, res.grown))
    gap0, gap1 = 1100 - tight[1] - tight[3], sc2.frames[1][1] - sc2.frames[0][1] - sc2.frames[0][3]
    check(1100 <= sc2.frames[1][1] <= 1100 + grown and gap1 >= min(gap0, frames.KEEP['ff']) - .5 and sc2.frames[0][3] == tight[3] + grown,
          '2. the frame below moved down only by what the gap did not absorb (frames.cascade_gap): gap %d -> %d (%s)' % (gap0, gap1, sc2.frames))
    f, w, out = checked(d2, tmp, 'grown.svg')
    check(f == 0, '2. check_diag.py after the push: FAILS 0' + ('' if f == 0 else ':\n' + out))
    # 2. push.keep_shapes: the arrows a growth cut keep their shape (stretched) where they stay valid; the rest are routed again
    import push as pushing
    k0 = load(EXAMPLE)
    g = frames.grow(k0, model.scene(k0).frames[0], 60, side='top')
    was = {p: dom.points(p) for p in g.cut}
    still = pushing.keep_shapes(k0, g, (0, -60))
    kept = [p for p in g.cut if p not in still]
    model.route_arrows(k0, model.take_out(k0, list(still), keep=list(still)))
    f, w, out = checked(k0, tmp, 'kept.svg')
    check(kept and all(len(route.straight(dom.points(p))) == len(route.straight(was[p])) for p in kept) and not model.invalid(k0) and f == 0,
          '2. push.keep_shapes: %d of %d cut arrows keep their bends, the rest routed again; nothing invalid, FAILS 0%s'
          % (len(kept), len(g.cut), '' if f == 0 else ':\n' + out))
    # 2. frames.inflate, each profile: the inflated frame keeps its crossings and orthogonality, no box changes size, a frame
    #    beside or below keeps its exact internal geometry (translated as a whole), nothing is routed
    ex = load(EXAMPLE)
    exf = model.scene(ex).frames[0]
    for grow_by, profile in (({'right': 120}, 'linear'), ({'bottom': 90}, 'graded'), ({'left': 40, 'right': 40, 'top': 30, 'bottom': 30}, 'linear'),
                             ({'top': 60}, 'edge')):
        t = ex.copy()
        push = frames.inflate(t, exf, grow_by, profile)
        check(len(push.cut) <= 1 and _inflate_ok(ex, t, exf), '2. frames.inflate %s %s: orthogonal, same crossings, boxes keep their size, '
              'what lies outside is translated' % (profile, grow_by))
    # 2. the cascade never leaves two frames overlapping, frames that touch both move
    check(_quiet(frames.selftest), '2. frames.selftest(): the cascade')
    # 3. add_nodes.py in a full frame, near a box: inside the frame (grown), in near's column, no overlap
    spec = os.path.join(tmp, 'spec.json')
    open(spec, 'w').write('{"repo": "acme/shop", "boxes": [{"num": 150, "state": "open", "title": "a new issue in a full frame", '
                          '"meta": "opened 2026-01-05 · still open", "new": true, "near": 103, "frame": "guest checkout"}], '
                          '"arrows": [{"from": 103, "to": 150, "kind": "follow-up"}]}')
    src, dst = os.path.join(tmp, 'full.svg'), os.path.join(tmp, 'added.svg')
    doc.write(src)
    code, out = call(add_nodes, [src, dst, spec])
    if code == 0 and os.path.exists(dst):
        sc3 = model.scene(load(dst))
        b = sc3.boxes.get(150)
        check(b is not None and route.holds(sc3.frames[0], b) and b[0] in (514.0, 514.0 + 260 + add_nodes.GAP_X, 990.5),
              '3. the new box is inside its grown frame, in or beside the column of `near` (%s)' % (b,))
        check(sc3.frames[1][1] > 1100 and not any(route.holds(sc3.frames[1], r) or _overlap(r, sc3.frames[1]) for r in [b]),
              '3. the frame below moved; the new box is not on it')
        need = sc3.frames[0][3] - tight[3]
        check(b is not None and need <= b[3] + frames.BOTTOM_PAD + 60, '3. the frame grew only by what the box needs (%dpx for a %dpx box)'
              % (need, b[3] if b else 0))
        f, w, out = checked(load(dst), tmp, 'added2.svg')
        check(f == 0, '3. check_diag.py after add_nodes.py: FAILS 0' + ('' if f == 0 else ':\n' + out))
    else:
        check(False, '3. add_nodes.py in a full frame ran (%s):\n%s' % (code, out))
    check(model.count_arrows(d2) == model.count_arrows(doc) + 1, '2. the push routed again every arrow it cut: none lost')
    # 2. move.py: a box moved below the bottom of its frame stays where it was asked to go; the frame grows to hold it, the frame
    #    below moves, the box keeps its frame in its data-frame
    src, dst = os.path.join(tmp, 'two.svg'), os.path.join(tmp, 'moved.svg')
    doc.write(src)
    code, out = call(move, [src, dst, '104@=,+60'])
    t2 = load(dst) if os.path.exists(dst) else None
    sc2 = model.scene(t2) if t2 is not None else None
    check(sc2 is not None and sc2.boxes[104][1] == 960.5 and route.holds(sc2.frames[0], sc2.boxes[104])
          and sc2.frames[1][1] > 1100 and svgmeta.boxes(t2)[104]['frame'] == 'guest checkout',
          '2. move.py below the frame bottom: the box stays at y 960.5, the frame grows, the frame below moves (%s)' % (sc2 and sc2.boxes[104],))
    if t2 is not None:
        f, w, out2 = checked(t2, tmp, 'moved2.svg')
        check(f == 0, '2. check_diag.py after that move: FAILS 0' + ('' if f == 0 else ':\n' + out2))
    # 2. move.py --grow on a bottom side is the same push
    code, out = call(move, [src, dst, '--grow', 'guest checkout:bottom:200'])
    f, w, out2 = checked(load(dst), tmp, 'grown2.svg')
    check(code == 0 and f == 0 and model.scene(load(dst)).frames[1][1] == 1300,
          '2. move.py --grow NAME:bottom:PX pushes the frame below' + ('' if f == 0 else ':\n' + out2))
    # 2. reroute.py routes one arrow at a time with the others drawn: no arrow ends invalid that was valid
    code, out = call(reroute, [src, dst, '--in-frame', 'guest checkout'])
    check(code == 0 and len(model.invalid(load(dst))) <= len(model.invalid(doc)),
          '2. reroute.py --in-frame leaves no new invalid arrow' + ('' if code == 0 else ':\n' + out))
    # 4. label room is a test on the path: the cheapest straight path has no room (a label just above it), the next one has
    sc4 = route.Scene({1: (0, 200, 100, 60), 2: (360, 200, 100, 60)}, labels=[(100, 190, 260, 30)], bounds=(-600, -600, 3000, 3000))
    cheap = route.route(sc4, 1, 2, '*', '*')
    got = route.route_labelled(sc4, 1, 2, 'follow-up')
    check(route.place_label(sc4, cheap, 'follow-up', shaft=route.LABEL_SHAFT) is None and got is not None and got[2]
          and got[0] != cheap, '4. the cheapest path has no room for the label; route_labelled takes the next that has (%s)' % (got,))
    # 4. a second chance tries K_RETRY candidates, not K_PATHS: an accept test that refuses all sees at most k of them
    seen_k: dict = {}
    for k in (None, route.K_RETRY):
        tried = seen_k[k] = []
        route.route(sc4, 1, 2, '*', '*', accept=lambda p, tried=tried: tried.append(p) and False, k=k)
    check(len(seen_k[route.K_RETRY]) <= route.K_RETRY < len(seen_k[None]),
          '4. route(k=K_RETRY) tries at most K_RETRY candidates (%d), fewer than K_PATHS (%d)' % (len(seen_k[route.K_RETRY]), len(seen_k[None])))
    # 4. a label is never put where hops.py will draw an arc: a vertical arrow crosses the straight path in the middle
    sc5 = route.Scene({1: (0, 200, 100, 60), 2: (300, 200, 100, 60)}, arrows=[[(200, -200), (200, 600)]], bounds=(-600, -600, 3000, 3000))
    lab = route.place_label(sc5, [(100, 230), (300, 230)], 'follow-up', shaft=route.LABEL_SHAFT)
    check(lab is None, '4. no label within 20px of the jump arc hops.py will draw (%s)' % (lab,))
    # 5. the spatial index answers like a full scan; _hit by the index equals a scan of every item
    check(_quiet(spatial.selftest), '5. spatial.selftest()')
    sc6 = model.scene(load(EXAMPLE))
    rnd = __import__('random').Random(3)
    differ = 0
    for _ in range(400):
        r = (rnd.uniform(0, 2000), rnd.uniform(150, 1100), rnd.uniform(30, 120), 18.0)
        full = route.Scene(dict(sc6.boxes), sc6.frames, list(sc6.labels), list(sc6.pills), list(sc6.arrows), sc6.bounds)
        if route._hit(r, sc6) != _hit_scan(r, full):
            differ += 1
    check(differ == 0, '5. route._hit by the index equals a scan of everything (%d of 400 differ)' % differ)
    # 6. no stale state: collapse.py (a box collapsed again keeps its arrows on it) and move.py (a box moved onto an arrow)
    src = os.path.join(tmp, 'c_in.svg')
    shutil.copy(EXAMPLE, src)
    dst = os.path.join(tmp, 'c_out.svg')
    code, out = call(collapse, [src, dst, '--set', '113=old checkout totals', '--set', '101=a new keyword line'])
    t6 = load(dst) if os.path.exists(dst) else None
    check(code == 0 and t6 is not None and not model.invalid(t6), '6. collapse.py leaves no invalid arrow (%s)' % (model.invalid(t6) if t6 is not None else out))
    dst = os.path.join(tmp, 'm_out.svg')
    rm = os.path.join(tmp, 'rm_out.svg')                    # --remove takes the box and every arrow into or out of it, in one run
    code, out = call(collapse, [src, rm, '--remove', '113', '--reason', 'test'])
    t6 = load(rm) if os.path.exists(rm) else None
    left = [svgmeta.arrow_of(p) for p in t6.arrows() if 113 in (svgmeta.arrow_of(p) or ())[:2]] if t6 is not None else None
    meta6 = svgmeta.read(t6) if t6 is not None else None
    check(code == 0 and t6 is not None and t6.box(113) is None and left == [] and not model.invalid(t6)
          and (meta6 is None or 113 in svgmeta.ignored_nums(meta6)),
          '6. collapse.py --remove drops the box, its arrows, and records it in "ignored" (%s)' % (left if t6 is not None else out))
    code, out = call(move, [src, dst, '104@700,880'])        # #104 onto the path of #103 -> #113 (not its own arrow)
    t6 = load(dst) if os.path.exists(dst) else None
    check(code == 0 and t6 is not None and not model.invalid(t6), '6. move.py routes again an arrow a moved box landed on (%s)'
          % (model.invalid(t6) if t6 is not None else out))
    # 7. a short label shaft is a WARN with its measure, not a FAIL; two boxes on top of each other are a FAIL
    t7 = load(EXAMPLE)
    lab7 = next(lb for lb in t7.labels() if dom.label_rect(lb)[:2] == (835.3, 286.5))
    dom.shift(lab7, 55, 0)                                   # the label 55px along its arrow, toward its tip
    f, w, out = checked(t7, tmp, 'short.svg')
    check(f == 0 and re.search(r'^WARN label \d+ at .* leaves \d+/\d+px of straight shaft', out, re.M) is not None,
          '7. a label with a short shaft: WARN with its measure, FAILS 0' + ('' if f == 0 else ':\n' + out))
    t8 = load(EXAMPLE)
    r122 = t8.box(122).find(dom.T('rect'))
    r122.set('x', '1444')
    r122.set('y', '420')                                     # the rect of #122 onto #121 (its texts stay: the overlap is the rect)
    f, w, out = checked(t8, tmp, 'boxes.svg')
    check(re.search(r'^FAIL boxes #121 and #122 overlap', out, re.M) is not None, '7. two boxes on top of each other: FAIL')


def room_cases(tmp):
    """One case per rule of the room work (push.py, dom.py layers): labels painted last, no arrow without a label (relaxed rules,
    then a push), a label that only fits relaxed is moved there by relabel, a detour opened by a one-sided push."""
    import push
    ex = load(EXAMPLE)
    # A. the labels layer painted before the arrows layer: check_diag.py fails it; a routed arrow's label always goes to the labels
    #    layer, which comes after the arrows
    early = ex.copy()
    early.root.remove(early.labels_g)
    early.root.insert(list(early.root).index(early.arrows_g), early.labels_g)
    f, w, out = checked(early, tmp, 'early.svg')
    check(re.search(r'^FAIL the labels layer comes before the arrows layer', out, re.M) is not None, 'A. labels painted before the paths: FAIL')
    f, w, out = checked(ex, tmp, 'ontop.svg')
    check(f == 0, 'A. the example, labels painted after the paths: FAILS 0' + ('' if f == 0 else ':\n' + out))
    t = ex.copy()
    first = t.arrows()[0]
    res = model.route_arrows(t, model.take_out(t, [first]))
    kids = list(t.root)
    check(res.routed and kids.index(t.labels_g) > kids.index(t.arrows_g) and all(lb in list(t.labels_g) for lb in t.labels())
          and t.label_of(t.arrow(dom.key(first))) is not None, 'A. model.route_arrows puts the label in the labels layer, naming its arrow')
    # B(a). relaxed: 20px, 8px and beside all fail (two labels block the places beside it); relaxed fits and covers nothing
    w8 = route.draw.label_width('follow-up')
    s8 = route.Scene({1: (0, 200, 100, 60), 2: (100 + w8 + 20, 200, 100, 60)}, labels=[(100, 196, 300, 20), (100, 244, 300, 20)],
                     bounds=(-600, -600, 3000, 3000))
    pts = [(100, 230), (100 + w8 + 20, 230)]
    lab = route.place_label_any(s8, pts, 'follow-up')
    check(route.place_label(s8, pts, 'follow-up', strict=False) is None and route.place_label_beside(s8, pts, 'follow-up') is None
          and lab is not None and lab[3] and not route._hit((lab[0] - w8 / 2, lab[1] - 9, w8, 18), s8, own=pts, pad=0, hop_pad=0, g=0),
          'B. a short arrow with no 8px place and no place beside: its label goes relaxed and covers nothing (%s)' % (lab,))
    # B(b). no place even relaxed: move.py puts #122 70px from #121; the room pass pushes a box until the label fits
    dst = os.path.join(tmp, 'tight.svg')
    src = os.path.join(tmp, 'ex.svg')
    ex.write(src)
    code, out = call(move, [src, dst, '122@1774,='])
    t = load(dst) if os.path.exists(dst) else None
    sc = model.scene(t) if t is not None else None
    gap = sc and sc.boxes[122][0] - sc.boxes[121][0] - sc.boxes[121][2]
    f, w, out2 = checked(t, tmp, 'tight2.svg') if t is not None else (-1, -1, '')
    check(code == 0 and sc is not None and gap > 70 and not push.needing_room(t) and f == 0 and 'PUSH room for the label of #121' in out
          and sc.boxes[122][2:] == (260.0, 122.0), 'B. an arrow with no room: its end boxes move apart (gap %s), it has a label, FAILS 0' % gap
          + ('' if code == 0 else ':\n' + out))
    # C. a label that has a place only relaxed (an arrow 6px from it) is moved there by relabel, not left where it sits badly
    t = ex.copy()
    a113 = t.arrow((113, 112, 'supersedes'))
    extra = route.draw.arrow([(1075, 763), (1075, 863)], 'related', 112, 113)
    extra.tail = '\n'
    t.arrows_g.insert(list(t.arrows_g).index(a113), extra)
    fixed_n, failed = model.relabel(t, hop_pad=route.LABEL_SHAFT)
    check(not any('no straight stretch' in why for *_, why in failed) and (113, 112, 'supersedes') not in push.needing_room(t),
          'C. relabel places a label relaxed when nothing else fits, and no label covers anything (%s)' % failed)
    # D. a detour round a column whose gap is too narrow: the probe goes through the gap; one side is pushed by the whole need
    col = {1: (0, 300, 100, 60), 2: (900, 300, 100, 60), 3: (400, -300, 160, 600), 4: (400, 328, 160, 600)}
    sc = route.Scene(dict(col), bounds=(-600, -600, 3000, 3000))
    far = route.route(sc, 1, 2, 'R', 'L')
    keep, route.BOXM = route.BOXM, 0
    probe = route.route(sc, 1, 2, 'R', 'L')
    route.BOXM = keep
    sets = push.detour_pushes(push.blockers(sc, probe, 1, 2))
    one = [c for c in sets if len(c) == 1 and c[0][0] == 4 and c[0][1] == 'bottom']
    ok = False
    if one:
        r = col[4]
        sc2 = route.Scene({**col, 4: (r[0], r[1] + one[0][0][2], r[2], r[3])}, bounds=(-600, -600, 3000, 3000))
        near = route.route(sc2, 1, 2, 'R', 'L')
        ok = near is not None and push._length(near) <= push.DETOUR_GAIN * push._length(far)
    check(ok, 'D. a gap too narrow: pushing the lower box down by the whole need opens a short path (%s; %s)' % (sets, far))
    # E. a detour round two frames whose gap holds no lane (20px: the router keeps route.FPROX from each border), each frame full of
    #    a box to 5px from its border (no lane inside either, even for the probe): the probe (PROBE_FPROX) runs down the gap; both
    #    frames are blockers (their boxes are not: they move with them); one frame moved away rigidly by the whole need opens a
    #    short path through the gap
    f1, f2 = (0, 0, 400, 500), (0, 520, 400, 500)
    fb = {1: (-300, 480, 100, 60), 2: (700, 480, 100, 60), 3: (20, 20, 360, 475), 4: (20, 525, 360, 475)}
    sc = route.Scene(dict(fb), [f1, f2], bounds=(-600, -600, 3000, 3000))
    far = route.route(sc, 1, 2, 'R', 'L')
    keep = route.BOXM, route.FPROX
    route.BOXM, route.FPROX = 0, push.PROBE_FPROX
    probe = route.route(sc, 1, 2, 'R', 'L')
    route.BOXM, route.FPROX = keep
    keys = [('f', 0), ('f', 1)]
    bl = push.blockers(sc, probe, 1, 2, keys)
    sets = push.detour_pushes(bl)
    one = [c for c in sets if len(c) == 1 and c[0][0] == ('f', 1) and c[0][1] == 'bottom']
    ok = False
    if one and far:
        d = one[0][0][2]
        sc2 = route.Scene({**fb, 4: (20, 525 + d, 360, 475)}, [f1, (0, 520 + d, 400, 500)], bounds=(-600, -600, 3000, 3000))
        near = route.route(sc2, 1, 2, 'R', 'L')
        ok = route.is_crazy(far) and near is not None and not route.is_crazy(near) and push._length(near) <= push.DETOUR_GAIN * push._length(far)
    check(ok, 'E. two frames whose gap holds no lane: both are blockers, one moved away by the whole need opens a short path (%s; %s)'
          % (bl, far))
    # E. push_box moves a frame rigidly: its boxes by the same vector, the frame and its title, and says so
    doc, _ = two_frames()
    box0 = doc.box_rects()
    fr0 = dom.frame_rect(doc.frames()[0])
    inside = [n for n, b in box0.items() if route.holds(fr0, b)]
    p = push.push_box(doc, ('f', 0), 'right', 40)
    box1 = doc.box_rects()
    check(inside and all(p.moved.get(n) == (40.0, 0.0) and box1[n][0] == box0[n][0] + 40 for n in inside)
          and dom.frame_rect(doc.frames()[0])[0] == fr0[0] + 40 and p.frames_moved and p.frames_moved[0][1:] == (40.0, 0.0),
          'E. push_box on a frame: the frame, its title and its boxes move 40px right together (%s)' % (p.frames_moved,))
    check(_quiet(push.selftest), 'B, D. push.selftest(): the cascade and reattach')


def next_to_cases(tmp):
    """add_nodes.py, a closing pull request for #103 in a frame whose column next to #103 is full (#112, #113) and whose spot under
    #103 is a little short (#104 too close): it lands next to #103 after a small push (no free spot elsewhere is taken), with no
    PROBLEM, every arrow kept, FAILS 0."""
    ex = load(EXAMPLE)
    ex.frames()[0][0].set('height', '560')                    # the frame with room at its bottom
    src, dst, spec = (os.path.join(tmp, n) for n in ('nt.svg', 'nt2.svg', 'nt.json'))
    ex.write(src)
    open(spec, 'w').write('{"repo": "acme/shop", "boxes": [{"num": 160, "state": "waiting", "title": "the fix for the checkout issue and '
                          'its tests", "meta": "opened 2026-01-06 · still open", "author": "dev", "near": 103, "frame": "guest checkout"}], '
                          '"arrows": [{"from": 103, "to": 160, "kind": "closed by"}]}')
    sc0 = model.scene(ex)
    code, out = call(add_nodes, [src, dst, spec])
    t = load(dst) if code == 0 and os.path.exists(dst) else None
    sc = model.scene(t) if t is not None else None
    b = sc and sc.boxes.get(160)
    moved = sc and {n: round(sc.boxes[n][1] - r[1]) for n, r in sc0.boxes.items() if n in sc.boxes and sc.boxes[n] != r}
    f, w, rep_ = checked(t, tmp, 'nt3.svg') if t is not None else (-1, -1, '')
    check(b is not None and add_nodes.next_to(b[:2], b[2], b[3], sc.boxes[103]) and 'PUSH room next to #103 for #160' in out
          and 'PROBLEM' not in out and moved and max(abs(v) for v in moved.values()) <= 100 and model.count_arrows(t) == model.count_arrows(ex) + 1
          and f == 0, 'I. a closing PR lands next to its issue after a small push (%s; moved %s)' % (b, moved)
          + ('' if f == 0 and code == 0 else ':\n' + out + rep_))


def assigned_cases(tmp):
    """assigned.py: the facts from search nodes (who assigned, when, the place and group rules of the settings; no place and no
    group without rules), union-find, and on the example a group of #100 and #120 (far apart): #120 lands in a row right of #100,
    the group frame holds both and no other box, the pills carry the settings' word and place, every arrow kept, FAILS 0; a second
    run moves nothing; clear() gives the `open` pills back."""
    import datetime, assigned, svg_state
    now = datetime.datetime(2026, 3, 10, tzinfo=datetime.timezone.utc)
    ago = lambda d: (now - datetime.timedelta(days=d)).strftime('%Y-%m-%dT%H:%M:%SZ')

    def node(num, actor, days, comments=(), state='OPEN'):
        return {'number': num, 'state': state,
                'timelineItems': {'nodes': [{'createdAt': ago(days), 'actor': {'login': actor}, 'assignee': {'login': 'me'}}]},
                'comments': {'nodes': [{'author': {'login': a}, 'createdAt': ago(1), 'body': b} for a, b in comments]}}
    nodes = [node(1, 'lead', 2, [('lead', 'Order: 2. Ship with #2.')]), node(2, 'lead', 3),
             node(3, 'me', 1), node(4, 'lead', 10), node(5, 'bob', 1), node(6, 'lead', 1, state='CLOSED'),
             node(7, 'lead', 1, [('bob', 'Ship with #8.')])]
    st = assigned.settings_of({'for': 'me', 'by': ['lead'], 'days': 7, 'word': 'NEXT', 'place': r'\bOrder:\s*(\d+)',
                               'group': r'Ship with\s+((?:#\d+(?:\s*(?:,|and)\s*)?)+)'})
    f = assigned.facts(nodes, st, now)
    bare = assigned.facts(nodes, {'for': 'me', 'by': ['lead']}, now)
    check(f['assigned'] == {1: 2, 2: None, 7: None} and f['groups'] == [[1, 2]]
          and bare['assigned'] == {1: None, 2: None, 7: None} and bare['groups'] == [],
          'J1. assigned.facts: assigned by a BY login in the window, open, not self; place and groups from the rules of the settings, '
          'only in BY comments; none without rules (%s; %s)' % (f, bare))
    try:
        assigned.settings_of({'for': 'me', 'place': r'Order: \d+'})
        no_group = False
    except ValueError:
        no_group = True
    check(assigned.union([[1, 2], [2, 3], [5, 6]]) == [[1, 2, 3], [5, 6]] and no_group,
          'J2. assigned.union joins groups that share an item; a rule without a group is refused')
    ex = load(EXAMPLE)
    n0 = model.count_arrows(ex)
    data = {'assigned': {'100': 1, '120': 1, '102': 3}, 'groups': [[100, 120]]}
    log, probs = [], []
    assigned.apply(ex, data, log, probs, st)
    r = ex.box_rects()
    gap = assigned.inner_gap(ex, [100, 120])
    words = {n: svg_state.kids(ex.box(n), 'text', 'pill')[0].text for n in (100, 102, 120)}
    f1, _, out = checked(ex, tmp, 'q1.svg')
    check(abs(r[120][1] - r[100][1]) < .5 and abs(r[120][0] - (r[100][0] + r[100][2] + gap)) < .5 and assigned.check(ex) == []
          and words == {100: 'NEXT 1', 102: 'NEXT 3', 120: 'NEXT 1'} and model.count_arrows(ex) == n0 and f1 == 0
          and 'next' in dom.plain(ex.box(120)).lower(),
          'J3. a group: #120 in a row right of #100, the frame holds both and no other box, pills in the settings\' word, FAILS 0 '
          '(%s; %s)' % (words, probs) + ('' if f1 == 0 else ':\n' + out))
    before = ex.box_rects()
    assigned.clear(ex)
    assigned.apply(ex, data, [], [], st)
    rows = sum(1 for e in ex.legend_g if e.get('data-legend') == 'assigned') if ex.legend_g is not None else 0
    check(ex.box_rects() == before and len(assigned.group_frames(ex)) == 1 and rows in (0, 3),
          'J4. a second run moves nothing and draws one group frame and the legend rows once (%d rows)' % rows)
    assigned.clear(ex)
    check(all(svg_state.pill_of(ex.box(n)) == 'open' for n in (100, 102, 120)) and assigned.groups_layer(ex) is None,
          'J5. assigned.clear gives the `open` pills back and takes the group layer out')
    assigned.save(ex, st, data)                              # a later run: both items closed, GitHub's open search finds no group
    closed = {'assigned': {}, 'groups': []}
    assigned.apply(ex, closed, [], [], st)
    check(svgmeta.read(ex) is not None and closed['groups'] == [[100, 120]] and len(assigned.group_frames(ex)) == 1,
          'J6. a group is history: its frame stays when its items are no longer open (%s)' % closed['groups'])


def finish_scope_cases(tmp):
    """model.finish makes room and straightens only for the arrows the call routed: #122 moved 70px from #121 with the push pass off
    (BBB_NO_PUSH), so #121 -> #122 has no room for its label (a whole-chart pass would push the boxes apart, case B); add_nodes.py
    then adds a box beside #100 and leaves #121, #122 and every old arrow as they were."""
    import push
    src, tight, dst, spec = (os.path.join(tmp, n) for n in ('fs.svg', 'fs1.svg', 'fs2.svg', 'fs.json'))
    shutil.copy(EXAMPLE, src)
    os.environ['BBB_NO_PUSH'] = '1'
    try:
        call(move, [src, tight, '122@1774,='])
    finally:
        del os.environ['BBB_NO_PUSH']
    t0 = load(tight) if os.path.exists(tight) else None
    open(spec, 'w').write('{"repo": "acme/shop", "boxes": [{"num": 170, "state": "open", "title": "a follow-up far from the rest", '
                          '"meta": "opened 2026-01-07 · still open", "near": 100, "frame": ""}], '
                          '"arrows": [{"from": 100, "to": 170, "kind": "follow-up"}]}')
    code, out = call(add_nodes, [tight, dst, spec])
    t = load(dst) if code == 0 and os.path.exists(dst) else None
    before = {dom.key(p): p.get('d') for p in t0.arrows()} if t0 is not None else {}
    after = {dom.key(p): p.get('d') for p in t.arrows()} if t is not None else {}
    b0, b1 = (t0.box_rects() if t0 is not None else {}), (t.box_rects() if t is not None else {})
    check(t0 is not None and (121, 122, 'closed by') in push.needing_room(t0) and t is not None and (100, 170, 'follow-up') in after
          and all(b1.get(n) == r for n, r in b0.items()) and after.get((121, 122, 'closed by')) == before.get((121, 122, 'closed by')),
          'J. add_nodes.py leaves an old arrow with no room for its label, and its boxes, as they were'
          + ('' if code == 0 else ':\n' + out))


def low_note_cases(tmp):
    """Rule of model.route_arrows: a low-importance arrow routed now whose path is crazy is not drawn: a note on its tail box and
    a "nopath" record; one a push cut (Pending.keep) and a stronger kind are drawn as always. route.CRAZY_OVERSHOOT -1 makes every
    path crazy, so the case does not hang on one picture's geometry."""
    ex = load(EXAMPLE)
    n0 = model.count_arrows(ex)
    keep = route.CRAZY_OVERSHOOT
    route.CRAZY_OVERSHOOT = -1
    try:
        t = ex.copy()
        res = model.route_arrows(t, [model.new_arrow(t, 122, 100, 'related')])
        t2 = ex.copy()
        res2 = model.route_arrows(t2, [model.new_arrow(t2, 122, 100, 'led to')])
        t3 = ex.copy()
        el = next(p for p in t3.arrows() if (dom.key(p) or ())[:2] == (111, 112))
        res3 = model.route_arrows(t3, model.take_out(t3, [el], keep=[el]))
    finally:
        route.CRAZY_OVERSHOOT = keep
    notes = [dom.visible(x) for x in t.box(122) if dom.tag(x) == 'text' and x.get('class') == 'note']
    linked = any(a.get('href', '').endswith('/100') for x in t.box(122) if x.get('class') == 'note' for a in x.iter(dom.T('a')))
    meta = svgmeta.read(t) or {}
    check(res.noted and res.noted[0][:3] == (122, 100, 'related') and model.count_arrows(t) == n0 and 'Related: #100.' in notes and linked
          and any((x['from'], x['to']) == (122, 100) and x['reason'].startswith(model.NOTED) for x in meta.get('nopath', [])),
          'H. a new related arrow with a crazy path: not drawn, "Related: #100." on #122, in nopath (%s)' % (res.noted,))
    check(not res2.noted and model.count_arrows(t2) == n0 + 1, 'H. a new led to arrow with the same path is drawn')
    check(not res3.noted and model.count_arrows(t3) == n0, 'H. a related arrow a push cut is routed again and drawn, never a note')


def resolved_cases(tmp):
    """svg_state.grey_resolved: a `blocked by` arrow whose blocker is closed or merged is grey, its label struck; one whose blocker is
    open keeps the normal style; idempotent; the blocker reopened gives the normal style back; check_diag.py sees no new FAIL or WARN."""
    import svg_state
    E = dom.E
    red, grey = route.draw.EDGE['blocked by'][0], route.draw.RESOLVED[0]

    def box(n, x, word):
        return dom.group({'id': 'n%d' % n}, [
            E('rect', {'x': x, 'y': 200, 'width': '260', 'height': '80', 'rx': '10', 'fill': '#f8e8e4', 'stroke': red, 'stroke-width': '1.6'}),
            E('text', {'class': 'pill', 'x': x + 220, 'y': 227, 'text-anchor': 'middle', 'style': 'fill:#f8e8e4'}, word)])

    def tiny(word2):                                    # #1 blocked by #2 (word2) and by #3 (open)
        root = E('svg', {}, text='\n', tail=None)
        root.append(E('defs', {}, children=[route.draw.marker_def('h-blocked', red)]))
        d = dom.Doc(root)
        for n, x, w in ((1, 100, 'open'), (2, 440, word2), (3, 900, 'open')):
            d.add_box(box(n, x, w))
        for pts, b, c in (([(200, 280), (200, 360), (570, 360), (570, 280)], 2, (385, 360)),
                          ([(300, 280), (300, 420), (1030, 420), (1030, 280)], 3, (665, 420))):
            el = route.draw.arrow(pts, 'blocked by', 1, b)
            d.add_arrow(el)
            d.add_label(route.draw.label('blocked by', c[0], c[1], None, el.get('id')))
        root.append(dom.group({'id': 'legend'}, [
            E('rect', {'x': '1300', 'y': '190', 'width': '500', 'height': '100', 'rx': '14', 'fill': '#fbfaf6', 'stroke': '#b9b3a8', 'stroke-width': '1.2'}),
            E('line', {'x1': '1316', 'y1': '226', 'x2': '1362', 'y2': '226', 'stroke': red, 'stroke-width': '1.9', 'marker-end': 'url(#h-blocked)'}),
            E('text', {'class': 'lgb', 'x': '1374', 'y': '230', 'style': 'font-size:12.5px'}, 'blocked by'),
            E('text', {'class': 'lg', 'x': '1500', 'y': '230', 'style': 'font-size:12px'}, 'A cannot finish until B is done'),
            E('line', {'x1': '1316', 'y1': '254', 'x2': '1362', 'y2': '254', 'stroke': '#6e6a64', 'stroke-width': '1.9', 'marker-end': 'url(#h-ref)'})]))
        d._index()
        return d
    g = tiny('merged')
    out = svg_state.grey_resolved(g)
    p12, p13 = g.arrow((1, 2, 'blocked by')), g.arrow((1, 3, 'blocked by'))
    l12, l13 = dom.label_parts(g.label_of(p12)), dom.label_parts(g.label_of(p13))
    leg = list(g.legend_g)
    check(out == [(1, 2)] and p12.get('stroke') == grey and p12.get('marker-end') == 'url(#h-resolved)' and p12.get('data-resolved') == '1'
          and p13.get('stroke') == red and p13.get('marker-end') == 'url(#h-blocked)' and p13.get('data-resolved') is None
          and 'line-through' in l12[1][0].get('style') and l12[0].get('stroke') == grey and 'line-through' not in l13[1][0].get('style')
          and any(m.get('id') == 'h-resolved' for m in g.root.iter(dom.T('marker')))
          and sum(1 for e in leg if e.get('data-legend') == 'resolved') == 3 and leg[0].get('height') == '128'
          and leg[-1].get('y1') == '282',                    # the legend row under it moved down one row
          'G. blocked by a merged #2: grey path, grey head, struck label; blocked by an open #3: normal; one legend row (%s)' % (out,))
    before = g.text()
    svg_state.grey_resolved(g)
    check(g.text() == before, 'G. grey_resolved is idempotent')
    next(t for t in g.box(2) if t.get('class') == 'pill').text = 'open'
    out = svg_state.grey_resolved(g)
    defs = g.root.find(dom.T('defs'))
    for m in [m for m in defs if m.get('id') == 'h-resolved']:
        defs.remove(m)                                       # the grey arrowhead def stays; the rest is as before
    check(out == [] and g.text() == tiny('open').text(), 'G. #2 reopened: every arrow, label and the legend as before')
    ex = load(EXAMPLE)                                       # the checker on a real picture: #121 blocked by #120, then #120 closed
    next(t for t in ex.box(120) if t.get('class') == 'pill' and t.text == 'open').text = 'closed'
    f0, w0, _ = checked(ex, tmp, 'res0.svg')
    out = svg_state.grey_resolved(ex)
    f1, w1, rep = checked(ex, tmp, 'res1.svg')
    check(out == [(121, 120)] and (f1, w1) == (f0, w0), 'G. check_diag.py: the grey arrow adds no FAIL or WARN (%s -> %s)' % ((f0, w0), (f1, w1))
          + ('' if (f1, w1) == (f0, w0) else ':\n' + rep))


def _inflate_ok(before, after, frame):
    """The invariants of frames.inflate between two documents: every arrow orthogonal; the same pairs of arrows cross, among the
    arrows that do not cross the frame border (one that does may take a corridor step); every box keeps its size; the boxes outside
    the frame moved by at most two amounts (pushed on one side, or not)."""
    import itertools

    def arrows_of(doc):
        return {dom.key(p)[:2]: route.straight(dom.points(p)) for p in doc.arrows() if dom.key(p)}
    a0, a1 = arrows_of(before), arrows_of(after)
    b0 = model.scene(before).boxes
    same_side = lambda k: route.holds(frame, b0[k[0]]) == route.holds(frame, b0[k[1]])   # an arrow across the border may take a step
    a0 = {k: v for k, v in a0.items() if same_side(k)}
    a1 = {k: v for k, v in a1.items() if k in a0}
    orth = all(abs(p[0] - q[0]) < .01 or abs(p[1] - q[1]) < .01 for pts in arrows_of(after).values() for p, q in zip(pts, pts[1:]))
    cross = lambda arr: {(u, v) for u, v in itertools.combinations(sorted(arr), 2)
                         if route._crossings(route.segments(arr[u]), route.segments(arr[v]))}
    b1 = model.scene(after).boxes
    sizes = all(b0[n][2:] == b1[n][2:] for n in b0)
    outside = {n: (b1[n][0] - b0[n][0], b1[n][1] - b0[n][1]) for n in b0 if not route.holds(frame, b0[n])}
    return orth and cross(a0) == cross(a1) and sizes and len(set(outside.values())) <= 2


def _quiet(fn):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn()


def _overlap(r, s):
    return r[0] < s[0] + s[2] and s[0] < r[0] + r[2] and r[1] < s[1] + s[3] and s[1] < r[1] + r[3]


def _hit_scan(rect, sc, pad=2, hop_pad=20, g=route.LABM):
    """route._hit as it was before the index: every item of the scene tested."""
    x, y, w, h = rect
    for (bx, by, bw, bh) in list(sc.boxes.values()) + list(sc.labels) + list(sc.pills):
        if bx - pad < x + w and bx + bw + pad > x and by - pad < y + h and by + bh + pad > y:
            return True
    for pts in sc.arrows:
        for o, c, lo, hi in route.segments(pts):
            if (o == 'h' and y - g < c < y + h + g and lo < x + w + g and hi > x - g) or (o == 'v' and x - g < c < x + w + g and lo < y + h + g and hi > y - g):
                return True
    return False


def main():
    if '--no-static' not in sys.argv:
        static()
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        passed = rules.selftest()                # True when every rule case passes
    check(passed, 'rules.selftest()' + ('' if passed else ':\n' + buf.getvalue()))
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        try:
            route.selftest()                     # exits 1 on a failure
            passed = True
        except SystemExit:
            passed = False
    check(passed, 'route.selftest() (%s router)' % os.environ.get('BBB_ROUTER', 'vis') + ('' if passed else ':\n' + buf.getvalue()))
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        passed = ovg.selftest()
    check(passed, 'ovg.selftest(): ' + buf.getvalue().strip())
    loop = [(0, 0), (-400, 0), (-400, 500), (300, 500)]
    check(reroute.crazier(loop, [(0, 0), (150, 0), (150, 500), (300, 500)]) and not reroute.crazier([(0, 0), (0, 500), (300, 500)], loop),
          'reroute.crazier: --improve never keeps a path that is crazy and crazier than the old one')
    check(model.no_label(model.Arrow(10, 11, 'closed by')) == '#10 closed by #11 has no label: no place on it or beside it',
          'model.no_label wording')
    with tempfile.TemporaryDirectory() as tmp:
        failure_paths(tmp)
        by_construction(tmp)
        room_cases(tmp)
        low_note_cases(tmp)
        next_to_cases(tmp)
        assigned_cases(tmp)
        finish_scope_cases(tmp)
        resolved_cases(tmp)
    print('selftest: %s' % ('OK' if not fails else '%d FAILED: %s' % (len(fails), '; '.join(f.split(':')[0] for f in fails))))
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
