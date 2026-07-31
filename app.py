"""
AI税务研究与风险分析助手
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
from ai_budget import get_budget_status
from models import (
    ExpenseRiskResult,
    PolicyStructuredResult,
    TaxCaseInput,
    TaxResearchMemo,
    max_risk_level,
)
from report_exporter import (
    build_result_dataframe,
    compute_metrics,
    export_research_memo_excel,
    export_research_memo_json,
    export_risk_report_excel,
)
from rules import check_required_columns, run_rule_checks
from tax_research import load_sample_case, memo_to_policy_bridge, run_tax_research

DISCLAIMER = (
    "本工具仅用于政策检索、公开案例整理和税务风险初步分析，"
    "不构成纳税申报、法律意见或专业税务建议。"
    "政策有效性、事实完整性和最终处理方案均需人工复核。"
)

SENSITIVE_HINT = (
    "请勿上传真实敏感数据、真实发票号码、真实身份证或企业机密。"
    "演示请使用内置案例或自行脱敏后的模拟数据。"
)

SOURCE_GRADE_HELP = (
    "来源等级：A 法律法规/财政部税务总局等官方文件；"
    "B 地方税务机关公开答复或官方案例；"
    "C 裁判文书/行政处罚公开信息；"
    "D 专业机构文章（非法律依据）；"
    "E 普通网络文章（仅线索）。系统优先展示 A/B 级。"
)


def init_session_state() -> None:
    defaults: Dict[str, Any] = {
        "research_memo": None,
        "fact_gaps": None,
        "search_hits": [],
        "policy_result": None,  # Tab2 联动用结构化摘要
        "expense_result_df": None,
        "expense_metrics": None,
        "overall_suggestions": "",
        "case_form": None,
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
    df = df.dropna(how="all")
    if df.empty:
        raise ValueError("工作表为空或没有有效数据行")
    df.columns = [str(c).strip() for c in df.columns]
    return df.reset_index(drop=True)


def render_ai_budget_caption() -> None:
    used, limit, stopped, reason = get_budget_status()
    if stopped:
        st.error(reason or "AI 调用已停止（额度或会话上限）。")
    elif limit > 0:
        st.caption(f"本会话 AI 调用：{used}/{limit}（达到上限后自动停止，避免刷完免费额度）")


def render_footer() -> None:
    st.markdown("---")
    st.caption(DISCLAIMER)


def _render_research_memo(memo: TaxResearchMemo) -> None:
    st.markdown("## 税务研究备忘录")

    if memo.used_demo_corpus:
        st.warning(memo.search_note or "本次使用了演示检索语料，仅用于功能演示。")
    else:
        st.info(memo.search_note or f"检索日期：{memo.retrieval_date}")

    st.markdown("### 一、事项摘要")
    st.write(memo.matter_summary)

    st.markdown("### 二、关键事实")
    if memo.insufficient_info_notice:
        st.warning(memo.insufficient_info_notice)
    fact_df = pd.DataFrame(
        [
            {
                "事项": f.item,
                "已知情况": f.known_status,
                "是否需补充": "是" if f.need_supplement else "否",
            }
            for f in memo.key_facts
        ]
    )
    if not fact_df.empty:
        st.dataframe(fact_df, use_container_width=True)
    else:
        st.write("未提取到关键事实。")

    st.markdown("### 三、适用政策")
    st.caption(SOURCE_GRADE_HELP)
    if memo.applicable_policies:
        policy_df = pd.DataFrame(
            [
                {
                    "政策名称": p.policy_name,
                    "发文机关": p.issuing_authority or "",
                    "文号": p.document_number or "",
                    "发布日期": p.publication_date or "",
                    "生效状态": p.effective_status,
                    "相关条款摘要": p.clause_summary,
                    "适用关联": p.relevance,
                    "来源等级": p.source_grade,
                    "来源类别": p.source_category,
                    "原始链接": p.source_url,
                    "检索日期": p.retrieval_date,
                    "演示语料": "是" if p.is_demo else "否",
                }
                for p in memo.applicable_policies
            ]
        )
        st.dataframe(policy_df, use_container_width=True)
        for p in memo.applicable_policies:
            if p.source_grade in {"D", "E"}:
                st.caption(f"注意：【{p.policy_name}】为 {p.source_grade} 级来源，非法律依据。")
    else:
        st.write("未找到足够可靠的公开依据，建议人工进一步核实。")

    st.markdown("### 四、官方口径与公开案例")
    if memo.official_views_and_cases:
        case_df = pd.DataFrame(
            [
                {
                    "案例来源": c.case_source,
                    "地区": c.region or "",
                    "时间": c.time_period or "",
                    "事实背景": c.fact_background,
                    "处理结果": c.outcome,
                    "相似点": c.similarity,
                    "差异": c.difference,
                    "是否直接约束力": c.binding_force,
                    "来源等级": c.source_grade,
                    "来源类别": c.source_category,
                    "链接": c.source_url,
                    "检索日期": c.retrieval_date,
                    "演示语料": "是" if c.is_demo else "否",
                }
                for c in memo.official_views_and_cases
            ]
        )
        st.dataframe(case_df, use_container_width=True)
    else:
        st.write("未检索到可引用的官方口径或公开案例，建议人工进一步核实。")

    st.markdown("### 五、风险分析")
    risk_df = pd.DataFrame(
        [
            {
                "风险点": r.risk_point,
                "风险等级": r.risk_level,
                "判断依据": r.judgment_basis,
                "建议": r.suggestion,
            }
            for r in memo.risk_analysis
        ]
    )
    if not risk_df.empty:
        st.dataframe(risk_df, use_container_width=True)

    st.markdown("### 六、初步结论")
    st.write(memo.preliminary_conclusion)
    st.caption("本结论仅为风险初筛，不构成最终税务判断，需人工复核。")

    st.markdown("### 七、待补充资料")
    if memo.documents_to_supplement:
        for i, d in enumerate(memo.documents_to_supplement, 1):
            st.write(f"{i}. {d}")
    else:
        st.write("暂无额外待补充项（仍建议人工复核）。")

    st.markdown("### 八、建议处理步骤")
    if memo.next_steps:
        for i, s in enumerate(memo.next_steps, 1):
            st.write(f"{i}. {s}")

    with st.expander("查看内部政策结构化摘要（系统环节，非独立用户功能）", expanded=False):
        sp = memo.structured_policy_summary
        if sp:
            st.json(sp.model_dump())
        else:
            st.write("本次未生成内部结构化摘要（可能因 API 未配置或结构化失败）。")

    st.markdown("### 下载研究备忘录")
    try:
        xbytes = export_research_memo_excel(memo)
        jbytes = export_research_memo_json(memo)
        c1, c2 = st.columns(2)
        c1.download_button(
            "下载 Excel 备忘录",
            data=xbytes,
            file_name="tax_research_memo.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
        c2.download_button(
            "下载 JSON 备忘录",
            data=jbytes,
            file_name="tax_research_memo.json",
            mime="application/json",
            use_container_width=True,
        )
    except Exception as exc:  # noqa: BLE001
        st.error(f"导出失败：{exc}")


def tab_research() -> None:
    st.subheader("税务问题研究")
    st.info(SENSITIVE_HINT)
    st.caption(
        "流程：输入事项 → 提取事实与缺口 → 国内检索中国税收政策/案例 → "
        "内部政策结构化 → 输出固定格式研究备忘录。"
        "检索引擎：博查（可选）或阿里云百炼联网搜索；不使用境外搜索引擎。"
    )

    if st.button("加载演示案例", use_container_width=False):
        try:
            sample = load_sample_case()
            for k, v in sample.model_dump().items():
                st.session_state[f"case_{k}"] = v
            st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.error(f"加载演示案例失败：{exc}")

    for field in (
        "basic_facts",
        "tax_type",
        "matter_description",
        "occurrence_time",
        "entity_type",
        "region",
        "existing_documents",
        "question",
    ):
        sk = f"case_{field}"
        if sk not in st.session_state:
            st.session_state[sk] = ""

    c1, c2 = st.columns(2)
    with c1:
        tax_type = st.text_input("涉及税种", key="case_tax_type")
        occurrence_time = st.text_input("发生时间", key="case_occurrence_time")
        entity_type = st.text_input("企业类型", key="case_entity_type")
        region = st.text_input("所在地区", key="case_region")
    with c2:
        basic_facts = st.text_area("基本事实", key="case_basic_facts", height=100)
        existing_documents = st.text_area(
            "已取得的资料", key="case_existing_documents", height=100
        )

    matter_description = st.text_area(
        "交易或事项描述", key="case_matter_description", height=120
    )
    question = st.text_area("希望解决的问题", key="case_question", height=100)

    force_demo = st.checkbox(
        "仅用内置演示语料（不联网，最快）",
        value=True,
        help="勾选后跳过国内联网检索，通常 20–60 秒内出结果；取消勾选会更慢（百炼联网搜索）。",
    )
    fast_mode = st.checkbox(
        "快速模式（推荐）",
        value=True,
        help="规则提取事实 + 跳过单独结构化 AI 调用，只保留 1 次大模型生成备忘录。",
    )
    if not force_demo:
        st.info(
            "将启用国内联网检索（博查优先，否则百炼联网搜索）。"
            "联网搜索通常是最慢的一步，可能需要几十秒到两分钟。"
        )

    cfg = get_env_ai_config()
    render_ai_budget_caption()
    if not cfg["api_key"]:
        st.warning(
            "未检测到 OPENAI_API_KEY / DASHSCOPE_API_KEY。仍可运行规则化事实提取与演示检索，"
            "但 AI 深度分析与内部结构化会降级。"
        )
    else:
        st.caption(
            f"当前模型：{cfg.get('model')}｜"
            "国内检索优先税务总局/财政部等公开来源，结果需人工复核。"
        )

    if st.button("测试 Qwen API 连通性", use_container_width=False):
        if not cfg["api_key"]:
            st.error("未配置 API Key")
        else:
            try:
                from openai import OpenAI
                from ai_budget import guard_before_call, register_ai_call, handle_ai_exception

                guard_before_call()
                client = OpenAI(
                    api_key=cfg["api_key"],
                    base_url=cfg["base_url"],
                    timeout=30.0,
                )
                with st.spinner("正在请求 Qwen…"):
                    resp = client.chat.completions.create(
                        model=cfg["model"] or "qwen3.7-plus",
                        messages=[{"role": "user", "content": "只回复：连通成功"}],
                        max_tokens=20,
                    )
                register_ai_call()
                text = (resp.choices[0].message.content or "").strip()
                st.success(f"API 调用成功：{text}")
            except Exception as exc:  # noqa: BLE001
                from ai_budget import handle_ai_exception

                handle_ai_exception(exc)
                st.error(
                    "API 调用失败。请核对：1) 是否为阿里云百炼 Key；"
                    "2) Base URL 是否匹配；3) 模型名是否为 qwen3.7-plus。"
                    f" 错误：{exc}"
                )

    if st.button("生成税务研究备忘录", type="primary", use_container_width=True):
        case = TaxCaseInput(
            basic_facts=basic_facts.strip(),
            tax_type=tax_type.strip(),
            matter_description=matter_description.strip(),
            occurrence_time=occurrence_time.strip(),
            entity_type=entity_type.strip(),
            region=region.strip(),
            existing_documents=existing_documents.strip(),
            question=question.strip(),
        )
        if not any(
            [
                case.matter_description,
                case.question,
                case.basic_facts,
                case.tax_type,
            ]
        ):
            st.error("请至少填写税种、事项描述、基本事实或希望解决的问题。")
            return

        st.session_state["case_form"] = case.model_dump()
        status = st.empty()

        def _progress(msg: str) -> None:
            status.info(msg)

        try:
            with st.spinner("正在生成研究备忘录…"):
                gaps, memo, hits = run_tax_research(
                    case,
                    api_key=cfg["api_key"] or "",
                    base_url=cfg["base_url"],
                    model=cfg["model"] or "qwen3.7-plus",
                    force_demo_search=force_demo,
                    fast_mode=fast_mode,
                    progress_callback=_progress,
                )
        except Exception as exc:  # noqa: BLE001
            st.error(f"研究流程失败：{exc}")
            return

        status.empty()
        # 先展示信息不足提示（再展示完整备忘录）
        st.markdown("### 研究前：信息完整性提示")
        st.warning(gaps.insufficient_info_notice)
        gap_df = pd.DataFrame(
            [
                {
                    "事项": f.item,
                    "已知情况": f.known_status,
                    "是否需补充": "是" if f.need_supplement else "否",
                }
                for f in gaps.key_facts
            ]
        )
        st.dataframe(gap_df, use_container_width=True)

        bridge = memo_to_policy_bridge(memo)
        st.session_state["fact_gaps"] = gaps
        st.session_state["research_memo"] = memo
        st.session_state["search_hits"] = hits
        st.session_state["policy_result"] = bridge
        st.success("研究备忘录已生成，并已同步到「费用明细风险检查」作为参考研究。")

    memo: Optional[TaxResearchMemo] = st.session_state.get("research_memo")
    if memo is not None:
        _render_research_memo(memo)
    else:
        st.caption("尚未生成研究备忘录。可点击「加载演示案例」后生成。")


def merge_ai_and_policy(
    results: List[ExpenseRiskResult],
    ai_map: Dict[int, Any],
    policy: Optional[PolicyStructuredResult],
) -> None:
    """将 AI 分析与政策/研究上下文合并进规则结果。"""
    for r in results:
        ai = ai_map.get(r.row_index)
        if ai is not None:
            r.ai_risk_description = ai.risk_description
            r.ai_rd_relevance = ai.rd_relevance
            r.ai_suggested_documents = list(ai.suggested_documents)
            r.review_required = True
            r.policy_references = list(ai.policy_reference or [])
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
                    "参考研究提示：请结合研究备忘录中的风险点与材料要求核对，建议人工复核。"
                )
            if not r.policy_references:
                refs = list(policy.source_references.required_documents) + list(
                    policy.source_references.risk_points
                )
                r.policy_references = list(dict.fromkeys(refs))[:6]


def tab_expense() -> None:
    st.subheader("费用明细风险检查")
    st.info(SENSITIVE_HINT)

    memo: Optional[TaxResearchMemo] = st.session_state.get("research_memo")
    policy: Optional[PolicyStructuredResult] = st.session_state.get("policy_result")
    if memo and memo.matter_summary:
        st.success(f"当前参考研究：{memo.matter_summary}")
    elif policy and policy.policy_name:
        st.success(f"当前参考研究：{policy.policy_name}")
    else:
        st.caption("当前未关联参考研究。固定规则检查仍可独立运行。")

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
                        research_memo=memo,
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
        filtered = filtered[
            filtered["风险类型"].fillna("").str.contains(sel_type, regex=False)
        ]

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
        page_title="AI税务研究与风险分析助手",
        page_icon="📋",
        layout="wide",
    )
    init_session_state()

    st.title("AI税务研究与风险分析助手")
    st.caption(
        "求职作品展示 · MVP · 税务问题研究 + 费用明细风险检查 · 数据仅会话处理，不落库"
    )

    tab1, tab2 = st.tabs(["税务问题研究", "费用明细风险检查"])
    with tab1:
        try:
            tab_research()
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
