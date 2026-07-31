"""AI 调用配额守卫：会话上限 + 额度用尽后停止。"""

from __future__ import annotations

import os
import re
from typing import Optional, Tuple

from dotenv import load_dotenv

# 进程内状态（Streamlit 重跑仍保留；公开部署时建议再配合平台账单封顶）
_ai_calls_used: int = 0
_quota_exhausted: bool = False
_stop_reason: str = ""

_QUOTA_PATTERNS = [
    r"insufficient[_\s-]?quota",
    r"quota[_\s-]?exceeded",
    r"exceeded.*quota",
    r"billing",
    r"payment[_\s-]?required",
    r"余额不足",
    r"额度不足",
    r"欠费",
    r"免费额度",
    r"已用完",
    r"overage",
    r"rate[_\s-]?limit",  # 部分平台额度耗尽也返回限流
    r"429",
    r"Arrearage",
    r"AccessDenied\.Unpaid",
    r"AllocationQuota",
]


def reset_ai_budget() -> None:
    """测试用：重置计数。"""
    global _ai_calls_used, _quota_exhausted, _stop_reason
    _ai_calls_used = 0
    _quota_exhausted = False
    _stop_reason = ""


def _max_calls() -> int:
    load_dotenv()
    raw = os.getenv("MAX_AI_CALLS_PER_SESSION", "30")
    try:
        return max(0, int(raw))
    except ValueError:
        return 30


def _stop_on_quota() -> bool:
    load_dotenv()
    return (os.getenv("STOP_ON_QUOTA_EXHAUSTED", "true") or "true").lower() in {
        "1",
        "true",
        "yes",
        "y",
    }


def is_quota_exhausted_error(exc: BaseException | str) -> bool:
    """判断异常是否像额度/账单耗尽。"""
    text = str(exc)
    for pat in _QUOTA_PATTERNS:
        if re.search(pat, text, flags=re.IGNORECASE):
            return True
    return False


def mark_quota_exhausted(reason: str) -> None:
    global _quota_exhausted, _stop_reason
    if not _stop_on_quota():
        return
    _quota_exhausted = True
    _stop_reason = reason


def get_budget_status() -> Tuple[int, int, bool, str]:
    """返回 (已用次数, 上限, 是否已停, 原因)。"""
    return _ai_calls_used, _max_calls(), _quota_exhausted, _stop_reason


def can_call_ai() -> Tuple[bool, str]:
    """调用前检查。"""
    if _quota_exhausted and _stop_on_quota():
        return False, _stop_reason or "API 额度已用尽，已停止继续调用 AI。"
    limit = _max_calls()
    if limit > 0 and _ai_calls_used >= limit:
        reason = (
            f"本会话 AI 调用已达上限（{limit} 次），已停止继续调用，"
            "以免刷完免费额度。可在 .env 调整 MAX_AI_CALLS_PER_SESSION。"
        )
        mark_quota_exhausted(reason)
        return False, reason
    return True, ""


def register_ai_call() -> None:
    """成功发起一次 API 请求后计数。"""
    global _ai_calls_used
    _ai_calls_used += 1


def guard_before_call() -> None:
    """不可用时抛出 RuntimeError。"""
    ok, reason = can_call_ai()
    if not ok:
        raise RuntimeError(reason)


def handle_ai_exception(exc: BaseException) -> None:
    """若判定额度问题则标记停止。"""
    if is_quota_exhausted_error(exc):
        mark_quota_exhausted(
            "检测到 API 额度/账单不足或限流，已停止继续调用 AI。"
            "请到阿里云百炼/模型服务控制台查看额度，并建议设置消费上限。"
            f" 原始信息：{str(exc)[:160]}"
        )
