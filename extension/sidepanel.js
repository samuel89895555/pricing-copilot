// 侧边栏界面。
// MV3 的 CSP 不允许内联脚本和内联事件, 所以所有逻辑都在这个文件里。

import { USERS, getUser, answer, examplesFor, ui, LANGUAGES, DEFAULT_LANG }
  from "./engine.js";

const $ = id => document.getElementById(id);
const log = $("log"), who = $("who"), langSel = $("lang"), scope = $("scope");
const form = $("form"), qbox = $("q"), sendBtn = $("send");
const settings = $("settings"), source = $("source"), apiUrl = $("apiUrl"),
      apiRow = $("apiRow");

let LANG = DEFAULT_LANG;

// ---------- 设置的保存与读取 ----------
const DEFAULTS = { user_id: "analyst_de", source: "bundled",
                   api: "http://127.0.0.1:8000", lang: DEFAULT_LANG };

async function loadPrefs() {
  try { return { ...DEFAULTS, ...(await chrome.storage.local.get(DEFAULTS)) }; }
  catch { return { ...DEFAULTS }; }          // 在普通网页里预览时没有 chrome.storage
}
async function savePrefs(patch) {
  try { await chrome.storage.local.set(patch); } catch { /* 忽略 */ }
}

// ---------- 极简 markdown 渲染 ----------
function esc(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
function inline(s) {
  return esc(s)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`(.+?)`/g, "<code>$1</code>");
}
function md(src) {
  const lines = src.split("\n");
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const isRow = /^\|.*\|$/.test(line.trim());
    const isSep = /^\|[\s\-:|]+\|$/.test((lines[i + 1] || "").trim());
    if (isRow && isSep) {
      const head = line.trim().slice(1, -1).split("|");
      i += 2;
      const body = [];
      while (i < lines.length && /^\|.*\|$/.test(lines[i].trim())) {
        body.push(lines[i].trim().slice(1, -1).split("|"));
        i++;
      }
      out.push('<div class="tablewrap"><table><thead><tr>' +
        head.map(c => `<th>${inline(c.trim())}</th>`).join("") +
        "</tr></thead><tbody>" +
        body.map(r => "<tr>" + r.map(c => `<td>${inline(c.trim())}</td>`).join("") +
          "</tr>").join("") +
        "</tbody></table></div>");
      continue;
    }
    if (line.trim() === "---") { out.push("<hr>"); i++; continue; }
    if (line.startsWith("> ")) {
      const buf = [];
      while (i < lines.length && lines[i].startsWith("> ")) { buf.push(lines[i].slice(2)); i++; }
      out.push(`<blockquote>${inline(buf.join(" "))}</blockquote>`);
      continue;
    }
    if (line.startsWith("- ")) {
      const buf = [];
      while (i < lines.length && lines[i].startsWith("- ")) { buf.push(lines[i].slice(2)); i++; }
      out.push("<ul>" + buf.map(b => `<li>${inline(b)}</li>`).join("") + "</ul>");
      continue;
    }
    if (line.trim() === "") { i++; continue; }
    const buf = [];
    while (i < lines.length && lines[i].trim() !== "" && !lines[i].startsWith("- ")
           && !lines[i].startsWith("> ") && !/^\|/.test(lines[i].trim())
           && lines[i].trim() !== "---") { buf.push(lines[i]); i++; }
    out.push(`<p>${inline(buf.join(" "))}</p>`);
  }
  return out.join("");
}

// ---------- 气泡 ----------
function bubble(text, mine, meta) {
  const d = document.createElement("div");
  d.className = "msg" + (mine ? " me" : "");
  const label = document.createElement("div");
  label.className = "who";
  label.textContent = mine ? ui(LANG, "you") : ui(LANG, "assistant");
  d.appendChild(label);
  const body = document.createElement("div");
  if (mine) body.textContent = text; else body.innerHTML = md(text);
  d.appendChild(body);
  if (meta) d.appendChild(meta);
  log.appendChild(d);
  d.scrollIntoView({ behavior: "smooth", block: "end" });
  return d;
}

function metaBar(r) {
  const pills = [];
  if (r.intent) pills.push("intent: " + r.intent);
  if (r.countries?.length) pills.push("scope: " + r.countries.join(","));
  if (r.backend) pills.push("source: " + r.backend);
  (r.policies || []).forEach(p => pills.push(`${p.doc_id} (${p.score})`));
  const d = document.createElement("div");
  d.className = "meta";
  for (const p of pills) {
    const s = document.createElement("span");
    s.className = "pill";
    s.textContent = p;
    d.appendChild(s);
  }
  return d;
}

