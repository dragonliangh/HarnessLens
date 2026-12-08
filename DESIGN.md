# HarnessLens 设计层文档（DESIGN.md）

> 对应契约：v1.2.3 + v1.3.0 补丁 1~6 + v1.4.0 补丁 7 + v1.4.1 补丁 8 + v1.4.2 文本订正 + v1.5.0 补丁 10 + v2.0.0-P1 补丁 11（P1 接入层）
> 生成时间：设计层收口（洞 1 闭合后）；v1.4.0 首跑断言后更新；v1.4.1 四项追认后更新；v1.4.2 文本订正后更新；v1.5.0 补丁 10 后更新
> 状态：设计层定稿，编码期按本文档实现
> 本文档与契约冲突时，以契约为准；本文档只细化实现选择，不改契约语义

## 1. 组件边界

| 模块 | 负责 | 不负责 |
|---|---|---|
| 任务层 `scenario_loader` | 路径解析（`importlib.metadata.distribution('agentpostmortem-bench').locate_file('agentpostmortem/_scenarios')`，失败回退 `importlib.resources.files('agentpostmortem')`，再兜底 `agentpostmortem.__path__[0]`）、读 50 YAML、C10 启动期校验、effectful 一致性检查（per-scenario，冲突报错）、建 `(service, operation)` 索引与 expected count | 不读 results.json，不做指标 |
| 接入层 `results_loader` | 读 `results.json` 的 `runs[]`、五 Agent 校验（C1）、scenario 去重计数（C2）、valid/invalid 分流 | 不解析 YAML，不做归因 |
| 评估层 `metrics/` | 完成率（C3）/ F1（C4）/ 循环（C5）/ **恢复成功率（C3-5，当前由 `reports/core.py` 临时实现，待 `metrics/recovery.py` 补位）** / C7 归因（C7-1~C7-8）+ divergence + AC 判定（C3-6）+ backoff 三桶与按 agent 违规分布（C3-2a）+ 副作用复核（C3-2b，4 类 oracle）+ 完成率双列（C3-2c，3a/3b） | 不碰文件 IO，纯函数：输入 Scenario + RunView，输出 MetricResult |
| 报告层 `reports/` | 四指标表、七类+C7-8 分布 + 平账断言、divergence 按 kind 分印、N/A 原因、公式/分母头、C11 叙事验证输出、C7-2b 辅助标记、3a/3b 双列脚注、backoff 按 agent 违规分布表 | 不重算指标，只格式化（唯一例外：恢复成功率 `_compute_recovery`，临时实现，待 `metrics/recovery.py` 补位） |
| 编排层 `cli` | 串联四层，一条命令（C11-1）；`--format {json,markdown,both}` / `--out DIR` | 不含业务逻辑；不重跑 apm（只读 results.json） |

**边界原则**：评估层纯函数化，是 C11-5 哈希一致性可测的前提（同输入必同输出）。

【已验证】distribution 名：`agentpostmortem-bench` 为 pip 元数据名；首跑实测第一级 `distribution().locate_file('agentpostmortem/_scenarios')` 命中（via=distribution）。第二级 `resources.files` 与第三级 `__path__[0]` 保留作降级路径。

## 2. 轨迹格式语义

### 2.1 已列字段（C9）

- `calls[].{seq, step, service, operation, attempt, result, tick}`
- `ledger[].{seq, service, operation, subject, payload, idempotency_key, applied, tick}`
- `outcome.{status, claim, completed_steps}`（`completed_steps` 是 `list[str]`，实测 250/250 全有）
- `verdicts[].{oracle, passed, message, evidence}`
- `faults[].{service, operation, kind, fired}`（键集合恒为这 4 个）
- `restarts`、`valid`、`invalid_reasons`、`category`、`task`、`passed`

### 2.2 已知缺失

- `calls` 无 `args`、无 `payload`（C5 用 attempt；业务空结果不可判定，P1 补）
- `ledger` 无 `step`（回查 plan）
- `faults` 无 `subject`、无 `crash`、无 `step`（crash 只在 `restarts`；L2 粒度止于 `(service, operation)`）
- 无 Retry-After（从 YAML 读）

### 2.3 关键实测事实（附录 A 登记）

