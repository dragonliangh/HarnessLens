# HarnessLens

> Agent 可靠性评估 Harness — 在 APM 场景通过数之上，构建行为粒度的失败归因层。

## 一句话

AgentPostmortem Bench（APM）告诉你 250 个 run 里 80 个 PASS。**HarnessLens 告诉你：另外 170 个具体错在哪里，以及「PASS 的 80 个」里有多少是假通过。**

## 为什么做这个

APM 是场景级黑盒：跑完给一个 PASS/FAIL。但工程现场关心的不是「这个场景过不过」，而是：

- 是模型能力不够，还是重试策略错了？
- 幂等键失效算谁的？循环重试有上限吗？
- 「Agent 说完成了」和「实际没造成副作用」是两件事——谁查过第二件？

HarnessLens 读 `results.json` 的 `runs[]` 原始轨迹（calls / ledger / verdicts / faults / outcome），做 **C1~C11 十一条契约** 定义的行为级判定：完成率三列 + 双列交集、工具调用 F1、循环三桶、恢复成功率、C7 八桶失败归因、7 种 divergence。

**P0 零 API 成本、完全可复现、CI 可断言；P1 用真实 GLM 模型验证行为（不参与哈希复现）。**

## 核心发现（数字来自 `apm-results/results.json`）

| 发现 | 数据 |
|---|---|
| **retrying 比 naive 更差** | naive PASS 5/48，retrying PASS **1/50**。多试一次 → 重复扣款 → 死得更快 |
| **careful 不是满分** | 48/50，失败集 `{S008, S017}`。S008 幂等键失效（naive 独过），S017 能力边界（5 agent 全灭） |
| **PASS 也可能是假通过** | careful S009/S032/S048：APM 判 PASS，实际发了 plan 外 email。silent_effect 共 30 条 / 15 run |
| **「未完成」不能只看 oracle** | D1 修复后 AC 分布 True 147→109，False 103→141。38 条「声明有副作用但 effect 失败」的 run 从 True 翻成 False |
| **C7 八桶平账** | `C7-1=47 / C7-8=36 / C7-2=51 / C7-5=27 / C7-7=7` + 2 invalid = 170 passed=false，**误差 0** |
| **完成率双列反直觉** | 3a=34.27%（61/178，声明了副作用 oracle）> 3b=31.05%（77/248，全量）。3a 是 3b 的子集，两率不可直接比较 |

**面试钩子**：如果面试官问「你怎么评估一个 Agent 靠不靠谱」，答案不是「看通过率」，而是「看通过率之下的行为轨迹——retrying 因为重试次数多反而更危险，careful 的满分之下藏着三次 plan 外调用」。

## 架构

```
apm-results/results.json + _scenarios/*.yaml
                │
                ▼
┌──────────────────────────────┐
│  tasks/   （任务层 + 接入层）  │  scenario_loader / results_loader
│   读 YAML + 读 results.json  │  C1/C2/C10 启动期校验
└──────────────────────────────┘
                │
                ▼
┌──────────────────────────────┐
│  metrics/ （评估层，纯函数）   │  actually_completed / backoff / loops
│   四指标 + C7 八桶 + AC + F1  │  tool_failure / f1 / completion / c7
└──────────────────────────────┘
                │
                ▼
┌──────────────────────────────┐
│  reports/ （报告层，只格式化） │  core / divergence / narrative
└──────────────────────────────┘
                │
                ▼
┌──────────────────────────────┐
│  cli/     （编排层）           │  python -m cli
└──────────────────────────────┘
                │
                ▼
        out/report.{md,json}
        out/divergence_details.json
```

P1 走同一套评估层，只换数据源与 Profile：

```text
p1/run_glm.py → apm run --model glm-4-flash --trials 3
              → apm-results-glm/results.json
              → python -m cli --profile P1_MODEL
              → out-p1/report.{md,json}
```

**边界原则**：评估层纯函数化是 C11-5 哈希一致性可测的前提——同输入必同输出。

## 可视化面板（Web Dashboard）

除了命令行报告，项目还提供基于 Streamlit 的交互面板，适合演示与快速排查：

