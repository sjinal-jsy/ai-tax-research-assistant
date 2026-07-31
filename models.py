"""Pydantic 数据模型：税务研究备忘录、政策结构化与费用风险分析。"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

SourceGrade = Literal["A", "B", "C", "D", "E"]
RiskLevel = Literal["高", "中", "提示", "低"]
RelevanceLevel = Literal["高度相关", "可能适用", "参考", "关联性不明"]


# ---------- 政策结构化（内部环节，供 Tab2 联动） ----------


class PolicySourceReferences(BaseModel):
    """各项结论对应的原文段落编号。"""

    policy_name: List[str] = Field(default_factory=list)
    tax_type: List[str] = Field(default_factory=list)
    issuing_authority: List[str] = Field(default_factory=list)
    publication_date: List[str] = Field(default_factory=list)
    effective_date: List[str] = Field(default_factory=list)
    expiry_date: List[str] = Field(default_factory=list)
    applicable_entities: List[str] = Field(default_factory=list)
    eligibility_requirements: List[str] = Field(default_factory=list)
    eligible_items: List[str] = Field(default_factory=list)
    required_documents: List[str] = Field(default_factory=list)
    calculation_or_treatment: List[str] = Field(default_factory=list)
    reporting_requirements: List[str] = Field(default_factory=list)
    risk_points: List[str] = Field(default_factory=list)
    manual_review_items: List[str] = Field(default_factory=list)


class PolicyStructuredResult(BaseModel):
    """税收政策结构化整理结果（系统内部环节产出）。"""

    policy_name: Optional[str] = None
    tax_type: Optional[str] = None
    issuing_authority: Optional[str] = None
    publication_date: Optional[str] = None
    effective_date: Optional[str] = None
    expiry_date: Optional[str] = None
    applicable_entities: List[str] = Field(default_factory=list)
    eligibility_requirements: List[str] = Field(default_factory=list)
    eligible_items: List[str] = Field(default_factory=list)
    required_documents: List[str] = Field(default_factory=list)
    calculation_or_treatment: Optional[str] = None
    reporting_requirements: List[str] = Field(default_factory=list)
    risk_points: List[str] = Field(default_factory=list)
    manual_review_items: List[str] = Field(default_factory=list)
    source_references: PolicySourceReferences = Field(
        default_factory=PolicySourceReferences
    )

    def to_display_dict(self) -> Dict[str, Any]:
        return self.model_dump()


# ---------- 税务问题研究输入 / 检索 / 备忘录 ----------


class TaxCaseInput(BaseModel):
    """用户输入的税务问题与事实。"""

    basic_facts: str = ""
    tax_type: str = ""
    matter_description: str = ""
    occurrence_time: str = ""
    entity_type: str = ""
    region: str = ""
    existing_documents: str = ""
    question: str = ""


class FactItem(BaseModel):
    """关键事实一行。"""

    item: str
    known_status: str
    need_supplement: bool = True


class FactGapAnalysis(BaseModel):
    """事实提取与信息缺口分析。"""

    matter_summary: str = ""
    insufficient_info_notice: str = ""
    key_facts: List[FactItem] = Field(default_factory=list)
    search_keywords: List[str] = Field(default_factory=list)
    missing_documents_hint: List[str] = Field(default_factory=list)


class SearchHit(BaseModel):
    """单条检索结果。"""

    title: str
    url: str = ""
    snippet: str = ""
    source_name: str = ""
    source_grade: SourceGrade = "E"
    source_category: str = "普通网络文章"
    published_date: Optional[str] = None
    document_number: Optional[str] = None
    issuing_authority: Optional[str] = None
    is_demo: bool = False
    query_used: str = ""


class PolicyMemoItem(BaseModel):
    """备忘录中的适用政策条目（必须绑定检索来源）。"""

    policy_name: str
    issuing_authority: Optional[str] = None
    document_number: Optional[str] = None
    publication_date: Optional[str] = None
    effective_status: str = "需人工核实"
    clause_summary: str = ""
    relevance: RelevanceLevel = "关联性不明"
    source_url: str = ""
    source_grade: SourceGrade = "E"
    source_category: str = ""
    retrieval_date: str = ""
    is_demo: bool = False


class CaseMemoItem(BaseModel):
    """备忘录中的官方口径 / 公开案例条目。"""

    case_source: str
    region: Optional[str] = None
    time_period: Optional[str] = None
    fact_background: str = ""
    outcome: str = ""
    similarity: str = ""
    difference: str = ""
    binding_force: str = "不具有直接约束力，仅供参考"
    source_url: str = ""
    source_grade: SourceGrade = "E"
    source_category: str = ""
    retrieval_date: str = ""
    is_demo: bool = False


class RiskMemoItem(BaseModel):
    """风险分析一行。"""

    risk_point: str
    risk_level: RiskLevel = "中"
    judgment_basis: str = ""
    suggestion: str = ""


class TaxResearchMemo(BaseModel):
    """固定格式税务研究备忘录。"""

    matter_summary: str = ""
    key_facts: List[FactItem] = Field(default_factory=list)
    insufficient_info_notice: str = ""
    applicable_policies: List[PolicyMemoItem] = Field(default_factory=list)
    official_views_and_cases: List[CaseMemoItem] = Field(default_factory=list)
    risk_analysis: List[RiskMemoItem] = Field(default_factory=list)
    preliminary_conclusion: str = (
        "现有信息不足以形成最终税务判断，建议结合补充材料与主管税务机关口径人工复核。"
    )
    documents_to_supplement: List[str] = Field(default_factory=list)
    next_steps: List[str] = Field(default_factory=list)
    search_keywords: List[str] = Field(default_factory=list)
    retrieval_date: str = ""
    used_demo_corpus: bool = False
    search_note: str = ""
    # 内部结构化汇总，供 Tab2 联动
    structured_policy_summary: Optional[PolicyStructuredResult] = None


# ---------- 费用风险检查 ----------


class ExpenseAIReviewResult(BaseModel):
    """单条费用摘要的 AI 分析结果。"""

    description_clarity: Literal["clear", "unclear"] = "unclear"
    rd_relevance: Literal["high", "medium", "low", "uncertain"] = "uncertain"
    risk_description: str = "现有资料不足以作出判断，建议结合原始凭证人工复核。"
    review_required: bool = True
    suggested_documents: List[str] = Field(default_factory=list)
    policy_reference: List[str] = Field(default_factory=list)


class RuleHit(BaseModel):
    """单条规则命中结果。"""

    rule_id: int
    risk_level: RiskLevel
    risk_type: str
    risk_reason: str
    suggestion: str
    review_required: bool = True


class ExpenseRiskResult(BaseModel):
    """单条费用记录的综合风险结果。"""

    row_index: int
    rule_risk_level: RiskLevel = "低"
    risk_types: List[str] = Field(default_factory=list)
    risk_reasons: List[str] = Field(default_factory=list)
    suggestions: List[str] = Field(default_factory=list)
    review_required: bool = False
    hit_rule_ids: List[int] = Field(default_factory=list)
    ai_risk_description: Optional[str] = None
    ai_rd_relevance: Optional[str] = None
    ai_suggested_documents: List[str] = Field(default_factory=list)
    policy_risk_hints: List[str] = Field(default_factory=list)
    policy_references: List[str] = Field(default_factory=list)
    policy_required_documents: List[str] = Field(default_factory=list)
    overall_risk_level: RiskLevel = "低"


RISK_LEVEL_ORDER = {"高": 4, "中": 3, "提示": 2, "低": 1}
SOURCE_GRADE_ORDER = {"A": 1, "B": 2, "C": 3, "D": 4, "E": 5}


def max_risk_level(*levels: str) -> RiskLevel:
    """取最高风险等级。"""
    best: RiskLevel = "低"
    best_score = 0
    for level in levels:
        score = RISK_LEVEL_ORDER.get(level, 0)
        if score > best_score:
            best_score = score
            best = level  # type: ignore[assignment]
    return best


REQUIRED_EXPENSE_COLUMNS = [
    "日期",
    "项目编号",
    "费用类别",
    "费用摘要",
    "金额",
    "发票号码",
    "支持材料",
]