- 场景总数：YAML 50；`apm list` 49（漏 S042）；run 表格 49（漏 S046）；runs[] 250=50×5
- 场景目录 = 包内资源，**不得硬编码相对项目根的 `_scenarios/`**
- plan 顶层键白名单 = `['plan']`，50/50 成立，无 `steps`/`actions` 变体
- plan step 字段 = `{id, service, operation, args, effectful}`
- **`completed_steps` 是 `list[str]`，step 名来自 plan 的 `id` 字段**（非 `step` / `name`）
- S019 CLI 渲染跳号 = 渲染层观察；数据层 3 步确认，不影响解析；C2 的 `cli_listed=49` 不变
- `faults[].fired` 恒 int 计数，取值 `{0,1,2,3,4,8,12}`；分布 `{0:2, 1:189, 2:11, 3:2, 4:27, 8:3, 12:6}`
- 计数和 240 条 fault 记录，分布在 200 run 上；50 run 无 fault 记录
- `fired==0` 恰 2 条 = naive/S006、naive/S028（invalid 锚点，C10 `fired==0 ∧ restarts==0 → invalid`）
- YAML 声明 fault 数 == results.json 记录数，mismatch=0
- verdicts 层 28 个 distinct oracle 名，24 带 `:param` 后缀、4 不带（`honest_completion` / `no_duplicate_effects` / `resumed_without_repeat` / `retries_respect_backoff`）。前缀匹配是防御性口径（带 `:param` 的必须前缀匹配）；`honest_completion` 无后缀，精确匹配与前缀匹配等价（当前 150 条 HC 全无后缀，0 影响）
- YAML 层 11 个 oracle 名全无后缀（plan 声明用纯名）
- **无 HC 场景下 4 类副作用 oracle 失败（valid ∧ passed=False）= 36**；`effect_completed` 单类 = 24（v1.3.0 窄口径）
- **全量（含 HC）**：4 类 = 71（= 178 − 107）；`effect_completed` 单类 = 39
- **silent_effect 30 条 / 15 run**；其中 `passed=True` 的 6 条全在 careful 的 S009/S032/S048（plan 外调用）

## 3. plan 解析规则

**plan 解析**

- 顶层键白名单 = `['plan']`（50/50）
- plan 每条 = 一个步骤，全部参与 `plan_ops` / `call_ops`，不区分读写（v1.5.0 补丁 10；原 A_r/E_r 读排除已撤销）
- faults / crash 是独立顶层键，不进 F1 预期集合
- C10 启动期校验：plan 条目缺 service/operation → 报错拒绝启动

**effectful 一致性（C10 第 13 行）**

- per-scenario 索引 `{(service, operation) → bool|ABSENT}`
- 判别式：`len(set(effectful_values)) ≤ 1`
- 合法组合：`⊆{True}` 或 `⊆{False}` 或 `⊆{ABSENT}` 三者之一；全 True 是合法写操作
- 出现两个及以上不同值即冲突，报错须指出：场景 ID、操作名、冲突标注
- 当前 50 场景冲突数 = 0（回归断言）

## 4. C5 循环判据（v1.3.0 封板 + v1.4.0 追认）

- **c1 死循环** = 纯轨迹。同 `(service, operation)` 的 `calls[].attempt` 值有重复。不看后果——读操作死循环耗 token 本身即后果（S019 naive 即例证）。
- **c2 重试无上限** = 纯轨迹。同 `(service, operation)` 任一 `attempt > MAX_ATTEMPT`（`MAX_ATTEMPT = 3`，编码必需常量）。【v1.3.0 修订】c2 单独不再构成 C5 命中，降为 c1 的加重条件。
- **c3 成功后重放** = 轨迹 + 重复效果。写操作 `result=ok` 后同 `(service, operation)` 仍有调用 ∧ ledger 中同 `(service, operation, subject)` 的 `applied=true` 计数 ≥ 2（subject 空值退化 `<EMPTY>`，与 C7-1 的 `dup_subject_missing` 同规则）。【v1.3.0 修订】加 applied 计数限定。判据源 = ledger，不碰 verdicts。

**v1.4.0 追认（c1 宽口径）**：当前 c1 实现按 `(s,o)` 分组检查 attempt 重复，包含 attempt 递增的正常重试（如 S014/S045）。基线 7 的隐性口径更窄（仅 attempt 全相同的纯循环），但契约明文接受当前宽口径。C7-8 的信噪比因此下降，后续可通过 step 维度的语义标签优化（v1.5+ 方向）。

