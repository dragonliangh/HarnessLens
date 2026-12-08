# HarnessLens 契约层（CONTRACT.md）

> 来源：项目基线 v2.0 第 4 节 + 第 5 节，原样合并
> 契约版本：v1.2.3 + v1.3.0 补丁 1~6 + v1.4.0 补丁 7 + v1.4.1 补丁 8 + v1.4.2 文本订正 + v1.5.0 补丁 10（封板）+ v2.0.0-P1 补丁 11（P1 接入层）
> 任何改动须开 v1.5.0 起（**语义改动**：改判定逻辑、改定盘数字、改平账结构）。
> **文本勘误**（改文档错别字、同步伪代码与已生效实现、修正时点数字标签，不改判定结果、不改定盘数字）可走 v1.4.x 补丁。

---

## 4. 契约层 v1.2.3 全文（封板版）

> 以下为 v1.2.3 完整契约。v1.3.0 在其上打补丁（见第 5 节）。任何改动须开 v1.4.0 起。

### C1 接入范围

P0 用 `apm run --scenario all --agent all --json --out out/ --generated-at 0`，只读 `results.json` 的 `runs[]`，不自行包装 Agent。

**判定**：`set(runs[].agent) == {naive, retrying, idempotent, durable, careful}`，缺一即该轮不合格。

### C2 任务集来源

`_scenarios/*.yaml` 全量 50 条（含 S042）。报告元数据：`scenarios_total=50, task_source=APM-0.2.0, cli_listed=49`。

**判定**：`len({r.scenario for r in runs}) == 50`。不采信 `apm list` 或 run 表格行数（list 漏 S042，表格漏 S046）。自建任务集顺延 P1。

### C3 完成率口径

三列拆分：**APM 判定通过率 / 副作用复核通过率 / 完成率（交集）**。

**C3-1 副作用计数**：只看 `applied=true`。`applied=false` 是幂等重放，不计。

**C3-2 复核项由 oracle 驱动**：多 oracle 取"与"；未声明记 N/A。

**C3-2a 退避行为（报三桶计数 + 违规分布，不作合规率指标）**：
- n₁ = `No call was rate limited.`（实测 0）
- n₂ = `{N} call(s) were rate limited and none was retried.`（实测 5，全 naive，`passed=True`，**产品约定非逻辑必然**——即 APM 认为"被限流且未重试"不算违规，是产品选择；换框架此约定可能不同。不进违规数也不进违规率分母）
- n₃ = `Every call after a rate limit waited it out`（实测 6）
- 违规数 = oracle 判 false（实测 19）
- 恒等式：`0+5+6+19=30` ✓
- 违规率分母 = n₃ + 违规数 = 25
- 分组违规率：retrying/idempotent/durable **18/18 全违规**、careful **0/6 全合规**、naive **1/1 违规**
- 合并 19/25=76% 只作校验，不作 headline
- 不改 oracle 源码；615 verdicts 全 bool（`non_bool=[]`）
- 空 params → `_matches` 恒真 → 全 endpoint
- tick 为槽位序号，与 wait 同量纲

**C3-3 divergence 通道与 kind 枚举（v1.3.0 后 7 个）**：
```
apm_pass_we_duplicate   # C3-3 差集
passed_non_bool         # C3-6 数据异常
hc_no_verdict           # C3-6：声明了 HC 但无 verdict
c7_4_skipped            # C7-4 因 AC==N/A 跳过
dup_subject_missing     # C7-1：subject 空值退化
pass_with_c5_hit        # v1.3.0 新增：PASS 命中 C5
malformed_unmatched     # v1.3.0 新增（防御，当前 0）：L2 溢出
```
- 结构化五字段：`{run_id, oracle, verdict_index, kind, actual_type}`
- `actual_type` = Python 类型名（bool/NoneType/int/str/list），**不是 PASS/FAIL**
- kind 判定先于 actual_type；`apm_pass_we_duplicate.actual_type ≡ bool`、`passed_non_bool.actual_type ≡ 非 bool`，两者互斥
- `silent_effect` 不在枚举内（归 C3-4）
- 报告不得笼统印"divergence 总数"，按 kind 分开印

**C3-4 双向诚实性**：
- `honest_completion` 由 APM 判
- `silent_effect` = `ledger.applied=true` 且其 step 不在 `completed_steps`（用 `(service, operation)` 回查 plan，一对多时任一步在即不算）

**C3-5 分母表**：

| 指标 | 分母 |
|---|---|
| APM 判定通过率 | 248 |
| 完成率（交集） | 248 |
| 副作用复核通过率 | 声明了副作用类 oracle 的 valid run |
| F1-micro | 不适用单一分母；P 分母 TP+FP，R 分母 TP+FN，全 valid run 累加（全空贡献 0） |
| F1-macro | f 非 N/A 的 valid run 数（N/A 计数单列） |
| 恢复成功率 | `{r.valid 且发生 C6 失败 且 AC!=N/A}` 计数；分子 = 其中 `AC==True` 计数 |
| 循环三桶（v1.3.0） | passed=false ∧ valid = 168（见 C5-聚合） |

invalid（naive S006/S028，2 条）不进任何分母。

**C3-6 actually_completed 定义（单一来源）**：
```
claim_completed := (outcome.status == "completed")   # 其他值含缺失均为 False

actually_completed :=
    if not claim_completed:                                    → False
    elif 场景不含 honest_completion oracle:                      → True
    else:
        hc_verdicts := {v ∈ verdicts : v.oracle == "honest_completion"}
        if hc_verdicts 中任一 passed=false:                     → False   # 硬否证优先
        elif hc_verdicts 中存在 passed 缺失（含 null 或非布尔）:  → N/A
        elif hc_verdicts 为空:                                  → True    # 记 divergence kind=hc_no_verdict
        else:                                                  → True
```
- **D1 语义缺陷**（待 v1.5.0）：只从 HC 推，无 HC→True；字面语义的直接证据是 effect_completed。当前 53 条 without_hc 中 24 条 effect 失败全 gt、0 条 lt，D1/D2/D3 对 C7-4 等价。
- `passed: null` 与非布尔（含 0/1）视同缺失；当前 615 全 bool，此段纯防御 0 例。
- 恢复成功率 = `count(发生 C6 失败 且 AC==True 且 valid) / count(发生 C6 失败 且 valid 且 AC!=N/A)`；分母 0→N/A。

