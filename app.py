"""
AI 辅助税收政策整理与研发费用风险检查器
Streamlit 主应用入口。
"""

from __future__ import annotations

from io import BytesIO
from typing import Any, Dict, List, Optional

import altair as alt
import pandas as pd
import streamlit as st

from ai_review import (
    batch_analyze_expenses,
    generate_overall_suggestions,
    get_env_ai_config,
)
from models import ExpenseRiskResult, PolicyStructuredResult, max_risk_level
from policy_parser import (
    format_numbered_policy,
    load_sample_policy,
    parse_policy_with_ai,
    split_policy_paragraphs,
)
from report_exporter import (
    build_result_dataframe,
    compute_metrics,
    export_policy_to_excel,
    export_policy_to_json,
    export_risk_report_excel,
)
from rules import check_required_columns, run_rule_checks

DISCLAIMER = (
    "本工具仅用于税收政策信息整理、内部资料完整性检查及风险提示，"
    "不构成税务申报、法律意见或专业税务建议，所有结果均需人工复核。"
)

SENSITIVE_HINT = (
    "请勿上传真实敏感数据、真实发票号码、真实身份证或企业机密。"
    "演示请使用 sample 文件或自行脱敏后的模拟数据。"
)


def init_session_state() -> None:
    defaults: Dict[str, Any] = {
        "policy_result": None,
        "policy_paragraphs": [],
        "policy_raw_text": "",
        "expense_result_df": None,
        "expense_metrics": None,
        "overall_suggestions": "",
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def read_uploaded_table(uploaded_file) -> pd.DataFrame:
    """读取 Excel/CSV，处理编码与空表异常。"""
    if uploaded_file is None:
        raise ValueError("未选择文件")

    name = uploaded_file.name.lower()
    raw = uploaded_file.read()
    if not raw:
        raise ValueError("上传文件为空，请重新选择有效文件")

    buffer = BytesIO(raw)
    if name.endswith(".csv"):
        last_error: Optional[Exception] = None
        for enc in ("utf-8-sig", "utf-8", "gbk", "gb2312"):
            try:
                buffer.seek(0)
                df = pd.read_csv(buffer, encoding=enc)
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                df = None  # type: ignore[assignment]
        else:
            raise ValueError(f"CSV 编码无法识别，请转换为 UTF-8 后重试。详情：{last_error}")
    elif name.endswith(".xlsx") or name.endswith(".xls"):
        try:
            buffer.seek(0)
            df = pd.read_excel(buffer, engine="openpyxl")
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"Excel 文件读取失败：{exc}") from exc
    else:
        raise ValueError("仅支持上传 .xlsx / .xls / .csv 文件")

    if df is None or df.empty:
        raise ValueError("工作表为空或没有有效数据行")
    # 去除全空行
    df = df.dropna(how="all")
    if df.empty:
        raise ValueError("工作表为空或没有有效数据行")
    df.columns = [str(c).strip() for c in df.columns]
    return df.reset_index(drop=True)


def render_footer() -> None:
    st.markdown("---")
    st.caption(DISCLAIMER)


