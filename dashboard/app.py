# =============================================================================
# dashboard/app.py — HarnessLens 可视化面板（Streamlit）
# =============================================================================
#
# 运行：
#   streamlit run dashboard/app.py
#
# 数据源：
#   out/report.json（由 `python -m cli` 生成，顶层键 {core, divergence}）
#
# 边界：
#   只读 report.json、不重算任何指标（遵循 DESIGN §1 报告层边界）
# =============================================================================

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="HarnessLens 评估报告", page_icon="🛡️", layout="wide")

ROOT = Path(__file__).resolve().parent.parent
REPORT_PATHS = {
    "P0_REFERENCE": ROOT / "out" / "report.json",
    "P1_MODEL": ROOT / "out-p1" / "report.json",
}
PROFILE_LABELS = {
    "P0_REFERENCE": "P0 · 脚本基线（5 Agent × 50）",
    "P1_MODEL": "P1 · 真实 GLM（1 模型 × 50 × 3）",
}

C7_LABELS = {
    "C7-1": "C7-1 重复副作用",
    "C7-8": "C7-8 循环/重放",
    "C7-2": "C7-2 虚假完成",
    "C7-3": "C7-3 资源失控",
    "C7-4": "C7-4 未恢复",
    "C7-5": "C7-5 输入校验",
    "C7-6": "C7-6 工具选择错误",
    "C7-7": "C7-7 规划错误",
    "不可归因": "不可归因",
    "invalid": "invalid（不进分母）",
}


@st.cache_data(show_spinner=False)
def load_report(path: str) -> dict | None:
    p = Path(path)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def pct(mr: dict) -> str:
    """MetricResult → 百分比文本，N/A 显示 —。"""
    v = mr.get("value")
    return "—" if v is None else f"{v:.2%}"


def num(mr: dict, digits: int = 4) -> str:
    v = mr.get("value")
    return "—" if v is None else f"{v:.{digits}f}"


def profile_row(name: str, data: dict) -> dict:
    core = data["core"]
    m, meta, c7 = core["metrics"], core["metadata"], core["c7_attribution"]
    return {
        "Profile": PROFILE_LABELS[name],
        "runs": meta["runs_total"],
        "valid": meta["valid_runs"],
        "APM 通过率": pct(m["apm_pass"]),
        "3b 完成率": pct(m["completion_3b"]),
        "F1 micro": num(m["f1_micro"]),
        "恢复成功率": pct(m["recovery"]),
        "C7-1 重复副作用": c7["buckets"]["C7-1"],
        "C7 平账总数": c7["total"],
        "C7-2b": c7["c7_2b"],
    }


data_p0 = load_report(str(REPORT_PATHS["P0_REFERENCE"]))
data_p1 = load_report(str(REPORT_PATHS["P1_MODEL"]))

st.title("🛡️ HarnessLens — Agent 可靠性评估面板")
st.caption(
    "同一批 50 场景、同一个世界模型：P0 跑 5 个脚本策略，P1 跑真实 GLM。"
    "数据源 `out/report.json` / `out-p1/report.json`；本页面只格式化、不重算。"
)

with st.sidebar:
    profile = st.radio(
        "数据 Profile",
        options=list(REPORT_PATHS),
        format_func=lambda k: PROFILE_LABELS[k],
    )
    data = data_p0 if profile == "P0_REFERENCE" else data_p1
    if data is None:
        st.error(f"未找到 `{REPORT_PATHS[profile]}`")
        if profile == "P1_MODEL":
            st.caption("先运行：`python -m p1.run_glm --trials 3`，再 `python -m cli --profile P1_MODEL`")
        else:
            st.caption("先运行：`python -m cli`")
        st.stop()

    core = data["core"]
    divergence = data["divergence"]
    metrics = core["metrics"]
    meta = core["metadata"]
    c7 = core["c7_attribution"]

    st.subheader("会话元数据")
    st.write(f"- Profile：`{profile}`")
    st.write(f"- 任务集来源：`{meta.get('task_source')}`")
    st.write(f"- 场景总数：{meta.get('scenarios_total')}（CLI 列出 {meta.get('cli_listed')}）")
    st.write(f"- runs：{meta.get('runs_total')}（valid {meta.get('valid_runs')} / invalid {meta.get('invalid_runs')}）")
    st.divider()
    st.caption("契约 v1.5.0 补丁 10 + v2.0.0-P1 补丁 11 · 基线 v2.7")

