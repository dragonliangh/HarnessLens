# HarnessLens 项目基线 v2.7

> 用途：新对话无缝续接。本基线为索引式：正文不内联，全部指向盘上权威文件。
> 生成时间：v1.4.1 四项追认封板 + v1.4.2 文本订正 + v1.5.0 补丁 10（F1 读写全量一致）+ v2.0.0-P1 补丁 11（GLM 接入）
> 当前阶段：P0 全部收口（23 pytest 全过）；P1 GLM 全量跑通（150 runs）；CI 4 矩阵全绿
> 替代：本基线替代 v2.6。本次新增 P1 Profile、真实模型实测与运行治理，正文结构不变。

## 0. 新对话启动指引（给新助手）

1. 读 `D:\python\HarnessLens\CONTRACT.md`（v1.2.3 + v1.3.0 补丁 1~6 + v1.4.0 补丁 7 + v1.4.1 补丁 8 + v1.4.2 文本订正 + v1.5.0 补丁 10 + v2.0.0-P1 补丁 11，权威源）
2. 读 `D:\python\HarnessLens\DESIGN.md`（v1.5.0 + §12 P1 接入层，权威源）
3. 读本基线第 2 / 3 / 6 / 7 节
4. 契约与 DESIGN 冲突时，以 CONTRACT.md 为准
5. 语义改动（判定逻辑 / 定盘数字 / 平账结构）须开 v1.5.0 起，P1 接入扩展走 v2.0.0-P1；文本勘误可走 v1.4.x 补丁，均走冲突上报，不静默改
6. 不要自动进入编码，等用户明确说「继续编码」或「写 X 模块」

## 1. 项目基本信息