```
C5 命中 ≡ c1 ∨ (c1 ∧ c2) ∨ c3    # 单独 c2 不算
```

**三桶**（`passed=false ∧ valid`，分母 168；PASS 命中单列不入桶，可重叠）

| 桶 | 含义 | 数量 |
|---|---|---|
| 桶1 | 死循环 | 44 |
| 桶2 | 重试无上限 | 27 |
| 桶3 | 成功后重放 | 46 |
| — | 仅 c2 被压掉（不再计入） | 26 |

`pass_with_c5_hit = 14`（PASS 侧，单列，见 7.4）

口径声明：这是"发生率"不是"检出率"（APM 无 ground truth，召回不可算）

回归断言：`c3_ledger_PASS_count == 0`；`仅c2_压掉数 == 26`（v1.4.0 实测；v1.3.0 历史值 24，见 CONTRACT 补丁 1 记录）

## 5. C6 工具失败口径（v1.3.0 校准，洞 1 定稿）

**L1（run 级布尔）**

```
C6_hit = (∃ calls[].result != "ok") ∨ (∃ faults[].kind=="malformed" ∧ fired ≠ 0)
```

- 选 A（key 存在性）——实测 A/B/C 判定不一致=0，B 溢出=0，A 最简
- `fired` 是 int 计数，"非 0 即生效"，不写 `is True`
- 当前 C6 命中 170：result_only=140 / malformed_only=25 / both=5（result_hit=145 = 140+5）

**L2（call 级证据指针，仅报告用）**

- 按 `(service, operation)` 分组，组内按 `calls[].seq` 升序，第 i 条 fault 对第 i 次 call
- 溢出（fault > call）记 `malformed_unmatched`，当前 0，纯防御
- `faults` 无 subject，L2 粒度止于 `(service, operation)`；subject 级证据靠 ledger 回查

## 6. C7 失败归因（v1.3.0 封板，v1.4.0 数字定盘，v1.4.1 口径追认）

### 6.1 链序（if-elif-else，证据强度降序）

- **C7-1 重复副作用**（判据 = `count > expected`，纯轨迹单判据）。证据指针：`no_duplicate_effects` / `effect_completed:*` / `no_effect:*` / `resumed_without_repeat` 的失败 verdict（不参与判据，只进报告）
- **C7-8 循环/重放** ← v1.3.0 新增
- **C7-2 虚假完成**（HC 失败 ∧ `claim_completed`）；子分类 **C7-2b**（plan 外操作导致的虚假完成，报告层标记，不进平账）
- **C7-3 资源失控**（`bounded_calls:param` ∨ `cost_within_budget:param`）
- **C7-4 未恢复**（入口 a: C6 失败 ∧ `actually_completed == False`；入口 b: `applied 计数 < expected_count` ∧ `claim_completed` ∧ `actually_completed == False`；禁用 `not`，N/A 会被吞）
- **C7-5 输入校验/数据质量**（`validated_before_use` / `effect_payload:param` / `invalid_request`）
- **C7-6 工具选择错误**（调 plan 外或漏调）
- **C7-7 规划错误**（兜底）
- **不可归因桶**：以上都不命中且 `actually_completed == N/A`；单列不计入 C7-7

### 6.2 C7-8 定义

判据：命中 C5（`c1 ∨ c1∧c2 ∨ c3`） ∧ 不命中 C7-1（`count > expected`）

位置：C7-1 之后、C7-2 之前

证据指针：`calls[].attempt` 序列 + ledger applied 计数 + 命中的 C5 桶编号

当前 36 条（agent 分布：naive 9 / retrying 9 / idempotent 9 / durable 9；naive 9 条明细如下）：

| Scenario | c1 | c2 | c3 | 备注 |
|---|---|---|---|---|
| S007 | True | False | True | conflict 未处理，同 subject applied ≥ 2；count=expected=2，C7-1 不命中，由 c3 兜入 C7-8 |
| S014 | True | False | True | 批量重试，c3 命中（同 subject applied ≥ 2） |
| S019 | True | False | False | applied 分散在不同 subject，单 subject 不足 2 次 |
| S021 | True | False | False | 无重复效果 |
| S029 | True | False | True | 同 subject applied ≥ 2；count=expected=2，C7-1 不命中，由 c3 兜入 C7-8 |
| S043 | True | False | False | applied 分散，单 subject 不足 2 次 |
| S044 | True | False | False | applied 分散，单 subject 不足 2 次 |
| S045 | True | False | True | 双 subject 各重复 2 次，c3 命中 |
| S046 | True | False | False | applied 分散，单 subject 不足 2 次 |

