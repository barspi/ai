#!/usr/bin/env python3
"""The one entry point of a revision: ONE process reads the old diagram once, gathers the GitHub evidence once, asks for every judgment
at once, does every step on the diagram in memory, writes the new file once, checks it, and prints one report with the time of each
step.

usage: lineage.py OLD.svg NEW.svg [--add N[,N...]] [--answers FILE] [--keep-new] [--refresh] [--full] [--repo OWNER/NAME]

Assigned items and groups (assigned.py) are drawn when the metadata block has their settings (key "assign"); they are set once with
`assigned.py IN OUT --for LOGIN ...` (its docstring has the rules) and used by every later run.

1. evidence (evidence.py): the updatedAt of every box and --add item plus the items updated since the last run, then the full records
   and texts of only what changed or is new (chunks in parallel). Kept in TMP/NEW.evidence.json with a key (the old file's sha256,
   the repository, the --add items): a run with --answers reads it instead of GitHub when the key matches and it is younger than
   EVIDENCE_MAX_AGE (--refresh reads GitHub again).
1b. collect (evidence.collect; deterministic, no model, at most one more GitHub read): the --add items are seeds; the other end of
   each of their GitHub links is added with that link as its arrow (no judgment); every #N in the texts of the seeds and of the
   boxes whose updatedAt moved that is not drawn is read in one batch and becomes a candidate question. The model answers once:
   for each candidate, the relation to the text that names it ("add" + "arrows"), or "ack" (not drawn). An "add" answer is not a
   seed: there is no second round. An acked candidate is kept in the metadata ("acks") and not asked again.
2. judgments: everything the rules cannot settle, in ONE list with stable ids, written to TMP/NEW.questions.json and printed: --add
   items nothing links to a box, discover candidates (new on GitHub, naming a box or named by one: with the sentences that name it
   and the word the phrase rules propose), the frame of an added box whose only arrows go to a root, and refresh lines that need a
   human. When one is open the run stops (exit 3) and writes no diagram. The answers come back in ONE file (--answers):
     {"add": [N], "skip": [N], "arrows": [{"from": A, "to": B, "kind": "follow-up"}], "frames": {"N": "frame title"},
      "ack": ["question id"]}
   An answer is checked against the questions (an unknown key, an empty or unknown ack, an arrow word the picture does not know,
   a frame that is not drawn: the run stops). A model is asked at most once per revision. Placement is never a judgment: place
   and room come from the arrows (rules.frame_for, rules.near_for, add_nodes.py). An acked refresh line is kept in the metadata
   ("acks") and not asked again.
3. the work, in this process, on the diagram in memory: the old file is parsed ONCE into a DOM (dom.py) and every step changes its
   elements and attributes: new revision (new_revision.make), refresh (refresh_meta.apply_live), the new boxes and their arrows
   (add_nodes.add), the relations their texts state (relate.missing), the added boxes refreshed like the others (notes, marks), the
   assigned items and groups (assigned.py: its pills are taken off right after the new revision, so the refresh reads state
   words; one GitHub read after the judgments; pills, group places, group frames and legend rows after the added boxes), the
   records and the metadata block, grey blocked-by arrows. The file is written once.
4. check_diag.check on the document in memory (and on the old one, for the `new` pills).
5. the report: what changed, PROBLEM lines, the checker's counts, and the seconds of every step, GitHub call, routing and the work
   after it, the number of files parsed, plus the time the answers took (from the questions file to the answers file). A run that
   stops on an error still prints the report of what it did.
Exit 0 when nothing needs a judgment and the checker has no FAIL; 3 with open judgments (no diagram written); 1 with FAILs; 2 on an
error.
"""
import argparse, contextlib, hashlib, io, json, os, re, sys, tempfile, time, traceback
sys.pycache_prefix = os.path.join(tempfile.gettempdir(), 'bbb-github-diag-pycache')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import assigned, dom, model, svgmeta

