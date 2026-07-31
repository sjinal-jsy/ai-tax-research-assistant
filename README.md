# AI 辅助税收政策整理与研发费用风险检查器

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-Web%20App-FF4B4B.svg)](https://streamlit.io/)
[![License](https://img.shields.io/badge/License-Portfolio%20Demo-lightgrey.svg)](#12-免责声明)

> 求职作品 / Portfolio Project · 税务数字化 × AI 落地 MVP

把税收政策原文整理成**可追溯**的结构化信息，并对研发费用明细做**规则检查 + 可选 AI 风险提示**，支持 Excel / JSON 报告导出。

**适用投递方向：** 税务咨询、税务数字化、财务 BP / 财务共享、RPA / AI 业务落地、数据产品助理等。

> **重要：** 本工具仅用于信息整理与内部资料风险提示，**不构成**税务申报、法律意见或专业税务建议。所有结果均需人工复核。示例政策与费用均为**模拟数据**。

### 快速开始

```bash
pip install -r requirements.txt
copy .env.example .env   # 填写 OPENAI_API_KEY（可选；规则检查可不配）
streamlit run app.py
```

浏览器打开终端提示的本地地址（通常为 `http://localhost:8501`）。

---

## 1. 项目简介

本项目面向“税务 / 财务数字化 / AI 落地”求职场景，重点展示：

1. 税收政策文本结构化整理（可追溯到原文段落）
2. 财务数据固定规则检查
3. AI 文本理解（OpenAI 兼容 API）
4. 风险分级与人工复核标记
5. Streamlit Web 页面展示
6. Excel / JSON 报告导出

**刻意不做：** 数据库、登录权限、企业级架构、自动算税、正式申报、爬取电子税务局。

---

## 2. 功能介绍

### Tab 1：税收政策整理

- 粘贴原文 / 上传 TXT / 加载 `sample_policy.txt`
- 按段落编号（P1、P2…）后交给 AI 结构化提取
- AI **只能基于用户提供原文**，不得补充外部政策知识
- 展示基本信息、适用主体、条件、材料、申报要求、风险点、人工确认事项、引用对照表
- 导出 Excel / JSON；结果写入 `session_state`，供 Tab 2 引用

### Tab 2：研发费用风险检查

- 上传 Excel/CSV，或使用 `sample_expenses.xlsx`
- 校验必需字段；缺失则停止并提示
- 执行 10 条固定规则（高 / 中 / 提示）
- 可选开启 AI 费用摘要分析（最多 50 条，有缓存）
- 若 Tab 1 已有政策，显示“当前参考政策”，并联动材料要求与段落引用
- 指标、筛选、图表、Excel 风险报告下载

---

## 3. 技术栈

| 组件 | 用途 |
|------|------|
| Python | 主语言 |
| Streamlit | Web UI |
| Pandas | 表格处理 |
| OpenPyXL | Excel 读写 |
| Pydantic | 结构化输出校验 |
| python-dotenv | 读取 `.env` |
| OpenAI SDK | OpenAI 兼容 API |
| Altair | 简单图表 |

---

## 4. 项目结构

```text
tax-policy-risk-checker/
├── app.py                 # Streamlit 入口
├── policy_parser.py       # 政策段落拆分与 AI 结构化
├── rules.py               # 研发费用固定规则
├── ai_review.py           # AI 费用分析与总结
├── report_exporter.py     # Excel / JSON 导出
├── models.py              # Pydantic 模型
├── sample_policy.txt      # 演示用模拟政策
├── sample_expenses.xlsx   # 演示用模拟费用（≥20 条）
├── requirements.txt
├── .env.example
└── README.md
```

---

## 5. 安装方式

建议使用 Python 3.10+：

```bash
cd tax-policy-risk-checker
pip install -r requirements.txt
```

---

## 6. .env 配置方法

```bash
copy .env.example .env
```

编辑 `.env`：

```env
OPENAI_API_KEY=sk-your-api-key-here
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o-mini
```

说明：

- 支持任意 OpenAI 兼容接口（改 `OPENAI_BASE_URL` 即可）
- **不要**把真实 Key 写进代码或提交到 Git
- 未配置 Key 时：固定规则检查仍可用；政策 AI 整理与费用 AI 分析会提示失败/跳过

---

## 7. 启动方法

```bash
streamlit run app.py
```

浏览器打开终端提示的本地地址即可。

---

## 8. 示例文件说明

| 文件 | 说明 |
|------|------|
| `sample_policy.txt` | **演示用模拟政策**，文首声明“并非现行有效税收政策” |
| `sample_expenses.xlsx` | **模拟费用数据**（≥20 条），覆盖正常工资/材料/软件费、项目号缺失、摘要过简、材料缺失、发票缺失、重复、招待、礼品、罚款、金额异常、类别不一致等 |

所有示例均为虚构，不含真实个人信息或企业信息。

---

## 9. 使用流程

1. （可选）配置 `.env` 中的 API Key  
2. 打开 **税收政策整理**，加载演示政策或粘贴文本 → 开始结构化整理 → 下载结果  
3. 切换到 **研发费用风险检查**，确认“当前参考政策”  
4. 上传费用表或勾选演示数据 → 选择是否启用 AI → 开始检查  
5. 筛选结果、查看图表 → 下载 Excel 风险报告  

数据仅在当前 Streamlit 会话中处理，**不落库、不持久化用户上传文件**。

---

## 10. 风险规则说明

| 编号 | 规则 | 等级 |
|------|------|------|
| 1 | 项目编号为空 | 高 |
| 2 | 金额为空 / ≤0 / 非数字 | 高 |
| 3 | 摘要为空或中文字符 < 4 | 中 |
| 4 | 支持材料为空 / “无” / “缺失” | 中 |
| 5 | 发票号码为空 | 提示 |
| 6 | 同日期+金额+摘要重复 | 高 |
| 7 | 摘要含招待/礼品/罚款/捐赠/旅游/聚餐/娱乐 | 高 |
| 8 | 费用类别与摘要明显不一致 | 中 |
| 9 | 日期缺失或格式异常 | 中 |
| 10 | 同类金额 IQR/倍数异常 | 提示 |

多规则命中时：合并原因与建议，等级取 **高 > 中 > 提示 > 低**。

---

## 11. AI 使用边界

- 政策整理：不得补充外部政策知识；结论须带段落引用  
- 费用分析：只给风险提示，禁止“一定可以/不能扣除”等确定性表述  
- 无政策文本时：不得虚构条款编号  
- API 失败：保留规则结果，应用不崩溃  
- 相同摘要缓存，减少重复调用；单次最多分析 50 条  
- **所有 AI 结果标记需人工复核**

---

## 12. 免责声明

本工具仅用于税收政策信息整理、内部资料完整性检查及风险提示，不构成税务申报、法律意见或专业税务建议，所有结果均需人工复核。

请勿上传真实敏感数据。作者不对基于本工具结果作出的任何税务处理承担责任。

---

## 13. 可进一步扩展的方向

- 更多费用科目规则与行业模板  
- 政策多文档对比与版本管理（仍可不落库，仅会话/本地文件）  
- 更细的人工复核工作流与批注导出  
- 本地小模型离线推理，降低 API 成本  
- 与企业内部费用系统只读对接（需严格权限与脱敏）

---

## License / 用途说明

个人求职作品演示用途。示例政策与费用均为模拟数据。
