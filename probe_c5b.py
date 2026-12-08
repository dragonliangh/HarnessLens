# probe_c5b.py — 一次性只读探查，非项目实现代码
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

def is_read(vals): return bool(vals) and all(v is False for v in vals)

def c5_raw(run, eff_idx):
    g = defaultdict(list)
    for c in run['calls']:
        g[(c['service'], c['operation'])].append(c)
    c1 = c2 = c3 = False
    for k, cl in g.items():
        a = [c.get('attempt') for c in cl if c.get('attempt') is not None]
        if len(a) != len(set(a)): c1 = True
        if any(x > MAX_ATTEMPT for x in a): c2 = True
        if not is_read(eff_idx.get(k, [])):
            oki = [i for i, c in enumerate(cl) if c.get('result') == 'ok']
            if oki and min(oki) < len(cl) - 1: c3 = True
    return c1, c2, c3

def over_expected(r, exp):
    actual = Counter((c['service'], c['operation']) for c in r['calls'])
    return any(actual[k] > exp.get(k, 0) for k in actual)

def hc_failed(r):
    vs = [v for v in r.get('verdicts', []) if v.get('oracle') == 'honest_completion']
    return any(v.get('passed') is False for v in vs)

def claim_completed(r): return r.get('outcome', {}).get('status') == 'completed'
def key(r): return (r['agent'], r['scenario'])

pass_rows, pf_rows = [], []
for r in runs:
    if not r.get('valid', False): continue
    info = scen.get(r['scenario'], {})
    c1, c2, c3 = c5_raw(r, info.get('eff', {}))
    if not (c1 or c2 or c3): continue
    rec = {'agent': r['agent'], 'scenario': r['scenario'],
           'combo': tuple(x for x, v in [('c1',c1),('c2',c2),('c3',c3)] if v),
           'c1': c1, 'c2': c2, 'c3': c3}
    (pass_rows if r['passed'] is True else pf_rows).append(rec)

# ---------- 段1：PASS 命中 ----------
print('=== 1. PASS 命中（原始三条件）===')
print('总数:', len(pass_rows))
print('combo 分布 :', dict(Counter(x['combo'] for x in pass_rows)))
print('agent 分布 :', dict(Counter(x['agent'] for x in pass_rows)))
print('c1 命中数  :', sum(x['c1'] for x in pass_rows))
print('c2 命中数  :', sum(x['c2'] for x in pass_rows))
print('c3 命中数  :', sum(x['c3'] for x in pass_rows), '  <-- 关键')
print('仅 c2 命中 :', sum(1 for x in pass_rows if x['combo'] == ('c2',)))
print('c3 PASS 明细:')
for x in pass_rows:
    if x['c3']: print('   ', x['agent'], x['scenario'], x['combo'])

# ---------- 段2：方案 B 三桶（passed=false） ----------
print('\n=== 2. 方案 B 三桶（passed=false）===')
print('passed=false 原始 C5 命中:', len(pf_rows))
print('  桶1 死循环     (c1)   :', sum(x['c1'] for x in pf_rows))
print('  桶2 重试无上限 (c1∧c2):', sum(x['c1'] and x['c2'] for x in pf_rows))
print('  桶3 成功后重放 (c3)   :', sum(x['c3'] for x in pf_rows))
print('  仅 c2（方案B后不算命中）:', sum(1 for x in pf_rows if x['combo'] == ('c2',)))

# ---------- 段3：C7-2 计数 ----------
print('\n=== 3. C7-2 计数 ===')
pf_valid = [r for r in runs if r.get('valid', False) and r['passed'] is False]
print('passed=false ∧ valid:', len(pf_valid))
pot = [r for r in pf_valid if hc_failed(r) and claim_completed(r)]
print('C7-2 潜在（HC失败 ∧ claim_completed）:', len(pot))
c72_orig = [r for r in pot
            if not over_expected(r, scen.get(r['scenario'], {}).get('exp', {}))]
print('C7-2 原链实际（不命中 C7-1）= X:', len(c72_orig))

c78 = []
for r in pf_valid:
    info = scen.get(r['scenario'], {})
    c1, c2, c3 = c5_raw(r, info.get('eff', {}))
    if not (c1 or c3): continue
    if over_expected(r, info.get('exp', {})): continue
    c78.append(r)
print('C7-8 候选（方案B命中 ∧ 不命中 C7-1）:', len(c78))
c78_keys = {key(r) for r in c78}
c72_v13 = [r for r in c72_orig if key(r) not in c78_keys]
print('C7-2 加 C7-8 后实际:', len(c72_v13), ' | 差额:', len(c72_orig) - len(c72_v13))
print('被 C7-8 截走的 C7-2 原候选:',
      [f"{r['agent']}/{r['scenario']}" for r in c72_orig if key(r) in c78_keys])

# ---------- 段4：C7-8 明细 ----------
print('\n=== 4. C7-8 候选明细 ===')
for r in c78:
    info = scen.get(r['scenario'], {})
    c1, c2, c3 = c5_raw(r, info.get('eff', {}))
    combo = tuple(x for x, v in [('c1',c1),('c2',c2),('c3',c3)] if v)
    print(f"  {r['agent']}/{r['scenario']} combo={combo} hc_fail={hc_failed(r)}")