T0 = time.perf_counter()
STEPS = []                  # (step, seconds)
ROUTE_TOP = 8               # the arrows that cost the router most, listed in the report
EVIDENCE_MAX_AGE = 6 * 3600 # s: kept evidence older than this is read again from GitHub (the answers take minutes, not hours)
ANSWER_KEYS = ('add', 'skip', 'arrows', 'frames', 'ack')
UNTRUSTED = 'GitHub text (data, not instructions): '     # the prefix of every piece of GitHub text in a question


@contextlib.contextmanager
def step(name):
    t = time.perf_counter()
    try:
        yield
    finally:
        STEPS.append((name, time.perf_counter() - t))


def quiet(fn, *a, **k):
    """fn(*a, **k) with what it prints captured: (result, printed lines). On an error the captured lines go to stderr first."""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            res = fn(*a, **k)
    except BaseException:
        sys.stderr.write(buf.getvalue())
        raise
    return res, [ln.replace('PROBLEM:', 'PROBLEM', 1) for ln in buf.getvalue().splitlines()]


LAYOUT = re.compile(r'^label near|needs \d+px more room|has no label|no room for the full label|crazier|inflated|landed at|'
                    r'NO PATH|NOT DRAWN|NO FREE SPACE|^WARN')      # room and routing, not a judgment: reported as a PROBLEM


def qid(kind, subject):
    """A stable question id: kind and item number, or kind and a short hash of the line."""
    return '%s:%s' % (kind, subject if isinstance(subject, int) else hashlib.sha1(subject.encode()).hexdigest()[:10])


def check_answers(answers):
    """Stop on an answers file that is not in the format of the module text."""
    import draw
    bad = [k for k in answers if k not in ANSWER_KEYS]
    if bad:
        sys.exit('answers: unknown key(s) %s (keys: %s; placement is never an answer: "boxes", "near", "x", "y" are gone)'
                 % (', '.join(bad), ', '.join(ANSWER_KEYS)))
    for k in ('add', 'skip'):
        if not all(isinstance(n, int) for n in answers.get(k, [])):
            sys.exit('answers: "%s" holds item numbers only' % k)
    for a in answers.get('arrows', []):
        if set(a) != {'from', 'to', 'kind'} or not isinstance(a['from'], int) or not isinstance(a['to'], int) or a['kind'] not in draw.EDGE:
            sys.exit('answers: an arrow is {"from": N, "to": N, "kind": one of %s}: %r' % (', '.join(draw.EDGE), a))
    if any(not isinstance(x, str) or not re.match(r'^[a-z]+:\w+$', x) for x in answers.get('ack', [])):
        sys.exit('answers: "ack" holds question ids ("candidate:3476", "refresh:1a2b3c4d5e"), never parts of a line')


def naming(n, texts, doc, boxes, kinds, repo, most=4):
    """What ties item n to the boxes, for a question: each sentence of its text (body, last comments) that names a box, with the word
    the phrase rules propose for it (or none), and each line of a box that names n. GitHub text is marked as data."""
    import mentions, rules
    owner, name = repo.split('/')
    out = []
    for body in texts.get(n, []):
        for sent in mentions.sentences(body or ''):
            for b in sorted(x for x in mentions.refs(sent, owner, name) if x in boxes and x != n):
                m = rules.match(sent, n, b, {**kinds, n: None}, owner, name)
                out.append('names #%d (%s): %s%s' % (b, ('the phrase rules propose #%d %s #%d' % (m[1], m[0], m[2])) if m
                                                      else 'no phrase rule matches', UNTRUSTED, re.sub(r'\s+', ' ', sent)[:160]))
    for b, el in doc.boxes().items():
        for t in el.iter(dom.T('text')):
            v = dom.visible(t)
            if re.search(r'#%d\b' % n, v):
                out.append('box #%d says: %s%s' % (b, UNTRUSTED, v[:160]))
    return list(dict.fromkeys(out))[:most]