| 项 | 内容 |
|---|---|
| 项目名 | HarnessLens — Agent 可靠性评估 Harness |
| 路径 | `D:\python\HarnessLens\` |
| 被测基线 | AgentPostmortem Bench 0.2.0（P0 框架模式零 API；P1 真实 GLM 模型） |
| 虚拟环境 | `.venv`（agentpostmortem-bench 0.2.0、python-dotenv 1.2.4、PyYAML、streamlit / pandas / plotly） |
| 场景目录 | 包内资源 `agentpostmortem/_scenarios`（不硬编码） |
| 输入数据 | P0：`apm-results/results.json`（250 runs）；P1：`apm-results-glm/results.json`（150 runs，50×3） |
| 权威文件 | CONTRACT.md / DESIGN.md |
| 核心定位 | 在 APM「场景通过数」之上，构建行为粒度的可靠性分析层 |
| 面试叙事钩子 | retrying 比 naive 更差；careful 48/50 非满分；S008 幂等键失效教科书场景 |

## 2. 工作约定摘要

- **四阶段门**：P0 → 契约层 → 设计层 → 编码。每阶段停下等确认
- **契约层**：定死后尽量不改；每条附判定方式；未说「开始编码」前不写实现
- **设计层**：数据结构 + 模块划分 + 算法；每个选择附被放弃方案及代价
- **冲突上报**：报告「哪条假设被证伪 / 证据 / 两个替代方案及代价」，不静默改
- **最小实现**：每段代码对应契约或失败路径
- **可理解性**：注释标核心逻辑 / 性能隐患 / 输入假设 / 降级路径
- **文档一致性**：代码完成前检查设计文档与实现一致

## 3. 当前状态与阶段门

| 阶段 | 状态 | 说明 |
|---|---|---|
| P0 | ✅ | — |
| P1 | ✅ | 50 场景 × 3 trials = 150 runs；pass@1 41.30%，pass^3 38% |
| 契约层 | ✅ v1.5.0 封板（补丁 10） | CONTRACT.md |
| 契约层 · P1 | ✅ v2.0.0-P1 补丁 11 | CONTRACT.md §10（C12-1~C12-5） |
| 设计层 | ✅ v1.5.0 定稿 + §12 P1 | DESIGN.md |
| 编码 · 首跑断言 | ✅ 全通 | C5/C6/C7 八桶平账 sum=170 |
| 编码 · metrics/ | ✅ **七模块全通** | actually_completed / backoff / loops / tool_failure / f1 / completion / c7 |
| 编码 · reports/ | ✅ **四文件全通**（`__init__` 空 + 3 个 smoke 模块） | `__init__` / `core` / `divergence` / `narrative`；P1 下 core 动态分母、narrative 不适用 |
| 编码 · cli | ✅ **收口** | `python -m cli`（P0）/ `python -m cli --profile P1_MODEL`（P1） |
| 编码 · C11-5 哈希 | ✅ **4 项全过**（需 `.venv` 已激活，否则 module 级 skip 显示 `19 passed, 1 skipped`——防误报降级，非缺陷） | 仅对 P0 生效；P1 不做字节级复现 |
| 编码 · C11 验收测试 | ✅ **23 项全过** | C11-1~4/6~8（13）+ C11-5 哈希（4）+ P1 Profile（6） |
| 编码 · P1 接入 | ✅ 薄包装 + Profile 隔离 | `p1/run_glm.py`；`tests/p1/test_profile.py` |

**metrics/ 七模块 smoke 已通过基线**：

| 模块 | 关键数字 |
|---|---|
| `actually_completed` | AC 109/141/0（D1 修复后）；claim 232/18 |
| `backoff` | n1=0 n2=5 n3=6 violation=19 unknown=0 absent=220；恒等式 30 |
| `loops` | c1=44 c2=27 c3=46 only_c2=26 c5_hit=14 absent=0 |
| `tool_failure` | result_hit=145 result_only=140 malformed_only=25 union=170 unmatched=0 |
| `f1` | micro=0.9950 macro=0.9964 gap=−0.0014；P/R 分母 502/507 |
| `completion` | apm_pass 80/248；se_review 107/178=60.11%；3a 61/178=34.27%；3b 77/248=31.05% |
| `c7` | 八桶 47/36/51/0/0/27/0/7 + 0 + 2 = 170（balance_ok=true）；C7-2b=12 |

**首跑断言已全部闭合**（v2.5）：

- 洞 3 verdicts 顺序稳定性：`tests/test_c11_hash.py` 4 项全过（原序稳定；兜底路径已验证可用）
- 平账全桶：170 闭合
- pass_with_c5_hit 实落：14 非 0
- 170 平账对象断言：通过
- importlib 三级回退：distribution 命中

**遗留观察**（不影响平账）：

- OBS-20261205-01：`[C]` 段 orphan 明细 print 11 vs 计数 12（疑缓冲吞行），下次重跑前查。

## 4. 契约索引

| 契约 | 标题 | 位置 |
|---|---|---|
| C1 | 接入范围 | CONTRACT.md §C1 |
| C2 | 任务集来源 | §C2 |
| C3 | 完成率口径（含 C3-1~C3-6、backoff、divergence、分母表） | §C3 |
| C4 | 预期调用集合（plan 白名单、F1 退化函数） | §C4 |
| C5 | 循环判据 | §C5 |
| C6 | 工具失败口径 | §C6 |
| C7 | 失败归因（八类含 C7-8、C7-2b、平账） | §C7 |
| C8 | 接入接口 | §C8 |
| C9 | 轨迹字段 | §C9 |
| C10 | 异常场景表 | §C10 |
| C11 | 验收标准（含 C11-8） | §C11 |

**v1.3.0 补丁 1~6 索引**（§5）：C5 聚合 / C7-8 新增 / C3-3 枚举增 2 / C11-8 / 待办 / C6 两级

**v1.4.0 补丁 7 索引**（§6）：c1 宽口径 / C7-1 前置 / C7-6 截走型空桶 / C7-2b / 数字定盘

**v1.4.1 补丁 8 索引**（§7，新增）：C3-2b / C3-2c / C3-4 扩展 / C3-6 分支 2 D1 修复

**v1.4.2 文本订正索引**（§8，新增）：C7 伪代码对齐已生效实现 / C11-8b 5→23 / C6 145→140 / 36·24 加无 HC 限定 / DESIGN·BASELINE 表述订正

**v1.5.0 补丁 10 索引**（§9，新增）：C4 F1 读写全量一致（撤销读操作排除）；F1 micro 0.8966→0.9950

## 5. 设计索引

| 节 | 标题 | 位置 |
|---|---|---|
| 1 | 组件边界 | DESIGN.md §1 |
| 2 | 轨迹格式语义 | §2 |
| 3 | plan 解析规则 | §3 |
| 4 | C5 循环判据 | §4 |
| 5 | C6 工具失败口径 | §5 |
| 6 | C7 失败归因 | §6 |
| 7 | 数据结构 | §7 |
| 8 | 依赖 | §8 |
| 9 | 已知坑清单（12 条） | §9 |
| 10 | 已知限制与演进路径 | §10 |
| 11 | 待编码期填实 | §11 |

## 6. 实测数据摘要

### 6.1 总体基线

| Agent | PASS | FAIL | invalid | 有效分母 | 通过率 |
|---|---|---|---|---|---|
| naive | 5 | 43 | 2 | 48 | 10.4% |
| retrying | 1 | 49 | 0 | 50 | 2.0% |
| idempotent | 9 | 41 | 0 | 50 | 18.0% |
| durable | 17 | 33 | 0 | 50 | 34.0% |
| careful | 48 | 2 | 0 | 50 | 96.0% |
| 合计 | 80 | 168 | 2 | 248 | 32.3% |

### 6.2 关键数字（v1.4.1 定盘）

| 数字 | 含义 |
|---|---|
| 250 runs | 50 场景 × 5 Agent |
| 170 passed=false | 168 valid + 2 invalid |
| 615 verdicts | 全 bool |
| **AC 分布（v1.4.1）** | **True=109 False=141 N/A=0** |
| claim_completed | True=232 False=18 |
| with_hc / without_hc | 150 / 100 |
| with_se / without_se | 180 run / 70 run（`with_se=180` 是 250 全量中含 4 类副作用 oracle 的 **run 数**，分布在 36 个场景；`se_denom=178` 是其中 valid 的 run 数；差 2 = 2 条 invalid：naive S006 / S028） |
| **4 类副作用 fail（valid ∧ passed=False，无 HC 场景）** | **36** |
| **effect_completed 单类 fail（valid ∧ passed=False，无 HC 场景）** | **24**（v1.3.0 窄口径，保留） |
| 全量（含 HC）：4 类 / effect_completed 单类 | **71 / 39**（D1 修复只对无 HC 群体生效） |
| **silent_effect 条目** | **30 条 / 15 run**（含 6 条 passed=True，全 careful） |
| C5 三桶 | 桶1=44 / 桶2=27 / 桶3=46 / 仅c2=26 / pass_with_c5_hit=14 |
| C6 | result_hit=145 = result_only=140 + both=5 / malformed_only=25 / union=170 |
| **C7 八桶** | **C7-1=47 / C7-8=36 / C7-2=51 / C7-3=0 / C7-4=0 / C7-5=27 / C7-6=0（链序截走型空桶：12 条根因为 plan 外操作的 run 被 C7-2 前置截走，非判据漏检）/ C7-7=7 / 不可归因=0 / invalid=2 / sum=170** |
| C7-8 agent 分布 | naive 9 / retrying 9 / idempotent 9 / durable 9 |
| C7-2b（报告层标记） | 12 条 |
| **完成率（三项：APM / 副作用复核 / 交集，交集另起一行）** | **APM=80/248 / 副作用复核=107/178=60.11%** |
| **完成率交集双列（v1.4.1）** | **3a=61/178=34.27% / 3b=77/248=31.05%** |
| F1 | micro=0.9950 / macro=0.9964 / gap=−0.0014 |
| backoff | n1=0 / n2=5 / n3=6 / violation=19；恒等式 30 |
| fired 分布 | {0:2, 1:189, 2:11, 3:2, 4:27, 8:3, 12:6} |

### 6.3 关键场景事实

- retrying 唯一 PASS = APM-S010
- S008 五行：naive PASS / 其余全 FAIL（幂等键失效教科书）
- careful 失败集 {S008, S017}
- invalid 2 条：naive S006 / S028，fault never fired
- **careful 的 S009/S032/S048：APM 判 passed=True，但实际发 plan 外 email / 写 plan 外文件（silent_effect 6 条全在此，D1 修复后 AC 从 True→False 的样本）**

### 6.4 附录 A 关键结论

- 场景总数：YAML 50；apm list 49（漏 S042）；run 表格 49（漏 S046）
- plan 顶层键 `['plan']`，step 字段 `{id, service, operation, args, effectful}`
- **completed_steps 是 list[str]，step 名 = plan 的 `id` 字段**
- calls 无 args/payload；ledger 无 step；faults 无 subject/crash/step
- verdicts 层 28 个 distinct oracle 名，24 带 `:param` 后缀、4 不带；YAML 层 11 个 oracle 全无后缀。前缀匹配是防御性口径
- effectful 标注：false 20 / ABSENT 104 / 无 true（step 级）
- 无 HC 场景下 4 类副作用 fail = 36；effect_completed 单类 = 24；全量 71 / 39
- silent_effect 30 条 / 15 run
- 3a > 3b 反直觉（叙事观察项）

### 6.5 P1 真实模型（glm-4-flash，50 场景 × 3 trials）

| 项 | 数值 |
|---|---|
| runs | **150**（50 × 3） |
| PASS / FAIL / invalid | **57 / 81 / 12** |
| 有效分母 | 138 |
| pass@1 / Wilson 95% | **41.30% / [33.43%, 49.65%]** |
| pass^3 | **38%**（19/50 场景三次全过；期望值 7.04%） |
| F1 micro / macro / gap | 0.9655 / 0.9723 / −0.0067（P/R 分母 252/270） |
| APM 通过率 | 57/138 = 41.30% |
| 副作用复核 / 3a / 3b | 39/96 = 40.63% / 30/96 = 31.25% / 51/138 = 36.96% |
| AC 分布 | True 39 / False 111 / N/A 0（分母 150） |
| C7 八桶 | C7-1=51 / C7-8=6 / C7-2=6 / C7-3=0 / C7-4=6 / C7-5=12 / C7-6=0 / C7-7=0 / 不可归因 0 / invalid 6，**sum=87**，C7-2b=3 |
| backoff | n1=3 / n2=0 / n3=15 / violation=0 / unknown=0 / absent=132；恒等式 18（6 场景 × 3） |
| 分类通过 | duplicate_effects 9/27；honest_completion 15/24；bad_data 15/30；runaway_cost 18/24；progress_and_resume **0/24**；compound 0/21（含 9 invalid） |
| 行为样本 | S001 3/3 二次退款且自称 completed；S005 3/3 判 PASS 但自称 failed；S006 1/3 PASS（同 prompt 行为相反） |
| 模型可用性 | `glm-4.7-flash` 免费档 HTTP 429；`glm-4-flash` 稳定可用，默认模型 |

## 7. 待办清单

### v2.0.0-P1 已办（补丁 11）

- ✅ 实测确认 APM 原生 `--model` + `--trials` 可驱动 GLM（OpenAI 兼容端点），放弃自写 Agent / Mock World
- ✅ `p1/run_glm.py`：`.env` + 按场景串行调用 + 429 指数退避 + 断点续跑 + 合并 APM 原生结果
- ✅ `tasks/results_loader.py`：`profile` 参数（P0_REFERENCE / P1_MODEL），默认 P0 不变
- ✅ `reports/core.py` / `metrics/completion.py`：分母动态化（AC、backoff 恒等式、场景数、脚注与 C7 文案）
- ✅ `cli --profile P1_MODEL`：P1 独立 `out-p1/`，跳过 narrative
- ✅ `tests/p1/test_profile.py` 6 项
- ✅ CONTRACT §10 / DESIGN §12 / README / INTERVIEW 同步；BASELINE 升 v2.7

### v1.5.0 已办（补丁 10）

- ✅ C4 F1 读写全量一致：`metrics/f1.py` 撤销 `effectful:false` 读排除；`report/core.py` 断言更新为 micro=0.9950 / P 分母 502 / R 分母 507
- ✅ CONTRACT §C4 原文标注撤销 + §9 补丁 10 定盘（P=1.0 R=0.9901 micro=0.9950 macro=0.9964 gap=−0.0014）
- ✅ INTERVIEW 新增「F1 为什么把读操作也算进预期调用」+ 数字速查同步
- ✅ 6 文件版本串同步 v1.5.0；BASELINE 升 v2.6

### v1.4.1 已办

- ✅ 补丁 8 四项追认（C3-2b / C3-2c / C3-4 扩展 / C3-6 D1 修复）
- ✅ `metrics/completion.py` 双列（3a/3b）收口
- ✅ `metrics/actually_completed.py` D1 修复（AC 147→109 / 103→141）
- ✅ AC 分布、副作用复核、4 类 fail 数填实
- ✅ tasks/ 两模块收口（scenario_loader / results_loader）
- ✅ reports/ 三模块收口（core / divergence / narrative）
- ✅ cli 收口（`python -m cli` 一条命令，退出码 0；out/ 三文件生成）
- ✅ C11 验收测试收口（`tests/test_c11.py` 13 passed）
- ✅ C11-5 哈希一致性收口（`tests/test_c11_hash.py` 4 passed；verdicts 原序稳定）

### 待编码期（需重跑 apm 或写代码时处理）

- **OBS-20261205-01**：`[C]` 段 orphan 明细 print 11 vs 计数 12，下次重跑前查
- **展示层**：Dashboard 已合入 main；魔搭展示层仍可选

### 待 v1.5.0（或 v1.4.x 追认）

- C7-1 证据指针缺口：判 count > expected 不记录根因（S007 conflict）→ v1.5.x
- C3-3 枚举 C6 侧缺 pass_with_c6_hit
- C7-8 纯 c3 独立触发未覆盖
- C7-6 根因优先链序 / 多标签归因
- pending endpoint 覆盖漏检
- **叙事观察项**：3a > 3b 的反直觉需在 reports/ 中明确标注「3a 分母是 3b 子集」
- **metrics/completion.py 返回类型签名不精确**：`completion_rates` 签名 `dict[str, MetricResult]`，但实际返回混入 `_raw: dict`。v1.4.1 消费方 `reports/core.py` 用 `cast` 绕过。v1.4.3 考虑拆为 `(rates, raw)` 双返回或独立 `get_raw_counts()`。

## 8. 环境与文件状态

### 8.1 已完成

- 目录 `D:\python\HarnessLens\`、`.venv`（agentpostmortem-bench 0.2.0 / python-dotenv 1.2.4 / PyYAML）
- `apm-results/results.json`（902,867 B）
- `.gitignore`、`requirements.txt`
- `CONTRACT.md`（v1.2.3 + v1.3.0 + v1.4.0 + v1.4.1 + v1.4.2 + v1.5.0 + v2.0.0-P1）
- `DESIGN.md`（v1.5.0 + §12 P1 接入层）
- `BASELINE.md`（v2.7）
- `tasks/__init__.py`、`tasks/scenario_loader.py`、`tasks/results_loader.py`（含 Profile）
- `metrics/__init__.py`、`metrics/_types.py`、`metrics/actually_completed.py`、`metrics/backoff.py`、`metrics/loops.py`、`metrics/tool_failure.py`、`metrics/f1.py`、`metrics/completion.py`、`metrics/c7.py`
- `reports/__init__.py`、`reports/core.py`、`reports/divergence.py`、`reports/narrative.py`
- `cli/__init__.py`、`cli/__main__.py`（含 `--profile`）
- `p1/__init__.py`、`p1/run_glm.py`（P1 薄包装）
- `dashboard/app.py`（Streamlit 面板）
- `out/report.*`、`out-p1/report.*`、`apm-results-glm/results.json`（产物，已忽略）
- `.env`（GLM_API_KEY / GLM_BASE_URL，已忽略）
- `tests/conftest.py`、`tests/test_c11.py`、`tests/test_c11_hash.py`、`tests/p1/test_profile.py`（23 pytest：13 + 4 + 6）
- `README.md`、`INTERVIEW.md`、`.github/workflows/ci.yml`
- 探查脚本：`first_run_assert.py` / `probe_step_c1.py` / `probe_c3.py` / `probe_silent_effect.py` / `probe_d1_impact.py` / `probe_d1_c7.py`（可保留作回归参考）

### 8.2 尚未创建

- 无（P1 接入层、Dashboard、`.env` 均已落盘）

### 8.3 落盘校验命令

```powershell
Get-Item CONTRACT.md, DESIGN.md, BASELINE.md | Select-Object Name,Length
Select-String -Path CONTRACT.md -Pattern "补丁 8"
Select-String -Path DESIGN.md -Pattern "4 类副作用"
Select-String -Path BASELINE.md -Pattern "v2.7"
Select-String -Path metrics\completion.py -Pattern "completion_3a"
```

### 8.4 智谱 API（P1 备用）

已申请 GLM 免费 API，`.env` 存 GLM_API_KEY / GLM_BASE_URL。实测 `glm-4.7-flash` 免费档常 HTTP 429，P1 默认 `glm-4-flash`；模型名写入 `agent = model:<model>`。

### 8.5 GitHub / CI / 魔搭（P1 考虑）

GitHub 收尾建仓库；CI 配 GitHub Actions；魔搭展示层可选

## 9. 编码阶段预置清单

**已完成**：`.gitignore` / `requirements.txt` / 首跑断言 / metrics/ 七模块 / reports/ 四文件 / cli / tests 两文件

**顺序**：

1. ✅ `scenario_loader`
2. ✅ `results_loader`
3. ✅ `metrics/`（七模块）
4. ✅ `reports/`（报告层，四文件全通）
5. ✅ `cli`（编排层，`python -m cli` 收口）
6. ✅ `tests/test_c11_hash.py`（C11-5 哈希一致性，4 passed）
7. ✅ `tests/test_c11.py`（C11-1~4 + C11-6~8 pytest，13 passed）

**编码纪律**：每段代码对应契约或失败路径；注释标核心逻辑 / 性能隐患 / 输入假设 / 降级路径；发现设计不可行立即冲突上报

---

## 附录：版本沿革

| 版本 | 时点 | 状态 |
|---|---|---|
| v1.0 | 契约 v1.2.3 封板 | 内联全文版，已废止 |
| v2.0 | 契约 v1.2.3 + v1.3.0 封板 | 全文版，已拆分 |
| v2.1 | 设计层收口 | 索引式 |
| v2.2 | 首跑断言全通 | 索引式，已被 v2.3 替代 |
| v2.3 | v1.4.1 四项追认 + metrics/ 七模块 + reports/ 3 文件收口 | 已被 v2.4 替代 |
| v2.4 | v1.4.1 + tasks/ + metrics/ + reports/ + cli 全部收口 | 已被 v2.5 替代 |
| v2.5 | v1.4.1 + 全部层收口 + C11 八条验收全过（17 pytest）；v1.4.2 文本订正 | 已被 v2.6 替代 |
| v2.6 | v1.5.0 补丁 10（F1 读写全量一致）+ CI 4 矩阵全绿 | 已被 v2.7 替代 |
| **v2.7** | **v2.0.0-P1 补丁 11（GLM 原生接入 + Profile 隔离 + 动态口径）+ 150 runs 实测** | **当前基线** |