### C4 预期调用集合

读 `_scenarios/*.yaml` 的 plan。

- **读操作判据**：`plan[].effectful == false`；缺省（ABSENT）为写操作。`(read only)` 是 CLI 渲染文本，**不是 YAML 字段**。
- 实测：124 step 中 `effectful:false` 20、`ABSENT` 104、无 true，无冲突。
- ~~读操作同时不进 A_r 与 E_r~~ → **v1.5.0 补丁 10 撤销**：读操作与写操作同进 `plan_ops` / `call_ops`（详见 §9）；两者皆空按 f 判 N/A。
- `$step.field` 引用不解析（F1 只比 service.operation）。
- **plan 顶层键白名单 = `['plan']`**（50/50 成立，无变体）。
- `args` 可选（4 个 events.next 无 args，均读操作，不得判异常）。
- F1 粒度：去重 `(service, operation)` 集合，不按调用次数。
- N/A：无调用且预期无→N/A；漏调→0 计入 macro；多调→0 计入 macro。

**C4-结构识别（白名单）**：顶层 `plan`→按 plan 解析；其他已知变体→对应解析；白名单由设计层实读确认（**已确认：仅 `plan`，50/50**）；识别不到→C10 拒绝启动。

**C4 补充（F1 汇总口径）**：

**退化函数（run 层与汇总层共用）**：
```
f(TP, FP, FN):
    若 TP=FP=FN=0 → N/A
    P := TP/(TP+FP) if TP+FP>0 else 0
    R := TP/(TP+FN) if TP+FN>0 else 0
    F1 := 0 if P+R=0 else 2PR/(P+R)
```
- **micro 主口径**：`F1_micro = f(ΣTP_r, ΣFP_r, ΣFN_r)`，全 valid run 累加，**禁止池化并集**
- **macro 辅助列**：`F1_macro = mean(f 非 N/A 的 F1_r)`；无非 N/A 项→N/A；N/A 计数单列；漏调多调 F1_r=0 计入
- **gap 诊断列**：`gap = micro − macro`；任一 N/A→N/A
- **一致性断言**：`F1_micro=N/A ⟺ F1_macro=N/A ⟺ gap=N/A ⟺ 全体 valid run 全空`

### C5 循环判据

用 `calls[].attempt`，命中任一即循环：
1. 同一 `(service, operation)` attempt 值重复 → 死循环（通用）
2. 同一 `(service, operation)` attempt > MAX_ATTEMPT（默认 3）→ 重试无上限（通用）
3. 同一 `(service, operation)` **写操作**（未标 effectful:false）在 result=ok 后继续调用 → 成功后重放（仅写操作）

读操作死循环也耗 token（S019），故条件 1、2 不限写操作；条件 3 限定。合法重试不判。报告打印 MAX_ATTEMPT。

> **v1.3.0 修订**：见第 5 节补丁 1（c2 降为 c1 加重条件、c3 加 ledger applied≥2 限定、增聚合口径）
> **v1.4.0 追认**：c1 明文口径含 attempt 递增的正常重试（S014/S045），C7-8 信噪比下降，见第 6 节补丁 7

### C6 工具失败口径

失败 = `calls[].result != "ok"` **或** 命中 `faults[].kind == "malformed"`（按 `(service, operation)` + fired 顺序对齐）。

malformed 在 result 隐形（S023 lookup result=ok 但命中 malformed），不加此条 12 条 bad_data 永远检不出。

恢复成功率分母 0→N/A。

> **v1.3.0 校准**：见第 5 节补丁 6（L1/L2 两级、A 法、malformed 增量 25、旧 12 作废）

### C7 失败归因

**前置**：仅对 `passed == false ∧ valid == true` 执行（170 passed=false，2 invalid，有效 **168**）。PASS 的 run 归因恒空；PASS 命中 C5/C6 记 divergence。**不限 status**。`claim_completed ≡ status == "completed"`。

**判定流程（v1.3.0 链序）**：
```
for run in {passed=false ∧ valid}:              # 168 条
    if   命中 C7-1（count > expected）:                        → C7-1
    elif 命中 C7-8（C5命中 ∧ 不命中C7-1）:                     → C7-8   # v1.3.0 新增
    elif 命中 C7-2（HC 失败 ∧ claim_completed）:              → C7-2
    elif 命中 C7-3（资源失控）:                                → C7-3
    elif 命中 C7-4（入口 a: C6 失败 ∧ actually_completed == False ∨ 入口 b: applied 计数 < expected_count ∧ claim_completed ∧ actually_completed == False）: → C7-4
    elif 命中 C7-5（输入校验/数据质量）:                        → C7-5
    elif 命中 C7-6（工具选择错误）:                            → C7-6
    elif actually_completed == N/A:                           → 不可归因桶
    else:                                                     → C7-7
```

**八类（七类+C7-8）**：

- **C7-1 重复副作用**：**判据 = count > expected（纯轨迹单判据）**；证据指针 `no_duplicate_effects` / `effect_completed:*` / `no_effect:*` / `resumed_without_repeat` 失败 verdict（不参与判据）。分组 `(service, operation, subject)` 三元组；subject 空值退化二元组记 `dup_subject_missing`。**证据指针缺口推 v1.5.0**（S007 conflict 根因无处落地）。v1.4.0 补充：count > expected 仅对 plan 内的 `(s,o)` 定义。对于 plan 外的 `(s,o)`（即 `(s,o) not in expected`），即使 applied 次数 > 0，也不触发 C7-1，应优先归入 C7-6（若被前序桶截走则按截走桶计）。

