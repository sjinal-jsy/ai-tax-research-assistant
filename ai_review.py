"""OpenAI 兼容 API：费用摘要分析与报告总结。"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional

from openai import OpenAI
from pydantic import ValidationError

from models import ExpenseAIReviewResult, PolicyStructuredResult, TaxResearchMemo
from ai_budget import guard_before_call, handle_ai_exception, register_ai_call

# 简单进程内缓存，避免相同摘要重复调用
_AI_CACHE: Dict[str, ExpenseAIReviewResult] = {}

EXPENSE_SYSTEM_PROMPT = """你是一名研发费用资料完整性与风险提示助手。
你只能提供风险提示，不得作出确定性税务结论。

禁止输出：
- “该费用一定可以扣除”
- “该费用一定不能扣除”
- 任何确定性合规/不合规判断

应优先使用以下措辞：
- “可能存在风险”
- “关联性不明确”
- “建议结合原始凭证人工复核”
- “现有资料不足以作出判断”

若未提供政策文本，不得虚构政策条款编号。
所有结果默认需要人工复核。
只返回合法 JSON，不要 markdown。

输出格式：
{
  "description_clarity": "clear" | "unclear",
  "rd_relevance": "high" | "medium" | "low" | "uncertain",
  "risk_description": "风险说明",
  "review_required": true,
  "suggested_documents": ["建议补充的材料"],
  "policy_reference": ["P5", "P8"]
}
"""

SUMMARY_SYSTEM_PROMPT = """你是一名风险检查结果汇总助手。
只总结已经识别的风险，不得生成确定性税务结论。
提出资料补充、流程优化和人工核验建议。
使用谨慎措辞，例如“可能存在风险”“建议人工复核”。
只返回纯文本总结，不要 markdown 标题堆砌。
"""


def _extract_json_object(text: str) -> Dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", text)
        if not match:
            raise ValueError("AI 返回内容中未找到有效 JSON")
        return json.loads(match.group(0))


def _cache_key(
    summary: str,
    category: str,
    support: str,
    policy_fingerprint: str,
) -> str:
    raw = f"{summary}||{category}||{support}||{policy_fingerprint}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def policy_context_for_ai(policy: Optional[PolicyStructuredResult]) -> str:
    """将政策整理结果压缩为 AI 参考上下文。"""
    if policy is None:
        return "未提供参考政策。不得虚构政策条款编号。"

    parts = [
        f"政策名称：{policy.policy_name or '未提取'}",
        f"适用主体：{'; '.join(policy.applicable_entities) or '未提取'}",
        f"适用条件：{'; '.join(policy.eligibility_requirements) or '未提取'}",
        f"可能适用事项：{'; '.join(policy.eligible_items) or '未提取'}",
        f"所需材料：{'; '.join(policy.required_documents) or '未提取'}",
        f"风险点：{'; '.join(policy.risk_points) or '未提取'}",
        f"人工确认事项：{'; '.join(policy.manual_review_items) or '未提取'}",
        f"来源引用：{json.dumps(policy.source_references.model_dump(), ensure_ascii=False)}",
    ]
    return "\n".join(parts)


def research_context_for_ai(memo: Optional[TaxResearchMemo]) -> str:
    """将税务研究备忘录压缩为费用 AI 审核参考上下文。"""
    if memo is None:
        return "未提供参考研究备忘录。不得虚构政策条款。"
    if memo.structured_policy_summary is not None:
        base = policy_context_for_ai(memo.structured_policy_summary)
    else:
        base = f"研究事项：{memo.matter_summary}"
    extra = [
        base,
        f"待补充资料：{'；'.join(memo.documents_to_supplement) or '未提取'}",
        f"风险点：{'；'.join(r.risk_point for r in memo.risk_analysis) or '未提取'}",
        f"初步结论（仅供风险提示）：{memo.preliminary_conclusion}",
        "不得输出确定性税务结论；所有结果需人工复核。",
    ]
    return "\n".join(extra)


def _make_client(
    api_key: str,
    base_url: Optional[str],
    timeout: float,
) -> OpenAI:
    kwargs: Dict[str, Any] = {"api_key": api_key, "timeout": timeout}
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


def analyze_expense_with_ai(
    *,
    summary: str,
    category: str,
    support: str,
    policy: Optional[PolicyStructuredResult],
    api_key: str,
    base_url: Optional[str] = None,
    model: str = "gpt-4o-mini",
    timeout: float = 45.0,
    research_memo: Optional[TaxResearchMemo] = None,
) -> ExpenseAIReviewResult:
    """分析单条费用摘要。失败时抛出异常，由调用方决定是否降级。"""
    if not api_key:
        raise ValueError("未配置 API Key")

    if research_memo is not None:
        context = research_context_for_ai(research_memo)
        fingerprint = hashlib.md5(
            research_memo.model_dump_json().encode("utf-8")
        ).hexdigest()
    else:
        context = policy_context_for_ai(policy)
        fingerprint = (
            hashlib.md5(policy.model_dump_json().encode("utf-8")).hexdigest()
            if policy
            else "none"
        )
    key = _cache_key(summary, category, support, fingerprint)
    if key in _AI_CACHE:
        return _AI_CACHE[key]

    client = _make_client(api_key, base_url, timeout)
    user_prompt = (
        f"费用类别：{category}\n"
        f"费用摘要：{summary}\n"
        f"支持材料：{support}\n\n"
        f"参考研究/政策上下文：\n{context}\n\n"
        "请输出风险提示 JSON。review_required 必须为 true。"
    )

    guard_before_call()
    try:
        response = client.chat.completions.create(
            model=model,
            temperature=0,
            messages=[
                {"role": "system", "content": EXPENSE_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
        )
        register_ai_call()
    except Exception as exc:  # noqa: BLE001
        handle_ai_exception(exc)
        raise

    content = response.choices[0].message.content or ""
    data = _extract_json_object(content)
    data["review_required"] = True  # 强制人工复核
    if policy is None and research_memo is None:
        data["policy_reference"] = []

    try:
        result = ExpenseAIReviewResult.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"AI 返回字段不完整：{exc}") from exc

    _AI_CACHE[key] = result
    return result


def batch_analyze_expenses(
    rows: List[Dict[str, str]],
    *,
    policy: Optional[PolicyStructuredResult],
    api_key: str,
    base_url: Optional[str] = None,
    model: str = "gpt-4o-mini",
    max_items: int = 50,
    research_memo: Optional[TaxResearchMemo] = None,
) -> Dict[int, ExpenseAIReviewResult]:
    """
    批量分析费用摘要。

    Returns:
        {row_index: ExpenseAIReviewResult}；失败的行不会出现在结果中。
    """
    results: Dict[int, ExpenseAIReviewResult] = {}
    for item in rows[:max_items]:
        idx = int(item["row_index"])
        try:
            results[idx] = analyze_expense_with_ai(
                summary=item.get("费用摘要", ""),
                category=item.get("费用类别", ""),
                support=item.get("支持材料", ""),
                policy=policy,
                api_key=api_key,
                base_url=base_url,
                model=model,
                research_memo=research_memo,
            )
        except Exception:  # noqa: BLE001
            continue
    return results


def generate_overall_suggestions(
    risk_summary: str,
    *,
    api_key: str,
    base_url: Optional[str] = None,
    model: str = "gpt-4o-mini",
    timeout: float = 45.0,
) -> str:
    """基于已识别风险生成总体整改建议。失败时返回默认文案。"""
    default = (
        "建议优先处理高风险记录，补充项目归属、金额凭证与支持材料，"
        "并对摘要不充分、材料缺失及关联性存疑事项组织人工复核。"
        "本建议仅基于本次规则检查结果，不构成税务合规结论。"
    )
    if not api_key:
        return default
    try:
        guard_before_call()
        client = _make_client(api_key, base_url, timeout)
        response = client.chat.completions.create(
            model=model,
            temperature=0.2,
            messages=[
                {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": f"以下是已识别风险摘要，请给出总体整改建议：\n{risk_summary}",
                },
            ],
        )
        register_ai_call()
        text = (response.choices[0].message.content or "").strip()
        return text or default
    except Exception as exc:  # noqa: BLE001
        handle_ai_exception(exc)
        return default


def get_env_ai_config() -> Dict[str, Optional[str]]:
    """从环境变量读取 AI 配置（兼容 OPENAI_* 与 DASHSCOPE_API_KEY）。"""
    import os

    from dotenv import load_dotenv

    load_dotenv()
    api_key = (
        os.getenv("OPENAI_API_KEY")
        or os.getenv("DASHSCOPE_API_KEY")
        or ""
    )
    return {
        "api_key": api_key,
        "base_url": os.getenv("OPENAI_BASE_URL")
        or "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": os.getenv("OPENAI_MODEL") or "qwen3.7-plus",
    }
