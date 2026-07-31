"""税务问题研究编排：事实缺口 → 检索 → 内部结构化 → 固定格式备忘录。"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openai import OpenAI
from pydantic import ValidationError

from models import (
    CaseMemoItem,
    FactGapAnalysis,
    FactItem,
    PolicyMemoItem,
    PolicyStructuredResult,
    RiskMemoItem,
    SearchHit,
    TaxCaseInput,
    TaxResearchMemo,
)
from policy_parser import structure_from_search_snippets
from web_search import search_policies_and_cases
from ai_budget import guard_before_call, handle_ai_exception, register_ai_call

SAMPLE_CASE_PATH = Path(__file__).resolve().parent / "sample_case.json"

FACT_SYSTEM = """你是税务问题研究助手，负责从用户描述中提取关键事实、识别信息缺口，并生成检索关键词。
不得编造用户未提供的事实，不得给出确定性税务结论。
只返回合法 JSON。

输出：
{
  "matter_summary": "一句话事项摘要",
  "insufficient_info_notice": "若信息不足，用中文提示建议补充哪些材料；若较完整也可提示仍需人工核实",
  "key_facts": [
    {"item": "事实事项名", "known_status": "已知情况", "need_supplement": true}
  ],
  "search_keywords": ["检索关键词1", "关键词2"],
  "missing_documents_hint": ["建议补充的资料"]
}
"""

MEMO_SYSTEM = """你是税务研究备忘录撰写助手。
你只能基于「用户事实」和「已提供的检索结果」生成内容。
严禁：
1. 编造检索结果中不存在的政策名称、文号、链接或案例；
2. 输出“可以享受加计扣除”“一定不能扣除”等确定性结论；
3. 把 D/E 级来源写成法律依据。

应使用谨慎措辞：可能存在风险、关联性不明确、建议结合原始凭证人工复核、现有资料不足以作出判断。
若可靠来源不足，明确写：未找到足够可靠的公开依据，建议人工进一步核实。

只返回合法 JSON：
{
  "matter_summary": "...",
  "applicable_policies": [
    {
      "policy_name": "必须来自检索结果标题或可核对字段",
      "issuing_authority": "仅可用检索结果中的机关，否则 null",
      "document_number": "仅可用检索结果中的文号，否则 null",
      "publication_date": "仅可用检索结果日期，否则 null",
      "effective_status": "需人工核实",
      "clause_summary": "仅概括检索摘要中出现的内容",
      "relevance": "高度相关|可能适用|参考|关联性不明",
      "source_url": "必须等于某条检索结果 url",
      "source_grade": "A|B|C|D|E",
      "source_category": "...",
      "is_demo": false
    }
  ],
  "official_views_and_cases": [
    {
      "case_source": "...",
      "region": null,
      "time_period": null,
      "fact_background": "仅基于检索摘要",
      "outcome": "仅基于检索摘要",
      "similarity": "...",
      "difference": "...",
      "binding_force": "不具有直接约束力，仅供参考",
      "source_url": "必须等于某条检索结果 url",
      "source_grade": "A|B|C|D|E",
      "source_category": "...",
      "is_demo": false
    }
  ],
  "risk_analysis": [
    {"risk_point": "...", "risk_level": "高|中|提示|低", "judgment_basis": "...", "suggestion": "..."}
  ],
  "preliminary_conclusion": "禁止确定性享受结论",
  "documents_to_supplement": ["..."],
  "next_steps": ["..."]
}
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


def _client(api_key: str, base_url: Optional[str], timeout: float = 60.0) -> OpenAI:
    kwargs: Dict[str, Any] = {"api_key": api_key, "timeout": timeout}
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


