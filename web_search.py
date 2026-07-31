"""中国大陆税收政策检索：博查 / 百炼联网搜索；失败回退演示语料。

不再使用境外搜索引擎（如 DuckDuckGo）。
"""

from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

from models import SOURCE_GRADE_ORDER, SearchHit, SourceGrade

CORPUS_PATH = Path(__file__).resolve().parent / "sample_search_corpus.json"

_A_HOST_HINTS = (
    "chinatax.gov.cn",
    "mof.gov.cn",
    "npc.gov.cn",
    "gov.cn",
    "statecouncil.gov.cn",
)
_B_HINTS = ("公开答复", "官方解读", "政策解读", "执行口径", "12366", "税务局")
_C_HINTS = ("court.gov.cn", "裁判文书", "行政处罚", "wenshu")
_D_HINTS = ("事务所", "律师", "cpa", "deloitte", "pwc", "ey.com", "kpmg", "瑞华", "立信")


def grade_source(title: str, url: str, snippet: str = "") -> Tuple[SourceGrade, str]:
    """根据标题/链接/摘要启发式判定来源等级。"""
    text = f"{title} {url} {snippet}".lower()
    host = urlparse(url).netloc.lower() if url else ""

    if any(h in host for h in ("chinatax.gov.cn", "mof.gov.cn", "npc.gov.cn")) or (
        host.endswith(".gov.cn")
        and any(k in text for k in ("公告", "通知", "办法", "规定", "条例"))
    ):
        return "A", "法律法规或财政部/税务总局等官方文件（启发式）"

    if host.endswith(".gov.cn"):
        if any(k in text for k in _B_HINTS) or "税务局" in (title + snippet):
            return "B", "地方税务机关公开答复或官方案例（启发式）"
        return "B", "政府网站公开信息（启发式）"

    if any(h in host or h in text for h in _C_HINTS):
        return "C", "法院裁判文书或行政处罚公开信息（启发式）"

    if any(h in text for h in _D_HINTS):
        return "D", "会计师/律师事务所或专业机构文章（非法律依据）"

    return "E", "普通网络文章，仅作线索参考（非法律依据）"