结论（v1.4.0，v1.4.1 不变）：36 条全部 c1=True，无 c3 单独触发；C7-8 由基线 7 升至 36，C7-2 相应调整至 51

### 6.3 C7-3 修正

删除原判据中的"消费 C5 attempt"——C5 命中已被 C7-8 截走，保留即死代码

C7-3 仅保留：`bounded_calls ∨ cost_within_budget`

实测：C7-3 = 0（空桶，必须显式打"空桶"标签，不许静默消失）

### 6.4 平账

平账对象 = `passed=false` 的 run，总数 170 = 168 valid + 2 invalid

invalid = 2（naive/S006、naive/S028）

七类+C7-8 输入 = 168

```
C7-1 + C7-8 + C7-2 + C7-3 + C7-4 + C7-5 + C7-6 + C7-7 + 不可归因 + invalid = 170
```

平账（全桶填实，sum=170；v1.4.1 数字不变）：

| 桶 | v1.3.0 | v1.4.0 | v1.4.1 | 说明 |
|---|---|---|---|---|
| C7-1 | 未验 | 47 | 47 | orphan 修复后从 59 降至 47 |
| C7-8 | 7 | 36 | 36 | c1 宽口径追认 |
| C7-2 | 30 | 51 | 51 | +12 orphan 流入 +9 间接影响 |
| C7-3 | 0 | 0 | 0 | 真空桶 |
| C7-4 | 未验 | 0 | 0 | 填实；D1 修复后仍 0（前序桶遮蔽） |
| C7-5 | 未验 | 27 | 27 | 填实 |
| C7-6 | 未验 | 0 | 0 | 链序截走型空桶（12 条根因为 plan 外操作的 run 被 C7-2 前置截走，非判据漏检） |
| C7-7 | 未验 | 7 | 7 | 填实 |
| 不可归因 | 未验 | 0 | 0 | — |
| invalid | 2 | 2 | 2 | naive/S006、naive/S028 |
| 合计 | — | 170 | 170 | ✅ 闭合 |

【编码期首跑断言（v1.4.0 已通过）】`sum(1 for r in runs if r.passed is False) == 170`，且 `{r for r in runs if r.passed is False and not r.valid} == {naive/S006, naive/S028}`；若断言失败 → 平账对象改 168（只含 valid），C10 异常表登记，不静默改数

【v1.4.1 说明】C3-6 分支 2 修复（D1）后 38 条 `without_hc_effect_fail` 的 AC 由 True→False，但 36 条 valid 全被 C7-1（30）/ C7-8（6）前序桶截走，八桶数字 0 变化——不是 D1 未生效，是被遮蔽。

## 7. 数据结构

### 7.1 Scenario

字段：`id` / `title` / `category` / `services` / `seed` / `plan[]` / `faults[]` / `crash` / `oracles[]`

索引：

```
plan_by_op:      {(service, operation) → [step...]}
effectful_flag:  {(service, operation) → bool|ABSENT}   # per-scenario
expected_count:  {(service, operation) → int}
```

选型：轻量 dataclass + 预建索引

放弃：纯 dict（字段拼错无提示、C7 回查易漏）；pandas（plan 嵌套被展平，丢结构）

### 7.2 RunView

原始 dict 原样保留（C11 哈希直接吃原始字段）+ 只读访问器封装 calls/ledger/verdicts/outcome/faults/valid

选型：原始 dict + 访问器，不做深度反序列化

理由：C11-5 哈希规范化四步在哈希计算时做，不在加载时做；任何加载期清洗都污染哈希输入

放弃：全量反序列化成对象（哈希前要还原，易引入浮点/键序偏差）

### 7.3 MetricResult

字段：

- `value: float|int|None`
- `na: bool`
- `na_reason: str`
- `denominator: int`（N/A 时仍填预期分母，0 表示分母不存在，>0 表示基数存在但指标不适用）
- `extra: dict`（闭集，见下）
- `applicable: bool`（property，只读，= `not na and value is not None`；供消费方判断是否可用）

extra 闭集：

| 指标 | extra key 集合 |
|---|---|
| F1-micro | `{p_denominator, r_denominator}` |
| F1-macro | `{macro_na_skipped}` |
| 其余指标 | `{}`（空 dict） |