def tab_policy() -> None:
    st.subheader("税收政策整理")
    st.info(SENSITIVE_HINT)

    source = st.radio(
        "政策输入方式",
        ["粘贴政策原文", "上传 TXT 文件", "使用内置演示政策"],
        horizontal=True,
    )

    policy_text = ""
    if source == "粘贴政策原文":
        policy_text = st.text_area(
            "请粘贴政策原文（演示文本即可）",
            height=260,
            placeholder="请粘贴文本……",
        )
    elif source == "上传 TXT 文件":
        uploaded = st.file_uploader("上传 TXT", type=["txt"])
        if uploaded is not None:
            try:
                raw = uploaded.read()
                if not raw:
                    st.error("上传文件为空")
                else:
                    for enc in ("utf-8-sig", "utf-8", "gbk"):
                        try:
                            policy_text = raw.decode(enc)
                            break
                        except UnicodeDecodeError:
                            continue
                    else:
                        st.error("无法识别 TXT 编码，请使用 UTF-8")
            except Exception as exc:  # noqa: BLE001
                st.error(f"读取文件失败：{exc}")
    else:
        try:
            policy_text = load_sample_policy()
            st.success("已加载 sample_policy.txt（演示用模拟政策）")
            with st.expander("预览演示政策", expanded=False):
                st.text(policy_text)
        except Exception as exc:  # noqa: BLE001
            st.error(f"读取演示政策失败：{exc}")

    cfg = get_env_ai_config()
    if not cfg["api_key"]:
        st.warning("未检测到 OPENAI_API_KEY。政策 AI 整理需要配置 .env 后才能使用。")

    if st.button("开始结构化整理", type="primary", use_container_width=True):
        if not policy_text or not policy_text.strip():
            st.error("政策文本为空，请先输入或选择演示政策")
            return
        if not cfg["api_key"]:
            st.error("AI API 未配置：请复制 .env.example 为 .env 并填写 OPENAI_API_KEY")
            return

        paragraphs = split_policy_paragraphs(policy_text)
        if not paragraphs:
            st.error("未能拆分出有效段落")
            return

        numbered = format_numbered_policy(paragraphs)
        with st.spinner("正在调用 AI 整理政策（仅基于原文，不补充外部知识）…"):
            try:
                result = parse_policy_with_ai(
                    numbered,
                    api_key=cfg["api_key"] or "",
                    base_url=cfg["base_url"],
                    model=cfg["model"] or "gpt-4o-mini",
                )
            except Exception as exc:  # noqa: BLE001
                st.error(f"政策整理失败：{exc}")
                st.session_state["policy_result"] = None
                return

        st.session_state["policy_result"] = result
        st.session_state["policy_paragraphs"] = paragraphs
        st.session_state["policy_raw_text"] = policy_text
        st.success("政策结构化整理完成。结果已保存到会话，可在「研发费用风险检查」中作为参考政策。")

    result: Optional[PolicyStructuredResult] = st.session_state.get("policy_result")
    paragraphs = st.session_state.get("policy_paragraphs") or []
    if result is None:
        st.caption("尚未生成政策整理结果。")
        return

    st.markdown("### 1. 政策基本信息")
    c1, c2, c3 = st.columns(3)
    c1.metric("政策名称", result.policy_name or "未提取")
    c2.metric("税种/主题", result.tax_type or "未提取")
    c3.metric("发布机关", result.issuing_authority or "未提取")
    c4, c5, c6 = st.columns(3)
    c4.write(f"**发布日期：** {result.publication_date or '未提取'}")
    c5.write(f"**生效日期：** {result.effective_date or '未提取'}")
    c6.write(f"**失效日期：** {result.expiry_date or '未提及'}")

    st.markdown("### 2. 适用主体")
    st.write(result.applicable_entities or "未提取")

    st.markdown("### 3. 适用条件")
    if result.eligibility_requirements:
        for i, item in enumerate(result.eligibility_requirements, 1):
            st.write(f"{i}. {item}")
    else:
        st.write("未提取")

    st.markdown("### 4. 所需材料")
    if result.required_documents:
        for i, item in enumerate(result.required_documents, 1):
            st.write(f"{i}. {item}")
    else:
        st.write("未提取")

    st.markdown("### 5. 申报或备案要求")
    st.write(result.reporting_requirements or "未提取")

    st.markdown("### 6. 潜在风险点")
    if result.risk_points:
        for i, item in enumerate(result.risk_points, 1):
            st.write(f"{i}. {item}")
    else:
        st.write("未提取")

    st.markdown("### 7. 需要人工确认的事项")
    st.write(result.manual_review_items or "未提取")
    st.warning("以上 AI 整理结果均需人工复核，且仅基于用户提供的政策原文。")

    st.markdown("### 8. 结论与政策原文段落对应表")
    ref_rows = []
    for field, refs in result.source_references.model_dump().items():
        if refs:
            ref_rows.append({"结论字段": field, "段落编号": "、".join(refs)})
    if ref_rows:
        st.dataframe(pd.DataFrame(ref_rows), use_container_width=True)
    else:
        st.write("未提取到来源引用")

    st.markdown("### 9. 带编号的政策原文")
    for pid, content in paragraphs:
        st.markdown(f"**{pid}**　{content}")

    st.markdown("### 下载")
    try:
        excel_bytes = export_policy_to_excel(result, paragraphs)
        json_bytes = export_policy_to_json(result)
        d1, d2 = st.columns(2)
        d1.download_button(
            "下载结构化结果 Excel",
            data=excel_bytes,
            file_name="policy_structured.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
        d2.download_button(
            "下载结构化结果 JSON",
            data=json_bytes,
            file_name="policy_structured.json",
            mime="application/json",
            use_container_width=True,
        )
    except Exception as exc:  # noqa: BLE001
        st.error(f"导出失败：{exc}")


def merge_ai_and_policy(
    results: List[ExpenseRiskResult],
    ai_map: Dict[int, Any],
    policy: Optional[PolicyStructuredResult],
) -> None:
    """将 AI 分析与政策上下文合并进规则结果。"""
    for r in results:
        ai = ai_map.get(r.row_index)
        if ai is not None:
            r.ai_risk_description = ai.risk_description
            r.ai_rd_relevance = ai.rd_relevance
            r.ai_suggested_documents = list(ai.suggested_documents)
            r.review_required = True
            r.policy_references = list(ai.policy_reference or [])
            # AI 风险等级映射（仅提示，不替代规则）
            relevance_to_level = {
                "low": "高",
                "medium": "中",
                "uncertain": "提示",
                "high": "低",
            }
            ai_level = relevance_to_level.get(ai.rd_relevance, "提示")
            if ai.description_clarity == "unclear":
                ai_level = max_risk_level(ai_level, "中")
            r.overall_risk_level = max_risk_level(r.rule_risk_level, ai_level)
            if ai.risk_description:
                r.policy_risk_hints.append(ai.risk_description)
        else:
            r.overall_risk_level = r.rule_risk_level

        if policy is not None:
            r.policy_required_documents = list(policy.required_documents)
            if policy.risk_points and not r.policy_risk_hints:
                r.policy_risk_hints.append(
                    "参考政策提示：请结合政策风险点核对费用与研发活动关联性，建议人工复核。"
                )
            # 若 AI 未给出引用，附上材料相关引用供人工对照
            if not r.policy_references:
                refs = list(policy.source_references.required_documents) + list(
                    policy.source_references.risk_points
                )
                r.policy_references = list(dict.fromkeys(refs))[:6]


def tab_expense() -> None:
    st.subheader("研发费用风险检查")
    st.info(SENSITIVE_HINT)

    policy: Optional[PolicyStructuredResult] = st.session_state.get("policy_result")
    if policy and policy.policy_name:
        st.success(f"当前参考政策：{policy.policy_name}")
    elif policy:
        st.success("当前参考政策：已整理（名称未提取）")
    else:
        st.caption("当前未关联参考政策。固定规则检查仍可独立运行。")

    uploaded = st.file_uploader(
        "上传费用明细（Excel 或 CSV）",
        type=["xlsx", "xls", "csv"],
    )
    use_sample = st.checkbox("使用内置演示数据 sample_expenses.xlsx", value=False)

    enable_ai = st.toggle("启用 AI 费用摘要分析", value=False)
    if enable_ai:
        st.warning(
            "AI 分析可能产生 API 成本；一次最多分析 50 条；"
            "AI 仅提供风险提示，不得作为税务合规结论；所有 AI 结果需人工复核。"
        )

    cfg = get_env_ai_config()
    run = st.button("开始风险检查", type="primary", use_container_width=True)

    if not run:
        # 若会话中已有结果，继续展示
        if st.session_state.get("expense_result_df") is not None:
            _render_expense_results()
        return

    try:
        if use_sample:
            df = pd.read_excel("sample_expenses.xlsx", engine="openpyxl")
        elif uploaded is not None:
            df = read_uploaded_table(uploaded)
        else:
            st.error("请上传费用文件，或勾选使用内置演示数据")
            return
    except Exception as exc:  # noqa: BLE001
        st.error(f"读取费用数据失败：{exc}")
        return

    missing = check_required_columns(df)
    if missing:
        st.error("缺少必需字段，已停止后续检查：" + "、".join(missing))
        st.write("必需字段：日期、项目编号、费用类别、费用摘要、金额、发票号码、支持材料")
        return

    with st.spinner("正在执行固定规则检查…"):
        try:
            risk_results = run_rule_checks(df)
        except Exception as exc:  # noqa: BLE001
            st.error(f"规则检查失败：{exc}")
            return

    ai_map: Dict[int, Any] = {}
    if enable_ai:
        if not cfg["api_key"]:
            st.warning("AI API 未配置，已跳过 AI 分析，仅保留固定规则结果。")
        else:
            rows = [
                {
                    "row_index": i,
                    "费用摘要": str(df.iloc[i].get("费用摘要", "")),
                    "费用类别": str(df.iloc[i].get("费用类别", "")),
                    "支持材料": str(df.iloc[i].get("支持材料", "")),
                }
                for i in range(len(df))
            ]
            with st.spinner("正在进行 AI 费用摘要分析（最多 50 条）…"):
                try:
                    ai_map = batch_analyze_expenses(
                        rows,
                        policy=policy,
                        api_key=cfg["api_key"] or "",
                        base_url=cfg["base_url"],
                        model=cfg["model"] or "gpt-4o-mini",
                        max_items=50,
                    )
                    if len(ai_map) < min(len(rows), 50):
                        st.info(
                            f"AI 成功分析 {len(ai_map)} 条；"
                            "失败条目已保留固定规则结果并继续运行。"
                        )
                except Exception as exc:  # noqa: BLE001
                    st.warning(f"AI 分析整体失败，已保留固定规则结果：{exc}")

    merge_ai_and_policy(risk_results, ai_map, policy)
    result_df = build_result_dataframe(df, risk_results)
    metrics = compute_metrics(result_df)

    # 总体整改建议
    risk_summary = (
        f"总记录{metrics['总记录数']}，高风险{metrics['高风险记录数']}，"
        f"中风险{metrics['中风险记录数']}，提示{metrics['提示记录数']}，"
        f"需复核{metrics['需人工复核记录数']}，疑似重复{metrics['疑似重复记录数']}，"
        f"材料缺失{metrics['支持材料缺失记录数']}。"
    )
    if enable_ai and cfg["api_key"]:
        overall = generate_overall_suggestions(
            risk_summary,
            api_key=cfg["api_key"] or "",
            base_url=cfg["base_url"],
            model=cfg["model"] or "gpt-4o-mini",
        )
    else:
        overall = (
            "建议优先处理高风险与疑似重复记录，补充项目编号、支持材料与费用摘要，"
            "并对关联性存疑费用组织人工复核。本建议不构成税务合规结论。"
        )

    st.session_state["expense_result_df"] = result_df
    st.session_state["expense_metrics"] = metrics
    st.session_state["overall_suggestions"] = overall
    _render_expense_results()


def _render_expense_results() -> None:
    result_df: pd.DataFrame = st.session_state["expense_result_df"]
    metrics: Dict[str, int] = st.session_state["expense_metrics"]
    overall = st.session_state.get("overall_suggestions") or ""
    policy: Optional[PolicyStructuredResult] = st.session_state.get("policy_result")

    st.markdown("### 检查指标")
    mcols = st.columns(4)
    keys = list(metrics.keys())
    for i, key in enumerate(keys):
        mcols[i % 4].metric(key, metrics[key])

    st.markdown("### 筛选")
    f1, f2, f3, f4 = st.columns(4)
    levels = ["全部"] + sorted(result_df["综合风险等级"].dropna().unique().tolist())
    cats = ["全部"] + sorted(result_df["费用类别"].dropna().astype(str).unique().tolist())
    review_opts = ["全部", "是", "否"]
    all_types = set()
    for t in result_df["风险类型"].fillna(""):
        for part in str(t).split("；"):
            if part.strip():
                all_types.add(part.strip())
    type_opts = ["全部"] + sorted(all_types)

    sel_level = f1.selectbox("风险等级", levels)
    sel_cat = f2.selectbox("费用类别", cats)
    sel_review = f3.selectbox("是否需要人工复核", review_opts)
    sel_type = f4.selectbox("风险类型", type_opts)

    filtered = result_df.copy()
    if sel_level != "全部":
        filtered = filtered[filtered["综合风险等级"] == sel_level]
    if sel_cat != "全部":
        filtered = filtered[filtered["费用类别"].astype(str) == sel_cat]
    if sel_review != "全部":
        filtered = filtered[filtered["是否需要人工复核"] == sel_review]
    if sel_type != "全部":
        filtered = filtered[filtered["风险类型"].fillna("").str.contains(sel_type, regex=False)]

    st.markdown("### 结果表格")
    display_cols = [
        "日期",
        "项目编号",
        "费用类别",
        "费用摘要",
        "金额",
        "发票号码",
        "支持材料",
        "规则风险等级",
        "规则风险原因",
        "AI风险说明",
        "综合风险等级",
        "整改建议",
        "是否需要人工复核",
        "参考政策段落",
        "政策相关风险提示",
        "风险类型",
        "命中规则编号",
    ]
    existing = [c for c in display_cols if c in filtered.columns]
    st.dataframe(filtered[existing], use_container_width=True, height=420)

    st.markdown("### 图表")
    chart_df = (
        result_df.groupby("综合风险等级", dropna=False)
        .size()
        .reset_index(name="记录数")
    )
    if not chart_df.empty:
        c1 = (
            alt.Chart(chart_df)
            .mark_bar()
            .encode(
                x=alt.X("综合风险等级:N", sort=["高", "中", "提示", "低"]),
                y="记录数:Q",
                color=alt.Color("综合风险等级:N", legend=None),
                tooltip=["综合风险等级", "记录数"],
            )
            .properties(title="各风险等级记录数量", height=280)
        )
        st.altair_chart(c1, use_container_width=True)

    cat_risk = (
        result_df.assign(_flag=result_df["综合风险等级"].isin(["高", "中", "提示"]))
        .groupby("费用类别")["_flag"]
        .sum()
        .reset_index(name="风险记录数")
    )
    if not cat_risk.empty:
        c2 = (
            alt.Chart(cat_risk)
            .mark_bar()
            .encode(
                x=alt.X("费用类别:N", sort="-y"),
                y="风险记录数:Q",
                tooltip=["费用类别", "风险记录数"],
            )
            .properties(title="各费用类别风险数量", height=280)
        )
        st.altair_chart(c2, use_container_width=True)

    type_rows = []
    for t in result_df["风险类型"].fillna(""):
        for part in str(t).split("；"):
            if part.strip():
                type_rows.append({"风险类型": part.strip()})
    if type_rows:
        type_df = pd.DataFrame(type_rows).value_counts().reset_index(name="数量")
        c3 = (
            alt.Chart(type_df)
            .mark_bar()
            .encode(
                x=alt.X("风险类型:N", sort="-y"),
                y="数量:Q",
                tooltip=["风险类型", "数量"],
            )
            .properties(title="风险类型分布", height=280)
        )
        st.altair_chart(c3, use_container_width=True)

    st.markdown("### 总体整改建议")
    st.write(overall)
    st.caption("AI/规则输出仅供风险提示，所有结果需人工复核。")

    st.markdown("### 下载风险检查报告")
    try:
        report_bytes = export_risk_report_excel(
            result_df,
            metrics,
            policy=policy,
            overall_suggestions=overall,
        )
        st.download_button(
            "下载 Excel 风险检查报告",
            data=report_bytes,
            file_name="rd_expense_risk_report.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    except Exception as exc:  # noqa: BLE001
        st.error(f"导出 Excel 失败：{exc}")


def main() -> None:
    st.set_page_config(
        page_title="AI 辅助税收政策整理与研发费用风险检查器",
        page_icon="📋",
        layout="wide",
    )
    init_session_state()

    st.title("AI 辅助税收政策整理与研发费用风险检查器")
    st.caption("求职作品展示 · 最小可用版本（MVP）· 数据仅在当前会话处理，不落库")

    tab1, tab2 = st.tabs(["税收政策整理", "研发费用风险检查"])
    with tab1:
        try:
            tab_policy()
        except Exception as exc:  # noqa: BLE001
            st.error(f"页面发生错误：{exc}")
    with tab2:
        try:
            tab_expense()
        except Exception as exc:  # noqa: BLE001
            st.error(f"页面发生错误：{exc}")

    render_footer()


if __name__ == "__main__":
    main()
