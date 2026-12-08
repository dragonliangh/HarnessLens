# HarnessLens — 面试叙事

## 一句话定位

在 AgentPostmortem Bench（APM）场景通过率之上，构建**行为粒度的 Agent 可靠性失败归因层**——零 API 成本，完全可复现，CI 可断言。

## 为什么做这个

**APM 是场景级黑盒，HarnessLens 是行为级解剖刀。**

APM 跑 50 场景 × 5 Agent = 250 run，给 80 PASS / 170 FAIL。这个数字有三层不够用：

1. **「FAIL」不是根因**——重复扣款、循环重试、虚假完成、工具选择错误，同归 FAIL，工程动作完全不同
2. **「PASS」不一定是真通过**——careful 的 S009/S032/S048 APM 判 PASS，实际发了 plan 外 email
3. **指标粒度太粗**——通过率说不了「Agent 在幂等性上退化」，C7 八桶能

## 三个核心发现（都来自 `apm-results/results.json`）

### 钩子 1：retrying 比 naive 更差

| Agent | PASS | 有效分母 | 通过率 |
|---|---|---|---|
| naive | 5 | 48 | 10.4% |
| retrying | **1** | 50 | **2.0%** |

**归因链**：retrying 多试一次 → 同一笔退款被 applied 两次 → `count > expected` → C7-1 重复副作用。naive 虽然也会重试，但幂等键在多数场景挡住了第二次生效。

**面试话术**：如果面试官问「为什么加 retry 会更差」，标准答案是「重试本身没错，错在重试不带幂等键」。HarnessLens 把这条从直觉变成 47/170 归因桶。

### 钩子 2：careful 48/50 不是满分

| Agent | PASS | FAIL 场景 |
|---|---|---|
| careful | 48/50 | **S008（幂等键失效）、S017（能力边界）** |

- **S008**：幂等键失效教科书场景——naive PASS，retrying / idempotent / durable / careful **全 FAIL**
- **S017**：能力边界——5 agent 全灭，说明 harness 本身有天花板
- **S022**：早期叙事说 careful 失败在 S022，实测 PASS，已作废

**面试话术**：「careful 96% 通过率听着很高，但失败的 2 个场景正好一个是幂等性、一个是能力边界，说明它在优雅覆盖不到的边界上也会掉链子。」

### 钩子 3：PASS 也可能是假通过（silent_effect）

**30 条 silent_effect 分布在 15 run，其中 6 条 `passed=True`**——全部在 careful 的 S009/S032/S048。

判定：`ledger.applied=true` 但其 step 不在 `completed_steps`（plan 内一对多从宽，plan 外直接算）。

**面试话术**：「APM 判 PASS 只说明它检查的 oracle 全过了。但 Agent 交上来的 completed_steps 清单里没有的副作用如果真发生了，账上没钱、客户投诉——这属于行为粒度的『假通过』，任何 oracle 层面的检查都抓不到。」

## 四个关键设计决策

### 决策 1：完成率拆成 3 列 + 交集双列 3a/3b

**为什么**：APM 说 PASS ≠ 真做对。区分三个维度：

- 官方口径：APM 直接判
- 副作用维度：按 4 类 oracle 独立重核
- 交集：两个维度都过

**交集拆双列的洞察**：3a（声明了副作用 oracle 的 178 run）vs 3b（全量 248 run）——**3a > 3b 反直觉，但数据事实**。原因是 3a 分母是 3b 的子集，无声明场景（70 条）多是 harder 场景（S017 能力边界、S019 rate-limit）。报告层必须标「不可直接比较」。

**为什么不用单一的 AC**：AC 是「Agent 自己是否真的完成」的判定，与「副作用是否干净」是两个正交维度。把它们混在一起会丢信息。

### 决策 2：C7 八桶链序按证据强度降序

```
C7-1 重复副作用  → C7-8 循环/重放 → C7-2 虚假完成 → C7-3 资源失控
→ C7-4 未恢复 → C7-5 输入校验 → C7-6 工具选择错误 → C7-7 规划错误
```

**证据强度依据**：

- `count > expected` 是「多调」最强证据（纯轨迹）
- attempt 重复/重放强于 HC 失败（循环是根因，虚假完成是表现）
- HC 失败强于资源失控（预算只是症状）
- 资源失控强于「未恢复」（未恢复是结果，不是原因）

**平账恒等式**：`C7-1 + C7-8 + ... + invalid = 170`。当前数据 100% 闭合，误差 0。

**为什么 C7-6 = 0 不是 bug**：12 条 plan 外操作 run 因同时满足 HC 失败 + claim completed，被 C7-2 前置截走。这不是判据漏检，是链序优先级。根因通过 C7-2b 子分类在报告层透明呈现。

### 决策 3：AC 三值逻辑（True / False / N/A）

**为什么不能只有两值**：