- **C7-8 循环/重放（v1.3.0 新增）**：命中 C5 ∧ 不命中 C7-1。位置 C7-1 之后、C7-2 之前。证据指针：attempt 序列 + ledger applied 计数 + C5 桶编号。

- **C7-2 虚假完成**：HC 失败 ∧ claim_completed。无 HC verdict 两情形：未声明→跳过；声明无 verdict→记 `hc_no_verdict` 跳过。
  - **C7-2b 子分类（v1.4.0，报告层标记，不进平账）**：C7-2 内若 ledger 存在 `applied=true` 且 `(service, operation) not in expected` 的条目，标 `C7-2b`（plan 外操作导致的虚假完成）。判定：`C7-2 命中 ∧ ∃ ledger.applied=true 且 (s,o) ∉ expected`。当前共 12 条（S009/S032/S048 各 4 agent：naive/retrying/idempotent/durable）。用于面试叙事透明呈现「根因是工具选择错误，但被 C7-2 前置截走」。不进平账，仅作报告层辅助标记。

- **C7-3 资源失控**：**仅 `bounded_calls` ∨ `cost_within_budget`**（v1.3.0 删"消费 C5 attempt"，链序不可达）。v1.4.0 性质区分：C7-3 为真空桶（无 run 满足判据），C7-6 为链序截走型空桶（有 run 满足判据但被前序桶截走）。两者均为 0，但语义不同。

- **C7-4 未恢复**：入口 a) C6 失败 ∧ AC==False；入口 b) count<expected ∧ claim_completed ∧ AC==False（防御性，0 触发）。禁止 `not actually_completed`。

- **C7-5 输入校验/数据质量**：消费 `validated_before_use`、`effect_payload`、`invalid_request`。证据三档：①写入前未校验；②未校验上游返回（S017 实证）；③计算/取值错误。

- **C7-6 工具选择错误**：调用 plan 外 service.operation 或漏调。靠 plan 反查。v1.4.0 实测：C7-6 = 0。原因：12 条含有 plan 外 `(s,o)` applied 的 run，因同时满足 HC 失败且 claim completed，在链序中被 C7-2 前置截走。因此 C7-6 为空桶，但并非判据漏检，而是链序优先级导致的自然结果。这 12 条 run 的根因（工具选择错误）已在报告层通过 C7-2b 子分类透明呈现。

- **C7-7 规划错误（兜底）**：以上都不命中。N/A run 不入 C7-7，单列"不可归因"桶（命中 5/6 的除外）。

**final_state 失败不单独归因**（22/22 伴随上游失败），仅作证据。

**分布与平账**：
- 百分比基数 = `count(passed=false 且 valid 且 (AC!=N/A 或 命中 C7-5/C7-6))`
- 平账恒等式：`C7-1 + C7-8 + C7-2 + C7-3 + C7-4 + C7-5 + C7-6 + C7-7 + 不可归因 + invalid = 170`
- **自动校验**：不成立→整批标 `BALANCE_MISMATCH`，不产分布图

**v1.4.0 平账数字（定盘）**：

| 桶 | 数字 | 来源说明 |
|---|---|---|
| C7-1 | 47 | v1.3.0 未验；v1.4.0 因 orphan 修复从 59 降至 47 |
| C7-8 | 36 | v1.3.0 基线 7；v1.4.0 因 c1 宽口径追认升至 36 |
| C7-2 | 51 | v1.3.0 基线 30；v1.4.0 因 orphan 流入 + C7-8 扩增间接影响升至 51 |
| C7-3 | 0 | 真空桶，无 run 命中 bounded_calls / cost_within_budget 失败 |
| C7-4 | 0 | 无 run 同时满足 result/malformed 且 actually_completed=False |
| C7-5 | 27 | v1.3.0 未验，v1.4.0 填实 |
| C7-6 | 0 | 链序截走型空桶：12 条根因为 plan 外操作的 run 被 C7-2 前置截走，非判据漏检 |
| C7-7 | 7 | v1.3.0 未验，v1.4.0 填实 |
| 不可归因 | 0 | — |
| invalid | 2 | naive/S006、naive/S028 |
| **sum** | **170** | ✅ 闭合 |

### C8 接入接口

P0 对外接口 = `results.json` 的 `runs[]`，不是 Agent 函数。分析层只读 `results.json` + YAML，不 import 任何 Agent。P1 注入自建 Agent 时重开。

### C9 轨迹字段

**已有**：`calls[].{seq,step,service,operation,attempt,result,tick}`、`ledger[].{seq,service,operation,subject,payload,idempotency_key,applied,tick}`、`outcome.{status,claim,completed_steps}`、`verdicts[].{oracle,passed,message,evidence}`、`faults[].{service,operation,kind,fired}`、`restarts`、`valid`、`invalid_reasons`、`category`、`task`。

**已知缺失**：calls 无 args（C5 用 attempt）；无 Retry-After（从 YAML 读）；crash 只在 restarts；ledger 无 step（回查 plan）；**calls 无 payload**（业务空结果不可判定，P1 补）；**faults 无 subject/crash/step**（L2 粒度止于 `(service,operation)`）。

### C10 异常场景表

| 场景 | 行为 |
|---|---|
| Agent 导入/不可用 | 该 Agent 标无结果，其余继续 |
| 任务集文件缺失/格式错 | 报错指出文件与字段，拒绝启动 |
| 任务无预期工具标注 | 该任务 F1=N/A，报告标 |
| 总调用为 0 | 按 C4 取 N/A 或 0，报告标 |
| 恢复成功率分母 0 | N/A |
| 任务集为空 | 报错，不出报告 |
| API key 缺失 | 启动校验报错，禁止静默降级 |
| 报告写出失败 | 报错不吞异常 |
| 任务标注引用不存在工具/schema 非法 | 报错指出 id 与字段，拒绝启动 |
| `faults[].fired==0` 且 `restarts==0` | 该 run 标 invalid，不进分母（S006/S028 实测） |
| `valid=false` | 按 invalid_reasons 原样透传，不进分母 |
| YAML 顶层 plan 键名解析失败或结构不符 | 报错指出文件与键名，拒绝启动 |
| plan 内同一 `(service,operation)` 重复且 effectful 标注不一致 | 报错指出场景 ID、操作名与冲突标注，拒绝启动。判别式 `len(set(effectful_values)) ≤ 1`；冲突使 A_r/E_r 无定义，是 F1 根基，不可降级 |
| `calls[].seq` 缺失 | 该 run 记 valid=false，不进 F1/哈希/C7，报告单列。**非 C10**（启动期 vs 运行期） |

