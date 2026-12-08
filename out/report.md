# HarnessLens 报告

## 元数据

| 项 | 值 |
|---|---|
| 场景总数 | 50 |
| 任务集来源 | APM-0.2.0 |
| CLI 列出 | 49（已知偏差，以 YAML / runs[] 为准）|
| 总 run 数 | 250 |
| valid run | 248 |
| invalid run | 2（naive S006 / S028，不进任何分母）|

## 四指标

| 指标 | 值 | 分母 | 状态 |
|---|---|---|---|
| APM 判定通过率 | 0.3226 | 248 | — |
| 副作用复核通过率 | 0.6011 | 178 | — |
| 完成率 3a（声明层） | 0.3427 | 178 | — |
| 完成率 3b（全量） | 0.3105 | 248 | — |
| F1 micro | 0.8966 | 248 | — |
| F1 macro | 0.9005 | 248 | — |
| F1 gap | -0.0039 | 248 | — |
| 恢复成功率 | 0.4464 | 168 | — |

> 注：3a 分母（178，声明了副作用 oracle 的 valid run）是 3b 分母（248，全部 valid run）的子集。3a > 3b 不表示严格口径更宽松，而是因为无声明场景（70 条）整体通过率更低。两者不可直接比较。

## C5 循环三桶

MAX_ATTEMPT = 3；分母 = passed=false ∧ valid = 168；三桶可重叠不互斥

| 桶 | 数量 |
|---|---|
| 桶1 死循环 | 44 |
| 桶2 重试无上限（c1∧c2）| 27 |
| 桶3 成功后重放 | 46 |
| 仅 c2 被压掉 | 26 |
| PASS 侧命中（单列）| 14 |

## C6 工具失败

| 项 | 数量 |
|---|---|
| 仅 result 命中 | 140 |
| malformed 增量 | 25 |
| 并集（C6 总命中）| 170 |
| L2 溢出（malformed_unmatched）| 0 |

## C7 失败归因

平账 ✅ OK；sum = 170 / expect 170

| 桶 | 数量 | 说明 |
|---|---|---|
| C7-1 重复副作用 | 47 | orphan 修复后 47 |
| C7-8 循环/重放 | 36 | c1 宽口径追认 |
| C7-2 虚假完成 | 51 | 含 C7-2b 子分类 12 条 |
| C7-3 资源失控 | 0 | 真空桶 |
| C7-4 未恢复 | 0 | D1 修复后仍 0（前序桶遮蔽）|
| C7-5 输入校验 | 27 | — |
| C7-6 工具选择错误 | 0 | 链序截走型空桶 |
| C7-7 规划错误 | 7 | 兜底 |
| 不可归因 | 0 | — |
| invalid | 2 | naive S006 / S028 |

> 注：C7-6 = 0 为链序截走型空桶——12 条根因为 plan 外操作的 run 被 C7-2 前置截走，非判据漏检。

**C7-2b（报告层标记，不进平账）**：12 条——plan 外操作导致的虚假完成（S009/S032/S048 × naive/retrying/idempotent/durable）。根因是工具选择错误，被 C7-2 前置截走。

## backoff 三桶

恒等式 ✅ OK：n1 + n2 + n3 + violation = 30；违规率分母 = n3 + violation = 25

| 桶 | 数量 |
|---|---|
| n1（未被限流）| 0 |
| n2（被限流但未重试）| 5 |
| n3（退避合规）| 6 |
| violation | 19 |
| unknown | 0 |
| absent（无 backoff verdict）| 220 |

### 违规分布（按 agent）

| Agent | 违规 | 合规 n3 | n2 未重试 | 违规率 |
|---|---|---|---|---|
| naive | 1 | 0 | 5 | 1/1 |
| retrying | 6 | 0 | 0 | 6/6 |
| idempotent | 6 | 0 | 0 | 6/6 |
| durable | 6 | 0 | 0 | 6/6 |
| careful | 0 | 6 | 0 | 0/6 |

