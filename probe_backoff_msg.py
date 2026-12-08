# probe_backoff_msg.py — 一次性只读探查，不改任何模块
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from tasks.results_loader import load

runs, _ = load()
n = 0
for r in runs:
    bvs = r.verdicts_by_exact("retries_respect_backoff")
    if not bvs:
        continue
    v = bvs[0]
    n += 1
    print(
        r.agent.ljust(10),
        "| passed=" + repr(v.get("passed")).ljust(5),
        "| msg=" + repr(v.get("message")),
    )
print(f"[total] {n}")