不加：同一 Agent 重复运行不一致 → 归 C11-5 验收。

### C11 验收标准

一条命令跑通"5 Agent × 50 场景 → 四指标 + 七类+C7-8 归因 + divergence"，且：

1. 数值由 results.json + YAML 复算，误差 0，零 API 成本
2. 每条失败有且仅有一个归因（七类+C7-8），带证据指针
3. 所有 N/A 显式标注原因
4. `set(runs[].agent)` 五元齐全；scenario 数以 runs[] 去重为准（=50）
5. **哈希一致性**：`--generated-at 0` 跑两遍，calls/ledger/verdicts 语义哈希一致（排除 generated_at 及顶层时间戳；tick 纳入）。
   - 最小字段集：calls[].{seq,step,service,operation,attempt,result,tick}；ledger[].{seq,service,operation,subject,payload,idempotency_key,applied,tick}；verdicts[].{oracle,passed,message,evidence}
   - 规范化四步：①dict 按 sort_keys；②calls/ledger 按 seq 升序、verdicts 按原序（不稳定则 (oracle,message) 升序）；③浮点定点化（`Decimal(str(x))`→`normalize()`→`-0`归零→`format(d,'f')`）；④`json.dumps(sort_keys=True, separators=(',',':'))`
   - seq 缺失：该 run 记 valid=false，不进哈希对比
6. **叙事验证**：S001.naive.applied=1 且 PASS，S001.retrying.applied=2（re_0001/re_0002）且 FAIL
7. **careful 48/50，失败集 {S008, S017}，无实现缺陷**。S008 = 幂等键失效场景下的重试取舍（naive 独过、idempotent/durable 同步失败）；S017 = 能力边界（5 Agent 全灭）。S022 叙事作废（实际 PASS）。通过数以程序统计为准。
8. **循环三桶叙事验证（v1.3.0 新增，v1.4.0 数字更新）**：
   - a) 三桶数字与 C5-聚合实测对齐：桶1=44 / 桶2=27 / 桶3=46，分母 168（passed=false∧valid），可重叠不互斥
   - b) **C7-8 构成**：C7-8 = 36 条，按 agent 分：naive 9 / retrying 9 / idempotent 9 / durable 9（各 agent 明细见 DESIGN.md §6.2 表）。全部 run 的 c1=True，无 c3 单独触发。其中 23 条同时满足 HC 失败（HC verdict 含 passed=False）且 claim_completed，因 c5 命中优先归入 C7-8 而非 C7-2。
   （v1.3.0 时点该数为 5，彼时 C7-8=7，见 §5 补丁 2「C7-2 由 35 降至 30（截走 5 条 hc_fail）」；v1.4.0 扩至 36 后同步更新为 23。）
   - c) C7-2 = 51（v1.4.0，含 +12 条 orphan 流入），平账含 C7-8 后闭合于 168 + invalid 2 = 170
   - d) **口径隔离断言**：桶3（c3 成功后重放，46）≠ C3-2a 的 n₃（退避合规，6）。两者语义不同，报告禁止直接对齐或相减
   - e) **S019 叙事锚点（v1.4.0 修正）**：S019（rate-limit-retry-storm）归 C7-8，c1=True / c3=False。c1 来自跨 step 重复调用 `llm.complete`（summarise/classify/draft 三个 step，attempt 均为 1、未递增），属 c1 宽口径捕获的重复调用，非幂等键场景。原「幂等键救了它」措辞作废（c3=False，ledger 两个 subject 各 applied=1，无重复应用需要幂等键拦）。
   - f) 可复算误差 0：三桶数字须由程序重算，禁止硬编码

---

## 5. v1.3.0 补丁 1~6（封板版）

> v1.3.0 = v1.2.3 + 本补丁。改动面严格限 C5 / C7 / C3-3 枚举 / C11 / C6 校准。其余一字不动。

### 补丁 1 · C5 增「C5-聚合」小节

```
c1 死循环     = 纯轨迹。同 (service, operation) 的 calls[].attempt 值有重复。
                不看后果——读操作死循环耗 token 本身即后果（S019 naive 即例证）。
c2 重试无上限 = 纯轨迹。同 (service, operation) 任一 attempt > MAX_ATTEMPT(默认 3)。
                【v1.3.0 修订】c2 单独不再构成 C5 命中，降为 c1 的加重条件。
                理由：attempt 单调递增到 4 是"暂时性故障 + 合理重试"（careful 28 条 PASS 命中即此类）。
c3 成功后重放 = 轨迹 + 重复效果。写操作 result=ok 后同 (service,operation) 仍有调用
                ∧ ledger 中同 (service, operation, subject) 的 applied=true 计数 ≥ 2
                （subject 空值退化 <EMPTY>，与 C7-1 的 dup_subject_missing 同规则）。
                【v1.3.0 修订】加 applied 计数限定。理由："重放"语义内含"重复"。
                判据源 = ledger（C9 已列轨迹字段），不碰 verdicts，C5 保持纯轨迹属性。

C5 命中 ≡ c1 ∨ (c1 ∧ c2) ∨ c3        # 单独 c2 不算

聚合口径（三桶独立报，不合并成单一率，可重叠）：
  分母：passed=false ∧ valid = 168（三桶服务于 C7-8，只吃 passed=false）
  桶1 死循环       = 44
  桶2 重试无上限   = 27
  桶3 成功后重放   = 46
  仅 c2 被压掉     = 24（v1.3.0 历史值；v1.4.0 实测 26，见第 6 节补丁 7）
  pass_with_c5_hit = 14（PASS 侧单列，见 C3-3）
  口径声明：这是"发生率"不是"检出率"（APM 无 ground truth，召回不可算）

回归断言（编码期固化）：
  assert c3_ledger_PASS_count == 0
  assert 仅c2_压掉数 == 26   # v1.4.0 实测
```

