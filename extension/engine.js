// Pricing Copilot — 引擎 (浏览器插件版)
//
// 这是 app/ 下 Python 代码的 JS 移植, 行为保持一致:
//   auth.py      -> USERS / resolveCountries
//   db.py        -> scopeRows / redact
//   rag.py       -> TfIdfIndex / searchPolicies
//   analytics.py -> marginBridge / findAnomalies / productOverview
//   agent.py     -> route / gather / renderTemplate / answer
//
// 没有服务器, 数据打包在 data.js 里。
// 所有文案和词表来自 data/strings.json (打包进 DATA.strings), Python 端读同一个文件。

import { DATA } from "./data.js";

const S = DATA.strings;
const LEX = S.lexicon;
export const LANGUAGES = S.languages;
export const DEFAULT_LANG = "zh";

function lang_(l) { return S.template[l] ? l : DEFAULT_LANG; }

/** 取一条文案并填入 {占位符}。 */
export function t(l, key, params) {
  let s = S.template[lang_(l)][key];
  if (s === undefined) return key;
  if (params) for (const [k, v] of Object.entries(params)) s = s.split(`{${k}}`).join(v);
  return s;
}
export function ui(l, key) { return (S.ui[lang_(l)] || S.ui[DEFAULT_LANG])[key] ?? key; }
export function examplesFor(l) { return S.examples[lang_(l)] || S.examples[DEFAULT_LANG]; }

// ==================================================================
// 1. 数据
// ==================================================================

const P = DATA.pricing_fields.reduce((m, k, i) => (m[k] = i, m), {});
const Q = DATA.product_fields.reduce((m, k, i) => (m[k] = i, m), {});

const PRODUCT_BY_SKU = new Map(DATA.products.map(r => [r[Q.sku], {
  sku: r[Q.sku], name: r[Q.name], category: r[Q.category],
  brand: r[Q.brand], tier: r[Q.tier],
}]));

const ROWS = DATA.pricing.map(r => {
  const p = PRODUCT_BY_SKU.get(r[P.sku]);
  return {
    sku: r[P.sku], country: r[P.country], month: r[P.month],
    list_price: r[P.list_price], net_price: r[P.net_price],
    unit_cost: r[P.unit_cost], qty: r[P.qty],
    name: p.name, category: p.category, brand: p.brand, tier: p.tier,
  };
});

export const MONTHS = [...new Set(ROWS.map(r => r.month))].sort();
export const CATEGORIES = [...new Set(ROWS.map(r => r.category))].sort();

// 按 (国家, 月份) 建索引, 避免每次全表扫描
const BY_CM = new Map();
for (const r of ROWS) {
  const k = r.country + "|" + r.month;
  if (!BY_CM.has(k)) BY_CM.set(k, []);
  BY_CM.get(k).push(r);
}
function rowsFor(countries, month) {
  const out = [];
  for (const c of countries) out.push(...(BY_CM.get(c + "|" + month) || []));
  return out;
}

// ==================================================================
// 2. 权限
// ==================================================================

export const ALL_COUNTRIES = ["DE", "FR", "NL", "PL", "UK"];

export const USERS = {
  analyst_de: { user_id: "analyst_de", display_name: "Anna (Pricing analyst DE)",
    role: "country_analyst", countries: ["DE"], can_see_cost: true },
  analyst_fr: { user_id: "analyst_fr", display_name: "Bruno (Pricing analyst FR)",
    role: "country_analyst", countries: ["FR"], can_see_cost: true },
  manager_eu: { user_id: "manager_eu", display_name: "Carla (Pricing manager EU)",
    role: "pricing_manager", countries: ALL_COUNTRIES, can_see_cost: true },
  sales_de: { user_id: "sales_de", display_name: "Dirk (Sales DE)",
    role: "sales", countries: ["DE"], can_see_cost: false },
};

export function getUser(id) { return USERS[id] || USERS.analyst_de; }

const COST_KEYS = new Set(["unit_cost", "gross_margin", "margin_pct",
  "cogs", "cost_change_pct", "impact_eur"]);

// 不能看成本的角色, 成本相关的键在这里就被删掉
function redact(rows, user) {
  if (user.can_see_cost) return rows;
  return rows.map(r => Object.fromEntries(
    Object.entries(r).filter(([k]) => !COST_KEYS.has(k))));
}