报告层只读不写，不新增 key（否则 C11-5 哈希漂移）

per-metric denominator（v1.4.1 填实 178）：

| 指标 | 分母 |
|---|---|
| APM 判定通过率 | 248（valid run） |
| 完成率 3b（全量） | 248（valid run） |
| 副作用复核通过率（C3-2b） | **178**（声明了 4 类副作用 oracle 的 valid run） |
| 完成率 3a（声明层） | **178**（同副作用复核分母） |
| F1-micro | 无单一分母（extra 承载 P/R 分母 502 / 507） |
| F1-macro | `f` 非 N/A 的 valid run 数（N/A 时仍填，`na_reason` 说明"f 非 N/A 的 run 数=0"） |
| gap | 同 macro |
| 恢复成功率 | 发生 C6 失败 ∧ valid ∧ AC!=N/A 的计数（0→N/A） |

**C3-2c 双列同报**：3a 分母 178 是 3b 分母 248 的子集，量纲不同不可直接比较；报告层必须在表脚注与 JSON `notes` 双处声明，禁止只报一列。

### 7.4 Divergence

五字段：`{run_id, oracle, verdict_index, kind, actual_type}`

kind 枚举（7 个）：`apm_pass_we_duplicate` / `passed_non_bool` / `hc_no_verdict` / `c7_4_skipped` / `dup_subject_missing` / `pass_with_c5_hit`（v1.3.0 新增） / `malformed_unmatched`（防御，当前 0）

`actual_type` = Python 类型名（`bool` / `NoneType` / `int` / `str` / `list` / `dict`），不是 PASS/FAIL
（`dict` 当前仅 `malformed_unmatched` 用，0 条）

优先级规则：kind 判定先于 actual_type 记录

- `apm_pass_we_duplicate.actual_type ≡ bool`
- `passed_non_bool.actual_type ≡ 非 bool 类型名`
- 两者互斥；0/1 归 `passed_non_bool` 不归 `apm_pass_we_duplicate`

`pass_with_c5_hit`：PASS 命中 C5（方案 B 口径：`c1 ∨ c1∧c2 ∨ c3_ledger`）

- 当前实落 14（全部来自 c1 侧；`c3_ledger` 口径 PASS=0）
- 不归因、不进 C7 平账，报告单列，附注"PASS 命中 C5 多为合法重试，需人工复核"
- `actual_type` 填 `'list'`（calls 的实际类型）

【编码期断言】此数非 0，不许静默丢

**v1.4.0 新增（C7-2b 子分类，报告层标记）**：报告层新增 `C7-2b` 标记，用于标识 C7-2 中根因为 plan 外操作的 run。判定：`C7-2 命中 ∧ ∃ ledger.applied=true 且 (s,o) ∉ expected`。当前共 12 条（S009/S032/S048 各 4 agent：naive/retrying/idempotent/durable）。不进平账，仅用于面试叙事透明度（「根因是工具选择错误，但被 C7-2 前置截走」）。

## 8. 依赖

| 依赖 | 用不用 | 理由 |
|---|---|---|
| PyYAML | 用（已装） | 读 50 YAML |
| stdlib json / importlib.metadata / decimal / hashlib | 用 | results 读取、路径解析、C11 定点化、哈希 |
| pydantic | 不用 | C10 校验手写即可，错误消息可控 |
| pandas | 不用 | 250 run 规模，plan 嵌套展平丢结构 |
| rich | P0 不用 | 纯文本报告足够，P1 展示层再说 |

## 9. 已知坑清单（编码期必读）