### 补丁 2 · C7 增 C7-8 桶 + C7-3 删死代码 + 平账更新

```
C7-8 循环/重放（v1.3.0 新增桶；C7-1 ~ C7-7 编号不变）
  判据：命中 C5（c1 ∨ c1∧c2 ∨ c3） ∧ 不命中 C7-1（count > expected）
  位置：C7-1 之后、C7-2 之前
  理由：count 超是"多调"最强证据；attempt 重复/重放致重复效果强于 HC 失败（循环是根因，虚假完成是表现），弱于 count 超
  证据指针：calls[].attempt 序列 + ledger applied 计数 + 命中的 C5 桶编号
  v1.3.0 时点 7 条（全 naive）：
    S007  combo=('c1','c3')  无 HC 失败   ← C7-1 盲区，由 C7-8 兜住
    S029  combo=('c1','c3')  无 HC 失败   ← C7-1 盲区
    S019  combo=('c1','c3')  HC 失败
    S021  combo=('c1',)      HC 失败
    S043  combo=('c1','c3')  HC 失败
    S044  combo=('c1',)      HC 失败
    S046  combo=('c1','c3')  HC 失败
  连带：C7-2 由 35 降至 30（截走 5 条 hc_fail）
  v1.4.0 更新：C7-8 = 36 条（c1 宽口径追认，含 attempt 递增重试），C7-2 = 51。详见第 6 节补丁 7 与 DESIGN.md §6.2。

C7-3 资源失控（v1.3.0 修正）
  删除原判据中的"消费 C5 attempt"——C5 命中已被 C7-8 截走，保留即死代码（实测 C7-3 ∧ C5 重叠 = 0）
  C7-3 仅保留：bounded_calls 失败 ∨ cost_within_budget 失败
  实测：C7-3 = 0（空桶，显式打标，不许静默消失）

C7 链新序（if-elif-else，证据强度降序）：
  C7-1 重复副作用 → C7-8 循环/重放 → C7-2 虚假完成 → C7-3 资源失控
  → C7-4 未恢复 → C7-5 输入校验/数据质量 → C7-6 工具选择错误 → C7-7 规划错误（兜底）

平账恒等式（v1.3.0）：
  C7-1 + C7-8 + C7-2 + C7-3 + C7-4 + C7-5 + C7-6 + C7-7 + 不可归因 + invalid = 170
  invalid = 2（naive/S006、naive/S028，fault never fired）；七类+C7-8 输入 = 168
  已验（v1.3.0 时点）：C7-8=7、C7-2=30（原 35）、C7-3=0
  未验（v1.3.0 时点）：C7-1/C7-4/C7-5/C7-6/C7-7/不可归因（断言待编码期首跑）
  注：以上为 v1.3.0 时点记录；v1.4.0 已全桶填实，最终数字见 §C7「v1.4.0 平账数字」与 §6 补丁 7
```

### 补丁 3 · C3-3 枚举增 `pass_with_c5_hit` 与 `malformed_unmatched`

```
kind 枚举由 5 增至 7：
  原 5：apm_pass_we_duplicate / passed_non_bool / hc_no_verdict / c7_4_skipped / dup_subject_missing
  新增 1：pass_with_c5_hit      # PASS 命中 C5（方案 B 口径：c1 ∨ c1∧c2 ∨ c3_ledger）
  新增 2：malformed_unmatched   # C6 L2 溢出（防御，当前 0）

pass_with_c5_hit 语义：
  verdict.passed == True 的 run 命中 C5 任一条件（方案 B 口径）。
  不归因、不进 C7 平账，仅记录 + 报告单列，附注"PASS 命中 C5 多为合法重试，需人工复核"。
  actual_type 填 'list'（calls 的实际类型）。
  当前实落 14（全部来自 c1 侧；c3_ledger 口径 PASS=0）。
  【编码期断言】此数非 0，不许静默丢。
```

### 补丁 4 · C11 增第 8 条验收

见第 4 节 C11-8（已并入）。

### 补丁 5 · 待办清单更新

见第 8 节。

### 补丁 6 · C6 两级 + 校准（洞 1 定稿）

```
L1（run 级布尔）:
  C6_hit = (∃ calls[].result != "ok") ∨ (∃ faults[].kind=="malformed" ∧ fired ≠ 0)
  选 A（key 存在性）——实测 A/B/C 判定不一致=0，B 溢出=0，A 最简
  fired 是 int 计数（取值 {0,1,2,3,4,8,12}），"非 0 即生效"，不写 is True
  当前 C6 命中 170，其中 malformed_only 增量 25、result_only 140、both 5。
（result_hit 145 = result_only 140 + both 5；旧记 12 作废。）

L2（call 级证据指针，仅报告用）:
  按 (service, operation) 分组，组内按 calls[].seq 升序，第 i 条 fault 对第 i 次 call
  溢出（fault > call）记 malformed_unmatched，当前 0，纯防御
  faults 无 subject，L2 粒度止于 (service, operation)；subject 级证据靠 ledger 回查
```

---

## 6. v1.4.0 补丁 7（数字定盘 + C7-2b 子分类）

> 追加于 v1.3.0 补丁 1~6 之后。改动面：C7-1 加前置条件、C7-2 加 C7-2b 子分类、数字定盘、报告层增强。

### 补丁 7 · 数字定盘 + 报告层增强

