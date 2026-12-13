# Pricing Copilot — Chrome 插件

演示用的侧边栏版本。**数据和全部计算都打包在插件里**，打开就能用，
不需要启动服务器、不需要联网、不需要 API key。

数据为虚构，仅用于演示。

---

## 安装（开发者模式）

1. 打开 Chrome，地址栏输入 `chrome://extensions`
2. 右上角打开 **开发者模式 / Developer mode**
3. 点 **加载已解压的扩展程序 / Load unpacked**
4. 选择这个 `extension` 文件夹
5. 点工具栏的图标，侧边栏就会打开

如果图标被收起了，点工具栏的拼图图标，把 Pricing Copilot 固定出来。

---

## 语言

侧边栏顶部可以切中文 / English / Nederlands。切换只影响界面和之后的新回答，
已经发出的消息保持原样。

走模型时语言由模型处理；离线模板模式的文案来自 `data/strings.json`。

## 两种数据来源

点右上角 ⚙ 可以切换：

| 模式 | 说明 | 什么时候用 |
|---|---|---|
| **插件内置**（默认） | 数据和计算都在插件里，完全离线 | 演示。不会因为忘了启动服务器而翻车 |
| **本地 Python 后端** | 调用 `http://127.0.0.1:8000/api/chat` | 想展示真实架构，或者想用真模型生成回答 |

用本地后端前要先在项目根目录启动：

```bash
uvicorn app.main:app --reload
```

想让后端用真模型而不是模板，设一个环境变量即可：

```bash
export DEEPSEEK_API_KEY=sk-...        # 或 ANTHROPIC_API_KEY / OPENAI_API_KEY
```

**API key 永远不要放进插件。** 插件是打包分发的，谁拿到 zip 都能把 key 翻出来。
所以链路必须是：插件 → 你本地的 Python 后端 → 模型服务。key 只存在于后端的环境变量里。

两种模式的计算结果完全一致（毛利分解和异常检测的数字逐项比对过）。

---

## 演示建议的顺序

1. **先用 Anna（DE 分析师）** 点「这个月有哪些价格异常？」
   → 8 条异常，按影响金额排序，最大的是成本涨了没调价
2. **再问「为什么 11 月德国摄像头类的毛利下降了？」**
   → 毛利跌 €7,740，其中 €7,500 是成本效应，和上一条对得上
3. **切到 Dirk（销售）再点同一个按钮**
   → 被拒绝，因为异常检测需要成本数据
4. **用 Dirk 问「KP-10007 的价格和毛利是多少？」**
   → 只返回标价和净价，成本和毛利率那两列直接不存在
5. **用 Anna 问「Show me the margin in France」**
   → 被拒绝，超出国家范围
6. **问「12% 的额外折扣需要谁批准？」**
   → 走 RAG，回答带政策编号和更新日期
7. **问一个无关问题，比如「今天天气怎么样」**
   → 拒答，不会瞎编

每条回答下面的灰色标签显示 intent、权限范围、数据来源和命中的政策编号，
方便边演示边解释系统是怎么决策的。

---

## 权限不是靠提示词

这是演示时最值得强调的一点。三道关卡都在数据层：

| 位置 | 做什么 |
|---|---|
| `engine.js` `scopeRows()` | 国家过滤，调用方绕不过去 |
| `engine.js` `redact()` | 删掉不能看成本的角色的成本字段 |
| `engine.js` `TfIdfIndex.search()` | 检索**打分之前**先按 audience 和国家筛掉文档 |

用户无权看的数据根本不会进入模型的上下文。只在提示词里写「不要透露价格」是不可靠的。

---

## 文件

```
manifest.json     MV3 配置
background.js     点图标打开侧边栏
sidepanel.html    界面结构
sidepanel.css     样式（跟随系统深色模式）
sidepanel.js      界面逻辑、markdown 渲染、设置保存
engine.js         引擎：权限、毛利分解、异常检测、TF-IDF 检索、路由
data.js           打包好的虚构数据（自动生成，84 KB）
build_data.py     从 data/ 重新生成 data.js
test_engine.mjs   14 项测试，和 Python 版一一对应
icons/            图标
```

改了 `data/` 下的 CSV 或政策文档之后：

```bash
python extension/build_data.py     # 重新生成 data.js
node extension/test_engine.mjs     # 跑测试
```

然后在 `chrome://extensions` 点一下刷新按钮。

---

## 权限说明

插件只申请两项：

- `sidePanel` — 打开侧边栏
- `storage` — 记住你选的身份和设置

加上 `host_permissions` 限定在 `127.0.0.1` 和 `localhost`，只为了可选的本地后端模式。
**插件不读取任何网页内容，不访问外部网络。**

---

## 已知的简化

和 Python 版一样：TF-IDF 检索只看字面词，中文问英文文档靠 `engine.js` 里的
`GLOSSARY` 词表硬撑。生产环境应该换成多语言 embedding 模型加 reranker。

问「12% 的额外折扣需要谁批准」时，排第一的是同一文档的另一节，正确的审批表排第二。
这正好可以在演示里拿来说明为什么需要 reranker。
