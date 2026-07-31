"""研发费用固定规则风险检查。"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from models import (
    REQUIRED_EXPENSE_COLUMNS,
    ExpenseRiskResult,
    RuleHit,
    max_risk_level,
)

# 与研发活动可能缺乏直接关联的关键词
FORBIDDEN_KEYWORDS = ["招待", "礼品", "罚款", "捐赠", "旅游", "聚餐", "娱乐"]

# 费用类别与摘要明显不一致的简易映射
CATEGORY_MISMATCH_PATTERNS: Dict[str, List[str]] = {
    "人员费用": ["材料", "设备", "软件", "采购", "购买", "试剂", "仪器"],
    "材料费用": ["工资", "薪金", "奖金", "社保", "差旅", "培训"],
    "折旧费用": ["工资", "材料采购", "招待", "软件订阅"],
    "软件服务费": ["工资", "实验材料", "钢筋", "水泥"],
}


def check_required_columns(df: pd.DataFrame) -> List[str]:
    """检查必需字段是否齐全，返回缺失字段列表。"""
    missing = [col for col in REQUIRED_EXPENSE_COLUMNS if col not in df.columns]
    return missing


def _count_chinese_chars(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", text))


def _normalize_text(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value).strip()


def _parse_amount(value: Any) -> Tuple[Optional[float], bool]:
    """解析金额。返回 (金额, 是否解析失败)。"""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None, False
    if isinstance(value, (int, float)):
        return float(value), False
    text = str(value).strip().replace(",", "").replace("，", "").replace("元", "")
    if not text:
        return None, False
    try:
        return float(text), False
    except ValueError:
        return None, True


def _parse_date(value: Any) -> Tuple[Optional[pd.Timestamp], bool]:
    """解析日期。返回 (日期, 是否异常)。"""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None, True
    if isinstance(value, pd.Timestamp):
        return value, False
    try:
        ts = pd.to_datetime(value, errors="raise")
        return ts, False
    except Exception:  # noqa: BLE001
        return None, True


def _is_empty_support(text: str) -> bool:
    return text == "" or text in {"无", "缺失", "无。", "缺失。", "-", "—", "N/A", "n/a"}


def apply_row_rules(
    row: pd.Series,
    *,
    duplicate_keys: set,
    amount_outlier_flags: Dict[int, bool],
    row_index: int,
) -> List[RuleHit]:
    """对单行应用固定规则，返回命中列表。"""
    hits: List[RuleHit] = []

    project_id = _normalize_text(row.get("项目编号"))
    category = _normalize_text(row.get("费用类别"))
    summary = _normalize_text(row.get("费用摘要"))
    invoice = _normalize_text(row.get("发票号码"))
    support = _normalize_text(row.get("支持材料"))
    amount, amount_parse_fail = _parse_amount(row.get("金额"))
    date_val, date_abnormal = _parse_date(row.get("日期"))

    # 规则1：项目编号为空
    if not project_id:
        hits.append(
            RuleHit(
                rule_id=1,
                risk_level="高",
                risk_type="项目归属缺失",
                risk_reason="无法判断费用所属研发项目",
                suggestion="补充研发项目编号、立项资料或项目归属说明",
                review_required=True,
            )
        )

    # 规则2：金额为空、<=0 或无法解析
    if amount_parse_fail:
        hits.append(
            RuleHit(
                rule_id=2,
                risk_level="高",
                risk_type="金额异常",
                risk_reason="金额包含非数字字符，无法解析",
                suggestion="建议人工核对金额及原始凭证",
                review_required=True,
            )
        )
    elif amount is None or amount <= 0:
        hits.append(
            RuleHit(
                rule_id=2,
                risk_level="高",
                risk_type="金额异常",
                risk_reason="金额为空、小于或等于 0",
                suggestion="建议人工核对金额及原始凭证",
                review_required=True,
            )
        )

    # 规则3：费用摘要为空或中文字符过少
    if not summary or _count_chinese_chars(summary) < 4:
        hits.append(
            RuleHit(
                rule_id=3,
                risk_level="中",
                risk_type="摘要不充分",
                risk_reason="摘要过于简单，无法判断业务实质",
                suggestion="补充能够反映研发业务实质的费用摘要",
                review_required=True,
            )
        )

    # 规则4：支持材料缺失
    if _is_empty_support(support):
        hits.append(
            RuleHit(
                rule_id=4,
                risk_level="中",
                risk_type="支持材料缺失",
                risk_reason="支持材料为空、为“无”或“缺失”",
                suggestion="建议补充合同、发票、领料单、工时记录、验收记录或其他支持材料",
                review_required=True,
            )
        )

    # 规则5：发票号码为空
    if not invoice:
        hits.append(
            RuleHit(
                rule_id=5,
                risk_level="提示",
                risk_type="发票信息缺失",
                risk_reason="发票号码为空，需人工复核，不直接认定不合规",
                suggestion="核对是否存在发票或其他合法原始凭证，并补充登记",
                review_required=True,
            )
        )

    # 规则6：疑似重复
    date_key = ""
    if date_val is not None:
        date_key = date_val.strftime("%Y-%m-%d")
    else:
        date_key = _normalize_text(row.get("日期"))
    amount_key = f"{amount:.2f}" if amount is not None else ""
    dup_key = (date_key, amount_key, summary)
    if amount is not None and summary and dup_key in duplicate_keys:
        hits.append(
            RuleHit(
                rule_id=6,
                risk_level="高",
                risk_type="疑似重复",
                risk_reason="相同日期、相同金额、相同费用摘要重复，疑似重复记录或重复报销",
                suggestion="核对原始凭证，确认是否为重复录入或重复报销",
                review_required=True,
            )
        )

    # 规则7：敏感关键词
    for kw in FORBIDDEN_KEYWORDS:
        if kw in summary:
            hits.append(
                RuleHit(
                    rule_id=7,
                    risk_level="高",
                    risk_type="关联性存疑",
                    risk_reason=f"费用摘要包含“{kw}”，费用可能与研发活动缺乏直接关联",
                    suggestion="必须人工复核，确认费用与研发活动的直接关联性",
                    review_required=True,
                )
            )
            break

    # 规则8：费用类别与摘要明显不一致
    for cat, patterns in CATEGORY_MISMATCH_PATTERNS.items():
        if cat in category:
            for p in patterns:
                if p in summary:
                    hits.append(
                        RuleHit(
                            rule_id=8,
                            risk_level="中",
                            risk_type="类别摘要不一致",
                            risk_reason=f"费用类别为“{category}”，摘要却涉及“{p}”，可能存在分类不一致",
                            suggestion="核对费用归类是否正确，必要时调整费用类别或补充说明",
                            review_required=True,
                        )
                    )
                    break
            break

    # 规则9：日期格式异常或缺失
    if date_abnormal:
        hits.append(
            RuleHit(
                rule_id=9,
                risk_level="中",
                risk_type="日期异常",
                risk_reason="日期格式异常或日期缺失",
                suggestion="核对并修正费用发生日期",
                review_required=True,
            )
        )

    # 规则10：金额异常值
    if amount_outlier_flags.get(row_index, False):
        hits.append(
            RuleHit(
                rule_id=10,
                risk_level="提示",
                risk_type="金额偏离",
                risk_reason="金额明显偏离同一费用类别的其他记录，仅提示人工复核，不直接判定错误",
                suggestion="结合同类费用区间与原始凭证复核金额合理性",
                review_required=True,
            )
        )

    return hits


def _detect_duplicates(df: pd.DataFrame) -> set:
    """识别相同日期+金额+摘要的重复键。"""
    counter: Dict[Tuple[str, str, str], int] = defaultdict(int)
    for _, row in df.iterrows():
        date_val, _ = _parse_date(row.get("日期"))
        amount, _ = _parse_amount(row.get("金额"))
        summary = _normalize_text(row.get("费用摘要"))
        date_key = date_val.strftime("%Y-%m-%d") if date_val is not None else _normalize_text(row.get("日期"))
        amount_key = f"{amount:.2f}" if amount is not None else ""
        if amount is None or not summary:
            continue
        counter[(date_key, amount_key, summary)] += 1
    return {k for k, v in counter.items() if v >= 2}


def _detect_amount_outliers(df: pd.DataFrame) -> Dict[int, bool]:
    """按费用类别使用 IQR 识别金额异常值。"""
    flags: Dict[int, bool] = {}
    work = df.copy()
    work["_amount"] = work["金额"].apply(lambda x: _parse_amount(x)[0])
    work["_idx"] = range(len(work))

    for _, group in work.groupby(work["费用类别"].fillna("未知").astype(str)):
        amounts = group["_amount"].dropna()
        if len(amounts) < 4:
            continue
        q1 = amounts.quantile(0.25)
        q3 = amounts.quantile(0.75)
        iqr = q3 - q1
        if iqr == 0:
            # 简单倍数规则：偏离中位数 5 倍以上
            median = amounts.median()
            if median == 0:
                continue
            for _, r in group.iterrows():
                a = r["_amount"]
                if a is not None and abs(a) >= abs(median) * 5:
                    flags[int(r["_idx"])] = True
            continue
        lower = q1 - 1.5 * iqr
        upper = q3 + 1.5 * iqr
        for _, r in group.iterrows():
            a = r["_amount"]
            if a is not None and (a < lower or a > upper):
                flags[int(r["_idx"])] = True
    return flags


def run_rule_checks(df: pd.DataFrame) -> List[ExpenseRiskResult]:
    """对全部费用记录执行固定规则检查。"""
    duplicate_keys = _detect_duplicates(df)
    outlier_flags = _detect_amount_outliers(df)
    results: List[ExpenseRiskResult] = []
    for pos, (_, row) in enumerate(df.iterrows()):
        hits = apply_row_rules(
            row,
            duplicate_keys=duplicate_keys,
            amount_outlier_flags=outlier_flags,
            row_index=pos,
        )
        if not hits:
            results.append(
                ExpenseRiskResult(
                    row_index=pos,
                    rule_risk_level="低",
                    overall_risk_level="低",
                    review_required=False,
                )
            )
            continue

        level = max_risk_level(*[h.risk_level for h in hits])
        results.append(
            ExpenseRiskResult(
                row_index=pos,
                rule_risk_level=level,
                risk_types=[h.risk_type for h in hits],
                risk_reasons=[h.risk_reason for h in hits],
                suggestions=[h.suggestion for h in hits],
                review_required=any(h.review_required for h in hits),
                hit_rule_ids=[h.rule_id for h in hits],
                overall_risk_level=level,
            )
        )
    return results


RULE_DESCRIPTIONS = [
    {
        "规则编号": 1,
        "规则名称": "项目编号为空",
        "风险等级": "高",
        "说明": "无法判断费用所属研发项目",
    },
    {
        "规则编号": 2,
        "规则名称": "金额异常",
        "风险等级": "高",
        "说明": "金额为空、<=0 或无法解析",
    },
    {
        "规则编号": 3,
        "规则名称": "摘要过于简单",
        "风险等级": "中",
        "说明": "摘要为空或中文字符少于 4 个",
    },
    {
        "规则编号": 4,
        "规则名称": "支持材料缺失",
        "风险等级": "中",
        "说明": "支持材料为空、为“无”或“缺失”",
    },
    {
        "规则编号": 5,
        "规则名称": "发票号码为空",
        "风险等级": "提示",
        "说明": "需人工复核，不直接认定不合规",
    },
    {
        "规则编号": 6,
        "规则名称": "疑似重复记录",
        "风险等级": "高",
        "说明": "相同日期、金额、摘要重复",
    },
    {
        "规则编号": 7,
        "规则名称": "敏感关键词",
        "风险等级": "高",
        "说明": "摘要含招待/礼品/罚款/捐赠/旅游/聚餐/娱乐",
    },
    {
        "规则编号": 8,
        "规则名称": "类别与摘要不一致",
        "风险等级": "中",
        "说明": "费用类别与摘要明显不符",
    },
    {
        "规则编号": 9,
        "规则名称": "日期异常",
        "风险等级": "中",
        "说明": "日期缺失或格式异常",
    },
    {
        "规则编号": 10,
        "规则名称": "金额偏离同类",
        "风险等级": "提示",
        "说明": "IQR/倍数规则识别异常值，仅提示复核",
    },
]
