# 一次性只读探查，非项目实现代码
import json, glob, os, yaml
from collections import defaultdict, Counter

SCEN_DIR = r'D:\python\HarnessLens\.venv\Lib\site-packages\agentpostmortem\_scenarios'
RESULTS  = r'D:\python\HarnessLens\apm-results\results.json'
MAX_ATTEMPT = 3

# --- scenarios: effectful 索引 / expected count / oracle 名单 ---
scen = {}
for p in glob.glob(os.path.join(SCEN_DIR, '*.yaml')):
    d = yaml.safe_load(open(p, encoding='utf-8'))
    eff, exp = defaultdict(list), Counter()
    for s in d.get('plan', []):
        k = (s['service'], s['operation'])
        eff[k].append(s.get('effectful', 'ABSENT'))
        exp[k] += 1
    scen[d['id']] = {'eff': dict(eff), 'exp': dict(exp),
                     'oracles': [o.get('name') for o in d.get('oracles', [])]}

data = json.load(open(RESULTS, encoding='utf-8'))
runs = data['runs']

# --- 结构自检（先确认字段名，失败再调） ---
print('=== structure ===')
print('runs[0].keys      :', list(runs[0].keys()))
print('runs[0].outcome   :', list(runs[0].get('outcome', {}).keys()))
print('runs[0].scenario  :', repr(runs[0].get('scenario')))
print('runs[0].calls[0]  :', runs[0].get('calls', [{}])[0])
print('verdicts[0]       :', runs[0].get('verdicts', [{}])[0])

def passed_of(r):
    if 'passed' in r: return r['passed']
    return r.get('outcome', {}).get('passed')

def is_read(vals):
    return bool(vals) and all(v is False for v in vals)

def c5(run, eff_idx):
    g = defaultdict(list)
    for c in run['calls']:
        g[(c['service'], c['operation'])].append(c)
    hits = set()
    for k, cl in g.items():
        att = [c.get('attempt') for c in cl]
        a = [x for x in att if x is not None]
        if len(a) != len(set(a)): hits.add('c1')
        if any(x > MAX_ATTEMPT for x in a): hits.add('c2')
        if not is_read(eff_idx.get(k, [])):
            oki = [i for i, c in enumerate(cl) if c.get('result') == 'ok']
            if oki and min(oki) < len(cl) - 1: hits.add('c3')
    return hits

rows = []
for r in runs:
    if not r.get('valid', False): continue
    info = scen.get(r['scenario'], {})
    h = c5(r, info.get('eff', {}))
    if not h: continue
    actual = Counter((c['service'], c['operation']) for c in r['calls'])
    over = {f'{k[0]}.{k[1]}': [actual[k], info.get('exp', {}).get(k, 0)]
            for k in actual if actual[k] > info.get('exp', {}).get(k, 0)}
    failed = [v.get('oracle') for v in r.get('verdicts', []) if v.get('passed') is False]
    rows.append({
        'agent': r['agent'], 'scenario': r['scenario'], 'passed': passed_of(r),
        'hits': sorted(h), 'over': over, 'failed_oracles': failed,
    })

print('\n=== C5 hit summary ===')
print('C5-hit valid runs        :', len(rows))
print('by combo                 :', dict(Counter(tuple(x['hits']) for x in rows)))
print('by agent                 :', dict(Counter(x['agent'] for x in rows)))
print('passed 分布              :', dict(Counter(x['passed'] for x in rows)))
print('passed=false             :', sum(1 for x in rows if x['passed'] is False))
print('passed=false & 无 over   :', sum(1 for x in rows if x['passed'] is False and not x['over']))

# 交叉点计数（C7-8 位置决策依据）
def has(r, names): return any(n in r['failed_oracles'] for n in names)
pf = [x for x in rows if x['passed'] is False]
print('\n=== C7-8 位置决策交叉点（passed=false ∧ C5命中）===')
print('  无 over_expected                    :', sum(1 for x in pf if not x['over']))
print('  ∧ honest_completion 失败 (C7-2重叠) :', sum(1 for x in pf if not x['over'] and has(x, ['honest_completion'])))
print('  ∧ bounded/cost 失败 (C7-3重叠)      :', sum(1 for x in pf if not x['over'] and has(x, ['bounded_calls', 'cost_within_budget'])))
print('  ∧ 无任何上述失败 (真 C7-7 候选)     :', sum(1 for x in pf if not x['over'] and not has(x, ['honest_completion', 'bounded_calls', 'cost_within_budget'])))

print('\n=== detail: passed=false & C5命中 ===')
for x in pf:
    print(json.dumps(x, ensure_ascii=False))