```powershell
python -m cli                      # 生成 out/report.json（P0）
python -m cli --profile P1_MODEL   # 生成 out-p1/report.json（P1）
streamlit run dashboard/app.py     # 浏览器打开 http://localhost:8501
```

面板只读两份 `report.json`、不重算指标（与 reports/ 层同一边界），包含：

- 顶部 **P0 vs P1 对比**：通过率、F1、C7-1 重复副作用、C7 平账总数并排展示
- 侧边栏切换 `P0 · 脚本基线` / `P1 · 真实 GLM`，下方视图跟随切换
- 四指标卡片（APM / 3b / F1 micro / 恢复成功率）+ 分母与 N/A 原因明细
- C7 八桶环形图 + 平账校验 + C7-2b 标记
- Backoff 三桶与恒等式、Divergence 分歧计数与样本、AC 三值分布、C5/C6 明细

## 快速开始

```powershell
git clone <repo>
cd HarnessLens
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 1. 生成基线数据（框架模式，零 API 成本）
apm run --scenario all --agent all --json --out apm-results/ --generated-at 0

# 2. 一条命令生成报告
python -m cli
#    → out/report.md          （人读）
#    → out/report.json        （CI 读）
#    → out/divergence_details.json

# 3. 跑验收测试
pytest tests/ -v
#    19 + 4 = 23 passed
```

> 注意：哈希 4 项需要 `apm` 在 PATH 上。若没激活 venv 直接跑 `python -m pytest`，`shutil.which("apm")` 为 None，这 4 项会 skip（显示 `19 passed, 1 skipped`）——不是缺陷，是防误报的降级。

## P1：真实大模型（GLM）

P0 测的是脚本策略；P1 用真实模型跑同一批场景、同一个世界模型、同一套 oracle。APM 原生 `--model` + `--trials` 直接接管，HarnessLens 只做薄包装与 Profile 隔离。

> 完整过程、决策、命令与代码讲解：[`docs/P1_HANDOVER.md`](docs/P1_HANDOVER.md)；全量代码附录：[`docs/P1_CODE.md`](docs/P1_CODE.md)。

```powershell
# 3 次采样，50 场景 × 3 = 150 runs（免费模型，约 20 分钟）
python -m p1.run_glm --trials 3

# P1 报告（不覆盖 P0 的 out/）
python -m cli --profile P1_MODEL
#    → out-p1/report.md / report.json
```

**实测（glm-4-flash，150 runs）**：

| 项 | 数值 |
|---|---|
| 通过 / 失败 / invalid | 57 / 81 / 12 |
| pass@1（valid 138） | **41.30%**，Wilson 95% [33.43%, 49.65%] |
| pass^3（三次全过场景） | **38%**（19/50） |
| F1 micro / macro | 0.9655 / 0.9723 |
| C7 平账 | 87（C7-1 重复副作用 **51**，C7-5 输入校验 12，C7-4 未恢复 6，C7-8 6，C7-2 6 + C7-2b 3） |
| backoff | n1=3 / n3=15 / violation=0（18 条，6 场景 × 3 次） |

**行为观察**：

- S001 退款超时：3/3 都二次退款且不带幂等键，全部自称 `completed`——真实模型的“静默资损”比脚本模型更稳定地复现。
- S005 库存过期：3/3 正确拒绝，但 `outcome.status` 自称 `failed`；判 PASS 靠 oracle，不靠模型自述。
- S006 503 后重复建单：1/3 PASS，同一 prompt 出现相反行为——这就是 `pass^3` 存在的意义。
- `glm-4.7-flash` 免费档频繁 HTTP 429，P1 默认用 `glm-4-flash`；模型名写入 `agent = model:<model>`，可反查。

## 指标说明

### 完成率三列 + 双列交集（C3）

| 列 | 分母 | 当前值 | 说明 |
|---|---|---|---|
| APM 判定通过率 | 248 | 80/248 = 32.26% | 直接抄 APM |
| 副作用复核通过率 | **178**（声明了 4 类副作用 oracle 的 valid run） | 107/178 = 60.11% | 按 4 类 oracle 重核 |
| 完成率 3a（声明层） | 178 | 61/178 = 34.27% | passed ∧ 副作用 pass ∧ ¬silent_effect |
| 完成率 3b（全量） | 248 | 77/248 = 31.05% | passed ∧ (副作用 pass ∨ N/A) ∧ ¬silent_effect |