// 强制国家过滤: 调用方传进来的国家先和权限求交集
function scopeRows(user, countries, month) {
  const allowed = countries.filter(c => user.countries.includes(c));
  return rowsFor(allowed, month);
}

export function resolveCountries(user, requested, l = DEFAULT_LANG) {
  if (!requested) return { countries: [...user.countries], denial: null };
  const c = requested.toUpperCase();
  if (!ALL_COUNTRIES.includes(c))
    return { countries: [...user.countries], denial: t(l, "denial_unknown", { code: c }) };
  if (!user.countries.includes(c))
    return { countries: [], denial: t(l, "denial_country",
      { allowed: user.countries.join(", "), asked: c }) };
  return { countries: [c], denial: null };
}

// ==================================================================
// 3. RAG — TF-IDF 检索
// ==================================================================

const STOP = new Set(("a about above after again against all am an and any are as at be " +
  "because been before being below between both but by can cannot could did do does " +
  "doing down during each few for from further had has have having he her here hers " +
  "herself him himself his how i if in into is it its itself me more most must my " +
  "myself no nor not of off on once only or other ought our ours ourselves out over " +
  "own same she should so some such than that the their theirs them themselves then " +
  "there these they this those through to too under until up very was we were what " +
  "when where which while who whom why with would you your yours yourself yourselves"
).split(" "));

const isLatin = s => /^[\u0000-ɏ ]+$/.test(s);
const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// 查询扩展词表预编译: 拉丁字母的词用词边界匹配 (避免 set 命中 opzetten),
// 中日韩字符用子串匹配 (那些语言不分词)。
const GLOSSARY_RULES = Object.entries(LEX.glossary)
  .filter(([k]) => !k.startsWith("_"))
  .map(([k, en]) => ({
    en,
    test: isLatin(k)
      ? (low => new RegExp(`(?<![a-z])${esc(k)}(?![a-z])`).test(low))
      : (low => low.includes(k)),
  }));

export function expandQuery(q) {
  const low = q.toLowerCase();
  const extra = GLOSSARY_RULES.filter(r => r.test(low)).map(r => r.en);
  return extra.length ? q + " " + extra.join(" ") : q;
}

function tokenize(text) {
  const words = (text.toLowerCase().match(/[a-z0-9]{2,}/g) || [])
    .filter(w => !STOP.has(w));
  const grams = [...words];
  for (let i = 0; i + 1 < words.length; i++) grams.push(words[i] + " " + words[i + 1]);
  return grams;
}

class TfIdfIndex {
  constructor(chunks) {
    this.chunks = chunks;
    // 标题重复两次 = 给标题更高权重
    const docs = chunks.map(c => tokenize(
      `${c.title} ${c.heading} ${c.heading} ${c.text}`));

    const df = new Map();
    for (const d of docs) for (const tk of new Set(d)) df.set(tk, (df.get(tk) || 0) + 1);

    this.idf = new Map();
    const n = docs.length;
    for (const [tk, c] of df) this.idf.set(tk, Math.log((1 + n) / (1 + c)) + 1);

    this.vectors = docs.map(d => this._vector(d));
  }

  _vector(tokens) {
    const tf = new Map();
    for (const tk of tokens) tf.set(tk, (tf.get(tk) || 0) + 1);
    const v = new Map();
    let norm = 0;
    for (const [tk, c] of tf) {
      const idf = this.idf.get(tk);
      if (idf === undefined) continue;          // 词表外的词忽略
      const w = (1 + Math.log(c)) * idf;        // sublinear tf
      v.set(tk, w);
      norm += w * w;
    }
    norm = Math.sqrt(norm) || 1;
    for (const [tk, w] of v) v.set(tk, w / norm);
    return v;
  }

