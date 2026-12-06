#!/usr/bin/env python3
"""本地 Web UI 的静态资源（v0.7.0 门面）。

**为什么把 HTML/CSS/JS 写成 Python 字符串而不是独立文件**

打包成单文件二进制（PyInstaller）时，任何独立资源都要在 ``dsai.spec`` 里
登记 ``datas``，漏一个就是「源码能跑、发布版白屏」。这层界面一共就三个
文件，直接放进模块里最省事，也不会被漏打包。

**为什么没有构建链**

不引入 node/npm/vite：一个只读看板不值得让贡献者装第二套工具链。
代价是没有 JSX/类型检查，所以这一层的复杂度必须自己控制住。
"""

CSS = r"""
:root{
  color-scheme: dark;
  --bg:#0f1115; --bg-2:#151922; --bg-3:#1b202b; --line:#262c38;
  --fg:#e6e9ef; --fg-2:#9aa4b2; --fg-3:#6b7686;
  --accent:#6c8cff; --accent-2:#22d3ee; --warn:#f5a524; --danger:#f2555a;
  --ok:#3ddc84; --shadow:0 12px 32px rgba(0,0,0,.45);
  --radius:10px;
}
@media (prefers-color-scheme: light){
  :root{
    color-scheme: light;
    --bg:#f7f8fa; --bg-2:#ffffff; --bg-3:#eef1f6; --line:#dde3ec;
    --fg:#161b24; --fg-2:#5a6472; --fg-3:#8b95a3;
    --shadow:0 10px 24px rgba(20,30,60,.10);
  }
}
*{box-sizing:border-box}
html,body{height:100%}
body{
  margin:0; background:var(--bg); color:var(--fg);
  font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",
    "Microsoft YaHei",Roboto,sans-serif;
  -webkit-font-smoothing:antialiased;
}
button,input{font:inherit;color:inherit}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}

/* ---- 顶栏 ---- */
.top{
  display:flex; align-items:center; gap:18px; padding:12px 20px;
  background:var(--bg-2); border-bottom:1px solid var(--line);
  position:sticky; top:0; z-index:20;
}
.brand{display:flex; align-items:center; gap:8px; font-weight:650; letter-spacing:.2px}
.logo{color:var(--accent-2); font-size:16px}
.tag{
  font-size:11px; font-weight:500; color:var(--fg-2); border:1px solid var(--line);
  padding:1px 6px; border-radius:99px;
}
.search{display:flex; gap:8px; flex:1; max-width:460px}
.search input{
  flex:1; background:var(--bg-3); border:1px solid var(--line); border-radius:8px;
  padding:7px 11px; outline:none;
}
.search input:focus{border-color:var(--accent)}
.search button,.tabs button{
  background:var(--bg-3); border:1px solid var(--line); border-radius:8px;
  padding:7px 12px; cursor:pointer; color:var(--fg-2);
}
.search button:hover,.tabs button:hover{color:var(--fg); border-color:var(--accent)}
.tabs{display:flex; gap:6px; margin-left:auto}
.tabs button.active{
  color:#fff; background:linear-gradient(135deg,var(--accent),#8a6cff);
  border-color:transparent;
}

/* ---- 主区域 ---- */
main{padding:18px 20px 60px; max-width:1180px; margin:0 auto}
.crumb{display:flex; align-items:center; gap:6px; color:var(--fg-2); margin-bottom:12px; flex-wrap:wrap}
.crumb a{color:var(--fg-2); text-decoration:none; cursor:pointer}
.crumb a:hover{color:var(--accent)}
.crumb .sep{color:var(--fg-3)}
.crumb .cur{color:var(--fg); font-weight:600}
.headline{display:flex; align-items:baseline; gap:10px; margin:2px 0 14px}
.headline h2{margin:0; font-size:18px; font-weight:650}
.headline .sub{color:var(--fg-2); font-size:12px}

.layout{display:grid; grid-template-columns:220px 1fr; gap:16px}
@media (max-width:820px){ .layout{grid-template-columns:1fr} }

.panel{background:var(--bg-2); border:1px solid var(--line); border-radius:var(--radius); overflow:hidden}
.panel-h{
  padding:9px 14px; font-size:12px; color:var(--fg-2); letter-spacing:.3px;
  border-bottom:1px solid var(--line); background:var(--bg-3);
}
.dirs{padding:6px}
.dir{
  display:flex; align-items:center; gap:8px; padding:7px 9px; border-radius:7px;
  cursor:pointer; color:var(--fg); font-size:13px;
}
.dir:hover{background:var(--bg-3)}
.dir .n{color:var(--fg-3); margin-left:auto; font-size:11px}
.dir.up{color:var(--fg-2)}

/* ---- 条目表 ---- */
table{width:100%; border-collapse:collapse}
thead th{
  text-align:left; font-size:11px; font-weight:600; color:var(--fg-3);
  padding:8px 12px; border-bottom:1px solid var(--line); white-space:nowrap;
}
tbody tr{cursor:pointer; border-bottom:1px solid var(--line)}
tbody tr:last-child{border-bottom:0}
tbody tr:hover{background:var(--bg-3)}
td{padding:8px 12px; font-size:13px; vertical-align:middle}
td.name{font-weight:550; max-width:280px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
td.mut{color:var(--fg-2); font-size:12px}
.chip{
  display:inline-block; padding:1px 7px; border-radius:99px; font-size:11px;
  border:1px solid var(--line); color:var(--fg-2);
}
.chip.pii{color:var(--warn); border-color:rgba(245,165,36,.45)}
.chip.never{color:var(--danger); border-color:rgba(242,85,90,.45)}
.chip.open{color:var(--ok); border-color:rgba(61,220,132,.4)}
.empty{padding:28px; text-align:center; color:var(--fg-3)}

/* ---- 详情抽屉 ---- */
#drawer{
  position:fixed; top:0; right:0; width:min(460px,92vw); height:100%;
  background:var(--bg-2); border-left:1px solid var(--line); box-shadow:var(--shadow);
  z-index:40; display:flex; flex-direction:column;
}
#drawer[hidden]{display:none}
.d-h{display:flex; align-items:center; gap:10px; padding:14px 16px; border-bottom:1px solid var(--line)}
.d-h h3{margin:0; font-size:15px; font-weight:650; flex:1; word-break:break-all}
.d-h button{background:none; border:0; color:var(--fg-2); font-size:18px; cursor:pointer}
.d-b{overflow:auto; padding:14px 16px 40px}
.kv{display:grid; grid-template-columns:88px 1fr; gap:6px 12px; font-size:13px}
.kv .k{color:var(--fg-3)}
.kv .v{word-break:break-all}
.section-h{margin:18px 0 8px; font-size:12px; color:var(--fg-3); letter-spacing:.4px}
.preview{
  background:var(--bg-3); border:1px solid var(--line); border-radius:8px;
  padding:12px; max-height:46vh; overflow:auto; white-space:pre-wrap;
  word-break:break-word; font-size:12.5px;
}
.hint{color:var(--fg-2); font-size:12.5px; line-height:1.6}
.btn{
  background:var(--bg-3); border:1px solid var(--line); border-radius:8px;
  padding:7px 12px; cursor:pointer; color:var(--fg);
}
.btn:hover{border-color:var(--accent)}
.btn[disabled]{opacity:.5; cursor:default}
.banner{
  display:flex; gap:10px; align-items:flex-start; padding:10px 12px; font-size:12.5px;
  background:rgba(245,165,36,.10); border:1px solid rgba(245,165,36,.35);
  border-radius:8px; color:var(--fg-2); margin-bottom:14px;
}
.banner b{color:var(--warn)}

/* ---- 状态卡片 ---- */
.cards{display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:14px}
.card{background:var(--bg-2); border:1px solid var(--line); border-radius:var(--radius); padding:14px 16px}
.card h4{margin:0 0 10px; font-size:12px; color:var(--fg-3); font-weight:600; letter-spacing:.4px}
.big{font-size:26px; font-weight:650; line-height:1.2}
.rows{display:flex; flex-direction:column; gap:6px; font-size:13px}
.row{display:flex; justify-content:space-between; gap:12px}
.row .k{color:var(--fg-2)}
.bar{height:6px; border-radius:99px; background:var(--bg-3); overflow:hidden; display:flex}
.bar i{display:block; height:100%}
.legend{display:flex; gap:14px; flex-wrap:wrap; margin-top:10px; font-size:12px; color:var(--fg-2)}
.dot{display:inline-block; width:8px; height:8px; border-radius:99px; margin-right:5px}

/* ---- 时间线 ---- */
.day{margin-bottom:18px}
.day-h{font-size:12px; color:var(--fg-3); margin:0 0 8px}
.tl{position:relative; padding-left:16px}
.tl:before{content:""; position:absolute; left:4px; top:4px; bottom:4px; width:1px; background:var(--line)}
.tl .ev{position:relative; padding:6px 0 6px 4px; cursor:pointer}
.tl .ev:before{
  content:""; position:absolute; left:-16px; top:13px; width:7px; height:7px;
  border-radius:99px; background:var(--accent); border:2px solid var(--bg);
}
.tl .ev:hover .t{color:var(--accent)}
.tl .t{font-size:13px}
.tl .s{font-size:11.5px; color:var(--fg-3)}

#toast{
  position:fixed; left:50%; bottom:26px; transform:translateX(-50%) translateY(20px);
  background:var(--bg-3); border:1px solid var(--line); border-radius:8px;
  padding:9px 14px; font-size:13px; opacity:0; pointer-events:none; transition:.2s;
  z-index:60; box-shadow:var(--shadow);
}
#toast.on{opacity:1; transform:translateX(-50%) translateY(0)}
.page-fatal{
  max-width:520px; margin:12vh auto; text-align:center; color:var(--fg-2);
}
.page-fatal h1{color:var(--fg); font-size:20px}
/* ---------- 问答 ---------- */
.askbar{display:flex; gap:10px; align-items:center; margin:16px 0 20px}
.askbar input{
  flex:1; padding:10px 12px; border-radius:var(--radius);
  border:1px solid var(--line); background:var(--bg-2); color:var(--fg); font:inherit;
}
.askbar input:focus{outline:none; border-color:var(--accent)}
.askopt{display:flex; gap:6px; align-items:center; font-size:12px; color:var(--fg-2); white-space:nowrap}
.answer{
  font-size:15px; line-height:1.75; padding:16px 18px; border-radius:var(--radius);
  background:var(--bg-2); border:1px solid var(--line); border-left:3px solid var(--accent);
  margin-bottom:16px;
}
.claims{margin:0 0 18px}
.claim{
  display:flex; gap:10px; flex-wrap:wrap; align-items:baseline;
  padding:8px 0; border-bottom:1px dashed var(--line); font-size:13px;
}
.claim .ctext{flex:1; min-width:220px}
.evidence{display:grid; gap:10px}
.ev{
  padding:12px 14px; border-radius:var(--radius); background:var(--bg-2);
  border:1px solid var(--line); cursor:pointer;
}
.ev:hover{border-color:var(--accent)}
.ev-h{display:flex; gap:8px; align-items:center; margin-bottom:6px}
.ev-h b{font-weight:600}
.ev-h .mut{font-size:12px; color:var(--fg-3)}
.ev-b{font-size:13px; color:var(--fg-2); line-height:1.6}
.warn{font-size:12px; color:var(--warn); margin-top:8px}

"""

HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DSAI-OS · 本机只读视图</title>
<link rel="stylesheet" href="/app.css">
</head>
<body>
<header class="top">
  <div class="brand"><span class="logo">✦</span><span>DSAI-OS</span><span class="tag">本机只读</span></div>
  <div class="search">
    <input id="q" placeholder="搜索名称 / 摘要 / 标签，回车搜索" autocomplete="off">
    <button id="go">搜索</button>
  </div>
  <nav class="tabs" id="tabs">
    <button data-view="browse" class="active">目录</button>
    <button data-view="timeline">时间线</button>
    <button data-view="ask">问答</button>
    <button data-view="status">状态</button>
  </nav>
</header>

<main>
  <section id="view-browse">
    <div class="banner">
      <span>⚠️</span>
      <div>此处显示的是<b>解密后的明文</b>。仅限本机可信环境，请勿在共享屏幕或录屏时打开。</div>
    </div>
    <div class="crumb" id="crumb"></div>
    <div class="headline"><h2 id="dir-title">/</h2><span class="sub" id="dir-sub"></span></div>
    <div class="layout">
      <div class="panel">
        <div class="panel-h">目录</div>
        <div class="dirs" id="dirs"></div>
      </div>
      <div class="panel">
        <div class="panel-h" id="items-h">条目</div>
        <div id="items"></div>
      </div>
    </div>
  </section>

  <section id="view-timeline" hidden>
    <div class="headline"><h2>时间线</h2><span class="sub">按入库时间分组，最近的在前</span></div>
    <div id="timeline"></div>
  </section>

  <section id="view-ask" hidden>
    <div class="banner">
      <span>🧠</span>
      <div>问答只依据本库条目。有本地模型才生成文字，没有就只给检索结果——
        <b>宁可不答，也不编</b>。每句结论都会标注来源条目。</div>
    </div>
    <div class="askbar">
      <input id="ask-q" placeholder="问点什么，例如：腾讯那份合同的金额是多少" autocomplete="off">
      <button class="btn" id="ask-go">提问</button>
      <label class="askopt"><input type="checkbox" id="ask-nollm"> 只检索</label>
    </div>
    <div id="ask-out"></div>
  </section>

  <section id="view-status" hidden>
    <div class="headline"><h2>状态</h2><span class="sub" id="status-sub"></span></div>
    <div class="cards" id="cards"></div>
  </section>
