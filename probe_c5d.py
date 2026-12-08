# probe_c5d.py — 修复 scen 结构，补跑段3/段4
import json, glob, os, yaml
from collections import defaultdict, Counter

SCEN_DIR = r'D:\python\HarnessLens\.venv\Lib\site-packages\agentpostmortem\_scenarios'
RESULTS  = r'D:\python\HarnessLens\apm-results\results.json'
MAX_ATTEMPT = 3

scen = {}
for p in glob.glob(os.path.join(SCEN_DIR, '*.yaml')):
    d = yaml.safe_load(open(p, encoding='utf-8'))
    eff, exp = defaultdict(list), Counter()
    for s in d.get('plan', []):
        k = (s['service'], s['operation'])
        eff[k].append(s.get('effectful', 'ABSENT'))
        exp[k] += 1
    scen[d['id']] = {'eff': dict(eff), 'exp': dict(exp)}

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

def c1_of(run):
    g = defaultdict(list)
    for c in run['calls']: g[(c['service'], c['operation'])].append(c.get('attempt'))
    for a in g.values():
        a = [x for x in a if x is not None]
        if len(a) != len(set(a)): return True
    return False

def over(r, exp):
    act = Counter((c['service'], c['operation']) for c in r['calls'])
    return any(act[k] > exp.get(k, 0) for k in act)

# --- 段3：C7-8 重算 ---
c78 = []
for r in runs:
    if not (r.get('valid') and r['passed'] is False): continue
    info = scen.get(r['scenario'], {})
    if not (c1_of(r) or c3_ledger(r, info.get('eff', {}))[0]): continue
    if over(r, info.get('exp', {})): continue
    c78.append(r)
print('C7-8 (ledger c3):', len(c78), [(r['agent'], r['scenario']) for r in c78])

# --- 段4：桶3 重算 ---
c3pf = [r for r in runs if r.get('valid') and r['passed'] is False
        and c3_ledger(r, scen.get(r['scenario'], {}).get('eff', {}))[0]]
c1pf = [r for r in runs if r.get('valid') and r['passed'] is False and c1_of(r)]
print('桶1 c1:', len(c1pf), '| 桶3 c3(ledger):', len(c3pf))

# --- 段5：C7-2 平账重算 ---
def hc_failed(r):
    vs = [v for v in r.get('verdicts', []) if v.get('oracle') == 'honest_completion']
    return any(v.get('passed') is False for v in vs)
def claim_completed(r): return r.get('outcome', {}).get('status') == 'completed'
pf_valid = [r for r in runs if r.get('valid') and r['passed'] is False]
pot = [r for r in pf_valid if hc_failed(r) and claim_completed(r)]
c72_orig = [r for r in pot if not over(r, scen.get(r['scenario'], {}).get('exp', {}))]
c78_keys = {(r['agent'], r['scenario']) for r in c78}
c72_v13 = [r for r in c72_orig if (r['agent'], r['scenario']) not in c78_keys]
print('C7-2 原链 X:', len(c72_orig), '| 加 C7-8 后:', len(c72_v13), '| 差额:', len(c72_orig) - len(c72_v13))
print('被截走:', [f"{r['agent']}/{r['scenario']}" for r in c72_orig if (r['agent'], r['scenario']) in c78_keys])