  search(user, query, countries, topK = 3, minScore = 0.12) {
    // 先按权限筛掉文档, 再打分 —— 无权的内容不参与检索
    const candidates = this.chunks
      .map((c, i) => ({ c, i }))
      .filter(({ c }) => {
        if (c.audience.length && !c.audience.includes(user.role)) return false;
        if (!c.countries.includes("ALL") &&
            !c.countries.some(x => countries.includes(x))) return false;
        return true;
      });
    if (!candidates.length) return [];

    const qv = this._vector(tokenize(expandQuery(query)));
    const scored = candidates.map(({ c, i }) => {
      let s = 0;
      for (const [tk, w] of qv) {
        const dw = this.vectors[i].get(tk);
        if (dw) s += w * dw;
      }
      return { chunk: c, score: s };
    });

    return scored
      .sort((a, b) => b.score - a.score)
      .slice(0, topK)
      .filter(x => x.score >= minScore)
      .map(x => ({
        chunk_id: x.chunk.chunk_id, doc_id: x.chunk.doc_id,
        title: x.chunk.title, heading: x.chunk.heading,
        updated: x.chunk.updated, text: x.chunk.text,
        score: Math.round(x.score * 1000) / 1000,
        citation: `${x.chunk.doc_id} · ${x.chunk.title} · ${x.chunk.heading}`,
      }));
  }
}

const INDEX = new TfIdfIndex(DATA.policy_chunks);
export function searchPolicies(user, query, countries, topK = 3) {
  return INDEX.search(user, query, countries, topK);
}

// ==================================================================
// 4. 分析工具
// ==================================================================

const THRESHOLDS = {
  large_price_change: 0.20,
  cost_not_passed_on: 0.05,
  country_corridor: 0.15,
};

const TIER_MIN_MARGIN = {
  "Genuine": 0.14, "A-brand": 0.20, "Third party": 0.24, "Own brand": 0.28,
};

const r2 = x => Math.round(x * 100) / 100;
const pct = x => `${x >= 0 ? "+" : ""}${(x * 100).toFixed(1)}%`;  // 模板里不再写 %

// ---- 毛利分解 ----
export function marginBridge(user, countries, category, monthFrom, monthTo,
                             l = DEFAULT_LANG) {
  const pick = rows => {
    const m = new Map();
    for (const r of rows) {
      if (category && r.category !== category) continue;
      m.set(r.sku + "|" + r.country, r);
    }
    return m;
  };
  const base = pick(scopeRows(user, countries, monthFrom));
  const curr = pick(scopeRows(user, countries, monthTo));

  if (!base.size || !curr.size) {
    return { tool: "margin_bridge", rows: [], summary: null,
      evidence: [], note: t(l, "no_data") };
  }

  let priceEff = 0, costEff = 0, volEff = 0;
  let gm0 = 0, gm1 = 0, rev0 = 0, rev1 = 0;
  const perSku = [];

  for (const [k, c] of curr) {
    const b = base.get(k);
    if (!b) continue;
    const pe = c.qty * (c.net_price - b.net_price);
    const ce = c.qty * (b.unit_cost - c.unit_cost);
    const ve = (c.qty - b.qty) * (b.net_price - b.unit_cost);
    priceEff += pe; costEff += ce; volEff += ve;
    gm0 += b.qty * (b.net_price - b.unit_cost);
    gm1 += c.qty * (c.net_price - c.unit_cost);
    rev0 += b.qty * b.net_price;
    rev1 += c.qty * c.net_price;
    perSku.push({ sku: c.sku, country: c.country, name: c.name,
      price_effect: r2(pe), cost_effect: r2(ce), volmix_effect: r2(ve),
      total_effect: r2(pe + ce + ve) });
  }

  let gmNew = 0, gmLost = 0;
  for (const [k, c] of curr) if (!base.has(k)) gmNew += c.qty * (c.net_price - c.unit_cost);
  for (const [k, b] of base) if (!curr.has(k)) gmLost += b.qty * (b.net_price - b.unit_cost);

  perSku.sort((a, b) => a.total_effect - b.total_effect);

  const summary = {
    month_from: monthFrom, month_to: monthTo, countries,
    category: category || t(l, "all_categories"),
    gross_margin_from: r2(gm0), gross_margin_to: r2(gm1),
    gross_margin_change: r2(gm1 - gm0),
    margin_pct_from: rev0 ? r2(gm0 / rev0 * 100) : null,
    margin_pct_to: rev1 ? r2(gm1 / rev1 * 100) : null,
    price_effect: r2(priceEff), cost_effect: r2(costEff), volmix_effect: r2(volEff),
    new_products_effect: r2(gmNew), lost_products_effect: r2(-gmLost),
    n_products: perSku.length,
  };

  return { tool: "margin_bridge", rows: perSku.slice(0, 10), summary,
    evidence: [{ type: "query", detail: t(l, "ev_margin", {
      m0: monthFrom, m1: monthTo, countries: countries.join(","),
      category: category || t(l, "all_categories"), n: perSku.length }) }],
    note: "" };
}