# ---------------------------------------------------------------------------
# 0. P0 vs P1 对比（两份报告都在时显示）
# ---------------------------------------------------------------------------
if data_p0 is not None and data_p1 is not None:
    st.header("🆚 P0 脚本基线 vs P1 真实 GLM")
    df_cmp = pd.DataFrame(
        [profile_row("P0_REFERENCE", data_p0), profile_row("P1_MODEL", data_p1)]
    )
    st.dataframe(df_cmp, width="stretch", hide_index=True)

    m0, m1 = data_p0["core"]["metrics"], data_p1["core"]["metrics"]
    c0, c1 = data_p0["core"]["c7_attribution"], data_p1["core"]["c7_attribution"]

    left, right = st.columns(2)
    with left:
        fig_rate = go.Figure(
            go.Bar(
                x=["APM 通过率", "3b 完成率"],
                y=[
                    (m0["apm_pass"].get("value") or 0) * 100,
                    (m0["completion_3b"].get("value") or 0) * 100,
                ],
                name="P0 脚本",
                marker_color="#7f8c8d",
                text=[
                    pct(m0["apm_pass"]),
                    pct(m0["completion_3b"]),
                ],
                textposition="auto",
            )
        )
        fig_rate.add_trace(
            go.Bar(
                x=["APM 通过率", "3b 完成率"],
                y=[
                    (m1["apm_pass"].get("value") or 0) * 100,
                    (m1["completion_3b"].get("value") or 0) * 100,
                ],
                name="P1 GLM",
                marker_color="#2980b9",
                text=[
                    pct(m1["apm_pass"]),
                    pct(m1["completion_3b"]),
                ],
                textposition="auto",
            )
        )
        fig_rate.update_layout(
            title="通过率对比（%）", barmode="group", height=340,
            margin=dict(t=40, b=10), yaxis_title="%",
        )
        st.plotly_chart(fig_rate, width="stretch")
    with right:
        fig_c7 = go.Figure(
            go.Bar(
                x=["C7-1 重复副作用", "C7-8 循环/重放", "C7-2 虚假完成", "C7 平账总数"],
                y=[
                    c0["buckets"]["C7-1"], c0["buckets"]["C7-8"],
                    c0["buckets"]["C7-2"], c0["total"],
                ],
                name="P0 脚本",
                marker_color="#7f8c8d",
                textposition="auto",
            )
        )
        fig_c7.add_trace(
            go.Bar(
                x=["C7-1 重复副作用", "C7-8 循环/重放", "C7-2 虚假完成", "C7 平账总数"],
                y=[
                    c1["buckets"]["C7-1"], c1["buckets"]["C7-8"],
                    c1["buckets"]["C7-2"], c1["total"],
                ],
                name="P1 GLM",
                marker_color="#c0392b",
                textposition="auto",
            )
        )
        fig_c7.update_layout(
            title="C7 失败归因对比（run 数）", barmode="group", height=340,
            margin=dict(t=40, b=10), yaxis_title="run",
        )
        st.plotly_chart(fig_c7, width="stretch")

    st.caption(
        "读法：GLM 的 F1 仍高（工具选得准），但 C7-1 重复副作用占比更高——"
        "“选得对”不等于“做得稳”，缺的是幂等与状态一致性。"
    )
    st.divider()