</main>

<aside id="drawer" hidden>
  <div class="d-h"><h3 id="d-title">详情</h3><button id="d-close" title="关闭">✕</button></div>
  <div class="d-b" id="d-body"></div>
</aside>

<div id="toast"></div>
<script src="/app.js"></script>
</body>
</html>
"""

JS = r"""
'use strict';

const state = { path: '/', view: 'browse', item: null };

const $ = (s) => document.querySelector(s);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null) n.textContent = String(text);
  return n;
};
const fmtSize = (n) => {
  if (n === null || n === undefined) return '-';
  if (n < 1024) return n + ' B';
  const u = ['KB', 'MB', 'GB', 'TB'];
  let v = n / 1024, i = 0;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (v >= 10 ? v.toFixed(0) : v.toFixed(1)) + ' ' + u[i];
};
const short = (s, n) => (s && s.length > n ? s.slice(0, n - 1) + '…' : (s || ''));

let toastTimer = null;
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('on'), 2600);
}

async function api(path, params) {
  const qs = params ? '?' + new URLSearchParams(params).toString() : '';
  const res = await fetch(path + qs, { credentials: 'same-origin' });
  let body = null;
  try { body = await res.json(); } catch (e) { body = null; }
  if (!res.ok) {
    if (res.status === 401) { showFatal('会话已失效', '请回到终端重新运行 dsai ui，用新的一次性链接打开。'); }
    const msg = (body && body.error && body.error.message) || ('HTTP ' + res.status);
    throw new Error(msg);
  }
  // 服务端统一包成 {ok, data}；这里解包一次，所有视图都拿真实结构。
  // （v0.7.0 忘了这一步，页面能开、数据区全空——HTTP 200 不等于渲染正确。）
  if (body && body.ok === true && Object.prototype.hasOwnProperty.call(body, 'data')) {
    return body.data;
  }
  return body;
}