// ---------- 提问 ----------
async function askLocalApi(question, userId, base, lang) {
  let res;
  try {
    res = await fetch(base.replace(/\/+$/, "") + "/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, user_id: userId, lang }),
    });
  } catch (e) {
    // 真正连不上: 服务没起、端口不对、被防火墙挡了
    const err = new Error(e.message);
    err.unreachable = true;
    throw err;
  }
  if (!res.ok) {
    // 连上了但服务端报错。把服务端的说明带出来, 不然只看到一个光秃秃的 500。
    let detail = "";
    try { detail = (await res.text()).slice(0, 400); } catch { /* 忽略 */ }
    throw new Error(`HTTP ${res.status}${detail ? " — " + detail : ""}`);
  }
  return res.json();
}

async function ask(question) {
  bubble(question, true);
  qbox.value = "";
  sendBtn.disabled = true;

  const pending = bubble("…", false);
  pending.querySelector("div:last-child").className = "typing";

  try {
    let data;
    if (source.value === "local") {
      data = await askLocalApi(question, who.value, apiUrl.value, LANG);
    } else {
      // 内置模式: 全部在本地算, 不发任何网络请求
      data = answer(getUser(who.value), question, LANG);
    }
    pending.remove();
    bubble(data.answer, false, metaBar(data));
  } catch (e) {
    pending.remove();
    // 分清两件事: 连不上后端, 还是后端自己报错了
    let hint;
    if (source.value !== "local") hint = ui(LANG, "error_generic");
    else if (e.unreachable) hint = ui(LANG, "error_local");
    else hint = ui(LANG, "error_server");
    bubble(`${hint}\n\n\`${e.message}\``, false);
  } finally {
    sendBtn.disabled = false;
    qbox.focus();
  }
}

// ---------- 按语言重绘界面 ----------
function paintScope() {
  const u = getUser(who.value);
  scope.innerHTML = ui(LANG, "scope")
    .replace("{role}", esc(u.role))
    .replace("{countries}", esc(u.countries.join(", ")))
    .replace("{cost}", ui(LANG, u.can_see_cost ? "cost_visible" : "cost_hidden"));
}

function paintExamples() {
  const ex = $("examples");
  ex.innerHTML = "";
  for (const text of examplesFor(LANG)) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    b.addEventListener("click", () => ask(text));
    ex.appendChild(b);
  }
}

function paintChrome() {
  document.documentElement.lang = LANG;
  for (const el of document.querySelectorAll("[data-i18n]"))
    el.textContent = ui(LANG, el.dataset.i18n);
  qbox.placeholder = ui(LANG, "placeholder");
  $("settingsBtn").title = ui(LANG, "settings");
  $("settingsBtn").setAttribute("aria-label", ui(LANG, "settings"));
  paintScope();
  paintExamples();
}

// ---------- 启动 ----------
(async function init() {
  const prefs = await loadPrefs();
  LANG = prefs.lang;

  for (const u of Object.values(USERS)) {
    const o = document.createElement("option");
    o.value = u.user_id;
    o.textContent = u.display_name;
    who.appendChild(o);
  }
  who.value = prefs.user_id;
  who.addEventListener("change", () => {
    paintScope();
    savePrefs({ user_id: who.value });
  });

  for (const { code, label } of LANGUAGES) {
    const o = document.createElement("option");
    o.value = code;
    o.textContent = label;
    langSel.appendChild(o);
  }
  langSel.value = LANG;
  langSel.addEventListener("change", () => {
    LANG = langSel.value;
    paintChrome();
    savePrefs({ lang: LANG });
  });

  source.value = prefs.source;
  apiUrl.value = prefs.api;
  apiRow.hidden = source.value !== "local";
  source.addEventListener("change", () => {
    apiRow.hidden = source.value !== "local";
    savePrefs({ source: source.value });
  });
  apiUrl.addEventListener("change", () => savePrefs({ api: apiUrl.value }));

  $("settingsBtn").addEventListener("click", () => {
    settings.hidden = !settings.hidden;
  });

  form.addEventListener("submit", e => {
    e.preventDefault();
    const v = qbox.value.trim();
    if (v) ask(v);
  });

  paintChrome();
  bubble(ui(LANG, "greeting"), false);
})();
