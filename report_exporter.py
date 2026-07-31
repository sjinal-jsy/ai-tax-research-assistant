"""Excel / JSON 报告导出。"""

from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
from typing import Any, Dict, List, Optional

import pandas as pd

from models import PolicyStructuredResult, TaxResearchMemo
from rules import RULE_DESCRIPTIONS


def export_research_memo_json(memo: TaxResearchMemo) -> bytes:
    """导出研究备忘录 JSON。"""
    text = json.dumps(memo.model_dump(), ensure_ascii=False, indent=2)
    return text.encode("utf-8")


def export_research_memo_excel(memo: TaxResearchMemo) -> bytes:
    """导出研究备忘录 Excel（多工作表）。"""
    summary = pd.DataFrame(
        [
            {"项目": "事项摘要", "内容": memo.matter_summary},
            {"项目": "信息不足提示", "内容": memo.insufficient_info_notice},
            {"项目": "初步结论", "内容": memo.preliminary_conclusion},
            {"项目": "检索日期", "内容": memo.retrieval_date},
            {"项目": "检索说明", "内容": memo.search_note},
            {
                "项目": "是否使用演示语料",
                "内容": "是" if memo.used_demo_corpus else "否",
            },
            {"项目": "检索关键词", "内容": "；".join(memo.search_keywords)},
            {
                "项目": "免责声明",
                "内容": (
                    "本工具仅用于政策检索、公开案例整理和税务风险初步分析，"
                    "不构成纳税申报、法律意见或专业税务建议。"
                ),
            },
        ]
    )
    facts = pd.DataFrame(
        [
            {
                "事项": f.item,
                "已知情况": f.known_status,
                "是否需补充": "是" if f.need_supplement else "否",
            }
            for f in memo.key_facts
        ]
    )
    policies = pd.DataFrame([p.model_dump() for p in memo.applicable_policies])
    cases = pd.DataFrame([c.model_dump() for c in memo.official_views_and_cases])
    risks = pd.DataFrame([r.model_dump() for r in memo.risk_analysis])
    docs = pd.DataFrame(
        {
            "序号": list(range(1, len(memo.documents_to_supplement) + 1)),
            "待补充资料": memo.documents_to_supplement,
        }
    )
    steps = pd.DataFrame(
        {
            "序号": list(range(1, len(memo.next_steps) + 1)),
            "建议处理步骤": memo.next_steps,
        }
    )

    buffer = BytesIO()
    try:
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            summary.to_excel(writer, sheet_name="概览与结论", index=False)
            facts.to_excel(writer, sheet_name="关键事实", index=False)
            if policies.empty:
                policies = pd.DataFrame(
                    [{"说明": "未找到可绑定检索来源的政策条目，建议人工核实"}]
                )
            policies.to_excel(writer, sheet_name="适用政策", index=False)
            if cases.empty:
                cases = pd.DataFrame(
                    [{"说明": "未找到可绑定检索来源的口径/案例，建议人工核实"}]
                )
            cases.to_excel(writer, sheet_name="口径与案例", index=False)
            risks.to_excel(writer, sheet_name="风险分析", index=False)
            docs.to_excel(writer, sheet_name="待补充资料", index=False)
            steps.to_excel(writer, sheet_name="建议步骤", index=False)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"导出 Excel 失败：{exc}") from exc
    return buffer.getvalue()


def export_policy_to_json(policy: PolicyStructuredResult) -> bytes:
    """导出政策结构化结果为 JSON 字节。"""
    payload = policy.model_dump()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return text.encode("utf-8")