function showFatal(title, text) {
  document.body.innerHTML = '';
  const box = el('div', 'page-fatal');
  box.appendChild(el('h1', null, title));
  box.appendChild(el('p', null, text));
  document.body.appendChild(box);
}

/* ---------- 目录视图 ---------- */

function segments(p) {
  return p.split('/').filter(Boolean);
}

function renderCrumb(path) {
  const c = $('#crumb');
  c.innerHTML = '';
  const root = el('a', null, '根目录');
  root.onclick = () => loadDir('/');
  c.appendChild(root);
  let acc = '';
  segments(path).forEach((seg) => {
    const sep = el('span', 'sep', '/');
    c.appendChild(sep);
    acc += '/' + seg;
    const a = el('a', null, seg);
    const target = acc;
    a.onclick = () => loadDir(target);
    c.appendChild(a);
  });
}

async function loadDir(path) {
  state.path = path;
  renderCrumb(path);
  $('#dir-title').textContent = path;
  try {
    const data = await api('/api/tree', { path });
    renderDirs(data);
    renderItems(data);
    $('#dir-sub').textContent = `${data.count || 0} 条 · ${(data.dirs || []).length} 个子目录`;
  } catch (e) { toast(e.message); }
}

function renderDirs(data) {
  const box = $('#dirs');
  box.innerHTML = '';
  if (state.path !== '/') {
    const up = el('div', 'dir up');
    const target = state.path.replace(/\/[^/]+$/, '') || '/';
    up.appendChild(el('span', null, '↩'));
    up.appendChild(el('span', null, '上一级'));
    up.onclick = () => loadDir(target);
    box.appendChild(up);
  }
  const dirs = data.dirs || [];
  if (!dirs.length && state.path === '/') {
    box.appendChild(el('div', 'empty', '无子目录'));
    return;
  }
  dirs.forEach((d) => {
    const row = el('div', 'dir');
    row.appendChild(el('span', null, '📁'));
    row.appendChild(el('span', null, d.name));
    row.appendChild(el('span', 'n', d.item_count));
    row.onclick = () => loadDir(d.path || (state.path.replace(/\/$/, '') + '/' + d.name));
    box.appendChild(row);
  });
}