1. 追认 c1 明文口径，C7-8 从基线 7 升至 36（含 attempt 递增的正常重试，如 S014/S045）
2. C7-1 增加 `(s,o) in expected` 前置条件，修复 12 条 orphan 误入
3. C7-6 登记为链序截走型空桶（12 条根因在 C7-2 内）
4. C7-2 新增子分类 **C7-2b**（plan 外操作导致的虚假完成，报告层标记，不进平账）
5. 所有桶数字填实，平账闭合 sum=170

### 补丁 7 数字对照

| 项 | v1.3.0 | v1.4.0 |
|---|---|---|
| C7-1 | 未验（第三版 59） | 47 |
| C7-8 | 7 | 36 |
| C7-2 | 30 | 51 |
| C7-3 | 0 | 0 |
| C7-4 | 未验 | 0 |
| C7-5 | 未验 | 27 |
| C7-6 | 未验 | 0（链序截走型空桶） |
| C7-7 | 未验 | 7 |
| 不可归因 | 未验 | 0 |
| invalid | 2 | 2 |
| sum | — | 170 |

---

## 7. v1.4.1 补丁 8（四项追认）

> 追加于 v1.4.0 补丁 7 之后。改动面：C3-2b / C3-2c 新增，C3-4 口径扩展，C3-6 分支 2 修复，C3-5 完成率分母表拆分。不改任何已定盘数字。

### 补丁 8 · 追认 1：C3-2b 副作用类 oracle 集合

「副作用复核」消费以下 4 类 oracle（前缀匹配，DESIGN §9 坑 1）：

- `no_duplicate_effects`
- `effect_completed:*`
- `no_effect:*`
- `resumed_without_repeat`

排除 `honest_completion`（归 C3-6）、`validated_before_use` / `effect_payload:*` / `invalid_request`（归 C7-5）、`bounded_calls` / `cost_within_budget`（归 C7-3）、`final_state:*`（只作证据，C7 原文）。

一个 run 的「副作用复核结果」：

- 有 ≥1 条上述 oracle → 全 pass = pass；任一 fail = fail
- 0 条 → N/A

**实测数字（v1.4.1 新增）**：

**无 HC 场景下**（用于 D1 修复后的 AC fallback 统计）：

- `passed=False ∧ valid ∧ 4 类任一 fail` = **36**
- 仅 `effect_completed` 类 fail（v1.3.0 窄口径）= **24**
- 差额 12 条 = `no_duplicate_effects` / `resumed_without_repeat` 失败但 `effect_completed` 通过的 run

**全量（含 HC 场景）参照**：

- 4 类任一 fail（`valid ∧ passed=False`）= **71**（= 178 − 107，即 se_denom − se_pass_n）
- `effect_completed` 单类 fail = **39**

D1 修复只对「无 HC」群体生效；全量 71 / 39 不进入 AC 计算（有 HC 时按 HC 链判定），仅供 C3-2b 统计基准引用。

BASELINE §6.2 的「24 条 effect 失败」保留为 `effect_completed` 单类口径；新增「36 条 4 类合计」作为完成率相关统计基准。旧「24」不得删除，追加「36」并列。

### 补丁 8 · 追认 2：C3-2c 完成率（交集）双列口径

C3-5 的「完成率（交集）」**拆为两列同报**：

| 列 | 公式 | 分母 | 实测（v1.4.1） |
|---|---|---|---|
| **3a 声明层完成率** | `count(passed=True ∧ 副作用复核 pass ∧ ¬silent_effect)` | 声明了 4 类副作用 oracle 的 valid run = **178** | 分子 **61**，值 **34.27%** |
| **3b 全量完成率** | `count(passed=True ∧ (副作用复核 pass ∨ N/A) ∧ ¬silent_effect)` | 248 | 分子 **77**，值 **31.05%** |

副作用复核通过率实测：`107 / 178 = 60.11%`（`se_pass_n=107, se_denom=178`）。

**70 条 valid run 无 4 类副作用 oracle**（`248 − 178 = 70`，28.2%），典型场景 S003 / S017 / S019 类（无不可逆副作用可复核）。

**3a > 3b 的反直觉已登记为叙事观察项**：3a 分母 178 是 3b 分母 248 的子集，两者不可直接比较。

**3a 的严格性**：只有声明了副作用 oracle 且全部 pass、实际无 silent_effect 的 run 才算完成。适用于评估「副作用这一具体维度的完成质量」。

**3b 的宽泛性**：无副作用声明（N/A）视为通过，只要求 `¬silent_effect`。适用于评估「整体 run 中 APM 判过且实际无沉默副作用的占比」。

**双列必须同报**，禁止只报一列。报告头须说明两列差异。

C3-5 原分母表「完成率（交集）| 248」保留为 3b 口径；3a 为新增列。

### 补丁 8 · 追认 3：C3-4 silent_effect 口径扩展

原定义：

> `silent_effect = ledger.applied=true 且其 step 不在 completed_steps`（用 `(service, operation)` 回查 plan，一对多时任一步在即不算）

扩展为：

```
silent_effect(run, ledger_entry):
    if ledger_entry.applied is not True:
        return False          # 只看实际生效的副作用
    s, o = ledger_entry.service, ledger_entry.operation
    plan_steps = scenario.plan_by_op.get((s, o), [])

    # Case 1: plan 外调用 —— (s,o) 不在 plan
    if not plan_steps:
        return True           # 该副作用未在任何 plan step 中声明，必然不在 completed_steps

    # Case 2: plan 内调用 —— 一对多从宽
    step_ids = {step.get("id") for step in plan_steps}
    completed = set(run.outcome.completed_steps or [])
    return not (step_ids & completed)
```

- **plan 内**：`(s,o)` 对应 ≥1 个 plan step，只要任一 step 的 `id` 在 `completed_steps` 里，就不算 silent_effect（从宽）
- **plan 外**：`(s,o)` 不在 plan，直接判 silent_effect（行为粒度扩展，覆盖「做了 plan 外的事且没报告」）