// ---- 异常检测 ----
function medianListPrices(month) {
  const bySku = new Map();
  // 各国中位数要看所有国家 (只用于比较, 不返回他国明细)
  for (const r of ROWS) {
    if (r.month !== month) continue;
    if (!bySku.has(r.sku)) bySku.set(r.sku, []);
    bySku.get(r.sku).push(r.list_price);
  }
  const out = new Map();
  for (const [sku, v] of bySku) {
    if (v.length < 3) continue;
    const s = [...v].sort((a, b) => a - b);
    const mid = s.length >> 1;
    out.set(sku, s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2);
  }
  return out;
}

export function findAnomalies(user, countries, month, prevMonth, limit = 15,
                              l = DEFAULT_LANG) {
  if (!user.can_see_cost) {
    return { tool: "find_anomalies", rows: [], summary: {},
      evidence: [], note: t(l, "no_cost_permission") };
  }

  const rows = scopeRows(user, countries, month);
  const prev = new Map(scopeRows(user, countries, prevMonth)
    .map(r => [r.sku + "|" + r.country, r]));
  const medians = medianListPrices(month);

  // 同类别同国家里最贵的那个当作"整套"
  const kit = new Map();
  for (const r of rows) {
    const k = r.category + "|" + r.country;
    if (!kit.has(k) || r.net_price > kit.get(k).net_price) kit.set(k, r);
  }

  const findings = [];
  for (const r of rows) {
    const margin = r.net_price - r.unit_cost;
    const marginPct = r.net_price ? margin / r.net_price : 0;
    const impact = margin * r.qty;
    const p = prev.get(r.sku + "|" + r.country);
    const flags = [];

    if (r.net_price < r.unit_cost)
      flags.push(["below cost", t(l, "d_below_cost"), "POL-002"]);

    const minM = TIER_MIN_MARGIN[r.tier];
    if (minM !== undefined && marginPct >= 0 && marginPct < minM) {
      flags.push(["below minimum margin", t(l, "d_below_min_margin", {
        pct: (marginPct * 100).toFixed(1), tier: r.tier,
        min: (minM * 100).toFixed(0) }), "POL-002"]);
    }

    if (p && p.net_price) {
      const chg = (r.net_price - p.net_price) / p.net_price;
      if (Math.abs(chg) > THRESHOLDS.large_price_change) {
        flags.push(["large price change",
          t(l, "d_price_change", { pct: pct(chg) }), "POL-003"]);
      }
      if (p.unit_cost) {
        const costChg = (r.unit_cost - p.unit_cost) / p.unit_cost;
        if (costChg > THRESHOLDS.cost_not_passed_on && Math.abs(chg) < 0.005) {
          flags.push(["cost not passed on",
            t(l, "d_cost_not_passed", { pct: pct(costChg) }), "POL-003"]);
        }
      }
    }

    const med = medians.get(r.sku);
    if (med) {
      const dev = (r.list_price - med) / med;
      if (Math.abs(dev) > THRESHOLDS.country_corridor) {
        flags.push(["outside country corridor",
          t(l, "d_corridor", { pct: pct(dev) }), "POL-005"]);
      }
    }

    const k = kit.get(r.category + "|" + r.country);
    if (k && k.sku !== r.sku && r.net_price > k.net_price * 0.9
        && r.unit_cost < k.unit_cost * 0.5) {
      flags.push(["range inconsistency",
        t(l, "d_range", { sku: k.sku }), "POL-004"]);
    }

    for (const [flag, detail, policy] of flags) {
      findings.push({ sku: r.sku, name: r.name, category: r.category,
        country: r.country, flag, detail,
        net_price: r2(r.net_price), unit_cost: r2(r.unit_cost),
        margin_pct: Math.round(marginPct * 1000) / 10,
        qty: r.qty, impact_eur: r2(impact), policy });
    }
  }

  // 按财务影响排序: 先看最值钱的问题
  findings.sort((a, b) => Math.abs(b.impact_eur) - Math.abs(a.impact_eur));

  const byFlag = {};
  for (const f of findings) byFlag[f.flag] = (byFlag[f.flag] || 0) + 1;

  return { tool: "find_anomalies", rows: findings.slice(0, limit),
    summary: { month, countries, total_findings: findings.length,
      by_flag: byFlag, thresholds: THRESHOLDS },
    evidence: [{ type: "query", detail: t(l, "ev_anomaly", {
      month, prev: prevMonth, countries: countries.join(","), n: rows.length }) }],
    note: "" };
}