function policyChip(p) {
  if (!p || p === 'gated') return null;
  const cls = 'chip ' + (p === 'never' ? 'never' : 'open');
  return el('span', cls, p);
}

function renderItems(data) {
  const box = $('#items');
  box.innerHTML = '';
  const items = data.items || [];
  $('#items-h').textContent = `条目 ${items.length}`;
  if (!items.length) {
    box.appendChild(el('div', 'empty', '这个目录里没有条目'));
    return;
  }
  const table = el('table');
  const thead = el('thead');
  const htr = el('tr');
  ['名称', '类型', '分类', '大小', '时间', '标记'].forEach((h) => htr.appendChild(el('th', null, h)));
  thead.appendChild(htr);
  table.appendChild(thead);
  const tbody = el('tbody');
  items.forEach((it) => {
    const tr = el('tr');
    tr.appendChild(el('td', 'name', it.name || ('<' + it.ref.slice(0, 8) + '>')));
    tr.appendChild(el('td', 'mut', it.schema));
    tr.appendChild(el('td', 'mut', it.classification));
    tr.appendChild(el('td', 'mut', fmtSize(it.size)));
    tr.appendChild(el('td', 'mut', (it.created || '').slice(0, 16)));
    const td = el('td');
    const p = policyChip(it.egress_policy);
    if (p) td.appendChild(p);
    if (it.pii && it.pii.length) {
      const c = el('span', 'chip pii', 'PII');
      c.title = it.pii.join(', ');
      td.appendChild(c);
    }
    tr.appendChild(td);
    tr.onclick = () => openItem(it.ref);
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  box.appendChild(table);
}

/* ---------- 详情 ---------- */

async function openItem(ref) {
  try {
    const it = await api('/api/item', { ref });
    state.item = it;
    const body = $('#d-body');
    body.innerHTML = '';
    $('#d-title').textContent = it.name || ('<' + it.ref.slice(0, 8) + '>');

    const kv = el('div', 'kv');
    const add = (k, v) => { kv.appendChild(el('div', 'k', k)); kv.appendChild(el('div', 'v', v === undefined || v === null || v === '' ? '—' : v)); };
    add('引用', it.ref);
    add('类型', it.schema);
    add('分类', it.classification);
    add('大小', fmtSize(it.size));
    add('目录', it.path || '/');
    add('传输类型', it.mime || '—');
    add('策略', it.egress_policy || 'gated');
    add('入库', it.created);
    if (it.updated_at) add('更新', it.updated_at);
    add('标签', (it.tags || []).join(', ') || '—');
    add('PII', (it.pii || []).join(', ') || '无');
    body.appendChild(kv);

    if (it.summary) {
      body.appendChild(el('div', 'section-h', '摘要'));
      const p = el('div', 'hint', it.summary);
      body.appendChild(p);
    }

    body.appendChild(el('div', 'section-h', '内容预览'));
    const note = el('div', 'hint');
    if (it.previewable) {
      const btn = el('button', 'btn', '加载明文预览');
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          const res = await api('/api/item/text', { ref: it.ref });
          body.querySelector('.preview')?.remove();
          const pre = el('div', 'preview', res.text || '');
          body.appendChild(pre);
          if (res.truncated) toast('内容较大，仅显示前 ' + fmtSize(res.limit));
          btn.remove();
        } catch (e) { btn.disabled = false; toast(e.message); }
      };
      note.appendChild(btn);
      note.appendChild(el('div', 'hint', '内容在本机解密后渲染，不会离开这台机器。'));
    } else {
      note.textContent = it.preview_note || '二进制内容不提供预览。';
    }
    body.appendChild(note);

    if (it.audit && it.audit.length) {
      body.appendChild(el('div', 'section-h', '审计足迹'));
      const rows = el('div', 'rows');
      it.audit.forEach((a) => {
        const r = el('div', 'row');
        r.appendChild(el('span', 'k', (a.timestamp || '') + ' · ' + a.action));
        r.appendChild(el('span', null, a.details || ''));
        rows.appendChild(r);
      });
      body.appendChild(rows);
    }

    $('#drawer').hidden = false;
  } catch (e) { toast(e.message); }
}