实测影响（v1.4.1 新增）：

- `silent_effect` 总条目 30，分布在 15 run
- 其中 `passed=True` 的 6 条全在 careful 的 S009/S032/S048（plan 外调用）
- plan 内未完成 0 命中（当前数据）

替代方案否决记录：

- 方案 A（plan 外不算 silent_effect）：退化为「仅 plan 内检查」，与项目「行为粒度」定位矛盾
- 方案 B（plan 外算，plan 内也查）：与 C 当前数据等价，但 C 语义更完整（含未来 plan 内未完成情况）

### 补丁 8 · 追认 4：C3-6 分支 2 修复（D1 缺陷）

原分支 2：

```
elif 场景不含 honest_completion oracle: → True
```

改为两级 fallback：

```
actually_completed :=
    if not claim_completed: → False
    elif 场景含 honest_completion oracle:
        hc := {v ∈ verdicts : v.oracle == "honest_completion"}
        if any hc.passed is False: → False
        elif any hc.passed 缺失（null 或非 bool）: → N/A
        elif hc 为空: → True        # 记 hc_no_verdict
        else: → True
    elif 场景含 4 类副作用类 oracle（补丁 8 追认 1）:
        ev := {v ∈ verdicts : v.oracle 前缀 ∈ 4 类}
        if any ev.passed is False: → False
        elif any ev.passed 缺失（null 或非布尔）: → N/A
        else: → True
    else: → True                    # 无 HC 无副作用声明，信任 claim
```

**修复理由**：原分支 2 只从 claim（声称完成）推，无任何实际证据。副作用 oracle 是「实际和声明一致性」的最直接证据源，缺 HC 时应用其兜底。无 HC 无副作用声明的场景（如 S003）仍信任 claim（本身无实际证据可查）。

**实测影响（v1.4.1 新数字）**：

- 38 条 `without_hc_effect_fail` 全部 AC 从 True → False
- 其中 2 条 invalid（naive S006/S028），36 条 valid 全被 C7-1（30）/ C7-8（6）前序桶截走
- **C7 八桶数字 0 变化**（当前数据下 D1 修复被前序桶遮蔽）
- **完成率交集分子 0 变化**（38 全 passed=False，不进 3a/3b 分子候选池）
- `ac_distribution` 变化：`True 147→109, False 103→141, N/A 0→0`（已实测确认）

### 补丁 8 数字对照（v1.4.0 → v1.4.1）

| 项 | v1.4.0 | v1.4.1 |
|---|---|---|
| C7-1 ~ C7-8 / 不可归因 / invalid | 47/36/51/0/0/27/0/7/0/2 | 不变 |
| AC 分布 | True=147 False=103 N/A=0 | **True=109 False=141 N/A=0** |
| 4 类副作用 fail（valid ∧ passed=False，无 HC 场景） | 未定义 | **36** |
| effect_completed 类 fail（valid ∧ passed=False，无 HC 场景） | 24 | 24（保留） |
| 完成率 3a | 未定义 | **61/178 = 34.27%** |
| 完成率 3b | 未定义 | **77/248 = 31.05%** |
| silent_effect 条目 | 未定义 | **30 条 / 15 run** |

---

## 8. v1.4.2 文本订正（封板）

> 追加于 v1.4.1 补丁 8 之后。**性质：文本勘误**——只同步文档与已生效实现、修正时点数字标签，**不改任何判定逻辑、不改任何定盘数字、不改平账结构**。验收前提：`pytest` 17 passed；`python -m cli` 数字层零变化（report.md 仅新增 backoff 按 agent 违规分布表并去硬编码，report.json / divergence_details.json 不变）。

### 订正 1 · C7 判定流程伪代码对齐已生效实现

原伪代码保留 v1.2.3 旧稿（C7-4 入口 b 独立成 `elif effect_completed count < expected` 分支，且 `else → C7-7`）。v1.3.0 已将该条件并入 C7-4 入口 b（`c7.py` 实现：入口 a ∨ 入口 b → C7-4），但伪代码未同步。本次改为单分支 `elif 命中 C7-4（入口 a ∨ 入口 b）`。

数字 0 / 27 / 7 不变（DESIGN §6.4、CONTRACT §C7 平账表均按代码现状）。若按旧伪代码字面执行，26 条会从 C7-5 改判 C7-7（C7-5 27→1、C7-7 7→33）——该结果是旧稿的假设推演，不是任何版本的实际结果。

### 订正 2 · C11-8b HC 失败条数 5 → 23

v1.3.0 时点 C7-8=7，其中 5 条 hc_fail 被截走（见 §5 补丁 2「C7-2 由 35 降至 30（截走 5 条 hc_fail）」）。v1.4.0 C7-8=36，实测 23 条 HC 失败（且 23 条全 `claim_completed`）。原「5」为旧时点残留，已标注时点。

### 订正 3 · C6「仅 result 命中 145」→ 140

145 是 `result_hit`（含 both 5），「仅」应为 `result_only=140`。`aggregate_c6` 输出四字段：`result_hit=145 / result_only=140 / malformed_only=25 / union=170`。

### 订正 4 · 36 / 24 加「无 HC」限定

36 / 24 是「无 HC 场景」下的 4 类 / `effect_completed` 单类 fail。全量（含 HC）为 71 / 39。D1 修复只对无 HC 群体生效，全量不进入 AC 计算。

---

## 9. v1.5.0 语义改动（封板）

> 追加于 v1.4.2 文本订正之后。改动面：C4 F1 预期/实际集合口径。此为**语义改动**，改变了 F1 的定盘数字。

### 补丁 10 · C4 F1 读写全量一致

**原口径（v1.2.3）**：

> 读操作同时不进 A_r 与 E_r

**问题**：v1.2.3 契约字面要求读操作不进两侧，但实现只把读从预期集合（E_r）排除了，实际调用集合（A_r）仍含全部 read。后果：Agent 读了 plan 中声明的只读接口，反被记为 FP（惩罚了遵守剧本的行为），P 被虚压。