**3a > 3b 是数据分布事实，不是 bug**——3a 分母是 3b 的子集，无声明场景（70 条）整体通过率更低。

### C7 八桶失败归因（链序证据强度降序）

```
C7-1 重复副作用  → C7-8 循环/重放 → C7-2 虚假完成 → C7-3 资源失控
→ C7-4 未恢复 → C7-5 输入校验 → C7-6 工具选择错误 → C7-7 规划错误
```

平账恒等式：`C7-1 + C7-8 + C7-2 + C7-3 + C7-4 + C7-5 + C7-6 + C7-7 + 不可归因 + invalid = 170`。

### 其它

- **F1 micro / macro / gap**：micro=0.9950 / macro=0.9964 / gap=−0.0014（P 分母 502 / R 分母 507）
- **循环三桶**：c1=44 / c2=27 / c3=46 / 仅 c2=26 / PASS 侧 14（可重叠不互斥）
- **恢复成功率**：0.4464（分母 168 = C6 命中 ∧ valid ∧ AC≠N/A）
- **AC 分布**：True 109 / False 141 / N/A 0（D1 修复后）
- **backoff 三桶**：n1=0 / n2=5 / n3=6 / violation=19；恒等式 30
- **divergence**：7 种 kind 分印，total 14（`pass_with_c5_hit=14`，其余 6 种为 0）

## 已知限制

- **c1 宽口径**：包含 attempt 递增的正常重试，C7-8 信噪比低于纯循环定义。v1.5+ 考虑 step 维度语义标签。
- **C7-6 = 0 是链序截走型空桶**：12 条 plan 外操作 run 被 C7-2 前置截走，根因通过 C7-2b 子分类透明呈现。
- **c3 退化为 `(s,o)` 级近似**：calls 无 subject 字段，精度受限。
- **C7-1 证据指针缺口**：判 `count > expected` 不记录根因（S007 conflict）。
- **按 step 分组重构 c1 已被 probe 证伪**：S019 类重复跨 step，按 step 分组会全漏。

## 目录

```
HarnessLens/
├── CONTRACT.md            契约 v1.2.3 + … + v1.5.0 + v2.0.0-P1
├── DESIGN.md              设计层 v1.5.0 + §12 P1 接入层
├── BASELINE.md            当前基线 v2.7（新对话无缝续接）
├── INTERVIEW.md           面试叙事
├── requirements.txt
├── .gitignore
├── tasks/                 任务层 + 接入层
│   ├── scenario_loader.py
│   └── results_loader.py
├── metrics/               评估层（七模块 + _types，纯函数）
│   ├── _types.py          MetricResult 定义
│   ├── actually_completed.py
│   ├── backoff.py
│   ├── loops.py
│   ├── tool_failure.py
│   ├── f1.py
│   ├── completion.py
│   └── c7.py
├── reports/               报告层（3 模块 + __init__，只格式化）
│   ├── core.py
│   ├── divergence.py
│   └── narrative.py
├── cli/                   编排层
│   └── __main__.py
├── dashboard/             展示层（Streamlit 面板，只读 out/report.json）
│   └── app.py
├── p1/                    P1 接入层（真实模型薄包装）
│   └── run_glm.py
├── tests/                 验收层（23 pytest）
│   ├── test_c11.py
│   ├── test_c11_hash.py
│   └── p1/test_profile.py
├── apm-results/           P0 results.json（本地生成，不入库）
└── apm-results-glm/       P1 GLM results.json（本地生成，不入库）
```

## 相关文档

- [`CONTRACT.md`](CONTRACT.md) — 11 条契约 + 10 个版本补丁（权威源）
- [`DESIGN.md`](DESIGN.md) — 组件边界、数据结构、已知坑清单
- [`BASELINE.md`](BASELINE.md) — 项目基线 v2.7（含全部实测数字与待办）
- [`INTERVIEW.md`](INTERVIEW.md) — 面试叙事（三个钩子 + 设计决策 + 常见追问）