- 「判不了」既不能算成功（放过问题），也不能算失败（冤枉 Agent）
- Python 陷阱：`not None` 是 True，`all([])` 也是 True——一不小心「判不了」就被语言默认值变成「失败」或「通过」

**D1 修复**（v1.4.1）：原契约分支 2「无 HC → True」只看声明不看实际。修复后：无 HC 时若声明了副作用 oracle，按 effect 类 oracle 兜底。实测 38 条 AC 从 True 翻 False，但 36 条 valid 全被 C7-1（30）/ C7-8（6）前序桶截走——**八桶数字 0 变化，但语义上从「只信声明」到「看实际轨迹」**。

### 决策 4：评估层纯函数化

**为什么**：C11-5 要求「两遍 `apm run --generated-at 0` 语义哈希一致」。评估层若有任何加载期清洗（比如预先把 verdicts 反序列化成 dataclass），哈希输入就与原始 JSON 不一致。

**实测**：`pytest tests/ -v` 23 passed（13 + 4 哈希 + 6 P1 Profile），约 2~4s 跑完（含两遍 `apm run`）——P0 **框架模式零 API 成本，CI 可以随便跑**；P1 才消耗真实模型调用。

## 踩过的坑

### 坑 1：C7-1 的 `expected.get((s,o), 0)` 陷阱

原实现：`any(cnt > expected.get((s,o), 0) for ...)`。对 plan 外 `(s,o)`，`expected.get` 返回 0，任何 applied 都触发 C7-1。

修复：先判 `(s,o) in expected`。C7-1 从 59 降到 47，12 条 orphan 不再误入。

### 坑 2：c3 的 `(s,o)` 级退化

c3 需要「同 `(service, operation, subject)` 的 applied ≥ 2」——但 `calls[]` 没有 subject 字段（只有 ledger 有）。只能退化为「同 `(s,o)` 下任意 subject 的 applied ≥ 2」。桶3=46 是当前数据的回证，但未来若数据分布变化可能失真。**这是个已知近似，登记在案，不假装精确。**

### 坑 3：按 step 分组重构 c1 被证伪

最初想做「同 step 内 attempt 重复」的精确循环判定。probe 发现 S019 的重复是跨 step 的（summarise/classify/draft 三个 step 的 `llm.complete` attempt 都是 1），按 step 分组会**全漏**。

结论：c1 保持 `(s,o)` 级宽口径。这是数据约束下的唯一可行实现，不是偷懒。

### 坑 4：n2 不是「空集恒真」

APM 的 `retries_respect_backoff` 对「被限流且未重试」判 True。我早期写成「空集恒真」——听起来像数学定理，实际把一个可商榷的产品口径钉死成不可辩的定理。契约 v1.3.0 已改回「产品约定，非逻辑必然」。

### 坑 5：tests/p1 子目录把 pytest 的 sys.path 打穿

加 P1 测试后 CI 四个矩阵同时红，报 `ModuleNotFoundError: No module named 'tasks'`。诡异的是本地 `python -m pytest` 全过：因为 cwd 在 `sys.path`，把问题盖住了。换成 console 版 `pytest.exe` 才复现——pytest 对 `tests/p1/` 这类子目录会把 `tests/p1` 放进 `sys.path`，项目根反而没进去。修复：根级 `pytest.ini` 固定 `pythonpath = .`、`testpaths = tests`，再补 `tests/p1/__init__.py` 作为包标记；CI 步骤名同步改成 23 tests。教训是**测试入口要与 CI 用同一种调用方式验证**，别拿 `python -m` 的路径巧合当通过。

## 常见追问

**Q：为什么不用 pandas？**

A：250 run 规模，plan 嵌套被展平会丢 `(service, operation, step, effectful)` 结构，反而增加解析成本。PyYAML + stdlib 够用。

**Q：为什么需要 C11-5 哈希一致性？**

A：CI 场景下防止「今天跑出 47/36/51，明天跑出 48/35/51」。数字漂移往往意味着数据生成有隐藏状态（比如时间戳、随机种子、字典序）。2.26s 跑 17 项，成本可接受。

**Q：AC 和完成率有什么区别？**

A：AC 是「Agent 自己是否真的完成」的判定（三值），完成率是「按各维度口径统计的百分比」（多列）。AC 用于 C7-4 判定和恢复成功率，完成率用于对外呈现。两者分母不同（AC 250 / 完成率 248 或 178）。

**Q：C7-6 为什么是 0？是不是漏了？**

A：不是漏。12 条 plan 外操作 run 被 C7-2 前置截走（HC 失败 + claim completed）。根因通过 C7-2b 在报告层可见。这是链序优先级的自然结果，v1.5 可考虑根因优先链序或多标签归因。

**Q：3a > 3b 是不是 bug？**

A：不是。3a 分母（178）是 3b 分母（248）的子集。无声明场景（70 条）整体通过率更低——这是数据分布事实，报告层必须标注「不可直接比较」。