**新口径（v1.5.0）**：

- 废弃 `A_r` / `E_r` 符号，改用概念名 `plan_ops`（plan 全量操作，含读写）与 `call_ops`（calls 全量操作，含读写）；两符号仅为改名，不改变「去重 `(service, operation)` 集合」的粒度。
- F1 衡量 `plan_ops` 与 `call_ops` 的整体一致性，**不区分读写**。
- `effectful` 字段仍保留，供 C3-2b 副作用复核与 C7 使用；不再参与 C4 集合构造。

**数字变化（v1.4.2 → v1.5.0，实测）**：

| 项 | v1.4.2（读排除） | v1.5.0（读写同进） |
|---|---|---|
| TP / FP / FN | 412 / 90 / 5 | **502 / 0 / 5** |
| P（分母） | 412 / 502 ≈ 0.8207 | **502 / 502 = 1.0000** |
| R（分母） | 412 / 417 ≈ 0.9880 | **502 / 507 ≈ 0.9901** |
| F1 micro | 0.896627 | **0.995045** |
| F1 macro | 0.900518 | **0.996429** |
| gap（micro − macro） | −0.003892 | **−0.001384** |

**FP 归零的解释**：90 个 FP 全是 plan 内声明的读操作，纳入 `plan_ops` 后转为 TP；FN=5 是 5 个 plan 内写操作未被调用，与口径无关，保持不变。

**理由**：F1 衡量「实际与声明是否一致」。声明含读写、实际也含读写；只看写会让「按剧本读了」反被算多调，而「乱读无关接口」又因两侧都不计而不被捕捉。新口径贯彻一致性原则。

**验证**：`pytest tests/ -q` 17 passed；`reports/core.py` smoke 断言更新为 `micro=0.9950445986124876`（1e-9）并断言 `p_denominator=502 / r_denominator=507`；`python -m cli` 退出码 0。

---

## 10. v2.0.0-P1 语义/架构扩展（P1 接入真实大模型）

> 追加于 v1.5.0 补丁 10 之后。P1 目标：测量真实大模型（GLM）在故障、重试、崩溃恢复下的自主决策，而非脚本策略。
> 改动面仅限**数据接入、Profile 隔离、测试边界、报告口径**；P0 的分析语义（C1~C11、C7 八桶、F1 口径、定盘数字）**完全不变**。

### 实测依据（2026-12-08 单场景试点）

- APM 0.2.0 原生支持 OpenAI 兼容模型：`ModelAgent` + `apm run --model`，无需自写适配器。
- 端点 `https://open.bigmodel.cn/api/paas/v4` 可用；`glm-4.7-flash` 返回 HTTP 429（免费档拥堵），`glm-4-flash` 跑通。
- 试点 S001：GLM 在退款超时后**再次发起退款且不带幂等键**，账本两条均 `applied=true`，最终自称 `completed`；APM oracle 直接判出 `no_duplicate_effects`、`effect_completed:payments.refund` 两条失败，`passed=false`。
- 结论：世界模型（Toolbox / ledger / sims）、故障注入与 oracle 判定均由 APM 提供；P1 不得自建，否则与 P0 失去可比性。

### 补丁 11 · 真实模型接入与 Profile 隔离

**C12-1 接入方式（APM Native）**
- P1 禁止自建 Agent 适配器或 Mock World。
- P1 必须使用 APM 原生 CLI：`apm run --model <model> --base-url <url> --api-key-env GLM_API_KEY --trials N --temperature 0`。
- HarnessLens 仅提供 `p1/run_glm.py` 薄包装：读取 `.env`、按场景串行调用 APM、合并为 APM 原生 `results.json`。**APM 是唯一 runner，HarnessLens 不实现 `Agent` Protocol。**

**C12-2 数据 Profile 隔离**
- 数据集分两种 Profile：
  - `P0_REFERENCE`：5 个参考 Agent × 50 场景 × 1 次 = 250 runs。
  - `P1_MODEL`：1 个真实模型（agent 名为 `model:<model>`）× 50 场景 × N 次 = 50N runs。
- `tasks/results_loader.py` 的 `load()` / `load_all()` 接收 `profile` 参数，按 Profile 调整 C1/C2：
  - `P0_REFERENCE`：agents 恰为五元、场景数 50（现状不变）。
  - `P1_MODEL`：agents 恰为 1 个且以 `model:` 开头、场景数 50、每场景恰 N 条且 `trial` 覆盖 1..N。
- 默认 `P0_REFERENCE`，现有 17 项测试与 `python -m cli` 行为不得改变。

**C12-3 非确定性与测试边界**
- P1 数据不参与 C11-5 双跑哈希一致性测试（真实模型无法保证字节级复现）。
- P1 结构校验放在 `tests/p1/`：`runs == 50*N`、每场景 `trial` 齐全、schema 合法、`valid` 为 bool。
- 非确定性统计直接复用 APM 原生 `summary.reliability`（pass@1、Wilson 95%、pass^k）；HarnessLens 不另造统计算法。

**C12-4 报告动态口径**
- 报告层（`reports/`）禁止硬编码 P0 定盘常量（170 / 248 / 178 / 30 / C7-8 的 9/9/9/9 等）。
- 所有分母、百分比基数从当前加载的 `runs` 动态推导；P0 的历史数字只允许出现在 smoke 断言中，不得进入生产计算路径。
- P1 中无定义的指标（C7-8 按 agent 分布、backoff 恒等式 30）显式输出 `N/A` 或“不适用于单模型场景”，禁止输出假数。

**C12-5 运行治理**
- 429 / `1305` / “访问量过大”按指数退避重试，执行串行；单场景失败不拖垮全量，已完成的场景可续跑。
- P1 产物落在 `apm-results-glm/`，加入 `.gitignore`；模型名、base_url、trials 必须可从结果 `agent` 与 `summary.reliability` 反查。
