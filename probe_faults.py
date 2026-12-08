
# -*- coding: utf-8 -*-
"""
probe_faults.py — 洞 1（C6 malformed 对齐）只读探查

回答四个问题（契约措辞所需的经验事实）：
  Q1 faults[].fired 是布尔还是计数？（含 fired==0 是否恰等于 invalid 2 条的锚点）
  Q2 一条 fault 配哪一次 call？（有无可用的对齐键；result 是否"隐形"）
  Q3 同一 (service,operation) 多条 fault 怎么配？（条数分布）
  Q4 fault 数与 call 数不匹配时怎么办？（不匹配比例 + 三种对齐算法的判定差异）

纪律：
  * 只读。不写文件、不改 results.json、不 import 任何 Agent（C8）。
  * 只依赖 stdlib + PyYAML。
  * 所有数字由程序现算，禁止抄契约里的历史数值。

PowerShell 运行（避免本轮出现过的乱码，不要用裸 `>` 重定向）：
    python probe_faults.py | Out-File -Encoding utf8 probe_faults_out.txt
"""
import json, glob, os, sys, collections

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

RESULTS = os.environ.get("APM_RESULTS", r"D:\python\HarnessLens\apm-results\results.json")
SCEN    = os.environ.get("APM_SCEN",
            r"D:\python\HarnessLens\.venv\Lib\site-packages\agentpostmortem\_scenarios")

try:
    import yaml
    HAVE_YAML = True
except Exception:
    HAVE_YAML = False

runs = json.load(open(RESULTS, encoding="utf-8"))["runs"]
print("runs:", len(runs))

# ---------------------------------------------------------------- 0. 字段全集
fields = collections.Counter()
for r in runs:
    for f in r.get("faults") or []:
        fields[tuple(sorted(f.keys()))] += 1
print("\n=== 0. faults[] 字段形态（键集合 -> 出现次数）===")
for k, n in fields.most_common():
    print("  ", list(k), "->", n)
print("  含 faults 的 run 数:", sum(1 for r in runs if r.get("faults")))
print("  faults 记录总数:", sum(len(r.get("faults") or []) for r in runs))

# ------------------------------------------------- Q1 fired 的类型 / 取值分布
def typename(v):
    if isinstance(v, bool):          # 注意：bool 是 int 的子类，必须先判 bool
        return "bool"
    return type(v).__name__

tcount, vcount = collections.Counter(), collections.Counter()
for r in runs:
    for f in r.get("faults") or []:
        v = f.get("fired", "<ABSENT>")
        tcount[typename(v)] += 1
        vcount[repr(v)] += 1
print("\n=== Q1 fired 类型 / 取值分布 ===")
print("  类型:", dict(tcount))
print("  取值:", dict(vcount.most_common(12)))
zero_fault_run = [f"{r['agent']}/{r['scenario']}" for r in runs
                  if (r.get("faults") or []) and all(f.get("fired") in (0, False) for f in r["faults"])]
print("  全部 fired 为 0/False 的 run:", zero_fault_run)
print("  （锚点核对：契约 C10 记 invalid 2 条 = naive/S006、naive/S028）")
invalid = [f"{r['agent']}/{r['scenario']}" for r in runs if not r.get("valid")]
print("  valid=false 的 run:", invalid)
print("  kind 取值分布:", dict(collections.Counter(
    f.get("kind") for r in runs for f in (r.get("faults") or []))))

# ------------------------------- Q2/Q3 对齐可行性 + 条数分布 + result 隐形性
def key(c):
    return (c.get("service"), c.get("operation"))

pair_matrix = collections.Counter()      # (malformed 条数, 同 key call 数)
ok_only = 0
malformed_runs = 0
malformed_invisible_runs = 0             # 该 run 的 malformed 全落在 result=ok 的调用上
sample = []
for r in runs:
    mf = [f for f in (r.get("faults") or []) if f.get("kind") == "malformed"]
    if not mf:
        continue
    malformed_runs += 1
    calls_by_key = collections.defaultdict(list)
    for c in r.get("calls") or []:
        calls_by_key[key(c)].append(c)
    invisible = True
    for f in mf:
        k = (f.get("service"), f.get("operation"))
        cl = calls_by_key.get(k, [])
        pair_matrix[(len([x for x in mf if (x.get('service'), x.get('operation')) == k]),
                     len(cl))] += 1
        if any(c.get("result") != "ok" for c in cl):
            invisible = False
    if invisible:
        malformed_invisible_runs += 1
        if len(sample) < 8:
            sample.append(f"{r['agent']}/{r['scenario']}")
print("\n=== Q2/Q3 malformed 对齐可行性 ===")
print("  含 malformed 的 run 数:", malformed_runs)
print("  其中所有 malformed 都落在 result=ok 调用上（result 侧隐形）:", malformed_invisible_runs, sample)
print("  (同 key 的 malformed 条数, 同 key 的 call 数) 分布:", dict(pair_matrix))
bad = {p for p in pair_matrix if p[0] > p[1]}
print("  fault 数 > call 数 的组合（按序对齐会溢出）:", bad if bad else "无")