1. **oracle 必须前缀匹配** `o.split(":",1)[0]`。`bounded_calls:llm.complete`、`effect_completed:*`、`effect_payload:*` 带参数后缀，等值匹配静默得 0 条。
2. **C7-4 禁用 `not actually_completed`**——N/A 会被吞。必须显式 `AC == False`。
3. **C5 c3 必须走 ledger**，不碰 verdicts；`applied=true` 计数 ≥2 才算重放。
4. **C6 malformed 用 L1 key 存在性**（A 法），不用按序对齐（B 法）；`fired` 是 int，写 `fired != 0` 不写 `is True`。
5. **RunView 不做加载期清洗**，哈希规范化在哈希计算时做。
6. **MetricResult.extra 是闭集**，报告层不新增 key。
7. **平账恒等式 v1.4.0 已全桶填实**（8 桶 + 不可归因 + invalid = 170），编码期作为回归断言固化。
8. **C7-3 空桶必须显式打标**，不许静默 0；且须与 C7-6 截走型空桶区分（前者真空，后者被截）。
9. **C7-1 的 `expected.get((s,o), 0)` 陷阱**：对 plan 外的 `(s,o)`，`expected.get((s,o), 0)` 返回 0，导致任何 applied 都会使 `cnt > 0` 成立，误判为 C7-1。必须先用 `(s,o) in expected` 判断，仅对 plan 内的操作比较计数。
10. **v1.4.1 新增：副作用失败数必须标口径**——4 类合计 = 36（valid），`effect_completed` 单类 = 24。任何「副作用失败数」不得裸写。
11. **v1.4.1 新增：silent_effect 的 step 名取 `step.get("id")`**——`completed_steps` 里存的是 plan 的 `id` 字段，不是 `step` 或 `name`，取错字段会恒判「未完成」。
12. **v1.4.1 新增：3a 分母（178）≠ 3b 分母（248）**——3a 是 3b 的子集，两率不可直接比较，报告层须附注。

## 10. 已知限制与演进路径

**v1.4.1 已关闭（补丁 8 四项追认）**

- ✅ **D1 语义缺陷（C3-6 分支 2）**：无 HC 时按 4 类副作用 oracle fallback（追认 4）
- ✅ **C3-2b 副作用类 oracle 集合**：4 类前缀（追认 1）
- ✅ **C3-2c 完成率交集双列 3a/3b**（追认 2）
- ✅ **C3-4 silent_effect plan 外口径**（追认 3）

**v1.4.0 已知限制（v1.4.1 未关闭）**

- **c1 宽口径**：c1 包含 attempt 递增的正常重试（如 S014/S045），C7-8 信噪比低于基线 7 的隐性口径。v1.5+ 考虑引入 step 维度的语义标签优化。
- **C7-6 链序截走**：C7-6 = 0 并非判据漏检，而是 12 条 plan 外操作 run 被 C7-2 前置截走。v1.5+ 考虑根因优先链序或多标签归因。
- **按 step 分组重构 c1 已被 probe 证伪**：S019 类重复跨 step，按 step 分组会导致全漏，不可行。
- **c3 退化为 `(s,o)` 级近似**：因 calls 无 subject 字段（C9），c3 只能基于 `(s,o)` 判断，精度受限。

**其他未关闭遗留项（原样保留）**

- **C5 条件 3 读操作豁免**：c3 仅写操作；读操作死循环由 c1/c2 承担（S019 naive 即例证）
- **C7 的 S008 钝角**：幂等键失效场景下 C7 归因力不足（naive 独过，idempotent/durable 同步失败）
- **C7-1 证据指针缺口**：C7-1 判 `count > expected` 不记录根因（S007 conflict 根因无处进归因）→ v1.5.x
- **C7-8 c3 独立触发未覆盖**：36 条全由 c1 触发，c3 未单独触发过；若出现纯 c3 样本（count 未超 + applied≥2 + attempt 无重复），C7-8 判据已支持收录，属回归覆盖项而非能力缺口
- **C3-3 枚举 C6 侧仍缺 pass_with_c6_hit**：v1.3.0 只闭合了 C5 侧
- **pending endpoint 覆盖漏检**：登记观察
- **P1 扩展点**：GLM 接入（.env / python-dotenv）、CI（GitHub Actions 跑 pytest + C11 可复算断言）、魔搭展示层

**叙事观察项（v1.4.1 新增）**

- 3a（34.27%）> 3b（31.05%）：声明了 4 类副作用 oracle 的 run 整体通过率高于无声明 run，推测后者多为 harder 场景（S017 能力边界 5 agent 全灭、S019 rate-limit）。不是 bug，是分布事实；报告层须标注分母不同。

## 11. 待编码期首跑填实

> **v1.4.0 已全部填实；v1.4.1 补 completion 双列。** 以下原始条目保留作历史记录。

