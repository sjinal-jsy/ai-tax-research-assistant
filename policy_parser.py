"""税收政策文本拆分与 AI 结构化整理。"""

from __future__ import annotations

import json
import re
from typing import Dict, List, Optional, Tuple

from openai import OpenAI
from pydantic import ValidationError

from models import PolicyStructuredResult
from ai_budget import guard_before_call, handle_ai_exception, register_ai_call


def split_policy_paragraphs(text: str) -> List[Tuple[str, str]]:
    """
    按空行或换行拆分政策文本为带编号段落。

    Returns:
        [(段落编号, 段落内容), ...]，例如 [("P1", "..."), ("P2", "...")]
    """
    if not text or not text.strip():
        return []

    # 先按空行拆分，若结果过少则按单行拆分
    blocks = re.split(r"\n\s*\n", text.strip())
    paragraphs: List[str] = []
    for block in blocks:
        cleaned = block.strip()
        if not cleaned:
            continue
        # 块内若有多行且较短，再按行拆分以保留编号粒度
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        if len(lines) > 1 and all(len(ln) < 120 for ln in lines):
            paragraphs.extend(lines)
        else:
            paragraphs.append(cleaned)

    # 若几乎没有段落，退化为按行拆分
    if len(paragraphs) <= 1:
        paragraphs = [ln.strip() for ln in text.splitlines() if ln.strip()]

    result: List[Tuple[str, str]] = []
    for i, para in enumerate(paragraphs, start=1):
        # 跳过演示声明行（保留在原文展示，但不强制编号进 AI 上下文也可）
        result.append((f"P{i}", para))
    return result


def format_numbered_policy(paragraphs: List[Tuple[str, str]]) -> str:
    """将编号段落格式化为发给 AI 的文本。"""
    return "\n\n".join(f"[{pid}] {content}" for pid, content in paragraphs)


POLICY_SYSTEM_PROMPT = """你是一名税收政策文本信息整理助手。
你只能根据用户提供的带编号政策原文整理信息，不得补充任何外部政策知识，不得猜测未提及的内容。

硬性要求：
1. 原文未提及的字段输出 null 或空列表；
2. 不允许猜测日期、适用主体、扣除比例或申报要求；
3. 不允许生成原文中没有的政策结论；
4. 每项重要结论必须在 source_references 中标注原文段落编号（如 P1、P2）；
5. 不得输出确定性税务合规判断；
6. 只返回合法 JSON，不要 markdown 代码块。

输出 JSON 字段：
{
  "policy_name": string|null,
  "tax_type": string|null,
  "issuing_authority": string|null,
  "publication_date": string|null,
  "effective_date": string|null,
  "expiry_date": string|null,
  "applicable_entities": string[],
  "eligibility_requirements": string[],
  "eligible_items": string[],
  "required_documents": string[],
  "calculation_or_treatment": string|null,
  "reporting_requirements": string[],
  "risk_points": string[],
  "manual_review_items": string[],
  "source_references": {
    "policy_name": ["P1"],
    "tax_type": [],
    "issuing_authority": [],
    "publication_date": [],
    "effective_date": [],
    "expiry_date": [],
    "applicable_entities": [],
    "eligibility_requirements": [],
    "eligible_items": [],
    "required_documents": [],
    "calculation_or_treatment": [],
    "reporting_requirements": [],
    "risk_points": [],
    "manual_review_items": []
  }
}
"""


def _extract_json_object(text: str) -> Dict:
    """从 AI 返回文本中提取 JSON 对象。"""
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


def parse_policy_with_ai(
    numbered_text: str,
    *,
    api_key: str,
    base_url: Optional[str] = None,
    model: str = "gpt-4o-mini",
    timeout: float = 60.0,
) -> PolicyStructuredResult:
    """
    调用 OpenAI 兼容 API，将带编号政策原文整理为结构化结果。

    Raises:
        ValueError / RuntimeError: API 未配置、超时、非 JSON、字段不完整等。
    """
    if not api_key:
        raise ValueError("未配置 API Key，请在 .env 中设置 OPENAI_API_KEY")

    client_kwargs = {"api_key": api_key, "timeout": timeout}
    if base_url:
        client_kwargs["base_url"] = base_url

    client = OpenAI(**client_kwargs)

    user_prompt = (
        "请仅根据以下带编号政策原文进行结构化整理，不要补充外部知识。\n\n"
        f"{numbered_text}"
    )

    try:
        guard_before_call()
        response = client.chat.completions.create(
            model=model,
            temperature=0,
            messages=[
                {"role": "system", "content": POLICY_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
        )
        register_ai_call()
    except Exception as exc:  # noqa: BLE001
        handle_ai_exception(exc)
        raise RuntimeError(f"AI API 调用失败：{exc}") from exc

    content = response.choices[0].message.content or ""
    try:
        data = _extract_json_object(content)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"AI 返回非 JSON 或解析失败：{exc}") from exc

    try:
        return PolicyStructuredResult.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"AI 返回字段不完整或格式不正确：{exc}") from exc


def load_sample_policy(path: str = "sample_policy.txt") -> str:
    """读取内置演示政策文本。"""
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def structure_from_search_snippets(
    snippets: List[Tuple[str, str]],
    *,
    api_key: str,
    base_url: Optional[str] = None,
    model: str = "gpt-4o-mini",
) -> PolicyStructuredResult:
    """
    基于检索片段做轻量政策结构化（内部环节）。

    snippets: [(来源标签, 文本), ...]
    仅允许使用提供的片段，不得补充外部知识。
    """
    if not snippets:
        return PolicyStructuredResult()

    numbered_parts = []
    for i, (label, text) in enumerate(snippets, start=1):
        numbered_parts.append(f"[P{i}] 来源：{label}\n{text}")
    numbered = "\n\n".join(numbered_parts)
    return parse_policy_with_ai(
        numbered,
        api_key=api_key,
        base_url=base_url,
        model=model,
    )