def _load_demo_corpus() -> List[dict]:
    if not CORPUS_PATH.exists():
        return []
    with open(CORPUS_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return list(data.get("items") or [])


def search_demo_corpus(keywords: List[str], *, max_results: int = 8) -> List[SearchHit]:
    """基于关键词匹配演示语料。"""
    items = _load_demo_corpus()
    if not items:
        return []

    scored: List[Tuple[int, dict]] = []
    keys = [k.strip() for k in keywords if k and k.strip()]
    for item in items:
        blob = " ".join(
            [
                item.get("title") or "",
                item.get("snippet") or "",
                " ".join(item.get("keywords") or []),
            ]
        )
        score = 0
        for k in keys:
            if k in blob:
                score += 2
            elif len(k) >= 2 and k[:2] in blob:
                score += 1
        if score == 0 and not keys:
            score = 1
        if score > 0:
            scored.append((score, item))

    if not scored:
        scored = [(1, it) for it in items if it.get("source_grade") in {"A", "B"}]

    scored.sort(
        key=lambda x: (
            -x[0],
            SOURCE_GRADE_ORDER.get(x[1].get("source_grade", "E"), 9),
        )
    )
    hits: List[SearchHit] = []
    for _, item in scored[:max_results]:
        hits.append(
            SearchHit(
                title=item.get("title") or "未命名演示条目",
                url=item.get("url") or "",
                snippet=item.get("snippet") or "",
                source_name=item.get("source_name") or "",
                source_grade=item.get("source_grade") or "E",  # type: ignore[arg-type]
                source_category=item.get("source_category") or "演示语料",
                published_date=item.get("published_date"),
                document_number=item.get("document_number"),
                issuing_authority=item.get("issuing_authority"),
                is_demo=True,
                query_used="；".join(keywords[:6]),
            )
        )
    return hits


def _to_hit(
    *,
    title: str,
    url: str,
    snippet: str,
    source_name: str = "",
    published_date: Optional[str] = None,
    query_used: str = "",
) -> SearchHit:
    grade, category = grade_source(title, url, snippet)
    host = urlparse(url).netloc if url else ""
    return SearchHit(
        title=title or url,
        url=url,
        snippet=snippet,
        source_name=source_name or host or "国内网页检索",
        source_grade=grade,
        source_category=category,
        published_date=published_date,
        is_demo=False,
        query_used=query_used,
    )


def search_bocha(
    query: str,
    *,
    api_key: str,
    count: int = 8,
    timeout: float = 20.0,
) -> List[SearchHit]:
    """博查 Web Search API（国内）。"""
    endpoints = [
        "https://api.bochaai.com/v1/web-search",
        "https://api.bocha.cn/v1/web-search",
    ]
    last_error: Optional[Exception] = None
    payload = {
        "query": query,
        "freshness": "noLimit",
        "summary": True,
        "count": count,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    for url in endpoints:
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
            if resp.status_code >= 400:
                last_error = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                continue
            data = resp.json()
            # 兼容 data.webPages.value / webPages.value
            root = data.get("data") if isinstance(data.get("data"), dict) else data
            pages = (root or {}).get("webPages") or data.get("webPages") or {}
            values = pages.get("value") or []
            hits: List[SearchHit] = []
            for row in values:
                title = (row.get("name") or row.get("title") or "").strip()
                link = (row.get("url") or "").strip()
                snippet = (
                    row.get("summary") or row.get("snippet") or row.get("description") or ""
                ).strip()
                if not title and not link:
                    continue
                hits.append(
                    _to_hit(
                        title=title,
                        url=link,
                        snippet=snippet,
                        source_name=(row.get("siteName") or "").strip(),
                        published_date=row.get("datePublished"),
                        query_used=query,
                    )
                )
            if hits:
                return hits
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            continue
    if last_error:
        raise RuntimeError(f"博查检索失败：{last_error}") from last_error
    return []


def search_dashscope_cn(
    query: str,
    *,
    api_key: str,
    model: str = "qwen-plus",
    timeout: float = 45.0,
) -> List[SearchHit]:
    """
    阿里云百炼 DashScope 原生联网搜索（国内基础设施），并要求返回来源 URL。
    使用轻量联网参数（不用 agent 多轮），以降低时延。
    """
    from ai_budget import guard_before_call, handle_ai_exception, register_ai_call

    url = "https://dashscope.aliyuncs.com/api/v1/services/aigc/text-generation/generation"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    prompt = (
        "请基于联网搜索，列出与下列中国税收问题最相关的公开网页标题与链接"
        "（优先国家税务总局、财政部、地方税务局）。不要编造链接。\n\n"
        f"检索问题：{query}"
    )
    # 不用 agent 多轮策略，显著更快；仍要求返回来源
    body = {
        "model": model,
        "input": {
            "messages": [
                {"role": "user", "content": prompt},
            ]
        },
        "parameters": {
            "result_format": "message",
            "enable_search": True,
            "search_options": {
                "forced_search": True,
                "enable_source": True,
            },
            "max_tokens": 800,
        },
    }
    guard_before_call()
    try:
        resp = requests.post(url, headers=headers, json=body, timeout=timeout)
        register_ai_call()
    except Exception as exc:  # noqa: BLE001
        handle_ai_exception(exc)
        raise

    if resp.status_code >= 400:
        err = RuntimeError(f"百炼联网搜索失败 HTTP {resp.status_code}: {resp.text[:240]}")
        handle_ai_exception(err)
        raise err
    data = resp.json()
    if data.get("code") and str(data.get("code")) not in {"", "Success", "None"}:
        if data.get("output") is None:
            err = RuntimeError(f"百炼联网搜索错误：{data.get('message') or data}")
            handle_ai_exception(err)
            raise err

    output = data.get("output") or {}
    search_info = output.get("search_info") or {}
    results = search_info.get("search_results") or []

    hits: List[SearchHit] = []
    for row in results:
        title = (row.get("title") or "").strip()
        link = (row.get("url") or row.get("link") or "").strip()
        snippet = (row.get("snippet") or row.get("content") or title).strip()
        if not title and not link:
            continue
        hits.append(
            _to_hit(
                title=title,
                url=link,
                snippet=snippet,
                query_used=query,
            )
        )

    if not hits:
        message = ((output.get("choices") or [{}])[0].get("message") or {}).get(
            "content"
        ) or output.get("text") or ""
        urls = re.findall(r"https?://[^\s\]）)]+", str(message))
        for u in urls[:8]:
            hits.append(
                _to_hit(
                    title=u,
                    url=u.rstrip("。．,，"),
                    snippet="来自百炼联网回答中的链接（需人工核实）",
                    query_used=query,
                )
            )
    return hits


def _build_cn_queries(
    keywords: List[str],
    *,
    region: str,
    tax_type: str,
) -> List[str]:
    base_keys = [k for k in keywords if k.strip()][:6]
    if not base_keys:
        base_keys = [tax_type or "企业所得税", "研发费用加计扣除"]

    queries: List[str] = []
    for k in base_keys[:3]:
        queries.append(
            re.sub(
                r"\s+",
                " ",
                f"{tax_type} {k} {region} 国家税务总局 政策".strip(),
            )
        )
    queries.append(
        f"site:chinatax.gov.cn {tax_type} {' '.join(base_keys[:2])} 加计扣除"
    )
    queries.append(f"site:mof.gov.cn {tax_type} 研发费用 加计扣除")
    if region:
        queries.append(f"{region} 税务局 {tax_type} {' '.join(base_keys[:2])} 公开答复")
    return list(dict.fromkeys(queries))[:4]


def search_policies_and_cases(
    keywords: List[str],
    *,
    region: str = "",
    tax_type: str = "",
    max_per_query: int = 6,
    max_total: int = 12,
    force_demo: bool = False,
) -> Tuple[List[SearchHit], str, bool]:
    """
    执行中国大陆税收政策检索。

    优先级：
    1) 页面选择仅用演示语料
    2) 博查 API（BOCHA_API_KEY）
    3) 阿里云百炼联网搜索（OPENAI_API_KEY / DASHSCOPE_API_KEY）
    4) 回退演示语料
    """
    load_dotenv()
    today = date.today().isoformat()
    queries = _build_cn_queries(keywords, region=region, tax_type=tax_type)
    base_keys = [k for k in keywords if k.strip()][:6]

    if force_demo:
        hits = search_demo_corpus(base_keys + [region, tax_type], max_results=max_total)
        note = (
            f"已使用内置中国税收政策演示语料（检索日期 {today}）。"
            "语料仅用于功能演示，不构成现行有效政策完整摘录或法律依据。"
        )
        return _dedupe_sort(hits)[:max_total], note, True

    bocha_key = (os.getenv("BOCHA_API_KEY") or "").strip()
    dash_key = (
        os.getenv("OPENAI_API_KEY") or os.getenv("DASHSCOPE_API_KEY") or ""
    ).strip()
    model = os.getenv("OPENAI_MODEL") or "qwen-plus"
    timeout = float(os.getenv("SEARCH_TIMEOUT_SECONDS", "20") or "20")

    collected: List[SearchHit] = []
    errors: List[str] = []
    provider = ""

    if bocha_key:
        provider = "博查"
        for q in queries[:3]:
            try:
                part = search_bocha(
                    q, api_key=bocha_key, count=max_per_query, timeout=timeout
                )
                collected.extend(part)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"博查|{q[:30]}… → {exc}")
    elif dash_key:
        provider = "阿里云百炼联网搜索"
        # 合并为 1 次查询，降低时延与费用
        merged = queries[0] if queries else f"{tax_type} 研发费用加计扣除 {region}"
        try:
            collected.extend(
                search_dashscope_cn(
                    merged,
                    api_key=dash_key,
                    model=model,
                    timeout=max(timeout, 45.0),
                )
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"百炼|{merged[:40]}… → {exc}")
    else:
        hits = search_demo_corpus(base_keys + [region, tax_type], max_results=max_total)
        note = (
            f"未配置国内检索密钥（BOCHA_API_KEY 或百炼 API Key），"
            f"已使用内置中国税收政策演示语料（检索日期 {today}）。"
        )
        return _dedupe_sort(hits)[:max_total], note, True

    collected = _dedupe_sort(collected)
    # 优先保留 gov.cn
    collected.sort(
        key=lambda h: (
            0 if "gov.cn" in (h.url or "") else 1,
            SOURCE_GRADE_ORDER.get(h.source_grade, 9),
            h.title,
        )
    )

    if len(collected) >= 2:
        note = (
            f"国内联网检索完成（引擎：{provider}；检索日期 {today}）。"
            "已优先关注税务总局/财政部/地方政府公开信息；来源等级为启发式判定，需人工复核。"
        )
        if errors:
            note += f" 部分查询失败 {len(errors)} 次。"
        return collected[:max_total], note, False

    demo_hits = search_demo_corpus(base_keys + [region, tax_type], max_results=max_total)
    note = (
        f"国内联网检索结果不足或失败（引擎：{provider or '未启用'}），"
        f"已回退内置中国税收政策演示语料（检索日期 {today}）。"
    )
    if errors:
        note += " 原因示例：" + errors[0][:180]
    return demo_hits[:max_total], note, True


def _dedupe_sort(hits: List[SearchHit]) -> List[SearchHit]:
    seen = set()
    unique: List[SearchHit] = []
    for h in hits:
        key = (h.url or h.title).strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(h)
    unique.sort(key=lambda x: (SOURCE_GRADE_ORDER.get(x.source_grade, 9), x.title))
    return unique