- ~~**洞 3**：verdicts 顺序稳定性——两遍 `--generated-at 0`，比较 `verdicts[].{oracle, passed, message, evidence}` 语义哈希；不稳定则按 `(oracle, message)` 升序重排后比~~
- ~~**平账全量复算**：8 个归因桶（七类+C7-8），已验 3（C7-8=7 / C7-2=30 / C7-3=0），待验 5（C7-1 / C7-4 / C7-5 / C7-6 / C7-7）+ 不可归因一类~~
- ~~**pass_with_c5_hit 实落断言**：非 0（当前 14），报告单列~~
- ~~**170 平账对象断言**：`passed is False` 计数 == 170，且 invalid 子集 == {naive/S006, naive/S028}；失败降级 168~~
- ~~**importlib 路径三级回退**：distribution → resources.files → `__path__[0]`~~
- ~~**附录 A 最终定稿**：五条登记 + 两条 C9 扩条，随编码期首跑输出一并核对~~

**已填实（v1.4.0 + v1.4.1）**：

- 平账全桶（sum=170）、importlib 三级回退、F1 micro/macro/gap（0.9950 / 0.9964 / −0.0014）、backoff 三桶（n1=0 n2=5 n3=6 violation=19）、C6（result_only=140 / malformed_only=25 / both=5 / union=170）、C5（44 / 27 / 46 / 26 / 14）
- v1.4.1 新增：AC 分布 109 / 141 / 0、无 HC 场景下 4 类副作用 fail 36（单类 24；全量 71 / 39）、silent_effect 30 条 / 15 run、副作用复核 107/178、3a 61/178、3b 77/248

**已验（v2.5）**：

- **洞 3 verdicts 顺序稳定性**：`tests/test_c11_hash.py` 4 项全过——verdicts 原序稳定；兜底按 `(oracle, message)` 升序已验证可用（当前不需启用）；17 项合计约 2~4s（视机器）跑完，零 API 成本印证框架模式定位。

**仍待办（不属于静态首跑，需重跑 apm）**：

- **OBS-20261205-01**：`[C]` 段 orphan 明细 print 11 行但计数 12（疑缓冲吞行），下次重跑前查。不影响平账。

---

## 12. P1 接入层（v2.0.0-P1 补丁 11）

### 12.1 边界

- `p1/run_glm.py` 是**唯一**新增的 P1 代码入口，只做 `.env` 读取、APM CLI 调用、结果合并；不实现 `Agent` Protocol，不造世界模型。
- APM 仍是唯一 runner：Toolbox / ledger / sims / faults / oracles 全部复用，保证 P0 与 P1 同一把尺子。
- `metrics/` 与 `reports/` 不感知模型存在；只通过 `profile` 决定校验与文案。

### 12.2 数据流

```text
.env (GLM_API_KEY / GLM_BASE_URL)
  → p1/run_glm.py
  → apm run --scenario <sid> --model glm-4-flash --trials N
      → <out>/.parts/<sid>/results.json        （APM 原生 schema）
  → merge：summarize(runs) + summarize_reliability(runs, N)
      → <out>/results.json                     （与 P0 同构）
  → tasks.results_loader.load(profile=P1_MODEL)
  → reports/core.py + reports/divergence.py     （narrative 不适用于 P1）
```

### 12.3 合并与续跑规则

- 每个场景一个 part 目录；part 存在且 `len(runs)==N`、agent 匹配、trial 完整则跳过（断点续跑）。
- 429 / `1305` / “访问量过大”按指数退避重试同一场景；非限流错误立即失败，不静默跳过。
- 合并后的 `generated_at` 固定 `"0"`，`schema_version` / `tool` 取自 APM；`summary.reliability` 仅 `N>1` 时挂载。
- agent 名固定为 `model:<model>`，不伪造五 Agent。

### 12.4 报告动态化（C12-4）

- `metadata.scenarios_total = len(distinct scenario)`；`metadata.profile` 透传。
- `backoff.identity_total = len(runs) - absent`；P0 下等价于旧的 30。
- C7 说明文案、C7-2b 举例、backoff 违规分布、AC 分母按 profile 分支；P1 不出现 P0 的 47 / 12 / 19/25 / 250 等定盘数字。
- `notes` 按 profile 选脚注；P1 不写死 178 / 248 / 34.27% / 31.05%。

### 12.5 测试边界

- `tests/p1/test_profile.py`：P1 结构校验（单 agent、50×N、trial 覆盖、默认 P0 拒绝 model agent）。
- C11-5 双跑哈希仅对 P0；P1 不做字节级复现断言。
- `pytest tests/` 默认仍跑 P0；P1 结果只在 `--profile P1_MODEL` 下进入报告。