def load_sample_case() -> TaxCaseInput:
    with open(SAMPLE_CASE_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return TaxCaseInput.model_validate(data)


def case_to_prompt(case: TaxCaseInput) -> str:
    return (
        f"基本事实：{case.basic_facts}\n"
        f"涉及税种：{case.tax_type}\n"
        f"交易或事项描述：{case.matter_description}\n"
        f"发生时间：{case.occurrence_time}\n"
        f"企业类型：{case.entity_type}\n"
        f"所在地区：{case.region}\n"
        f"已取得的资料：{case.existing_documents}\n"
        f"希望解决的问题：{case.question}\n"
    )


def analyze_fact_gaps(
    case: TaxCaseInput,
    *,
    api_key: str,
    base_url: Optional[str] = None,
    model: str = "gpt-4o-mini",
) -> FactGapAnalysis:
    """提取关键事实与信息缺口；无 API 时使用规则兜底。"""
    if not api_key:
        return _rule_based_fact_gaps(case)

    client = _client(api_key, base_url)
    try:
        guard_before_call()
        resp = client.chat.completions.create(
            model=model,
            temperature=0,
            messages=[
                {"role": "system", "content": FACT_SYSTEM},
                {"role": "user", "content": case_to_prompt(case)},
            ],
            response_format={"type": "json_object"},
        )
        register_ai_call()
        data = _extract_json_object(resp.choices[0].message.content or "")
        return FactGapAnalysis.model_validate(data)
    except Exception as exc:  # noqa: BLE001
        handle_ai_exception(exc)
        return _rule_based_fact_gaps(case)


def _rule_based_fact_gaps(case: TaxCaseInput) -> FactGapAnalysis:
    docs = case.existing_documents or ""
    facts = [
        FactItem(
            item="涉及税种",
            known_status=case.tax_type or "未提供",
            need_supplement=not bool(case.tax_type.strip()),
        ),
        FactItem(
            item="事项描述",
            known_status=case.matter_description[:80] or "未提供",
            need_supplement=len(case.matter_description.strip()) < 10,
        ),
        FactItem(
            item="发生时间",
            known_status=case.occurrence_time or "未提供",
            need_supplement=not bool(case.occurrence_time.strip()),
        ),
        FactItem(
            item="所在地区",
            known_status=case.region or "未提供",
            need_supplement=not bool(case.region.strip()),
        ),
        FactItem(
            item="人员工时记录",
            known_status="尚未明确提供" if "工时" not in docs else "已提及相关资料",
            need_supplement="工时" not in docs,
        ),
        FactItem(
            item="工资分配方法",
            known_status="尚不明确" if "分配" not in docs else "已提及分配相关资料",
            need_supplement="分配" not in docs,
        ),
        FactItem(
            item="研发项目立项",
            known_status="已提及立项" if "立项" in docs else "尚未提供",
            need_supplement="立项" not in docs,
        ),
    ]
    missing = [f.item for f in facts if f.need_supplement]
    notice = (
        "当前信息不足，建议补充："
        + "、".join(missing[:6])
        + "。补充前仅能做风险初筛，不能形成最终税务判断。"
        if missing
        else "关键信息已部分提供，但仍需人工核实政策适用年度与地方执行口径。"
    )
    keywords = [
        case.tax_type or "企业所得税",
        "研发费用加计扣除",
        "共用人员",
        "工时分配",
        case.region or "",
        "留存备查",
    ]
    keywords = [k for k in keywords if k]
    return FactGapAnalysis(
        matter_summary=(
            case.question[:60]
            or "企业拟判断相关费用是否可能纳入研发费用加计扣除归集范围。"
        ),
        insufficient_info_notice=notice,
        key_facts=facts,
        search_keywords=keywords,
        missing_documents_hint=missing
        or ["岗位职责说明", "费用分配计算表", "阶段性研发材料"],
    )


def _allowed_urls(hits: List[SearchHit]) -> Dict[str, SearchHit]:
    return {h.url: h for h in hits if h.url}


def _filter_policies_to_hits(
    items: List[dict],
    hits: List[SearchHit],
    retrieval_date: str,
) -> List[PolicyMemoItem]:
    by_url = _allowed_urls(hits)
    by_title = {h.title.strip(): h for h in hits}
    out: List[PolicyMemoItem] = []
    for raw in items:
        url = (raw.get("source_url") or "").strip()
        hit = by_url.get(url)
        if hit is None:
            title = (raw.get("policy_name") or "").strip()
            hit = by_title.get(title)
        if hit is None:
            continue
        # 强制绑定检索字段，防止模型编造文号/链接
        out.append(
            PolicyMemoItem(
                policy_name=hit.title,
                issuing_authority=hit.issuing_authority or raw.get("issuing_authority"),
                document_number=hit.document_number or raw.get("document_number"),
                publication_date=hit.published_date or raw.get("publication_date"),
                effective_status=raw.get("effective_status") or "需人工核实",
                clause_summary=(raw.get("clause_summary") or hit.snippet)[:500],
                relevance=raw.get("relevance") or "关联性不明",  # type: ignore[arg-type]
                source_url=hit.url,
                source_grade=hit.source_grade,
                source_category=hit.source_category,
                retrieval_date=retrieval_date,
                is_demo=hit.is_demo,
            )
        )
    # 若 AI 未产出有效绑定，用 A/B 级检索结果自动生成条目
    if not out:
        for hit in hits:
            if hit.source_grade not in {"A", "B"}:
                continue
            out.append(
                PolicyMemoItem(
                    policy_name=hit.title,
                    issuing_authority=hit.issuing_authority,
                    document_number=hit.document_number,
                    publication_date=hit.published_date,
                    effective_status="需人工核实",
                    clause_summary=hit.snippet[:500],
                    relevance="可能适用",
                    source_url=hit.url,
                    source_grade=hit.source_grade,
                    source_category=hit.source_category,
                    retrieval_date=retrieval_date,
                    is_demo=hit.is_demo,
                )
            )
    out.sort(key=lambda x: {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4}.get(x.source_grade, 9))
    return out


def _filter_cases_to_hits(
    items: List[dict],
    hits: List[SearchHit],
    retrieval_date: str,
) -> List[CaseMemoItem]:
    by_url = _allowed_urls(hits)
    out: List[CaseMemoItem] = []
    for raw in items:
        url = (raw.get("source_url") or "").strip()
        hit = by_url.get(url)
        if hit is None:
            continue
        # 政策类 A 级文件一般放政策节；案例节优先 B/C/D
        out.append(
            CaseMemoItem(
                case_source=raw.get("case_source") or hit.source_name or hit.title,
                region=raw.get("region"),
                time_period=raw.get("time_period") or hit.published_date,
                fact_background=raw.get("fact_background") or hit.snippet[:300],
                outcome=raw.get("outcome") or "检索摘要未明确处理结果，需人工核实",
                similarity=raw.get("similarity") or "可能存在事实相似点，需人工比对",
                difference=raw.get("difference") or "地区、年度与证据条件可能不同",
                binding_force=raw.get("binding_force")
                or "不具有直接约束力，仅供参考",
                source_url=hit.url,
                source_grade=hit.source_grade,
                source_category=hit.source_category,
                retrieval_date=retrieval_date,
                is_demo=hit.is_demo,
            )
        )
    if not out:
        for hit in hits:
            if hit.source_grade in {"B", "C"} or "答复" in hit.title or "案例" in hit.title:
                out.append(
                    CaseMemoItem(
                        case_source=hit.source_name or hit.title,
                        region=None,
                        time_period=hit.published_date,
                        fact_background=hit.snippet[:300],
                        outcome="检索摘要未明确处理结果，需人工核实",
                        similarity="与当前事项可能相关，需人工比对",
                        difference="个案事实、地区与证据条件可能不同",
                        binding_force="不具有直接约束力，仅供参考",
                        source_url=hit.url,
                        source_grade=hit.source_grade,
                        source_category=hit.source_category,
                        retrieval_date=retrieval_date,
                        is_demo=hit.is_demo,
                    )
                )
    out.sort(key=lambda x: {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4}.get(x.source_grade, 9))
    return out


def _build_memo_with_ai(
    case: TaxCaseInput,
    gaps: FactGapAnalysis,
    hits: List[SearchHit],
    *,
    api_key: str,
    base_url: Optional[str],
    model: str,
    retrieval_date: str,
) -> Dict[str, Any]:
    hit_payload = [
        {
            "title": h.title,
            "url": h.url,
            "snippet": (h.snippet or "")[:280],
            "source_grade": h.source_grade,
            "source_category": h.source_category,
            "published_date": h.published_date,
            "document_number": h.document_number,
            "issuing_authority": h.issuing_authority,
            "is_demo": h.is_demo,
        }
        for h in hits[:8]
    ]
    user_prompt = (
        f"{case_to_prompt(case)}\n"
        f"事项摘要草稿：{gaps.matter_summary}\n"
        f"信息不足提示：{gaps.insufficient_info_notice}\n"
        f"关键事实：{json.dumps([f.model_dump() for f in gaps.key_facts], ensure_ascii=False)}\n"
        f"检索结果（只能引用这些）：{json.dumps(hit_payload, ensure_ascii=False)}\n"
        f"检索日期：{retrieval_date}\n"
    )
    client = _client(api_key, base_url, timeout=90.0)
    guard_before_call()
    try:
        resp = client.chat.completions.create(
            model=model,
            temperature=0,
            messages=[
                {"role": "system", "content": MEMO_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            response_format={"type": "json_object"},
        )
        register_ai_call()
    except Exception as exc:  # noqa: BLE001
        handle_ai_exception(exc)
        raise
    return _extract_json_object(resp.choices[0].message.content or "")


def _fallback_memo_body(
    case: TaxCaseInput,
    gaps: FactGapAnalysis,
    hits: List[SearchHit],
    retrieval_date: str,
) -> Dict[str, Any]:
    policies = _filter_policies_to_hits([], hits, retrieval_date)
    cases = _filter_cases_to_hits([], hits, retrieval_date)
    risks = [
        RiskMemoItem(
            risk_point=item,
            risk_level="高" if "工时" in item or "分配" in item else "中",
            judgment_basis="用户提供事实显示相关资料不完整，关联性与归集合理性有待核实",
            suggestion=f"建议补充并核对：{item}",
        ).model_dump()
        for item in (gaps.missing_documents_hint or ["支持材料完整性"])[:5]
    ]
    ab_count = sum(1 for h in hits if h.source_grade in {"A", "B"})
    if ab_count == 0:
        conclusion = (
            "未找到足够可靠的公开依据（A/B级来源不足），"
            "现有信息不足以形成最终税务判断，建议人工进一步核实官方文件与地方口径。"
        )
    else:
        conclusion = (
            "根据当前检索到的公开资料及已提供事实，相关费用存在纳入研发费用归集范围讨论的可能性，"
            "但是否符合条件取决于人员实际参与研发活动情况、工时分配依据及支持材料完整性。"
            "现有信息不足以形成最终税务判断。"
        )
    return {
        "matter_summary": gaps.matter_summary,
        "applicable_policies": [p.model_dump() for p in policies],
        "official_views_and_cases": [c.model_dump() for c in cases],
        "risk_analysis": risks,
        "preliminary_conclusion": conclusion,
        "documents_to_supplement": gaps.missing_documents_hint,
        "next_steps": [
            "补充事实与材料",
            "核对政策适用年度",
            "验证地方执行口径",
            "建立费用归集底稿",
            "必要时向主管税务机关或专业顾问确认",
        ],
    }


def _heuristic_structured_from_hits(
    hits: List[SearchHit],
    gaps: FactGapAnalysis,
) -> PolicyStructuredResult:
    """从检索结果启发式生成 Tab2 联动摘要，避免额外 AI 调用。"""
    top = [h for h in hits if h.source_grade in {"A", "B"}][:5] or hits[:5]
    return PolicyStructuredResult(
        policy_name=top[0].title if top else (gaps.matter_summary[:80] or None),
        issuing_authority=top[0].issuing_authority if top else None,
        publication_date=top[0].published_date if top else None,
        required_documents=list(gaps.missing_documents_hint),
        risk_points=[f"需核对：{h.title[:40]}" for h in top[:3]],
        eligibility_requirements=[h.snippet[:120] for h in top[:3] if h.snippet],
        manual_review_items=[
            "核对政策适用年度与地方执行口径",
            "补充工时/分配等关键支持材料",
        ],
    )


def run_tax_research(
    case: TaxCaseInput,
    *,
    api_key: str,
    base_url: Optional[str] = None,
    model: str = "gpt-4o-mini",
    force_demo_search: bool = False,
    fast_mode: bool = True,
    progress_callback=None,
) -> Tuple[FactGapAnalysis, TaxResearchMemo, List[SearchHit]]:
    """
    执行完整研究流程。

    fast_mode=True（默认）：
    - 事实缺口用规则提取（几乎瞬间）
    - 跳过单独的政策结构化 AI 调用
    - 仅 1 次 AI 生成备忘录（另加国内检索耗时）
    """

    def _progress(msg: str) -> None:
        if progress_callback:
            progress_callback(msg)

    import time

    t0 = time.perf_counter()

    _progress("① 提取关键事实与信息缺口…")
    if fast_mode or not api_key:
        gaps = _rule_based_fact_gaps(case)
    else:
        gaps = analyze_fact_gaps(case, api_key=api_key, base_url=base_url, model=model)
    _progress(f"① 完成（{time.perf_counter() - t0:.1f}s）")

    t1 = time.perf_counter()
    _progress("② 国内检索相关政策与公开案例…")
    hits, search_note, used_demo = search_policies_and_cases(
        gaps.search_keywords,
        region=case.region,
        tax_type=case.tax_type,
        force_demo=force_demo_search,
    )
    retrieval_date = date.today().isoformat()
    _progress(
        f"② 完成（+{time.perf_counter() - t1:.1f}s，命中 {len(hits)} 条"
        f"{'，演示语料' if used_demo else ''}）"
    )

    structured: Optional[PolicyStructuredResult] = None
    if hits:
        if fast_mode:
            structured = _heuristic_structured_from_hits(hits, gaps)
        elif api_key:
            t2 = time.perf_counter()
            _progress("③ 对检索片段做内部结构化（较慢，可开快速模式跳过）…")
            try:
                top = [h for h in hits if h.source_grade in {"A", "B"}][:5] or hits[:5]
                snippets = [
                    (f"{h.source_grade}|{h.title}", f"{h.snippet}\n链接:{h.url}")
                    for h in top
                ]
                structured = structure_from_search_snippets(
                    snippets, api_key=api_key, base_url=base_url, model=model
                )
            except Exception:  # noqa: BLE001
                structured = _heuristic_structured_from_hits(hits, gaps)
            _progress(f"③ 完成（+{time.perf_counter() - t2:.1f}s）")
        else:
            structured = _heuristic_structured_from_hits(hits, gaps)

    t3 = time.perf_counter()
    _progress("④ 生成研究备忘录（主要耗时：大模型一次调用）…")
    body: Dict[str, Any]
    if api_key:
        try:
            body = _build_memo_with_ai(
                case,
                gaps,
                hits,
                api_key=api_key,
                base_url=base_url,
                model=model,
                retrieval_date=retrieval_date,
            )
        except Exception:  # noqa: BLE001
            body = _fallback_memo_body(case, gaps, hits, retrieval_date)
    else:
        body = _fallback_memo_body(case, gaps, hits, retrieval_date)
    _progress(f"④ 完成（+{time.perf_counter() - t3:.1f}s）；总耗时 {time.perf_counter() - t0:.1f}s")

    policies = _filter_policies_to_hits(
        body.get("applicable_policies") or [], hits, retrieval_date
    )
    cases = _filter_cases_to_hits(
        body.get("official_views_and_cases") or [], hits, retrieval_date
    )

    risk_items: List[RiskMemoItem] = []
    for raw in body.get("risk_analysis") or []:
        try:
            risk_items.append(RiskMemoItem.model_validate(raw))
        except ValidationError:
            continue
    if not risk_items:
        risk_items = [
            RiskMemoItem(
                risk_point="资料完整性不足",
                risk_level="高",
                judgment_basis=gaps.insufficient_info_notice,
                suggestion="先补齐关键事实与支持材料后再评估政策适用性",
            )
        ]

    docs = list(body.get("documents_to_supplement") or gaps.missing_documents_hint)
    if structured and structured.required_documents:
        for d in structured.required_documents:
            if d not in docs:
                docs.append(d)

    if not policies and not any(h.source_grade in {"A", "B"} for h in hits):
        conclusion = (
            "未找到足够可靠的公开依据，建议人工进一步核实。"
            "现有信息不足以形成最终税务判断。"
        )
    else:
        conclusion = body.get("preliminary_conclusion") or (
            "根据当前检索到的政策及已提供事实，存在进一步分析的空间，"
            "但现有信息不足以形成最终税务判断，所有结果均需人工复核。"
        )
        banned = ["一定可以", "一定不能", "可以享受加计扣除", "不能享受加计扣除"]
        for b in banned:
            if b in conclusion:
                conclusion = (
                    "根据当前检索到的公开资料及已提供事实，是否符合条件取决于"
                    "人员实际参与情况、分配依据及支持材料完整性。"
                    "现有信息不足以形成最终税务判断。"
                )
                break

    memo = TaxResearchMemo(
        matter_summary=body.get("matter_summary") or gaps.matter_summary,
        key_facts=gaps.key_facts,
        insufficient_info_notice=gaps.insufficient_info_notice,
        applicable_policies=policies,
        official_views_and_cases=cases,
        risk_analysis=risk_items,
        preliminary_conclusion=conclusion,
        documents_to_supplement=docs,
        next_steps=list(
            body.get("next_steps")
            or [
                "补充事实与材料",
                "核对政策适用年度",
                "验证地方执行口径",
                "建立费用归集底稿",
                "必要时向主管税务机关或专业顾问确认",
            ]
        ),
        search_keywords=gaps.search_keywords,
        retrieval_date=retrieval_date,
        used_demo_corpus=used_demo,
        search_note=search_note,
        structured_policy_summary=structured,
    )
    return gaps, memo, hits


def memo_to_policy_bridge(memo: TaxResearchMemo) -> PolicyStructuredResult:
    """将备忘录转为 Tab2 可用的 PolicyStructuredResult。"""
    if memo.structured_policy_summary is not None:
        base = memo.structured_policy_summary
    else:
        base = PolicyStructuredResult(
            policy_name=memo.matter_summary[:80] or "税务研究备忘录",
            tax_type=None,
        )
    # 用备忘录字段增强联动
    if not base.required_documents:
        base.required_documents = list(memo.documents_to_supplement)
    if not base.risk_points:
        base.risk_points = [r.risk_point for r in memo.risk_analysis]
    if not base.eligibility_requirements and memo.applicable_policies:
        base.eligibility_requirements = [
            p.clause_summary for p in memo.applicable_policies[:5] if p.clause_summary
        ]
    if not base.manual_review_items:
        base.manual_review_items = list(memo.next_steps[:5])
    if not base.policy_name:
        base.policy_name = memo.matter_summary[:80] or "税务研究备忘录"
    return base