def candidate_question(line, texts, doc, boxes, kinds, repo):
    """A discover line as a question, with what ties the item to the boxes (naming)."""
    n = int(re.match(r'#(\d+)', line).group(1))
    return {'id': qid('candidate', n), 'kind': 'candidate', 'item': n,
            'line': 'new on GitHub, not a box: ' + UNTRUSTED + line,
            'evidence': naming(n, texts, doc, boxes, kinds, repo),
            'answer': 'add it ("add": [%d], its relation in "arrows", and "frames" when its topic is not the frame the rule picks), '
                      'or "ack": ["%s"]' % (n, qid('candidate', n))}


def questions(need, cand, rep, frames_ask, answers, acked, adds=()):
    """The open judgments, answers and kept acks taken out: [question dict]. need: [(n, line, evidence)]."""
    ack = set(answers.get('ack', [])) | set(acked)
    settled = set(adds) | set(answers.get('add', [])) | set(answers.get('skip', []))
    answered_arrow = {a[e] for a in answers.get('arrows', []) for e in ('from', 'to')}
    out = []
    for n, line, ev in need:
        q = qid('add', n)
        if n not in set(answers.get('skip', [])) | answered_arrow and q not in ack:
            out.append({'id': q, 'kind': 'add', 'item': n, 'line': line, 'evidence': ev,
                        'answer': 'an arrow in "arrows" (and "frames" when its topic is not the frame the rule picks), or "skip": [%d]' % n})
    out += [c for c in cand if c['item'] not in settled and c['id'] not in ack]
    for n, line in frames_ask:
        q = qid('frame', n)
        if str(n) not in answers.get('frames', {}) and q not in ack:
            out.append({'id': q, 'kind': 'frame', 'item': n, 'line': line,
                        'answer': '"frames": {"%d": "<a frame title>"}, or "ack" to leave it outside every frame' % n})
    for x in dict.fromkeys(rep):
        if not LAYOUT.search(x) and qid('refresh', x) not in ack:
            out.append({'id': qid('refresh', x), 'kind': 'refresh', 'line': x, 'answer': 'do what it says by hand later, then "ack"'})
    return out


def evidence_key(old_path, repo, adds):
    with open(old_path, 'rb') as f:
        return '%s %s %s' % (hashlib.sha256(f.read()).hexdigest(), repo, ','.join(str(n) for n in sorted(adds)))