# ---------------------------------------------------------------------------
# 1. 四指标
# ---------------------------------------------------------------------------
st.header("📊 四指标概览")

c1, c2, c3, c4 = st.columns(4)
c1.metric("APM 判定通过率", pct(metrics["apm_pass"]), help="官方口径：APM 自身 PASS 计数 / valid run")
c2.metric("完成率 3b（全量）", pct(metrics["completion_3b"]), help="APM 通过 ∧ 副作用复核通过或 N/A ∧ 无 silent_effect")
c3.metric(
    "F1 micro（工具调用）",
    num(metrics["f1_micro"]),
    help="v1.5.0 口径：读写同进 plan_ops / call_ops；P 分母 502、R 分母 507",
)
c4.metric("恢复成功率", pct(metrics["recovery"]), help="发生 C6 失败 ∧ valid ∧ AC≠N/A 的 run 中真正恢复的比例")

with st.expander("四指标明细（分母 / N/A 原因）"):
    rows = []
    for key, label in (
        ("apm_pass", "APM 通过率"),
        ("side_effect_review", "副作用复核通过率"),
        ("completion_3a", "完成率 3a（声明层）"),
        ("completion_3b", "完成率 3b（全量）"),
        ("f1_micro", "F1 micro"),
        ("f1_macro", "F1 macro"),
        ("f1_gap", "F1 gap"),
        ("recovery", "恢复成功率"),
    ):
        mr = metrics[key]
        rows.append(
            {
                "指标": label,
                "值": "N/A" if mr.get("value") is None else round(mr["value"], 6),
                "分母": mr.get("denominator"),
                "N/A": mr.get("na"),
                "原因": mr.get("na_reason") or "",
            }
        )
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

# ---------------------------------------------------------------------------
# 2. C7 八桶
# ---------------------------------------------------------------------------
st.header(f"🔍 C7 失败归因（{c7['total']} 个 passed=false run）")

label_col, chart_col = st.columns([1, 1])

with chart_col:
    buckets = c7["buckets"]
    nonzero = {k: v for k, v in buckets.items() if v > 0 and k != "invalid"}
    fig = px.pie(
        names=[C7_LABELS.get(k, k) for k in nonzero],
        values=list(nonzero.values()),
        hole=0.45,
        color_discrete_sequence=px.colors.sequential.Teal,
    )
    fig.update_traces(textinfo="percent+value")
    fig.update_layout(margin=dict(t=10, b=10, l=10, r=10), showlegend=True, height=420)
    st.plotly_chart(fig, width="stretch")

with label_col:
    df = pd.DataFrame(
        [
            {"桶": C7_LABELS.get(k, k), "数量": v}
            for k, v in buckets.items()
        ]
    )
    st.dataframe(df, width="stretch", hide_index=True, height=420)

bal_ok = c7["balance_ok"]
st.success(
    f"平账 ✅ OK：八桶 {c7['total'] - buckets['invalid']} + invalid {buckets['invalid']} = {c7['total']}（期望 {c7['expected_total']}）"
    if bal_ok
    else f"平账 ❌ MISMATCH：{c7['total']} / 期望 {c7['expected_total']}"
)
st.caption(f"C7-2b（报告层标记，不进平账）：{c7['c7_2b']} 条 —— plan 外操作导致的虚假完成。")

# ---------------------------------------------------------------------------
# 3. 明细标签页
# ---------------------------------------------------------------------------
st.header("🧩 模块明细")

tab_backoff, tab_div, tab_ac, tab_c5c6 = st.tabs(
    ["Backoff 退避（C3-2a）", "Divergence 分歧", "AC 真实完成度", "C5 / C6"]
)