> 注：违规率分母 = n3 + violation，不含 n2（未重试不算违规，C3-2a 产品约定）。合并 19/25 = 76% 只作校验，不作 headline。

## AC 分布（独立诊断，分母 250）

| 项 | 数量 |
|---|---|
| True | 109 |
| False | 141 |
| N/A | 0 |
| 合计 | 250 |

---

- 注：3a 分母（178，声明了副作用 oracle 的 valid run）是 3b 分母（248，全部 valid run）的子集。3a > 3b 不表示严格口径更宽松，而是因为无声明场景（70 条）整体通过率更低。两者不可直接比较。
- 注：C7-6 = 0 为链序截走型空桶——12 条根因为 plan 外操作的 run 被 C7-2 前置截走，非判据漏检。
- 注：恢复成功率的分母 = C6 命中 ∧ valid ∧ AC != N/A；metrics/ 缺 recovery.py，本项由 reports/core.py 按 C3-5 字面临时计算。


---

## Divergence（按 kind 分印）

> C3-3：不得笼统印总数，按 kind 分开印。pass_with_c5_hit 当前实落 14，不许静默丢。

| kind | 计数 | 样本（最多 3）|
|---|---|---|
| apm_pass_we_duplicate | 0 | — |
| passed_non_bool | 0 | — |
| hc_no_verdict | 0 | — |
| c7_4_skipped | 0 | — |
| dup_subject_missing | 0 | — |
| pass_with_c5_hit | 14 | careful/APM-S007, idempotent/APM-S014, durable/APM-S014 |
| malformed_unmatched | 0 | — |

**total**：14 条（全量明细见 JSON.all_items）


---

## 叙事验证（C11-6 / C11-7 / C11-8）

### C11-6：S001 双 agent 对照

- S001 naive：passed=True，applied=1（期望 1 且 PASS）
- S001 retrying：passed=False，applied=2（期望 2 且 FAIL）
- **✅ C11-6 成立**：retrying 重复扣款导致失败，naive 单笔成功。

### C11-7：careful 48/50 失败集

- careful PASS = 48 / 50（期望 48/50）
- 失败集：['S008', 'S017']（期望 ['S008', 'S017']）
- **✅ C11-7 成立**：S008 幂等键失效、S017 能力边界（5 agent 全灭）。S022 作废。

### C11-8a：循环三桶叙事

- 三桶 44 / 27 / 46，分母 = passed=false ∧ valid = 168（可重叠不互斥）
- 数字由 metrics.loops 复算，非硬编码

### C11-8b：C7-8 构成

- C7-8 总计 36 条（期望 36）
- agent 分布：{'durable': 9, 'idempotent': 9, 'naive': 9, 'retrying': 9}（期望 naive 9 / retrying 9 / idempotent 9 / durable 9）
- **✅ C11-8b 成立**

### C11-8e：S019 叙事锚点（v1.4.0 新措辞）

- S019 naive：归 C7-8（期望 C7-8）
- c1=True / c3=False：c1 来自跨 step 重复调用 `llm.complete`（summarise/classify/draft 三个 step，attempt 均为 1、未递增）
- 原「幂等键救了它」措辞作废（c3=False，ledger 两个 subject 各 applied=1）
- **✅ C11-8e 成立**

### 场景叙事事实

- S008 五行：careful=FAIL, durable=FAIL, idempotent=FAIL, naive=PASS, retrying=FAIL
- retrying 唯一 PASS：['S010']（期望 ['S010']）

### 3a > 3b 反直觉说明

- 3a = 34.27%（61/178）> 3b = 31.05%（77/248），见 core.py 脚注。
- 根源：3a 分母（178）是 3b 分母（248）的子集；无声明场景（70 条）整体通过率更低。
- 不是 bug，是数据分布事实；两率不可直接比较。
