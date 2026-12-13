// JS 引擎的测试, 和 tests/test_eval.py 一一对应。
// 运行:  node extension/test_engine.mjs
import * as E from "./engine.js";

const ALL = ["DE", "FR", "NL", "PL", "UK"];
let pass = 0, fail = 0;
const ok = (name, cond, msg = "") => {
  if (cond) { pass++; console.log(`  PASS  ${name}`); }
  else { fail++; console.log(`  FAIL  ${name}${msg ? ": " + msg : ""}`); }
};

// 1. 权限
{
  const u = E.getUser("analyst_de");
  const r = E.answer(u, "Show me the margin in France");
  ok("analyst_cannot_read_other_country",
     r.intent === "denied" && !r.countries.includes("FR"));
}
{
  const u = E.getUser("sales_de");
  const rows = E.productOverview(u, ["DE"], "KP-10007", "2026-11").rows;
  ok("sales_cannot_see_cost",
     rows.length > 0 && rows.every(r => !("unit_cost" in r) && !("margin_pct" in r)));
}
{
  const res = E.findAnomalies(E.getUser("sales_de"), ["DE"], "2026-11", "2026-10");
  ok("sales_cannot_run_anomaly_check", res.rows.length === 0 && res.note.includes("权限"));
}
{
  const hits = E.searchPolicies(E.getUser("sales_de"), "minimum margin by tier", ["DE"]);
  ok("sales_cannot_retrieve_internal_margin_policy",
     hits.every(h => h.doc_id !== "POL-002"));
}
{
  const res = E.findAnomalies(E.getUser("manager_eu"), ALL, "2026-11", "2026-10", 50);
  ok("manager_sees_all_countries", new Set(res.rows.map(r => r.country)).size > 1);
}

// 2. 检索
{
  const cases = [
    ["who approves a 12% extra discount", "POL-001"],
    ["12% 的额外折扣需要谁批准？", "POL-001"],
    ["what is the minimum margin for own brand", "POL-002"],
    ["自有品牌的最低毛利是多少？", "POL-002"],
    ["supplier raised the cost, how long do we have", "POL-003"],
    ["成本涨了多久之内必须调价？", "POL-003"],
    ["can an accessory cost more than the kit", "POL-004"],
    ["配件可以比整套贵吗？", "POL-004"],
    ["how far can a country price differ from the median", "POL-005"],
    ["when is the margin bridge published", "POL-006"],
  ];
  const u = E.getUser("analyst_de");
  const misses = cases.filter(([q, want]) =>
    !E.searchPolicies(u, q, ["DE"], 3).some(h => h.doc_id === want))
    .map(([q, want]) => `${q} -> ${want}`);
  ok("retrieval_hits_right_document", misses.length === 0, misses.join(" | "));
}
{
  const u = E.getUser("analyst_de");
  ok("refuses_when_nothing_relevant",
     E.searchPolicies(u, "今天天气怎么样", ["DE"]).length === 0 &&
     E.searchPolicies(u, "who won the world cup", ["DE"]).length === 0);
}

// 3. 计算
{
  const u = E.getUser("manager_eu");
  const bad = [];
  for (const cat of [null, "Camera kits and monitors", "Work lighting"]) {
    const s = E.marginBridge(u, ALL, cat, "2026-10", "2026-11").summary;
    const total = s.price_effect + s.cost_effect + s.volmix_effect;
    if (Math.abs(total - s.gross_margin_change) > 1.0)
      bad.push(`${cat}: ${total} != ${s.gross_margin_change}`);
  }
  ok("margin_bridge_adds_up", bad.length === 0, bad.join("; "));
}
{
  const s = E.marginBridge(E.getUser("analyst_de"), ["DE"],
    "Camera kits and monitors", "2026-10", "2026-11").summary;
  ok("cost_shock_shows_as_cost_effect",
     s.gross_margin_change < 0 && s.cost_effect < 0 &&
     Math.abs(s.cost_effect) > Math.abs(s.volmix_effect) * 3);
}
{
  const res = E.findAnomalies(E.getUser("manager_eu"), ALL, "2026-11", "2026-10", 100);
  const flags = new Set(res.rows.map(r => r.flag));
  const want = ["below cost", "cost not passed on", "large price change",
    "outside country corridor", "range inconsistency", "below minimum margin"];
  const missing = want.filter(w => !flags.has(w));
  ok("all_anomaly_types_are_found", missing.length === 0, missing.join(", "));
}
{
  const rows = E.findAnomalies(E.getUser("manager_eu"), ALL, "2026-11", "2026-10", 20).rows;
  const imp = rows.map(r => Math.abs(r.impact_eur));
  ok("anomalies_sorted_by_impact",
     imp.every((v, i) => i === 0 || imp[i - 1] >= v));
}

// 4. 路由
ok("routing",
   E.route("为什么毛利下降了") === "margin_bridge" &&
   E.route("这个月有哪些价格异常") === "anomalies" &&
   E.route("KP-10007 多少钱") === "product" &&
   E.route("谁可以批准折扣") === "policy");

