"""Pydantic 数据模型：政策结构化结果与费用风险分析结果。"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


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
    """税收政策结构化整理结果。"""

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
        """转为便于页面展示的字典。"""
        return self.model_dump()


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
    risk_level: Literal["高", "中", "提示", "低"]
    risk_type: str
    risk_reason: str
    suggestion: str
    review_required: bool = True


class ExpenseRiskResult(BaseModel):
    """单条费用记录的综合风险结果。"""

    row_index: int
    rule_risk_level: Literal["高", "中", "提示", "低"] = "低"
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
    overall_risk_level: Literal["高", "中", "提示", "低"] = "低"


RISK_LEVEL_ORDER = {"高": 4, "中": 3, "提示": 2, "低": 1}


def max_risk_level(*levels: str) -> Literal["高", "中", "提示", "低"]:
    """取最高风险等级。"""
    best = "低"
    best_score = 0
    for level in levels:
        score = RISK_LEVEL_ORDER.get(level, 0)
        if score > best_score:
            best_score = score
            best = level  # type: ignore[assignment]
    return best  # type: ignore[return-value]


REQUIRED_EXPENSE_COLUMNS = [
    "日期",
    "项目编号",
    "费用类别",
    "费用摘要",
    "金额",
    "发票号码",
    "支持材料",
]