// ---- 产品概览 ----
export function productOverview(user, countries, sku, month, l = DEFAULT_LANG) {
  const want = sku.toUpperCase();
  let rows = scopeRows(user, countries, month).filter(r => r.sku === want);
  if (!rows.length) {
    return { tool: "product_overview", rows: [], summary: { sku: want },
      evidence: [], note: t(l, "product_not_found", { sku: want }) };
  }
  rows = rows.map(r => {
    const m = r.net_price - r.unit_cost;
    return { sku: r.sku, name: r.name, tier: r.tier, country: r.country,
      month: r.month, list_price: r2(r.list_price), net_price: r2(r.net_price),
      unit_cost: r2(r.unit_cost), gross_margin: r2(m),
      margin_pct: Math.round(m / r.net_price * 1000) / 10 };
  });
  rows = redact(rows, user);
  const p = PRODUCT_BY_SKU.get(want);
  return { tool: "product_overview", rows,
    summary: { sku: want, month, name: p.name, tier: p.tier },
    evidence: [{ type: "query", detail: t(l, "ev_product", {
      sku: want, month, countries: countries.join(",") }) }],
    note: "" };
}

// ==================================================================
// 5. 路由
// ==================================================================

const SKU_RE = /\bKP-?\s?(\d{5})\b/i;

export function detectCountry(text) {
  // 两字母代码必须大写。荷兰语里 "de" 是冠词,
  // 小写匹配会把每一个荷兰语问题都当成在问德国。
  for (const code of ALL_COUNTRIES) {
    if (new RegExp(`(?<![A-Za-z])${code}(?![A-Za-z])`).test(text)) return code;
  }
  const low = text.toLowerCase();
  for (const [code, names] of Object.entries(LEX.country_names)) {
    for (const n of names) {
      if (isLatin(n)) {
        if (new RegExp(`(?<![a-z])${esc(n)}(?![a-z])`).test(low)) return code;
      } else if (low.includes(n)) return code;
    }
  }
  return null;
}

export function detectCategory(text) {
  const low = text.toLowerCase();
  let best = null;
  for (const [cat, words] of Object.entries(LEX.category_aliases))
    for (const w of words)
      if (low.includes(w) && (!best || w.length > best[1])) best = [cat, w.length];
  return best ? best[0] : null;
}

export function detectMonths(text) {
  const low = text.toLowerCase();
  const found = new Set();
  for (const m of MONTHS) if (low.includes(m)) found.add(m);
  for (const [name, num] of Object.entries(LEX.month_names))
    if (new RegExp(`(?<![a-z])${esc(name)}(?![a-z])`).test(low) || low.includes(name))
      for (const m of MONTHS) if (m.endsWith("-" + num)) found.add(m);
  const f = [...found].sort();
  if (f.length >= 2) return [f[f.length - 2], f[f.length - 1]];
  if (f.length === 1) {
    const i = MONTHS.indexOf(f[0]);
    return [i > 0 ? MONTHS[i - 1] : MONTHS[0], f[0]];
  }
  return [MONTHS[MONTHS.length - 2], MONTHS[MONTHS.length - 1]];
}

// 这两类分析要同时查采购系统和竞品采集, 插件的内置数据里没有这些源。
// 与其糊弄一个答案, 不如明确说"去切后端"。
const REPRICING_WORDS = ["pass on", "passed on", "not passed", "overdue", "backlog",
  "repric", "cost increase", "doorberekend", "doorberekenen", "achterstand",
  "传导", "调价", "积压", "逾期"];