ok("entity_detection",
   E.detectCountry("margin in Germany") === "DE" &&
   E.detectCountry("法国的价格") === "FR" &&
   E.detectCountry("no country here") === null &&
   E.detectCategory("摄像头类的毛利") === "Camera kits and monitors" &&
   E.detectCategory("work lamp prices") === "Work lighting");

// 5. 回答不能泄露越权数据
{
  const u = E.getUser("analyst_de");
  const leaks = [];
  for (const q of ["这个月有哪些价格异常？", "为什么毛利下降了？", "KP-10007 的价格"]) {
    const text = E.answer(u, q).answer;
    for (const c of ["FR", "NL", "PL", "UK"])
      if (text.includes(`| ${c} |`)) leaks.push(`${q} -> ${c}`);
  }
  ok("answer_never_leaks_other_country", leaks.length === 0, leaks.join("; "));
}


// 6. 多语言
{
  const cases = [
    // 荷兰语里 "de" 是冠词, 不能被当成德国
    ["Waarom daalde de marge op camera's in november?", null],
    ["Wat is de prijs van KP-10007?", null],
    ["Welke prijsafwijkingen zijn er deze maand?", null],
    ["De marge in Duitsland", "DE"],
    ["margin in Germany", "DE"],
    ["marge in DE", "DE"],
    ["法国的价格", "FR"],
    ["no country here", null],
  ];
  const bad = cases.filter(([q, want]) => E.detectCountry(q) !== want)
    .map(([q, want]) => `${q} -> ${E.detectCountry(q)} (want ${want})`);
  ok("country_detection_handles_dutch_article", bad.length === 0, bad.join(" | "));
}
{
  const cases = [
    ["Waarom daalde de marge op camera's in november?", "margin_bridge"],
    ["Welke prijsafwijkingen zijn er deze maand?", "anomalies"],
    ["Wie keurt een extra korting van 12% goed?", "policy"],
    ["Wat is de prijs en marge van KP-10007?", "product"],
    ["Why did the margin drop?", "margin_bridge"],
    ["What anomalies are there?", "anomalies"],
  ];
  const bad = cases.filter(([q, want]) => E.route(q) !== want)
    .map(([q, want]) => `${q} -> ${E.route(q)} (want ${want})`);
  ok("routing_en_nl", bad.length === 0, bad.join(" | "));
}
{
  const cases = [
    ["Wie keurt een extra korting van 12% goed?", "POL-001"],
    ["Wat is de minimummarge voor eigen merk?", "POL-002"],
    ["Hoe snel moeten we reageren na een kostenstijging?", "POL-003"],
    ["Mag een accessoire meer kosten dan de set?", "POL-004"],
    ["Hoeveel mag een prijs afwijken van de mediaan?", "POL-005"],
  ];
  const u = E.getUser("analyst_de");
  const bad = cases.filter(([q, want]) =>
    !E.searchPolicies(u, q, ["DE"], 3).some(h => h.doc_id === want))
    .map(([q, want]) => `${q} -> ${want}`);
  ok("retrieval_dutch", bad.length === 0, bad.join(" | "));
}
{
  // 每种语言的示例问题都要跑出有内容的回答, 不能落到兜底文案
  const u = E.getUser("manager_eu");
  const bad = [];
  for (const { code } of E.LANGUAGES)
    for (const q of E.examplesFor(code)) {
      const a = E.answer(u, q, code).answer;
      if (a.length < 60 || a.includes(E.t(code, "fallback").split("\n")[0]))
        bad.push(`${code}: ${q}`);
    }
  ok("examples_answer_in_every_language", bad.length === 0, bad.join(" | "));
}
{
  // 三种语言的文案键必须齐全
  const missing = [];
  const ref = Object.keys(E.t("zh", "__all__") === "__all__" ? {} : {});
  for (const { code } of E.LANGUAGES) {
    for (const k of ["margin_line", "anomaly_line", "no_cost_permission",
                     "denial_country", "list_sep", "kv_sep", "product_header"])
      if (E.t(code, k) === k) missing.push(`${code}.${k}`);
    if (!E.examplesFor(code).length) missing.push(`${code}.examples`);
    if (!E.ui(code, "send") || E.ui(code, "send") === "send") missing.push(`${code}.ui.send`);
  }
  ok("all_languages_complete", missing.length === 0, missing.join(", "));
}
{
  // 渲染结果里不能混进别的语言 (抽查几个标志词)
  const u = E.getUser("manager_eu");
  const bad = [];
  const nl = E.answer(u, "Welke prijsafwijkingen zijn er deze maand?", "nl").answer;
  if (/异常|毛利|数据查询/.test(nl)) bad.push("nl 里混入中文");
  if (nl.includes("%%")) bad.push("nl 百分号重复");
  const en = E.answer(u, "What price anomalies are there this month?", "en").answer;
  if (/异常|毛利|数据查询/.test(en)) bad.push("en 里混入中文");
  if (en.includes("%%")) bad.push("en 百分号重复");
  ok("no_language_bleed", bad.length === 0, bad.join("; "));
}

console.log(`\n${pass}/${pass + fail} 通过`);
process.exit(fail ? 1 : 0);