def export_policy_to_excel(
    policy: PolicyStructuredResult,
    paragraphs: List[tuple],
) -> bytes:
    """
    导出政策整理结果 Excel。

    工作表：政策概览 / 适用条件 / 所需材料 / 风险点 / 原文引用
    """
    overview = pd.DataFrame(
        [
            {"字段": "政策名称", "内容": policy.policy_name or ""},
            {"字段": "税种/主题", "内容": policy.tax_type or ""},
            {"字段": "发布机关", "内容": policy.issuing_authority or ""},
            {"字段": "发布日期", "内容": policy.publication_date or ""},
            {"字段": "生效日期", "内容": policy.effective_date or ""},
            {"字段": "失效日期", "内容": policy.expiry_date or ""},
            {
                "字段": "适用主体",
                "内容": "；".join(policy.applicable_entities),
            },
            {
                "字段": "计算或处理方法",
                "内容": policy.calculation_or_treatment or "",
            },
            {
                "字段": "申报或备案要求",
                "内容": "；".join(policy.reporting_requirements),
            },
            {
                "字段": "需人工确认事项",
                "内容": "；".join(policy.manual_review_items),
            },
        ]
    )

    if policy.eligibility_requirements:
        eligibility = pd.DataFrame(
            {
                "序号": list(range(1, len(policy.eligibility_requirements) + 1)),
                "适用条件": policy.eligibility_requirements,
                "原文引用": "、".join(
                    policy.source_references.eligibility_requirements
                ),
            }
        )
    else:
        eligibility = pd.DataFrame(columns=["序号", "适用条件", "原文引用"])

    documents = pd.DataFrame(
        {
            "序号": list(range(1, len(policy.required_documents) + 1)),
            "所需材料": policy.required_documents,
        }
    )
    if not documents.empty:
        documents["原文引用"] = "、".join(
            policy.source_references.required_documents
        )

    risks = pd.DataFrame(
        {
            "序号": list(range(1, len(policy.risk_points) + 1)),
            "风险点": policy.risk_points,
        }
    )
    if not risks.empty:
        risks["原文引用"] = "、".join(policy.source_references.risk_points)

    # 原文引用表：字段 -> 段落编号
    ref_rows = []
    for field, refs in policy.source_references.model_dump().items():
        if refs:
            ref_rows.append(
                {
                    "结论字段": field,
                    "段落编号": "、".join(refs),
                    "引用原文": " | ".join(
                        next((c for p, c in paragraphs if p == r), "")
                        for r in refs
                    ),
                }
            )
    references = pd.DataFrame(ref_rows) if ref_rows else pd.DataFrame(
        columns=["结论字段", "段落编号", "引用原文"]
    )

    # 附带带编号原文
    original = pd.DataFrame(
        [{"段落编号": pid, "原文": content} for pid, content in paragraphs]
    )

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        overview.to_excel(writer, sheet_name="政策概览", index=False)
        eligibility.to_excel(writer, sheet_name="适用条件", index=False)
        documents.to_excel(writer, sheet_name="所需材料", index=False)
        risks.to_excel(writer, sheet_name="风险点", index=False)
        references.to_excel(writer, sheet_name="原文引用", index=False)
        original.to_excel(writer, sheet_name="带编号原文", index=False)
    return buffer.getvalue()


def build_result_dataframe(
    expense_df: pd.DataFrame,
    risk_results: List[Any],
) -> pd.DataFrame:
    """合并原始费用与风险结果，供页面展示与导出。"""
    rows = []
    for result in risk_results:
        base = expense_df.iloc[result.row_index].to_dict()
        rows.append(
            {
                **base,
                "规则风险等级": result.rule_risk_level,
                "风险类型": "；".join(result.risk_types),
                "规则风险原因": "；".join(result.risk_reasons),
                "AI风险说明": result.ai_risk_description or "",
                "综合风险等级": result.overall_risk_level,
                "整改建议": "；".join(result.suggestions + result.ai_suggested_documents),
                "是否需要人工复核": "是" if result.review_required else "否",
                "命中规则编号": "、".join(str(x) for x in result.hit_rule_ids),
                "政策相关风险提示": "；".join(result.policy_risk_hints),
                "参考政策段落": "、".join(result.policy_references),
                "政策材料要求": "；".join(result.policy_required_documents),
            }
        )
    return pd.DataFrame(rows)