const COMPETITIVE_WORDS = ["competitor", "competitive", "price index",
  "concurrent", "concurrentie", "marktprijs", "竞品", "竞争", "对手", "市场价"];

export function route(text) {
  const low = text.toLowerCase();
  if (SKU_RE.test(text)) return "product";
  // 政策问题经常带着指标词 ("minimum margin 是多少"), 不先判断会被数据工具抢走
  if ((LEX.policy_phrases || []).some(w => low.includes(w))) return "policy";
  if (COMPETITIVE_WORDS.some(w => low.includes(w))) return "competitive";
  if (REPRICING_WORDS.some(w => low.includes(w))) return "repricing";
  if (LEX.anomaly_words.some(w => low.includes(w))) return "anomalies";
  if (LEX.margin_words.some(w => low.includes(w))) return "margin_bridge";
  return "policy";
}

// ==================================================================
// 6. 收集证据 + 生成回答
// ==================================================================

export function gather(user, question, l = DEFAULT_LANG) {
  const { countries, denial } = resolveCountries(user, detectCountry(question), l);
  if (denial) {
    return { intent: "denied", denial, question, countries: [],
      tool: null, policies: [] };
  }

  const intent = route(question);
  const [mPrev, mCurr] = detectMonths(question);
  const category = detectCategory(question);
  let tool = null;

  // 内置数据里没有采购系统和竞品数据, 老实说明, 不编答案
  if (intent === "repricing" || intent === "competitive") {
    return { intent, question, countries, category,
      month_prev: mPrev, month_curr: mCurr, tool: null,
      policies: [], denial: null, needsBackend: true };
  }

  if (intent === "margin_bridge")
    tool = marginBridge(user, countries, category, mPrev, mCurr, l);
  else if (intent === "anomalies")
    tool = findAnomalies(user, countries, mCurr, mPrev, 15, l);
  else if (intent === "product")
    tool = productOverview(user, countries, "KP-" + question.match(SKU_RE)[1], mCurr, l);

  const policies = searchPolicies(user, question, countries, 3);
  return { intent, question, countries, category,
    month_prev: mPrev, month_curr: mCurr, tool, policies, denial: null };
}

const FLAG_KEYS = {
  "below cost": "flag_below_cost",
  "below minimum margin": "flag_below_min_margin",
  "large price change": "flag_large_price_change",
  "cost not passed on": "flag_cost_not_passed_on",
  "outside country corridor": "flag_outside_corridor",
  "range inconsistency": "flag_range_inconsistency",
};
const flagLabel = (l, f) => FLAG_KEYS[f] ? t(l, FLAG_KEYS[f]) : f;

function eur(x) {
  if (x === null || x === undefined) return "n/a";
  const s = Math.abs(x).toLocaleString("en-US", { maximumFractionDigits: 0 });
  return (x < 0 ? "-" : "") + "€" + s;
}

