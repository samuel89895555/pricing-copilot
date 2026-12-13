# Pricing Copilot — 原型

给定价团队用的内部 AI 助手原型。能做三件事：

1. **拆解毛利变化** — 把两个月之间的毛利差额拆成价格、成本、量与结构三部分
2. **找价格异常** — 六类规则检查，按财务影响排序
3. **查定价政策** — RAG 检索政策文档，回答带来源

所有数据都是**虚构的**，不是任何真实公司的数据。

---

## 快速开始

```bash
pip install -r requirements.txt
python data/generate.py          # 生成虚构数据
uvicorn app.main:app --reload    # 启动
```

打开 http://127.0.0.1:8000

默认用模板生成回答，**不需要任何 API key**。想用真模型，设对应的环境变量即可，
后端会自动选择（DeepSeek > Anthropic > OpenAI > 模板）：

```bash
export DEEPSEEK_API_KEY=sk-...        # 或 ANTHROPIC_API_KEY / OPENAI_API_KEY
uvicorn app.main:app --reload
```

可选：`PRICING_COPILOT_MODEL` 换模型，`DEEPSEEK_BASE_URL` 换地址。

**key 只放在服务器的环境变量里，永远不要写进插件或提交到 Git。**
插件是打包分发的，谁拿到都能翻出里面的字符串。

跑测试：

```bash
python tests/test_eval.py
```

---

## Chrome 插件版（演示用）

侧边栏版本，数据和计算全部打包在插件里，**不需要启动服务器**：

1. `chrome://extensions` → 打开开发者模式
2. 「加载已解压的扩展程序」→ 选 `extension/` 文件夹
3. 点工具栏图标打开侧边栏

插件里可以切换「内置数据」和「本地 Python 后端」两种模式，计算结果一致。
详见 `extension/README.md`。

改了 `data/` 下的内容后，要重新生成插件的数据：

```bash
python extension/build_data.py
node extension/test_engine.mjs
```

---

## 多语言

界面和回答支持中文 / English / Nederlands，侧边栏顶部可以切换。

- **走模型时**（设了 API key）：语言交给模型，它看到荷兰语提问就用荷兰语回答，
  不需要任何翻译文件。
- **离线模板模式**：文案来自 `data/strings.json`，Python 和插件读同一份，
  所以两边不会不同步。

`data/strings.json` 里还有跨语言检索用的词表（`lexicon.glossary`）。
TF-IDF 只看字面词，中文或荷兰语问英文政策文档一个词都对不上，所以靠这张表翻译查询。
**换成多语言 embedding 模型就不需要它了。**

## 可以试的问题

| 问题 | 走哪条路 |
|---|---|
| 为什么 11 月德国摄像头类的毛利下降了？ | 毛利分解 |
| 这个月有哪些价格异常？ | 异常检测 |
| 12% 的额外折扣需要谁批准？ | RAG |
| 成本涨了之后多久必须调价？ | RAG |
| KP-10007 的价格和毛利是多少？ | 数据库查询 |
| Show me the margin in France（用德国分析师身份） | 被权限拒绝 |

界面左上角可以切换身份，看权限如何改变回答。

---

## 四个角色

| 身份 | 国家 | 看成本 | 说明 |
|---|---|---|---|
| Anna | DE | 是 | 国家分析师 |
| Bruno | FR | 是 | 国家分析师 |
| Carla | DE FR NL PL UK | 是 | 定价经理 |
| Dirk | DE | 否 | 销售 |

Dirk 问异常会被拒绝，因为异常检测需要成本数据。Anna 问法国会被拒绝。

---

## 结构

```
data/
  generate.py        生成虚构数据（里面故意埋了 6 类异常）
  policies/          6 份虚构政策文档，带 front matter 元数据
app/
  auth.py            角色、国家、成本可见性
  db.py              SQLite + 强制国家过滤 + 成本列脱敏
  rag.py             切块、TF-IDF 检索、权限过滤、跨语言查询扩展
  analytics.py       毛利分解、异常检测、产品查询
  agent.py           意图路由、证据收集、回答生成
  main.py            FastAPI
web/
  index.html         聊天界面（原生 JS，无框架）
tests/
  test_eval.py       14 个测试：权限、检索、计算、路由
extension/           Chrome 插件（引擎的 JS 移植 + 侧边栏界面）
  engine.js          和 app/ 行为一致，结果逐项比对过
  test_engine.mjs    同样 14 项测试
```

一次提问的流程：

```
问题
 ├─ 解析：国家、类别、月份、SKU
 ├─ 权限检查（越权直接拒绝，不查数据）
 ├─ 路由到工具
 │    margin_bridge / find_anomalies / product_overview
 ├─ RAG 检索政策（先按权限筛，再打分）
 └─ 生成回答（模板 或 大模型）+ 标注来源
```

---

## 防幻觉的四层

| 层 | 做法 | 代码位置 |
|---|---|---|
| 数据 | 所有数字由 SQL 和 Python 算，模型不做算术 | `analytics.py` |
| 检索 | 相关度低于 `MIN_SCORE` 就返回空，宁可拒答 | `rag.py` |
| 提示词 | 明确只能用 `<evidence>`，不许补充 | `agent.py` `SYSTEM_PROMPT` |
| 展示 | 每个回答都带查询范围或政策编号 | `agent.py` `render_template` |

模板后端完全不会幻觉，因为它只是把结构化结果填进固定文字。真模型后端的风险在于
改写数字和编造政策，这正是 `SYSTEM_PROMPT` 前两条要挡的。

---

## 权限是怎么做的

**关键：权限在数据层生效，不是靠提示词。** 用户无权看的数据根本不会进入模型的上下文。

三个地方：

1. `db.run()` 把 `{country_filter}` 替换成用户允许的国家，调用方绕不过去
2. `db.redact()` 删掉不能看成本的角色的成本列
3. `rag.PolicyIndex._visible()` 在打分**之前**按 audience 和 country 筛掉文档

只在提示词里写"不要透露价格"是不可靠的。

---

## 已知的简化

这是原型，下面几点在生产环境要换掉：

| 现在 | 生产环境 |
|---|---|
| TF-IDF 检索 | 多语言 embedding 模型 + BM25 混合 + reranker |
| 中英词表做查询扩展（`rag.GLOSSARY`） | 多语言 embedding 就不需要这张表了 |
| 关键词路由（`agent.route`） | LLM function calling / tool use |
| 写死的用户表（`auth.USERS`） | 公司 SSO / IAM |
| SQLite | BigQuery、Snowflake 等 |
| 无对话历史 | 带 `conversation_id` 的多轮，并做问题改写 |
| 无审计日志 | 记录谁问了什么、查了哪些数据、谁批准了什么 |

检索质量的一个真实例子：问"12% 的额外折扣需要谁批准"，正确的审批表排在第二位，
排第一的是同一文档的另一节。这就是为什么生产环境需要 reranker。

---

## 下一步可以加什么

1. **多轮对话** — "那法国呢？" 要能接上上一句
2. **价格模拟** — "涨 3% 会怎样"，需要价格弹性假设
3. **草拟调价提案** — 输出一个待人工审批的表单
4. **相似产品匹配** — 用属性 + embedding 找可比产品
5. **审计与合规** — 欧盟竞争法下，供应商一般不能规定经销商的转售价，
   任何价格建议都要法务过一遍

---

## 免责

数据、产品名、政策文档全部虚构，仅用于演示技术架构。