def compute_metrics(result_df: pd.DataFrame) -> Dict[str, int]:
    """计算页面指标。"""
    if result_df.empty:
        return {
            "总记录数": 0,
            "高风险记录数": 0,
            "中风险记录数": 0,
            "提示记录数": 0,
            "需人工复核记录数": 0,
            "疑似重复记录数": 0,
            "支持材料缺失记录数": 0,
        }

    def count_level(level: str) -> int:
        return int((result_df["综合风险等级"] == level).sum())

    return {
        "总记录数": int(len(result_df)),
        "高风险记录数": count_level("高"),
        "中风险记录数": count_level("中"),
        "提示记录数": count_level("提示"),
        "需人工复核记录数": int((result_df["是否需要人工复核"] == "是").sum()),
        "疑似重复记录数": int(
            result_df["风险类型"].fillna("").str.contains("疑似重复").sum()
        ),
        "支持材料缺失记录数": int(
            result_df["风险类型"].fillna("").str.contains("支持材料缺失").sum()
        ),
    }


def export_risk_report_excel(
    result_df: pd.DataFrame,
    metrics: Dict[str, int],
    *,
    policy: Optional[PolicyStructuredResult] = None,
    overall_suggestions: str = "",
) -> bytes:
    """导出风险检查 Excel 报告。"""
    check_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 主要风险类型
    type_counter: Dict[str, int] = {}
    for text in result_df.get("风险类型", pd.Series(dtype=str)).fillna(""):
        for t in str(text).split("；"):
            t = t.strip()
            if t:
                type_counter[t] = type_counter.get(t, 0) + 1
    main_types = "；".join(
        f"{k}({v})"
        for k, v in sorted(type_counter.items(), key=lambda x: -x[1])[:8]
    )

    overview = pd.DataFrame(
        [
            {"项目": "检查日期", "内容": check_date},
            {"项目": "总记录数", "内容": metrics.get("总记录数", 0)},
            {"项目": "高风险记录数", "内容": metrics.get("高风险记录数", 0)},
            {"项目": "中风险记录数", "内容": metrics.get("中风险记录数", 0)},
            {"项目": "提示记录数", "内容": metrics.get("提示记录数", 0)},
            {
                "项目": "需人工复核记录数",
                "内容": metrics.get("需人工复核记录数", 0),
            },
            {
                "项目": "疑似重复记录数",
                "内容": metrics.get("疑似重复记录数", 0),
            },
            {
                "项目": "支持材料缺失记录数",
                "内容": metrics.get("支持材料缺失记录数", 0),
            },
            {"项目": "主要风险类型", "内容": main_types},
            {"项目": "总体整改建议", "内容": overall_suggestions},
            {
                "项目": "免责声明",
                "内容": (
                    "本报告仅用于资料完整性检查与风险提示，"
                    "不构成税务申报、法律意见或专业税务建议，所有结果均需人工复核。"
                ),
            },
        ]
    )

    high_df = result_df[result_df["综合风险等级"] == "高"].copy()
    review_df = result_df[result_df["是否需要人工复核"] == "是"].copy()
    rules_df = pd.DataFrame(RULE_DESCRIPTIONS)

    if policy is not None:
        policy_summary = pd.DataFrame(
            [
                {"项目": "政策名称", "内容": policy.policy_name or ""},
                {"项目": "适用主体", "内容": "；".join(policy.applicable_entities)},
                {
                    "项目": "适用条件",
                    "内容": "；".join(policy.eligibility_requirements),
                },
                {
                    "项目": "所需材料",
                    "内容": "；".join(policy.required_documents),
                },
                {"项目": "风险点", "内容": "；".join(policy.risk_points)},
                {
                    "项目": "人工确认事项",
                    "内容": "；".join(policy.manual_review_items),
                },
            ]
        )
    else:
        policy_summary = pd.DataFrame(
            [{"项目": "参考研究/政策", "内容": "本次检查未关联税务研究备忘录"}]
        )

    buffer = BytesIO()
    try:
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            overview.to_excel(writer, sheet_name="检查概览", index=False)
            result_df.to_excel(writer, sheet_name="全部费用记录", index=False)
            high_df.to_excel(writer, sheet_name="高风险记录", index=False)
            review_df.to_excel(writer, sheet_name="需人工复核记录", index=False)
            rules_df.to_excel(writer, sheet_name="规则说明", index=False)
            policy_summary.to_excel(writer, sheet_name="参考政策摘要", index=False)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"导出 Excel 失败：{exc}") from exc
    return buffer.getvalue()