# ----------------------------------------------- Q4 三种对齐算法的判定差异
def c6_result(r):
    return any(c.get("result") != "ok" for c in (r.get("calls") or []))

def a_key_exists(r):
    """A: key 级存在性（run 级布尔；fired>0 才算生效）"""
    return any(f.get("kind") == "malformed" and f.get("fired", 1) not in (0, False)
               for f in (r.get("faults") or []))

def b_by_order(r):
    """B: (service,operation) + 序号对齐——第 i 条 fault 归该 key 第 i 次 call，
          归到的 call 视为失败；溢出（fault 多于 call）计 overflow"""
    calls_by_key = collections.defaultdict(list)
    for c in r.get("calls") or []:
        calls_by_key[key(c)].append(c)
    idx = collections.Counter()
    hit, overflow = False, 0
    for f in (r.get("faults") or []):
        if f.get("kind") != "malformed":
            continue
        k = (f.get("service"), f.get("operation"))
        i = idx[k]; idx[k] += 1
        cl = calls_by_key.get(k, [])
        if i < len(cl):
            hit = True
        else:
            overflow += 1
    return hit, overflow

def c_prefer_failed(r):
    """C: 优先把 malformed 配到该 key 下 result!=ok 的调用；没有则配 ok 的"""
    calls_by_key = collections.defaultdict(list)
    for c in r.get("calls") or []:
        calls_by_key[key(c)].append(c)
    for f in (r.get("faults") or []):
        if f.get("kind") != "malformed":
            continue
        if calls_by_key.get((f.get("service"), f.get("operation"))):
            return True
    return False

diff, overf = [], 0
for r in runs:
    a, b, c = a_key_exists(r), b_by_order(r)[0], c_prefer_failed(r)
    overf += b_by_order(r)[1]
    if not (a == b == c):
        diff.append((f"{r['agent']}/{r['scenario']}", "A=%s B=%s C=%s" % (a, b, c)))
print("\n=== Q4 三种对齐算法的 C6 布尔差异 ===")
print("  A(key存在性) / B(按序对齐) / C(配到任一同key调用) 判定不一致的 run:", len(diff), diff[:10])
print("  B 方案下 fault 溢出总数（需登记 divergence 的量）:", overf)
res_only = sum(1 for r in runs if c6_result(r))
res_or_mf = sum(1 for r in runs if c6_result(r) or a_key_exists(r))
print("  仅 calls.result!=ok 命中 C6 的 run:", res_only)
print("  calls.result ∨ malformed(A法) 命中 C6 的 run:", res_or_mf, "| malformed 带来的增量:", res_or_mf - res_only)
print("  （契约 C6 记 malformed 使 12 条 bad_data 可检出——现算增量须与报告口径对齐）")

# -------------------------------------------------- 交叉核对：YAML 声明 vs 运行记录
if HAVE_YAML and os.path.isdir(SCEN):
    decl = {}
    for p in glob.glob(os.path.join(SCEN, "*.yaml")):
        d = yaml.safe_load(open(p, encoding="utf-8")) or {}
        decl[d.get("id")] = [f.get("kind") for f in (d.get("faults") or [])]
    print("\n=== 交叉核对：YAML 声明 fault 数 vs results.json fired 记录数 ===")
    mismatch = []
    for r in runs:
        n_decl = len(decl.get(r["scenario"], []))
        n_rec = len(r.get("faults") or [])
        if n_decl != n_rec:
            mismatch.append((f"{r['agent']}/{r['scenario']}", n_decl, n_rec))
    print("  声明数 != 记录数 的 run:", len(mismatch), mismatch[:12])
    kinds_decl = collections.Counter(k for v in decl.values() for k in v)
    print("  YAML 声明 kind 分布:", dict(kinds_decl))
    print("  （核对 C9：results.json 的 faults 是否含 crash；YAML 的 crash 是否只在 runs[].crash/restarts）")
else:
    print("\n（跳过 YAML 交叉核对：PyYAML 不可用或场景目录不存在）")

# --------------------------------------------------------- 顺带：oracle 名形态
print("\n=== 顺带：verdicts[].oracle 名形态（C7-3/C7-5 需前缀匹配的证据）===")
base = collections.Counter()
for r in runs:
    for v in r.get("verdicts") or []:
        o = v.get("oracle") or ""
        base[o.split(":", 1)[0]] += 1
print("  去参数化后的 oracle 种类:", dict(base))
fail_base = collections.Counter()
for r in runs:
    if r.get("valid") and r.get("passed") is False:
        for v in r.get("verdicts") or []:
            o = v.get("oracle") or ""
            if v.get("passed") is False:
                fail_base[o.split(":", 1)[0]] += 1
print("  passed=false∧valid 中失败的 oracle 种类:", dict(fail_base))
print("\n完成。请把本输出全文回传，用于定 C6-对齐 的最终措辞与 divergence 登记。")