$('#d-close').onclick = () => { $('#drawer').hidden = true; };
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') $('#drawer').hidden = true; });

/* ---------- 搜索 ---------- */

async function doSearch() {
  const q = $('#q').value.trim();
  if (!q) { loadDir(state.path); return; }
  switchView('browse');
  try {
    const data = await api('/api/search', { q, limit: 200 });
    renderCrumb('/');
    $('#dir-title').textContent = '搜索：' + q;
    $('#dir-sub').textContent = data.count + ' 条结果';
    $('#dirs').innerHTML = '';
    const box = $('#items');
    box.innerHTML = '';
    if (!data.results || !data.results.length) {
      box.appendChild(el('div', 'empty', '没有匹配的条目'));
      return;
    }
    const table = el('table');
    const tbody = el('tbody');
    data.results.forEach((it) => {
      const tr = el('tr');
      tr.appendChild(el('td', 'name', it.name || ('<' + it.ref.slice(0, 8) + '>')));
      tr.appendChild(el('td', 'mut', it.schema));
      tr.appendChild(el('td', 'mut', it.classification));
      tr.appendChild(el('td', 'mut', fmtSize(it.size)));
      tr.appendChild(el('td', 'mut', it.score !== undefined ? 'score ' + it.score : ''));
      const td = el('td');
      const p = policyChip(it.egress_policy);
      if (p) td.appendChild(p);
      tr.appendChild(td);
      tr.onclick = () => openItem(it.ref);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    box.appendChild(table);
  } catch (e) { toast(e.message); }
}

$('#go').onclick = doSearch;
$('#q').addEventListener('keydown', (e) => { if (e.key === 'Enter') doSearch(); });

/* ---------- 时间线 ---------- */

async function loadTimeline() {
  const box = $('#timeline');
  box.innerHTML = '';
  try {
    const data = await api('/api/timeline', { limit: 200 });
    if (!data.groups || !data.groups.length) {
      box.appendChild(el('div', 'empty', '还没有条目'));
      return;
    }
    data.groups.forEach((g) => {
      const day = el('div', 'day');
      day.appendChild(el('div', 'day-h', g.date + ' · ' + g.count + ' 条'));
      const tl = el('div', 'tl');
      g.items.forEach((it) => {
        const ev = el('div', 'ev');
        ev.appendChild(el('div', 't', it.name || ('<' + it.ref.slice(0, 8) + '>')));
        ev.appendChild(el('div', 's', (it.created || '').slice(11, 16) + ' · ' + it.schema + ' · ' + fmtSize(it.size)));
        ev.onclick = () => openItem(it.ref);
        tl.appendChild(ev);
      });
      day.appendChild(tl);
      box.appendChild(day);
    });
  } catch (e) { toast(e.message); }
}

/* ---------- 状态 ---------- */

function card(title) {
  const c = el('div', 'card');
  c.appendChild(el('h4', null, title));
  return c;
}

async function loadStatus() {
  const wrap = $('#cards');
  wrap.innerHTML = '';
  try {
    const s = await api('/api/status');
    $('#status-sub').textContent = s.version ? ('v' + s.version) : '';

    const c1 = card('数据规模');
    c1.appendChild(el('div', 'big', s.stats.total_items));
    c1.appendChild(el('div', 'row')).appendChild(el('span', 'k', '总大小'));
    c1.lastChild.appendChild(el('span', null, fmtSize(s.stats.total_size)));
    wrap.appendChild(c1);

    const c2 = card('分类分布');
    const rows2 = el('div', 'rows');
    Object.entries(s.stats.by_classification || {}).forEach(([k, v]) => {
      const r = el('div', 'row');
      r.appendChild(el('span', 'k', k));
      r.appendChild(el('span', null, v.count + ' 条 · ' + fmtSize(v.size)));
      rows2.appendChild(r);
    });
    if (!rows2.childNodes.length) rows2.appendChild(el('div', 'k', '暂无数据'));
    c2.appendChild(rows2);
    wrap.appendChild(c2);

    const c3 = card('能力阶梯');
    c3.appendChild(el('div', 'big', s.llm.tier));
    const rows3 = el('div', 'rows');
    (s.models || []).forEach((m) => {
      const r = el('div', 'row');
      r.appendChild(el('span', 'k', m.name));
      r.appendChild(el('span', null, m.ready ? '✅ 就绪' : ('缺 ' + (m.missing || 0) + ' 个文件')));
      rows3.appendChild(r);
    });
    c3.appendChild(rows3);
    wrap.appendChild(c3);

    const c4 = card('同步');
    const rows4 = el('div', 'rows');
    if (!s.sync || !s.sync.configured) {
      rows4.appendChild(el('div', 'k', '未配置远端（sync push --remote 路径）'));
    } else {
      const r = (k, v) => { const x = el('div', 'row'); x.appendChild(el('span', 'k', k)); x.appendChild(el('span', null, v)); rows4.appendChild(x); };
      r('状态', s.sync.vv_status || '-');
      r('本地 / 远端', (s.sync.local_count ?? '-') + ' / ' + (s.sync.remote_count ?? '-'));
      r('待上传 / 待拉取', (s.sync.ahead || 0) + ' / ' + (s.sync.behind || 0));
      r('墓碑 / 冲突', (s.sync.tombstones ?? 0) + ' / ' + (s.sync.conflicts ?? 0));
    }
    c4.appendChild(rows4);
    wrap.appendChild(c4);

    const c5 = card('出站策略');
    const rows5 = el('div', 'rows');
    Object.entries(s.egress || {}).forEach(([k, v]) => {
      const r = el('div', 'row');
      r.appendChild(el('span', 'k', k));
      r.appendChild(el('span', null, v + ' 条'));
      rows5.appendChild(r);
    });
    c5.appendChild(rows5);
    wrap.appendChild(c5);

    const c6 = card('本机');
    const rows6 = el('div', 'rows');
    const r6 = (k, v) => { const x = el('div', 'row'); x.appendChild(el('span', 'k', k)); x.appendChild(el('span', null, v)); rows6.appendChild(x); };
    r6('DID', short(s.did || '', 24));
    r6('数据目录', short(s.data_dir || '', 26));
    r6('版本', 'v' + s.version);
    c6.appendChild(rows6);
    wrap.appendChild(c6);
  } catch (e) { toast(e.message); }
}

/* ---------- 视图切换 ---------- */

/* ---------- 问答 ---------- */

function evCard(ev) {
  const box = el('div', 'ev');
  const head = el('div', 'ev-h');
  head.appendChild(el('b', null, ev.name || ('<' + ev.ref8 + '>')));
  head.appendChild(el('span', 'mut', ev.path || '/'));
  head.appendChild(el('span', 'mut', (ev.channels || []).join(' + ')));
  if (ev.score) head.appendChild(el('span', 'chip', 'score ' + ev.score.toFixed(3)));
  box.appendChild(head);
  const body = el('div', 'ev-b', (ev.summary || ev.excerpt || '（无摘要）').slice(0, 240));
  box.appendChild(body);
  box.onclick = () => openItem(ev.ref);
  return box;
}

async function doAsk() {
  const q = $('#ask-q').value.trim();
  if (!q) { toast('先输入一个问题'); return; }
  const out = $('#ask-out');
  out.replaceChildren(el('div', 'empty', '检索中…'));
  let data;
  try {
    data = await api('/api/ask', {
      q: q, top_k: 8, no_llm: $('#ask-nollm').checked ? 1 : 0,
    });
  } catch (e) {
    out.replaceChildren(el('div', 'warn', '请求失败：' + e.message));
    return;
  }
  out.replaceChildren();
  if (data.mode === 'generated' && data.answer) {
    out.appendChild(el('div', 'answer', data.answer));
    if ((data.claims || []).length) {
      out.appendChild(el('div', 'sub', '依据'));
      const box = el('div', 'claims');
      data.claims.forEach((c) => {
        const row = el('div', 'claim');
        row.appendChild(el('span', 'ctext', c.text));
        c.refs.forEach((r) => {
          const b = el('button', 'chip', r.slice(0, 8));
          b.onclick = () => openItem(r);
          row.appendChild(b);
        });
        box.appendChild(row);
      });
      out.appendChild(box);
    }
  } else {
    out.appendChild(el('div', 'sub', '检索结果（本机无生成模型，未生成任何文字）'));
    const box = el('div', 'evidence');
    (data.evidence || []).forEach((ev) => box.appendChild(evCard(ev)));
    out.appendChild(box);
  }
  (data.warnings || []).forEach((w) => out.appendChild(el('div', 'warn', '⚠️ ' + w)));
}

function switchView(view) {
  state.view = view;
  ['browse', 'timeline', 'ask', 'status'].forEach((v) => {
    document.getElementById('view-' + v).hidden = (v !== view);
  });
  document.querySelectorAll('#tabs button').forEach((b) => {
    b.classList.toggle('active', b.dataset.view === view);
  });
  if (view === 'timeline') loadTimeline();
  if (view === 'ask') $('#ask-q').focus();
  if (view === 'status') loadStatus();
  if (view === 'browse') loadDir(state.path);
}

document.querySelectorAll('#tabs button').forEach((b) => {
  b.onclick = () => switchView(b.dataset.view);
});

$('#ask-go').addEventListener('click', doAsk);
$('#ask-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') doAsk(); });

loadDir('/');
"""