**Q：为什么用 JSON + Markdown 双输出？**

A：JSON 供 CI 断言（结构化、字段名与 MetricResult 一致），Markdown 供人读（表格、百分比、叙事）。双输出不增加维护负担，同一个 `build_core_report` 返回 `{json, markdown}`。

**Q：F1 为什么把读操作也算进预期调用？**

A：v1.2.3 原口径把 `effectful:false` 的读操作排出预期集，却留在实际调用集里，导致 90 个纯净读调用被记成 FP、P 被虚压到 0.82。改为读写同进两侧后，P=1.0，F1 micro 0.8966→0.9950，宏微观差从 −0.0039 收窄到 −0.0014——说明原口径是「符号定义不对称」，不是模型能力问题。F1 因此回归到它作为「实际和声明一致性」指标的本质。

**Q：P1 接真实模型时，为什么不自建 Agent 适配器和 Mock World？**

A：这是 P1 最关键的一次“先验证再动手”。最初草案打算自己实现 Agent 回调、幂等账本和账户库存；实际读 APM 0.2.0 后发现它原生提供 `ModelAgent` + `apm run --model`（任意 OpenAI 兼容端点）以及 toolbox/ledger/sims/oracles。自建不仅多写几千行，更致命的是世界模型与 P0 不同源，两版数字失去可比性。最终只留 30 行薄包装（读 `.env`、调 APM、合并结果），S001 试点立刻抓到 GLM 二次退款：账本两条 `applied=true`，模型仍自称 `completed`。

**Q：真实模型有随机性，结果凭什么是可信的？**

A：不追求字节级复现，改用统计口径：同一场景跑 3 次，APM 原生给 pass@1、Wilson 95% 区间和 pass^k。150 runs 实测 pass@1 41.30%（[33.43%, 49.65%]），pass^3 38%；S006 同一 prompt 出现 1/3 通过，直接暴露行为不稳定。C11-5 哈希只保留给 P0 脚本基线，P1 只做结构校验（单 agent、50×N、trial 完整）。

**Q：这个项目有前端展示吗？**

A：有，`dashboard/app.py` 是 Streamlit 写的轻量面板，同时读 P0 的 `out/report.json` 与 P1 的 `out-p1/report.json`。它只格式化、不重算，所以和 CLI 报告永远同源同数。默认页就是 **P0 vs P1 对比**：同一批场景下脚本策略与真实 GLM 的通过率、F1、C7-1 重复副作用并排放；侧边栏可切到单个 Profile 看四指标卡、C7 八桶、backoff 三桶、divergence 与 AC 分布，面试时能直观讲「选得对 ≠ 做得稳」。

## 数字速查（面试时可用）

| 项 | 值 |
|---|---|
| 总 run | 250（50 场景 × 5 Agent） |
| PASS / FAIL / invalid | 80 / 170 / 2 |
| 有效分母 | 248 |
| C7 八桶 | 47/36/51/0/0/27/0/7/0/2（sum=170） |
| C5 三桶 | 44/27/46；仅 c2=26；PASS 侧 14 |
| F1 | micro 0.9950 / macro 0.9964 / gap −0.0014 |
| 完成率 | APM 32.26% / 副作用 60.11% / 3a 34.27% / 3b 31.05% |
| AC 分布 | 109 / 141 / 0 |
| backoff | n1=0 / n2=5 / n3=6 / violation=19 |
| silent_effect | 30 条 / 15 run（含 6 条 passed=True） |
| divergence | 7 种 kind，total 14（全为 pass_with_c5_hit） |
| C11 验收 | 23 pytest（13 C11-1~4/6~8 + 4 C11-5 哈希 + 6 P1 Profile） |

**P1（glm-4-flash，150 runs）**：

| 项 | 值 |
|---|---|
| PASS / FAIL / invalid | 57 / 81 / 12 |
| pass@1 / Wilson 95% | 41.30% / [33.43%, 49.65%] |
| pass^3 | 38%（19/50 场景三次全过） |
| F1 micro / macro | 0.9655 / 0.9723 |
| C7 | sum=87；C7-1=51 / C7-5=12 / C7-4=6 / C7-8=6 / C7-2=6 + C7-2b 3 |
| backoff | n1=3 / n2=0 / n3=15 / violation=0（18 条） |
| 典型行为 | S001 3/3 二次退款；S005 3/3 判 PASS 但模型自称 failed；S006 1/3 通过 |

## 已知限制（诚实清单）

- c1 宽口径含正常重试，C7-8 信噪比受影响
- C7-6 = 0 是链序截走型空桶
- c3 退化为 `(s,o)` 级近似
- C7-1 证据指针缺口（不记录根因）
- C3-3 枚举 C6 侧缺 `pass_with_c6_hit`
- pending endpoint 覆盖漏检（6 条已捕获）

**诚实清单本身是加分项**——比「我觉得没问题」更可信。