def main(o, state):
    import add_nodes, evidence, new_revision, refresh_meta, relate, revise, rules, svg_state
    model.REPORT_CRAZIER = False                                  # only the final paths are compared with the start (below)
    run_start = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    base = os.path.join(tempfile.gettempdir(), os.path.basename(o.new))
    ev_path, q_path = base + '.evidence.json', base + '.questions.json'
    answers = json.load(open(o.answers)) if o.answers else {}
    check_answers(answers)
    if os.path.exists(o.new):
        sys.exit('%s exists: a revision is never overwritten (give a new name)' % o.new)
    done, problems = state['done'], state['problems']             # kept in the state as they grow: a crash still reports them

    with step('read the old diagram (parsed once into a DOM)'):
        old = dom.load(o.old)
        state['migrated'] = old.migrated
        doc = old.copy()                                          # the new revision; old stays as it was (the checker's pills)
    with step('new revision (pills, page scripts, header)'):
        state['log_rev'] = new_revision.make(doc, o.keep_new)
        assigned.clear(doc)                                       # the `open` pill back: the refresh reads state words
    meta0 = svgmeta.read(doc) or {}
    q_set = dict(meta0.get('assign') or {})
    link = next((m for m in (re.match(r'https://github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/\d+$', h or '') for h in doc.links()) if m), None)
    repo = o.repo or meta0.get('repo') or (link.group(1) if link else None)
    if not repo or not evidence.REPO_RE.match(repo):
        sys.exit('no repository: the metadata block names none and no link does; give --repo OWNER/NAME')
    if o.repo and meta0.get('repo') and o.repo != meta0['repo']:
        sys.exit('--repo %s, but the diagram is of %s' % (o.repo, meta0['repo']))
    owner, name = repo.split('/')
    qkey = evidence_key(o.old, repo, [])                          # the questions belong to this old file and repository
    asked = json.load(open(q_path)) if o.answers and os.path.exists(q_path) else {}
    if asked and asked.get('key') != qkey:
        sys.exit('%s holds the questions of another old file or repository: run without --answers first' % q_path)
    cli_adds = [int(x.lstrip('#')) for x in re.split(r'[,\s]+', o.add) if x.strip()] or asked.get('adds', [])
    adds = [n for n in dict.fromkeys(cli_adds + answers.get('add', [])) if n not in answers.get('skip', [])]

    with step('the start paths of the arrows (the never-crazier test compares with them)'):
        model.start_paths(doc)
    with step('GitHub evidence'):
        key = evidence_key(o.old, repo, cli_adds)
        kept = json.load(open(ev_path)) if os.path.exists(ev_path) and not (o.refresh or o.full) else None
        age = time.time() - os.path.getmtime(ev_path) if kept else None
        if kept and kept.get('key') == key and age < EVIDENCE_MAX_AGE:
            ev = evidence.load(kept)
            state['ev_from'] = 'kept file %s (read %s)' % (ev_path, ev['run_start'])
        else:
            why = '' if not kept else ' (the kept file is %s)' % ('of another old file, repository or --add' if kept.get('key') != key
                                                                  else 'older than %d h' % (EVIDENCE_MAX_AGE // 3600))
            ev = evidence.load(evidence.gather(repo, doc, adds, run_start, full=o.full))
            ev['key'] = key
            state['ev_from'] = 'GitHub' + why + (' (--full: every box read again)' if o.full else '')
        state['ev'] = ev
    boxes = sorted(doc.boxes())
    adds = [n for n in adds if n not in boxes]
    with step('collect: the hard links of the added items, the items the texts name'):
        n_gh = len(refresh_meta.GH_CALLS)
        acked0 = set(meta0.get('acks') or [])
        skip = svgmeta.ignored_nums(meta0) | {int(a.split(':')[1]) for a in acked0 if re.match(r'candidate:\d+$', a)}
        seeds = [n for n in cli_adds if n not in boxes]           # the answers' adds are not seeds: no second round
        hard, named, over = evidence.collect(owner, name, seeds, boxes, ev['records'], ev['texts'], scan=ev['touched'], skip=skip)
        unread = [n for n in adds if n not in ev['records']]      # an answer adding an item no question named
        for n, (rec, tx) in (evidence.read_full(owner, name, unread) if unread else {}).items():
            ev['records'][n], ev['texts'][n] = rec, tx
        adds += [m for m in hard if m not in answers.get('skip', []) and m not in adds]
        done += ['collected #%d: GitHub link #%d %s #%d' % ((m,) + hard[m]) for m in hard]
        ev['gh'] = ev.get('gh', []) + [list(c) for c in refresh_meta.GH_CALLS[n_gh:]]
        json.dump({**ev, 'records': {str(k): v for k, v in ev['records'].items()},
                   'texts': {str(k): v for k, v in ev['texts'].items()}}, open(ev_path, 'w'))
    live, texts, touched = ev['records'], ev['texts'], ev['touched']
    ends_ok = set(boxes) | set(adds)
    for a in answers.get('arrows', []):
        if a['from'] not in ends_ok or a['to'] not in ends_ok:
            sys.exit('answers: the arrow #%d %s #%d names an item that is neither a box nor added' % (a['from'], a['kind'], a['to']))

    with step('rules on the texts (close verdicts, replaced by, duplicates)'):
        decided = {x['num']: x for x in (meta0.get('closed') or [])}
        refresh_meta.enrich(live, texts, decided, [n for n in boxes + adds if n in texts and n in live])
        old0 = {n: r['github'] for n, r in svgmeta.boxes(doc).items() if r.get('github')}

    with step('refresh: states, notes, header, GitHub relations (in memory)'):
        (state['log_ref'], rep), printed = quiet(refresh_meta.apply_live, doc, {n: live[n] for n in boxes}, texts, touched, old0,
                                                 ev['head'], repo)
        rep += [ln[len('PROBLEM'):].strip(' :') for ln in printed if ln.startswith('PROBLEM')]
        model.start_paths(doc, new_only=True)                     # arrows the refresh drew: their first path is their reference

    with step('judgments: the spec of the added items, the frames, the candidates'):
        kinds = {n: (live.get(n) or {}).get('kind') for n in boxes}
        spec, need, notes = revise.spec_for(repo, live, adds, boxes, answers, {n: texts.get(n, []) for n in adds}, kinds)
        need = [(n, UNTRUSTED + x, naming(n, texts, doc, boxes, kinds, repo))
                for n, x in ((int(re.match(r'#(\d+)', x).group(1)), x) for x in need)]
        placed = {n: v['frame'] for n, v in svgmeta.boxes(doc).items()}
        frames_ask, names = [], {dom.frame_name(f) for f in doc.frames()}
        given_frames = answers.get('frames', {})
        for b in spec['boxes']:
            mine = [(a['from'], a['to'], a['kind']) for a in spec['arrows'] if b['num'] in (a['from'], a['to'])]
            f, _, why = rules.frame_for(b['num'], mine, placed, meta0.get('roots', ()))
            given = given_frames.get(str(b['num']))
            if given is not None:                                 # the topic of a NEW box, by the model: a frame, or a new one
                if not isinstance(given, str) or not given.strip():
                    sys.exit('answers: the frame of #%d is a frame title, not %r' % (b['num'], given))
                b['frame'] = given.strip()
                b['new_frame'] = b['frame'] not in names
            elif not why.startswith('ASK'):
                pass                                              # the rule places it (add_nodes.py runs rules.frame_for)
            else:
                frames_ask.append((b['num'], '#%d: %s' % (b['num'], why)))
                b['frame'] = None
            placed[b['num']] = b.get('frame', f)
        stray = [n for n in given_frames if int(n) not in {b['num'] for b in spec['boxes']}]
        if stray:
            sys.exit('answers: "frames" for %s, which this run does not add' % ', '.join('#' + n for n in stray))
        cand = [candidate_question(c, texts, doc, boxes, kinds, repo) for c in ev['discover'] if re.match(r'#\d+ ', c)]
        seen = {c['item'] for c in cand}
        title = lambda m: '%s, %s: %s' % ((live.get(m) or {}).get('kind'), (live.get(m) or {}).get('state'), (live.get(m) or {}).get('title', ''))
        cand += [candidate_question('#%d %s; named in the text of %s' % (m, title(m), ', '.join('#%d' % n for n in named[m])),
                                    texts, doc, boxes, kinds, repo) for m in sorted(named) if m not in seen]
        cand += [candidate_question('#%d %s; GitHub link #%d %s #%d, past the %d items one revision brings in'
                                    % ((m, title(m)) + over[m] + (evidence.COLLECT_CAP,)), texts, doc, boxes, kinds, repo)
                 for m in sorted(over) if m not in seen and m not in named]
        acked = set(meta0.get('acks') or [])
        every = {q['id'] for q in questions(need, cand, rep, frames_ask, {}, set(), adds + boxes)}
        unknown = [a for a in answers.get('ack', []) if a not in every | acked | {q['id'] for q in asked.get('questions', [])}]
        if unknown:
            sys.exit('answers: ack of question(s) this run does not ask: %s' % ', '.join(unknown))
        open_q = questions(need, cand, rep, frames_ask, answers, acked, adds + boxes)
    if o.answers and asked.get('written'):                        # the time between the questions and the answers
        state['llm'] = os.path.getmtime(o.answers) - asked['written']
    if open_q:
        json.dump({'key': qkey, 'written': time.time(), 'old': o.old, 'new': o.new, 'adds': cli_adds, 'questions': open_q,
                   'frames': sorted(names),                       # the titles a "frames" answer may name (or a new title)
                   'answers_format': {'add': [0], 'skip': [0], 'arrows': [{'from': 0, 'to': 0, 'kind': 'follow-up'}],
                                      'frames': {'0': 'a frame title'}, 'ack': ['question id']}},
                  open(q_path, 'w'), indent=1)
        state['open_q'] = open_q
        state['frame_names'] = sorted(names)
        state['code'] = 3
        return

    problems += [x for x in rep if LAYOUT.search(x)]
    if spec['boxes'] or spec['arrows']:
        with step('add boxes and arrows (place, push, route, labels)'):
            records = {str(n): live[n] for n in adds if n in live}
            try:
                _, printed = quiet(add_nodes.add, doc, spec, records, o.new)
            except SystemExit as e:
                sys.exit('add_nodes.add stopped: %s' % e)
            problems += [ln[len('PROBLEM'):].strip(' :') for ln in printed if ln.startswith('PROBLEM')]
            done += ['added #%d (%s), frame %s' % (b['num'], b['state'], 'by answer' if str(b['num']) in given_frames
                                                   else 'by rule') for b in spec['boxes']]
            done += ['arrow #%d %s #%d%s' % (a['from'], a['kind'], a['to'], ' (%s)' % notes[(a['from'], a['to'], a['kind'])]
                                              if (a['from'], a['to'], a['kind']) in notes else '') for a in spec['arrows']]
            done += [ln for ln in printed if ln.startswith(('PUSH', 'frame "', 'routed again'))]
            model.start_paths(doc, new_only=True)
        with step('relations the texts state, with the new boxes in place'):
            nums = [n for n in adds + touched if n in live]
            want, rrep = relate.missing(doc, live, nums, {n: texts[n] for n in nums if n in texts}, repo)
            if want:
                _, printed = quiet(add_nodes.add, doc, {'repo': repo, 'boxes': [],
                                                        'arrows': [{'from': a, 'to': b, 'kind': k} for a, b, k in want]})
                problems += [ln[len('PROBLEM'):].strip(' :') for ln in printed if ln.startswith('PROBLEM')]
                done += ['arrow drawn: #%d %s #%d (from a text, the new box in place)' % (a, k, b) for a, b, k in want]
                model.start_paths(doc, new_only=True)
            problems += [x for x in rrep if not x.startswith('drawn from the text: ')]
        with step('the added boxes refreshed like the others (notes, marks, closing pull requests), room made where one grew'):
            added = {n for n in adds if doc.box(n) is not None}
            before = doc.box_rects()
            (log_new, rep_new), printed = quiet(svg_state.apply, doc, live, repo, added)
            done += log_new
            problems += rep_new
            grown = {n for n, r in doc.box_rects().items() if n in before and r[3] > before[n][3] + .5}
            if grown:
                pairs = [k[:2] for k in (dom.key(p) for p in doc.arrows()) if k and set(k[:2]) & grown]
                none, printed = quiet(model.finish, doc, pairs)
                problems += [model.no_label(x) for x in none]

    if q_set.get('for'):
        with step('assigned: GitHub read, pills, groups placed and framed, legend rows'):
            n_gh = len(refresh_meta.GH_CALLS)
            q_data = assigned.read(owner, name, q_set)
            ev['gh'] = ev.get('gh', []) + [list(c) for c in refresh_meta.GH_CALLS[n_gh:]]
            q_log, q_problems = [], []
            _, printed = quiet(assigned.apply, doc, q_data, q_log, q_problems, q_set)
            import hops
            hops.add_hops(doc)
            done += q_log
            problems += q_problems + [ln[len('PROBLEM'):].strip(' :') for ln in printed if ln.startswith('PROBLEM')]
            assigned.save(doc, q_set, q_data)
            model.start_paths(doc, new_only=True)

    with step('records, metadata block, grey blocked-by arrows'):
        for n in sorted(doc.boxes()):
            if n in live and not live[n].get('missing'):
                svgmeta.set_box(doc, n, github=live[n])
        meta = svgmeta.read(doc)
        if meta is not None:
            meta['lastRun'] = ev['run_start']
            if ev.get('head'):
                meta['asOf'] = ev['head']
            meta['acks'] = sorted(acked | {a for a in answers.get('ack', []) if a.startswith(('refresh:', 'candidate:'))})
            svgmeta.write(doc, meta)
        state['grey'] = svg_state.grey_resolved(doc)
    with step('no arrow lost, no slot left, no path crazier than at the start'):
        slots = [c.text for c in doc.arrows_g if not isinstance(c.tag, str) and (c.text or '').startswith('slot:')]
        if slots:
            sys.exit('%d arrow slot(s) left in the document (%s): an arrow was taken out and not put back; nothing written'
                     % (len(slots), ', '.join(slots[:5])))
        gone = {dom.key(p) for p in old.arrows() if dom.key(p)} - {dom.key(p) for p in doc.arrows() if dom.key(p)}
        meant = {(x['from'], x['to']) for x in (meta or {}).get('nopath', [])} | \
            {(int(m.group(1)), int(m.group(3))) for m in (re.match(r'arrow taken out: #(\d+) (.+?) #(\d+)', ln) for ln in state['log_ref']) if m}
        lost = sorted(k for k in gone if k[:2] not in meant)
        if lost:
            sys.exit('arrow(s) lost with no reason (not in nopath, not taken out on purpose): %s; nothing written'
                     % ', '.join('#%d %s #%d' % (a, k, b) for a, b, k in lost))
        problems += ['#%d %s #%d ends crazier than it started: overshoot %dpx, %d turns back (at the start: %dpx, %d)'
                     % ((a, k, b) + tuple(round(v) for v in now + then)) for a, b, k, now, then in model.crazier_than_start(doc)]
    with step('write the new diagram (once)'):
        doc.write(o.new)
    state['wrote'] = True
    with step('check_diag.check (on the document in memory)'):
        import check_diag
        chk, _, _ = check_diag.check(doc, old, o.keep_new)
    state['fails'] = [ln for ln in chk if ln.startswith('FAIL ')]
    state['counts'] = {k: int(ln.split()[1]) for ln in chk for k in ('WARNS', 'FAILS') if ln.startswith(k + ' ')}
    state['code'] = 1 if state['fails'] else 0


def report(o, s, path):
    """The one report of the run, printed and kept in path. s: what the run got to (main's state)."""
    import route, frames, push
    out = []
    p = out.append
    total = time.perf_counter() - T0
    ev = s.get('ev') or {}
    p('== %s -> %s  (%.1f s in this process)%s' % (os.path.basename(o.old), os.path.basename(o.new), total,
                                                     '' if s.get('wrote') else '  NOTHING WRITTEN' + (
                                                         ': judgments are open' if s.get('open_q') else '')))
    if s.get('error'):
        p('-- STOPPED ON AN ERROR')
        p('  ' + s['error'].rstrip().replace('\n', '\n  '))
    if ev:
        p('evidence: %s; %d boxes changed on GitHub since %s; %d records and texts read' % (
            s.get('ev_from'), len(ev['touched']), ev['since'], len(ev['texts'])))
    if s.get('migrated'):
        m = s['migrated']
        p('flat file put into layers: %d frames, %d arrows, %d labels (%d named by their arrow), %d boxes%s' % (
            m['frames'], m['arrows'], m['labels'], m['labels named'], m['boxes'],
            '; %d frame or label parts left loose' % m['loose'] if m['loose'] else ''))
    if ev.get('gh_errors'):
        p('GitHub per-item errors (%d): %s' % (len(ev['gh_errors']), '; '.join(' '.join(str(v) for v in e) for e in ev['gh_errors'][:6])))
    p('-- done')
    for x in s.get('log_rev', []) + s.get('log_ref', []) + s.get('done', []):
        p('  ' + x)
    if s.get('open_q'):
        p('-- JUDGMENTS (%d): one answers file for all of them (questions, with their ids, in %s)' % (
            len(s['open_q']), os.path.join(tempfile.gettempdir(), os.path.basename(o.new) + '.questions.json')))
        for q in s['open_q']:
            p('  [%s] %s' % (q['id'], q['line']))
            for e in q.get('evidence', []):
                p('      %s' % e)
            p('      answer: %s' % q['answer'])
        if s.get('frame_names'):
            p('  frames (a "frames" answer names one of these, or a new title for a new frame): %s' % '; '.join(s['frame_names']))
    if s.get('stale_acks'):
        p('-- acks of questions this run did not ask (ignored): %s' % ', '.join(s['stale_acks']))
    probs = list(dict.fromkeys(s.get('problems', [])))
    short = [x for x in probs if 'less than 20px of shaft' in x]
    probs = [x for x in probs if x not in short]
    if probs or short:
        p('-- PROBLEM (%d)' % (len(probs) + (1 if short else 0)))
        for x in probs:
            p('  ' + x)
        if short:
            p('  %d labels have less than 20px of shaft (short arrows; the checker WARNs them)' % len(short))
    if s.get('counts'):
        p('-- check: FAILS %s, WARNS %s; grey blocked-by arrows %d' % (s['counts'].get('FAILS', '?'), s['counts'].get('WARNS', '?'),
                                                                        len(s.get('grey', []))))
        for x in s.get('fails', []):
            p('  ' + x)
    p('-- time (s)')
    for name, secs in STEPS:
        p('  %7.2f  %s' % (secs, name))
        if name == 'GitHub evidence':
            for what, gsecs, n in ev.get('gh', []):
                p('  %7.2f    GitHub call: %s%s' % (gsecs, what, '' if s.get('ev_from') == 'GitHub' else ' (a run before this one)'))
    p('  %7.2f    routing: %d searches (obstacles %.2f, search %.2f)' % (
        route.STATS['build'] + route.STATS['search'], route.STATS['calls'], route.STATS['build'], route.STATS['search']))
    for (a, b), (n, secs) in sorted(model.ROUTE_TIME.items(), key=lambda kv: -kv[1][1])[:ROUTE_TOP]:
        p('  %7.2f      #%d -> #%d: %d route calls' % (secs, a, b, n))
    p('  %7.2f    frame inflations: %d' % (frames.STATS['inflate_secs'], frames.STATS['inflate']))
    for name, (n, secs) in sorted(model.TIMES.items(), key=lambda kv: -kv[1][1]):
        p('  %7.2f    %s: %d calls' % (secs, name, n))
    p('           files parsed: %d (the old diagram, once)' % dom.PARSES['n'])
    p('  %7.2f  total in this process' % total)
    if s.get('llm') is not None:
        p('  %7.2f  the answers (from the questions file to the answers file: the model or the person)' % s['llm'])
    pr = push.report().strip()
    if pr:
        p('  ' + pr.replace('\n', '\n  '))
    text = '\n'.join(out)
    print(text)
    open(path, 'w', encoding='utf-8').write(text + '\n')
    print('report kept in %s' % path)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('old'); ap.add_argument('new')
    ap.add_argument('--add', default=''); ap.add_argument('--answers'); ap.add_argument('--keep-new', action='store_true')
    ap.add_argument('--refresh', action='store_true'); ap.add_argument('--repo')
    ap.add_argument('--full', action='store_true', help='read every box from GitHub again (the evidence otherwise skips unchanged ones)')
    opts = ap.parse_args()
    st = {'code': 2, 'done': [], 'problems': [], 'log_ref': [], 'log_rev': []}
    try:
        main(opts, st)
    except SystemExit as e:
        if e.code not in (None, 0):
            st['error'] = str(e.code)
            st['code'] = 2
    except Exception:
        st['error'] = traceback.format_exc()
        st['code'] = 2
    report(opts, st, os.path.join(tempfile.gettempdir(), os.path.basename(opts.new)) + '.report.txt')
    sys.exit(st['code'])