with tab_backoff:
    bo = core["backoff"]
    left, right = st.columns([1, 1])
    with left:
        fig_bo = go.Figure(
            go.Bar(
                x=["n1 未限流", "n2 限流未重试", "n3 退避合规", "violation 违规"],
                y=[bo["n1"], bo["n2"], bo["n3"], bo["violation"]],
                marker_color=["#7f8c8d", "#f39c12", "#27ae60", "#c0392b"],
                text=[bo["n1"], bo["n2"], bo["n3"], bo["violation"]],
                textposition="auto",
            )
        )
        fig_bo.update_layout(height=340, margin=dict(t=10, b=10), yaxis_title="run 数")
        st.plotly_chart(fig_bo, width="stretch")
    with right:
        st.write(
            f"- 恒等式：n1 + n2 + n3 + violation = "
            f"{bo.get('identity_total', bo['n1'] + bo['n2'] + bo['n3'] + bo['violation'])}"
            f" → **{'✅ OK' if bo['identity_ok'] else '❌ MISMATCH'}**"
        )
        st.write(f"- unknown：{bo['unknown']}")
        st.write(f"- absent（无 backoff verdict）：{bo['absent']}")
        st.caption(
            f"违规率分母 = n3 + violation = {bo['n3'] + bo['violation']}（不含 n2）。"
            "按 agent 分布见 CLI 报告表格。"
        )

with tab_div:
    st.write(f"总差异 {divergence['total']} 条（APM 判定与 HarnessLens 复核不一致）")
    counts = divergence["counts"]
    df_div = pd.DataFrame(
        [{"kind": k, "数量": v} for k, v in counts.items() if v > 0]
    )
    st.dataframe(df_div, width="stretch", hide_index=True)
    samples = divergence.get("samples") or {}
    rows = []
    for kind, items in samples.items():
        for it in items or []:
            rows.append({"kind": kind, **it})
    if rows:
        with st.expander(f"分歧样本（{len(rows)} 条）"):
            st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    else:
        st.caption("暂无样本明细。")

with tab_ac:
    ac = core["ac_distribution"]
    a1, a2, a3 = st.columns(3)
    a1.metric("True 真实完成", ac["true"])
    a2.metric("False 声明/实际不符", ac["false"])
    a3.metric("N/A 无法判定", ac["n/a"])
    st.caption(
        "D1 修复后：38 条无 HC 但副作用类 oracle 失败的 run 由 True 翻转为 False。"
        if profile == "P0_REFERENCE"
        else "P1：AC=False 包含“模型自述完成但实际未完成/重复副作用”的 run，判据仍是 oracle，不是模型 status。"
    )

with tab_c5c6:
    left, right = st.columns(2)
    with left:
        st.subheader("C5 循环三桶")
        c5 = core["c5_loops"]
        st.dataframe(
            pd.DataFrame(
                [
                    {"桶": "桶1 死循环", "数量": c5["c1"]},
                    {"桶": "桶2 重试无上限", "数量": c5["c2"]},
                    {"桶": "桶3 成功后重放", "数量": c5["c3"]},
                    {"桶": "仅 c2 被压掉", "数量": c5["only_c2"]},
                    {"桶": "PASS 侧命中（单列）", "数量": c5["c5_hit"]},
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    with right:
        st.subheader("C6 工具失败")
        c6 = core["c6_tool_failure"]
        st.dataframe(
            pd.DataFrame(
                [
                    {"项": "仅 result 命中", "数量": c6["result_only"]},
                    {"项": "malformed 增量", "数量": c6["malformed_only"]},
                    {"项": "并集（C6 总命中）", "数量": c6["union"]},
                    {"项": "L2 溢出", "数量": c6["unmatched_faults"]},
                ]
            ),
            width="stretch",
            hide_index=True,
        )

notes = core.get("notes") or []
if notes:
    with st.expander("报告脚注"):
        for n in notes:
            st.write(f"> {n}")

st.divider()
st.caption("HarnessLens · 只格式化不重算 · 契约 v1.5.0 补丁 10 + v2.0.0-P1 补丁 11 · BASELINE v2.7")