export function renderTemplate(user, ev, l = DEFAULT_LANG) {
  if (ev.denial) return ev.denial;
  if (ev.needsBackend) return t(l, "needs_backend");
  const tool = ev.tool;
  const parts = [];

  if (tool && tool.tool === "margin_bridge" && tool.summary) {
    const s = tool.summary;
    parts.push(
      `**${s.category} · ${s.countries.join(",")} · ${s.month_from} → ${s.month_to}**\n\n` +
      t(l, "margin_line", {
        from: eur(s.gross_margin_from), to: eur(s.gross_margin_to),
        change: eur(s.gross_margin_change),
        p0: s.margin_pct_from, p1: s.margin_pct_to }) + "\n\n" +
      `| ${t(l, "h_effect")} | ${t(l, "h_amount")} |\n|---|---|\n` +
      `| ${t(l, "price_effect")} | ${eur(s.price_effect)} |\n` +
      `| ${t(l, "cost_effect")} | ${eur(s.cost_effect)} |\n` +
      `| ${t(l, "volmix_effect")} | ${eur(s.volmix_effect)} |\n` +
      `| ${t(l, "total")} | ${eur(s.gross_margin_change)} |`);
    const worst = tool.rows.filter(r => r.total_effect < 0).slice(0, 3);
    if (worst.length) {
      parts.push(t(l, "largest_impact") + "\n" +
        worst.map(r =>
          `- ${r.sku} ${r.name}${t(l, "kv_sep")}${eur(r.total_effect)}`).join("\n"));
    }
  } else if (tool && tool.tool === "find_anomalies") {
    const s = tool.summary;
    if (!tool.rows.length) {
      parts.push(tool.note || t(l, "no_anomalies", { month: s.month }));
    } else {
      const counts = Object.entries(s.by_flag)
        .map(([k, v]) => t(l, "count_item", { label: flagLabel(l, k), n: v }))
        .join(t(l, "list_sep"));
      // 只看一个国家时省掉国家列, 窄面板里省地方
      const multi = s.countries.length > 1;
      const head = multi
        ? `| ${t(l, "h_sku")} | ${t(l, "h_country")} | ${t(l, "h_type")} | ` +
          `${t(l, "h_detail")} | ${t(l, "h_impact")} |\n|---|---|---|---|---|\n`
        : `| ${t(l, "h_sku")} | ${t(l, "h_type")} | ${t(l, "h_detail")} | ` +
          `${t(l, "h_impact")} |\n|---|---|---|---|\n`;
      parts.push(
        t(l, "anomaly_line", { month: s.month, countries: s.countries.join(","),
          n: s.total_findings, counts }) + "\n\n" + head +
        tool.rows.slice(0, 8).map(r =>
          `| ${r.sku} |` + (multi ? ` ${r.country} |` : "") +
          ` ${flagLabel(l, r.flag)} | ${r.detail} | ${eur(r.impact_eur)} |`
        ).join("\n"));
      const refs = [...new Set(tool.rows.map(r => r.policy))].sort();
      if (refs.length) parts.push(t(l, "rules_applied") + refs.join(t(l, "list_sep")));
    }
  } else if (tool && tool.tool === "product_overview") {
    if (!tool.rows.length) {
      parts.push(tool.note);
    } else {
      const s = tool.summary;
      const head = `| ${t(l, "h_country")} | ${t(l, "h_list_price")} | ${t(l, "h_net_price")} |`
        + (user.can_see_cost ? ` ${t(l, "h_cost")} | ${t(l, "h_margin_pct")} |` : "");
      const sep = "|---|---|---|" + (user.can_see_cost ? "---|---|" : "");
      const lines = tool.rows.map(r => {
        let line = `| ${r.country} | €${r.list_price} | €${r.net_price} |`;
        if (user.can_see_cost) line += ` €${r.unit_cost} | ${r.margin_pct}% |`;
        return line;
      });
      parts.push(t(l, "product_header", {
        sku: s.sku, name: s.name, tier: s.tier, month: s.month }) + "\n\n" +
        [head, sep, ...lines].join("\n"));
    }
  }

  // 政策摘录只在真的相关时才贴: 问的就是政策一定贴, 问数据时只有高分才贴
  const show = ev.intent === "policy"
    ? ev.policies : ev.policies.filter(p => p.score >= 0.20);
  for (const p of show.slice(0, 2)) {
    const snippet = p.text.replace(/\s+/g, " ").slice(0, 420);
    parts.push(`${t(l, "relevant_policy")}\n\n> ${snippet}…\n\n` +
      t(l, "source_line", { citation: p.citation, updated: p.updated }));
  }

  if (!parts.length) {
    return t(l, "fallback") + "\n" +
      examplesFor(l).map(e => `- ${e}`).join("\n");
  }

  const srcs = [];
  if (tool && tool.evidence)
    srcs.push(...tool.evidence.map(e => t(l, "src_query", { detail: e.detail })));
  srcs.push(...show.slice(0, 2).map(p => t(l, "src_doc", { citation: p.citation })));
  if (srcs.length) parts.push("---\n" + srcs.map(s => `- ${s}`).join("\n"));

  return parts.join("\n\n");
}

export function answer(user, question, l = DEFAULT_LANG) {
  const ev = gather(user, question, l);
  return {
    answer: ev.denial ? ev.denial : renderTemplate(user, ev, l),
    intent: ev.intent,
    backend: "bundled",
    lang: lang_(l),
    countries: ev.countries,
    tool: ev.tool,
    policies: ev.policies.map(p => ({ citation: p.citation, score: p.score,
      doc_id: p.doc_id, heading: p.heading })),
  };
}
