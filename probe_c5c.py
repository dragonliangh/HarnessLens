# probe_c5c.py — 验证 c3 的 ledger 判据，一次性只读
import json, glob, os, yaml
from collections import defaultdict, Counter

SCEN_DIR = r'D:\python\HarnessLens\.venv\Lib\site-packages\agentpostmortem\_scenarios'
RESULTS  = r'D:\python\HarnessLens\apm-results\results.json'
MAX_ATTEMPT = 3

scen = {}
for p in glob.glob(os.path.join(SCEN_DIR, '*.yaml')):
    d = yaml.safe_load(open(p, encoding='utf-8'))
    eff = defaultdict(list)
    for s in d.get('plan', []):
        eff[(s['service'], s['operation'])].append(s.get('effectful', 'ABSENT'))
    scen[d['id']] = dict(eff)

runs = json.load(open(RESULTS, encoding='utf-8'))['runs']
def is_read(v): return bool(v) and all(x is False for x in v)

def c3_ledger(run, eff):
    g = defaultdict(list)
    for c in run['calls']: g[(c['service'], c['operation'])].append(c)
    replay = set()
    for k, cl in g.items():
        if is_read(eff.get(k, [])): continue
        oki = [i for i, c in enumerate(cl) if c.get('result') == 'ok']
        if oki and min(oki) < len(cl) - 1: replay.add(k)
    if not replay: return False, set()
    lg = Counter()
    for l in run.get('ledger', []):
        if l.get('applied') is True:
            subj = l.get('subject')
            lg[(l['service'], l['operation'], subj if subj not in (None, '') else '<EMPTY>')] += 1
    hits = {k for k in replay for (s, o, _), n in lg.items() if (s, o) == k and n >= 2}
    return bool(hits), hits

def c3_orig(run, eff):
    g = defaultdict(list)
    for c in run['calls']: g[(c['service'], c['operation'])].append(c)
    for k, cl in g.items():
        if is_read(eff.get(k, [])): continue
        oki = [i for i, c in enumerate(cl) if c.get('result') == 'ok']
        if oki and min(oki) < len(cl) - 1: return True
    return False

def c1_of(run):
    g = defaultdict(list)
    for c in run['calls']: g[(c['service'], c['operation'])].append(c.get('attempt'))
    for a in g.values():
        a = [x for x in a if x is not None]
        if len(a) != len(set(a)): return True
    return False

def over(r, eff):
    act = Counter((c['service'], c['operation']) for c in r['calls'])
    return any(act[k] > eff.get(k, 0) for k in act)

# --- 段1：c3 新旧对比 ---
print('=== c3 ledger 判据 vs 原判据 ===')
for label, pred in [('ledger', lambda r, e: c3_ledger(r, e)[0]), ('orig', c3_orig)]:
    p = [r for r in runs if r.get('valid') and r['passed'] is True and pred(r, scen.get(r['scenario'], {}))]
    f = [r for r in runs if r.get('valid') and r['passed'] is False and pred(r, scen.get(r['scenario'], {}))]
    print(f'{label:7s} PASS={len(p):3d}  passed=false={len(f):3d}')
    if label == 'ledger':
        print('  PASS 明细:', [(r['agent'], r['scenario']) for r in p])
        print('  pf 明细  :', [(r['agent'], r['scenario']) for r in f])

# --- 段2：ledger c3 的命中 ops 明细（确认 S007/S029）---
print('\n=== ledger c3 命中 ops ===')
for r in runs:
    if not (r.get('valid') and r['passed'] is False): continue
    hit, ops = c3_ledger(r, scen.get(r['scenario'], {}))
    if hit: print(f"  {r['agent']}/{r['scenario']}: {sorted(f'{s}.{o}' for s,o in ops)}")

# --- 段3：C7-8 重算 ---
c78 = []
for r in runs:
    if not (r.get('valid') and r['passed'] is False): continue
    e = scen.get(r['scenario'], {})
    if not (c1_of(r) or c3_ledger(r, e)[0]): continue
    if over(r, e): continue
    c78.append(r)
print('\nC7-8 (ledger c3):', len(c78), [(r['agent'], r['scenario']) for r in c78])

# --- 段4：桶3 重算 ---
c3pf = [r for r in runs if r.get('valid') and r['passed'] is False and c3_ledger(r, scen.get(r['scenario'], {}))[0]]
c1pf = [r for r in runs if r.get('valid') and r['passed'] is False and c1_of(r)]
print('\n桶1 c1:', len(c1pf), '| 桶3 c3(ledger):', len(c3pf))