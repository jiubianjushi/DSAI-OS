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
/* 互联页：表单控件与拖放区。样式集中在这里，避免视图里散落一大串 inline style */
.ix-input, .ix-ta, .ix-sel{
  padding:7px 10px; border-radius:8px; border:1px solid var(--line);
  background:var(--bg-3); color:var(--fg); font:inherit; font-size:12.5px;
}
.ix-input:focus, .ix-ta:focus, .ix-sel:focus{outline:none; border-color:var(--accent)}
.ix-ta{width:100%; height:82px; resize:vertical; font-family:ui-monospace,Consolas,monospace; line-height:1.5}
.ix-drop{
  border:1px dashed var(--line); border-radius:10px; padding:22px 16px; text-align:center;
  color:var(--fg-2); font-size:12.5px; cursor:pointer; transition:border-color .12s, background .12s;
}
.ix-drop:hover, .ix-drop.drop-hover{border-color:var(--accent); background:var(--bg-3)}
.ix-drop b{color:var(--fg)}
.ix-pick{display:flex; align-items:center; gap:8px; padding:7px 10px; font-size:12.5px;
  border-bottom:1px solid var(--line)}
.ix-pick .nm{flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap}
.ix-pick .meta{color:var(--fg-3); font-size:11.5px; white-space:nowrap}
.ix-flag{color:var(--danger); font-weight:600}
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

/* ---------- 交易（T3） ---------- */
.tr-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.tr-lab{font-size:12px;color:var(--fg-2);display:flex;flex-direction:column;gap:4px}
.tr-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.tr-find{margin:10px 0 0;padding:10px 12px;border-radius:8px;border:1px solid var(--line);
  background:var(--bg-3);font-size:12.5px;line-height:1.65}
.tr-find.bad{border-color:rgba(242,85,90,.45)}
.tr-find ol, .tr-find ul{margin:4px 0 0 18px;padding:0}
.tr-find li{margin:3px 0}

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

/* ---- v2 驾驶舱：侧栏导航与只读视图 ---- */
.shell{display:flex; gap:0; min-height:calc(100vh - 46px)}
.sidebar{
  width:190px; flex:none; background:var(--bg-2); border-right:1px solid var(--line);
  padding:10px 8px; position:sticky; top:46px; align-self:flex-start;
  height:calc(100vh - 46px); overflow:auto;
}
.nav-g{margin:10px 8px 4px; font-size:11px; color:var(--fg-3); letter-spacing:.5px}
.nav-i{
  display:flex; align-items:center; gap:8px; padding:6px 9px; border-radius:8px;
  cursor:pointer; color:var(--fg-2); font-size:13px; user-select:none;
}
.nav-i:hover{background:var(--bg-3); color:var(--fg)}
.nav-i.active{background:linear-gradient(135deg,var(--accent),#8a6cff); color:#fff}
.nav-i .ico{width:16px; text-align:center; opacity:.9}
.content{flex:1; min-width:0}
.badges{display:flex; gap:6px; align-items:center; margin-left:auto}
.badge{font-size:11px; padding:2px 8px; border-radius:99px; border:1px solid var(--line); color:var(--fg-2)}
.badge.ok{color:var(--ok); border-color:rgba(61,220,132,.4)}
.kpi{font-size:24px; font-weight:650; line-height:1.2}
.grade{display:inline-block; padding:1px 7px; border-radius:99px; font-size:11px; border:1px solid var(--line)}
.grade.ok{color:var(--ok); border-color:rgba(61,220,132,.4)}
.grade.warn{color:var(--warn); border-color:rgba(245,165,36,.45)}
.grade.fail{color:var(--danger); border-color:rgba(242,85,90,.45)}
.grade.skip{color:var(--fg-3)}
.chk{padding:9px 0; border-bottom:1px dashed var(--line); font-size:13px}
.chk:last-child{border-bottom:0}
.chk .t{display:flex; gap:8px; align-items:center}
.chk .d{color:var(--fg-2); font-size:12px; margin-top:4px}
.chk .h{color:var(--warn); font-size:12px; margin-top:4px}
/* ---- 资源管理器式交互：多选 / 右键菜单 / 拖拽 / 排序 ---- */
.toolbar{display:flex; gap:6px; align-items:center; flex-wrap:wrap; margin:0 0 10px}
.toolbar .sep{width:1px; height:18px; background:var(--line); margin:0 4px}
.toolbar .selinfo{font-size:12px; color:var(--fg-3); margin-left:auto}
.toolbar .btn[disabled]{opacity:.42; cursor:not-allowed}
table.items{width:100%; border-collapse:collapse; font-size:13px}
table.items th{
  text-align:left; padding:6px 8px; color:var(--fg-3); font-weight:500; font-size:12px;
  border-bottom:1px solid var(--line); cursor:pointer; user-select:none; white-space:nowrap;
}
table.items th:hover{color:var(--fg)}
table.items th .ar{opacity:.55; font-size:10px; margin-left:3px}
table.items td{padding:6px 8px; border-bottom:1px dashed var(--line); vertical-align:middle}
table.items tbody tr:hover{background:var(--bg-3)}
table.items tbody tr.sel{background:linear-gradient(90deg,rgba(110,86,255,.22),rgba(110,86,255,.05))}
table.items tr.drop-hover{outline:1px dashed var(--accent); outline-offset:-2px}
td.ck{width:24px}
td.ck input{cursor:pointer}
.dir.drop-hover{outline:1px dashed var(--accent); outline-offset:-1px; border-radius:6px}
.crumb .drop-hover{outline:1px dashed var(--accent)}
.ctx{
  position:fixed; z-index:70; min-width:176px; padding:5px; background:var(--bg-2);
  border:1px solid var(--line); border-radius:10px; box-shadow:0 14px 38px rgba(0,0,0,.38);
  font-size:13px;
}
.ctx .it{display:flex; gap:9px; align-items:center; padding:6px 10px; border-radius:7px; cursor:pointer; white-space:nowrap}
.ctx .it:hover{background:var(--bg-3)}
.ctx .it.danger{color:var(--danger)}
.ctx .it.dis{opacity:.38; cursor:not-allowed}
.ctx .it .k{margin-left:auto; font-size:11px; color:var(--fg-3)}
.ctx .div{height:1px; background:var(--line); margin:4px 6px}
#cf-input{
  width:100%; margin-top:11px; padding:8px 10px; border-radius:8px;
  border:1px solid var(--line); background:var(--bg-3); color:var(--fg); font:inherit;
}
/* 语音 */
.rec-time{font-variant-numeric:tabular-nums; font-size:13px; color:var(--fg-2)}
.rec-time.on{color:var(--danger)}
.rec-bar{height:4px; border-radius:2px; background:var(--bg-3); margin-top:10px; overflow:hidden}
.rec-bar-fill{height:100%; width:0; background:linear-gradient(90deg,var(--accent),var(--accent-2)); transition:width .2s linear}
.rec-bar-fill.warn{background:var(--danger)}
.voice-row{display:flex; align-items:center; gap:10px; padding:8px 12px; border-bottom:1px solid var(--line)}
.voice-row:last-child{border-bottom:0}
.voice-row .nm{flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:13px}
.voice-row .meta{font-size:12px; color:var(--fg-3); font-variant-numeric:tabular-nums; white-space:nowrap}
.voice-row audio{height:32px; max-width:260px}
@media (max-width:820px){ .shell{flex-direction:column} .sidebar{width:auto; height:auto; position:static; border-right:0; border-bottom:1px solid var(--line)} .voice-row audio{max-width:150px} }

"""

HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DSAI-OS · 本机驾驶舱</title>
<link rel="stylesheet" href="/app.css">
</head>
<body>
<header class="top">
  <div class="brand"><span class="logo">✦</span><span>DSAI-OS</span><span class="tag">本机驾驶舱</span></div>
  <div class="search">
    <input id="q" placeholder="搜索名称 / 摘要 / 标签，回车搜索" autocomplete="off">
    <button id="go">搜索</button>
  </div>
  <div class="badges" id="badges">
    <span class="badge" id="badge-profile">—</span>
    <span class="badge" style="color:var(--warn);border-color:rgba(245,165,36,.45)">受控写入</span>
    <span class="badge" id="badge-policy">—</span>
    <span class="badge" id="badge-version">—</span>
  </div>
</header>

<div class="shell">
<nav class="sidebar" id="sidebar">
  <div class="nav-g">资料</div>
  <div class="nav-i active" data-view="overview"><span class="ico">◎</span>概览</div>
  <div class="nav-i" data-view="browse"><span class="ico">▦</span>目录</div>
  <div class="nav-i" data-view="timeline"><span class="ico">◷</span>时间线</div>
  <div class="nav-i" data-view="entities"><span class="ico">◈</span>知识实体</div>
  <div class="nav-i" data-view="ask"><span class="ico">✧</span>问答</div>
  <div class="nav-i" data-view="sessions"><span class="ico">✎</span>AI 会话</div>
  <div class="nav-i" data-view="voice"><span class="ico">◍</span>语音</div>
  <div class="nav-g">治理</div>
  <div class="nav-i" data-view="caps"><span class="ico">⚿</span>凭证</div>
  <div class="nav-i" data-view="egress"><span class="ico">⇥</span>出站日志</div>
  <div class="nav-i" data-view="audit"><span class="ico">=</span>审计足迹</div>
  <div class="nav-i" data-view="sync"><span class="ico">⇅</span>同步</div>
  <div class="nav-i" data-view="doctor"><span class="ico">✚</span>诊断</div>
  <div class="nav-g">交易</div>
  <div class="nav-i" data-view="trade"><span class="ico">⇌</span>交易</div>
  <div class="nav-g">系统</div>
  <div class="nav-i" data-view="profiles"><span class="ico">◑</span>档案</div>
  <div class="nav-i" data-view="archive"><span class="ico">⤓</span>网页归档</div>
  <div class="nav-i" data-view="interconnect"><span class="ico">⇄</span>互联</div>
  <div class="nav-i" data-view="settings"><span class="ico">⚙</span>设置</div>
  <div class="nav-i" data-view="status"><span class="ico">◉</span>状态</div>
</nav>

<main>
  <section id="view-overview" hidden>
    <div class="banner">
      <span>⚠️</span>
      <div>此处显示的是<b>解密后的明文</b>。仅限本机可信环境，请勿在共享屏幕或录屏时打开。</div>
    </div>
    <div class="headline"><h2>概览</h2><span class="sub" id="ov-sub"></span></div>
    <div class="cards" id="ov-cards"></div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px" id="ov-mid"></div>
    <div class="panel" style="margin-top:14px">
      <div class="panel-h">最近活动 <span style="float:right;cursor:pointer;color:var(--accent)" id="ov-more">查看时间线 →</span></div>
      <div id="ov-recent"></div>
    </div>
  </section>

  <section id="view-browse">
    <div class="banner">
      <span>⚠️</span>
      <div>此处显示的是<b>解密后的明文</b>。仅限本机可信环境，请勿在共享屏幕或录屏时打开。</div>
    </div>
    <div class="crumb" id="crumb"></div>
    <div class="headline"><h2 id="dir-title">/</h2><span class="sub" id="dir-sub"></span>
      <span style="margin-left:auto;display:flex;gap:8px">
        <button class="btn" id="btn-mkdir">新建目录</button>
        <button class="btn" id="btn-upload">上传文件</button>
      </span>
    </div>
    <div class="toolbar">
      <button class="btn" id="tb-copy" disabled>复制</button>
      <button class="btn" id="tb-cut" disabled>剪切</button>
      <button class="btn" id="tb-paste" disabled>粘贴</button>
      <span class="sep"></span>
      <button class="btn" id="tb-rename" disabled>重命名</button>
      <button class="btn" id="tb-delete" disabled>删除</button>
      <span class="sep"></span>
      <button class="btn" id="tb-bundle" disabled>打包导出</button>
      <span class="sep"></span>
      <button class="btn" id="tb-refresh">刷新</button>
      <span class="selinfo" id="selinfo">未选中</span>
    </div>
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

  <section id="view-entities" hidden>
    <div class="headline"><h2>知识实体</h2><span class="sub">从条目中提炼的人、事、物与关系</span></div>
    <div id="entities-out"></div>
  </section>

  <section id="view-caps" hidden>
    <div class="banner"><span>⚿</span><div>凭证是本机签发的出站许可。<b>签发只在终端做</b>（签发是放宽方向）；
      <b>撤销可以在这里做</b>——撤销是收紧方向，点错了也只是少一条出口。</div></div>
    <div class="headline"><h2>凭证</h2><span class="sub">设备凭证与租约</span></div>
    <div id="caps-out"></div>
  </section>

  <section id="view-egress" hidden>
    <div class="headline"><h2>出站日志</h2><span class="sub">只记录决策与摘要，不含原始引用</span></div>
    <div id="egress-out"></div>
  </section>

  <section id="view-audit" hidden>
    <div class="headline"><h2>审计足迹</h2><span class="sub">最近的入库、读取与预览记录</span></div>
    <div id="audit-out"></div>
  </section>

  <section id="view-sync" hidden>
    <div class="headline"><h2>同步</h2><span class="sub">本机与远端的差异</span></div>
    <div id="sync-out"></div>
  </section>

  <section id="view-doctor" hidden>
    <div class="banner"><span>✚</span><div>诊断只读，不改任何东西。<b>所有异常项都会显示</b>，每项附处理建议。</div></div>
    <div class="headline"><h2>诊断</h2><span class="sub" id="doctor-sub"></span></div>
    <div id="doctor-out"></div>
  </section>  <section id="view-sessions" hidden>
    <div class="headline"><h2>AI 会话</h2><span class="sub" id="sess-sub"></span>
      <span style="margin-left:auto"><button class="btn" id="btn-new-session">新建会话</button></span>
    </div>
    <div class="layout" style="grid-template-columns:240px 1fr;align-items:start">
      <div class="panel">
        <div class="panel-h">会话列表</div>
        <div id="sess-list" class="list"></div>
      </div>
      <div class="panel" style="display:flex;flex-direction:column;min-height:460px">
        <div class="panel-h" id="sess-title">未选择会话</div>
        <div id="chat-log" style="flex:1;overflow:auto;padding:12px;display:flex;flex-direction:column;gap:10px;max-height:52vh"></div>
        <div style="border-top:1px solid var(--line);padding:10px">
          <textarea id="chat-input" rows="3" placeholder="输入消息，Ctrl+Enter 发送" title="Ctrl+Enter 发送" style="width:100%;resize:vertical;box-sizing:border-box;height:68px;font-size:13px;line-height:1.6"></textarea>
          <div style="display:flex;align-items:center;gap:8px;margin-top:8px">
            <span class="hint" id="chat-mode" style="flex:1"></span>
            <button class="btn" id="btn-send">发送</button>
          </div>
        </div>
      </div>
    </div>
  </section>

  <section id="view-profiles" hidden>
    <div class="headline"><h2>档案</h2><span class="sub" id="prof-sub"></span></div>
    <div class="panel">
      <div class="panel-h">本机档案</div>
      <div id="prof-list"></div>
    </div>
    <div class="hint" style="margin-top:12px;line-height:1.7">
      档案之间<b>零共享</b>：各有独立主密钥与保险库，一个档案看不到另一个档案的任何条目。<br>
      切换档案<b>必须重新输入该档案的主密码</b>——主密钥不会跨档案缓存。<br>
      默认档案就是 <code>~/.dsai</code> 本身，不可删除；新建档案放在 <code>~/.dsai/profiles/</code> 下。
    </div>
  </section>

  <section id="view-voice" hidden>
    <div class="banner"><span>◍</span><div>语音存进库里就是一条<b>普通加密条目</b>：可播、可销毁、可同步、可定档。
      但要说清一件事——<b>声纹不能脱敏</b>。文本里的手机号可以打码，录音里的声音不行：
      原始音频一旦导出，说话人身份就永久跟着走了。所以默认 <code>gated</code>，
      要更严请显式选 <code>never</code>（那样它也不参与同步）。</div></div>
    <div class="headline"><h2>语音</h2><span class="sub" id="voice-sub"></span></div>

    <div class="panel">
      <div class="panel-h">录音</div>
      <div style="padding:14px">
        <div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap">
          <button class="btn" id="btn-rec">开始录音</button>
          <span class="rec-time" id="rec-time">0:00 / 10:00</span>
          <span class="hint" id="rec-hint">单条上限 10 分钟，到点自动停止</span>
        </div>
        <div class="rec-bar"><div class="rec-bar-fill" id="rec-bar"></div></div>

        <div id="rec-review" hidden style="margin-top:14px">
          <audio id="rec-audio" controls preload="metadata"></audio>
          <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:10px">
            <span class="hint">目录</span>
            <input id="voice-path" value="/语音" spellcheck="false" style="width:150px;padding:6px 9px;border-radius:8px;border:1px solid var(--line);background:var(--bg-2);color:var(--fg);font:inherit;font-size:12.5px">
            <span class="hint">策略</span>
            <select id="voice-policy" style="padding:6px 8px;border-radius:8px;border:1px solid var(--line);background:var(--bg-2);color:var(--fg);font:inherit;font-size:12.5px">
              <option value="">按分类定档（含设置下限）</option>
              <option value="never">never（不出本机，不参与同步）</option>
              <option value="gated">gated</option>
            </select>
            <button class="btn primary" id="btn-rec-save">保存到库</button>
            <button class="btn" id="btn-rec-discard">丢弃</button>
          </div>
        </div>
        <div class="hint" id="rec-msg" style="margin-top:10px"></div>
        <div class="hint" style="margin-top:8px; padding-top:10px; border-top:1px solid var(--line)">
          <b>转写：本版不做。</b>要转成文字得引入本地 ASR 引擎（另一个模型、另一套依赖），属 P5b。
          现在这条链路是纯本地的：<b>不进模型、不联网、不上传</b>——音频只加密存下来，能听、能销毁、能同步。
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h">已存语音</div>
      <div id="voice-list"></div>
    </div>
  </section>

  <section id="view-archive" hidden>
    <div class="banner"><span>⤓</span><div>只抓网页<b>正文</b>，不当浏览器用：不执行脚本、不带 Cookie、不保持登录态、不下载图片视频。
      本机、内网与云元数据地址一律拒绝（每跳重定向都重新校验）。</div></div>
    <div class="headline"><h2>网页归档</h2><span class="sub" id="arch-sub"></span></div>
    <div class="panel">
      <div class="panel-h">抓取一个页面</div>
      <div style="padding:12px 14px">
        <div class="askbar" style="margin:0 0 10px">
          <input id="arch-url" placeholder="粘贴网页地址（http 或 https，公网页面）" spellcheck="false" autocomplete="off">
          <button class="btn" id="btn-archive">抓取并入库</button>
        </div>
        <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
          <span class="hint">目录</span>
          <input id="arch-path" value="/网页" spellcheck="false" style="width:170px;padding:6px 9px;border-radius:8px;border:1px solid var(--line);background:var(--bg-2);color:var(--fg);font:inherit;font-size:12.5px">
          <span class="hint">策略</span>
          <select id="arch-policy" style="padding:6px 8px;border-radius:8px;border:1px solid var(--line);background:var(--bg-2);color:var(--fg);font:inherit;font-size:12.5px">
            <option value="">按分类定档（含设置下限）</option>
            <option value="gated">gated</option>
            <option value="never">never</option>
            <option value="open">open</option>
          </select>
          <span class="hint" id="arch-hint">正文会存成一条普通加密条目：可搜索、可销毁、可同步</span>
        </div>
        <div class="hint" id="arch-msg" style="margin-top:10px"></div>
      </div>
    </div>
    <div class="panel" style="margin-top:12px">
      <div class="panel-h">已归档</div>
      <div id="arch-list"></div>
    </div>
  </section>

  <section id="view-interconnect" hidden>
    <div class="banner"><span>⇄</span><div>互联只有两条路：<b>出站</b>过闸门与凭证，<b>入站</b>过复核后隔离落库。
      页面能做的都在这两条路上——<b>签发凭证不在页面里</b>（签发是放宽，撤销才是收紧）。</div></div>
    <div class="headline"><h2>互联</h2><span class="sub" id="ix-sub"></span></div>

    <div class="panel">
      <div class="panel-h">导出 bundle · 把脱敏副本交给对方</div>
      <div style="padding:12px 14px">
        <div id="ix-picked"></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px">
          <input id="ix-to" class="ix-input" style="flex:1;min-width:280px"
                 placeholder="收件人 DID：did:dsai:…" spellcheck="false" autocomplete="off">
          <select id="ix-purpose" class="ix-sel">
            <option value="analysis">用途：analysis</option>
            <option value="modeling">用途：modeling</option>
            <option value="training">用途：training</option>
          </select>
        </div>
        <div style="margin-top:10px">
          <textarea id="ix-cap" class="ix-ta" spellcheck="false"
            placeholder="粘贴授权凭证 JSON（终端：trade lease <引用> --to <DID> --purpose <用途> --save cap.json）"></textarea>
        </div>
        <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-top:10px">
          <label style="font-size:12.5px;color:var(--fg-2);display:flex;gap:6px;align-items:center">
            <input type="checkbox" id="ix-noreshare" checked> 禁止再分发（对方不得转发）
          </label>
          <button class="btn" id="btn-ix-export">生成 bundle</button>
          <span class="hint" id="ix-export-msg"></span>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h">导入 bundle · 收下别人的数据（先看清单，再决定收不收）</div>
      <div style="padding:12px 14px">
        <div id="ix-drop" class="ix-drop">
          把 bundle <b>文件夹</b>拖到这里，或点击选择文件夹
          <input type="file" id="ix-dir" webkitdirectory directory multiple hidden>
        </div>
        <div id="ix-preview"></div>
      </div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h">入站来源</div>
      <div id="ix-sources"></div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h">三个端口</div>
      <div id="ix-ports"></div>
    </div>
  </section>

  <section id="view-trade" hidden>
    <div class="banner"><span>⇌</span><div>交易的是<b>一次可撤销、有上限、带披露规格的取用权</b>，不是数据本身，也没有价格与货币。
      <b>签发授权凭证只在终端做</b>；这里只做挂牌、受理与<b>撤销</b>（撤销是收紧方向，签发是放宽）。
      披露报告与摘要可见，<b>视图内容不会出现在这里</b>。</div></div>
    <div class="headline"><h2>交易</h2><span class="sub" id="trade-sub"></span>
      <span style="margin-left:auto"><button class="btn" id="trade-refresh">刷新</button></span>
    </div>
    <div id="tr-action-out"></div>

    <div class="panel">
      <div class="panel-h" id="tr-tradable-h">可授权条目</div>
      <div id="tr-tradable"></div>
    </div>
    <div class="panel" style="margin-top:12px">
      <div class="panel-h" id="tr-blocked-h">暂不可挂牌（列出具体原因）</div>
      <div id="tr-blocked"></div>
    </div>

    <div class="panel" id="tr-offer-panel" style="margin-top:12px">
      <div class="panel-h">挂牌 · 设置授权条件（无价格、无金额、无「最优」）</div>
      <div style="padding:12px 14px">
        <div class="tr-grid">
          <label class="tr-lab">条目
            <select id="tr-ref" class="ix-sel"></select>
          </label>
          <label class="tr-lab">用途
            <select id="tr-purpose" class="ix-sel">
              <option value="analysis">analysis · 分析</option>
              <option value="modeling">modeling · 建模</option>
              <option value="training">training · 训练</option>
            </select>
          </label>
          <label class="tr-lab">条款（非货币）
            <select id="tr-terms" class="ix-sel">
              <option value="none">none · 无附加条款</option>
              <option value="attribution">attribution · 署名</option>
              <option value="reciprocal">reciprocal · 互惠</option>
              <option value="grant">grant · 授权回馈</option>
            </select>
          </label>
          <label class="tr-lab">期限（小时，留空=不限）
            <input id="tr-ttl" class="ix-input" inputmode="numeric" placeholder="例如 72">
          </label>
          <label class="tr-lab">次数上限（留空=不限）
            <input id="tr-limit" class="ix-input" inputmode="numeric" placeholder="例如 5">
          </label>
          <label class="tr-lab">披露规格
            <select id="tr-vkind" class="ix-sel">
              <option value="">不指定（仅非 sensitive）</option>
              <option value="aggregate">aggregate · 聚合结果</option>
              <option value="model_update">model_update · 模型更新</option>
            </select>
          </label>
          <label class="tr-lab">最小分组（aggregate 用，≥20）
            <input id="tr-ming" class="ix-input" inputmode="numeric" value="20">
          </label>
          <label class="tr-lab">DP epsilon（≤1.0）
            <input id="tr-eps" class="ix-input" inputmode="decimal" value="1.0">
          </label>
        </div>
        <div class="hint" style="margin-top:8px">
          sensitive 只能 aggregate / model_update，且须设期限（≤720h）与次数（≤10）；critical 连授权都不做。
          界面只提交规格（kind / 阈值 / DP），不提交也不展示视图内容。
        </div>
        <div class="tr-row" style="margin-top:10px">
          <button class="btn" id="tr-review-btn">先看合规</button>
          <button class="btn" id="tr-offer-btn">挂牌</button>
          <span class="hint" id="tr-offer-msg"></span>
        </div>
        <div id="tr-review-out"></div>
      </div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h" id="tr-listings-h">我的挂牌</div>
      <div id="tr-listings"></div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h">登记需求（受权方 · 无价格）</div>
      <div style="padding:12px 14px">
        <div class="tr-grid">
          <label class="tr-lab">受权方 DID
            <input id="tr-d-to" class="ix-input" placeholder="did:dsai:…" spellcheck="false">
          </label>
          <label class="tr-lab">用途
            <select id="tr-d-purpose" class="ix-sel">
              <option value="analysis">analysis</option>
              <option value="modeling">modeling</option>
              <option value="training">training</option>
            </select>
          </label>
          <label class="tr-lab">定向挂牌（可选）
            <select id="tr-d-listing" class="ix-sel"></select>
          </label>
          <label class="tr-lab">期限（小时）
            <input id="tr-d-ttl" class="ix-input" inputmode="numeric" placeholder="留空=不限">
          </label>
          <label class="tr-lab">次数
            <input id="tr-d-uses" class="ix-input" inputmode="numeric" placeholder="留空=不限">
          </label>
          <label class="tr-lab">期望披露规格（可选）
            <select id="tr-d-vkind" class="ix-sel">
              <option value="">未指定</option>
              <option value="aggregate">aggregate</option>
              <option value="model_update">model_update</option>
            </select>
          </label>
        </div>
        <div class="tr-row" style="margin-top:8px">
          <label class="askopt"><input type="checkbox" id="tr-d-attr"> 接受署名条款</label>
          <label class="askopt"><input type="checkbox" id="tr-d-recip"> 接受互惠条款</label>
          <button class="btn" id="tr-demand-btn">登记需求</button>
          <span class="hint" id="tr-demand-msg"></span>
        </div>
        <div class="hint" style="margin-top:6px">sensitive 挂牌的需求必须选披露规格（aggregate / model_update），否则不相容。</div>
      </div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h" id="tr-demands-h">收到的需求</div>
      <div id="tr-demands"></div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h" id="tr-matches-h">条件相容匹配</div>
      <div id="tr-matches"></div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h" id="tr-deals-h">成交记录</div>
      <div class="tr-row" style="padding:10px 14px 0">
        <input id="tr-deal-kw" class="ix-input" style="flex:1;min-width:180px"
               placeholder="过滤：条目 ref / 成交 ID / 凭证 ID" spellcheck="false">
        <select id="tr-deal-party" class="ix-sel"><option value="">全部对手方</option></select>
        <select id="tr-deal-time" class="ix-sel">
          <option value="">全部时间</option>
          <option value="7">最近 7 天</option>
          <option value="30">最近 30 天</option>
        </select>
      </div>
      <div id="tr-deals"></div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h" id="tr-caps-h">授权凭证</div>
      <div class="hint" id="tr-caps-note" style="padding:10px 14px 0">
        签发授权凭证只在终端做；界面只可撤销（撤销是收紧方向），没有签发按钮。
      </div>
      <div id="tr-caps"></div>
    </div>

    <div class="panel" style="margin-top:12px">
      <div class="panel-h" id="tr-ledger-h">授权台账时间线</div>
      <div id="tr-ledger"></div>
    </div>
  </section>

  <section id="view-settings" hidden>
    <div class="headline"><h2>设置</h2><span class="sub" id="set-sub"></span></div>
    <div id="set-groups"></div>
    <div style="display:flex;align-items:center;gap:10px;margin-top:14px">
      <button class="btn" id="btn-set-save">保存修改</button>
      <span class="hint">安全与互联两档需要主密码；新条目出站下限只能往严改</span>
    </div>
  </section>
</main>

<aside id="drawer" hidden>
  <div class="d-h"><h3 id="d-title">详情</h3><button id="d-close" title="关闭">✕</button></div>
  <div class="d-b" id="d-body"></div>
</aside>

<div id="toast"></div>
<input type="file" id="file-input" multiple hidden>
<div id="ctx" class="ctx" hidden></div>
<div id="confirm" hidden style="position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:80;display:flex;align-items:center;justify-content:center">
  <div class="panel" style="max-width:420px;width:90vw;padding:20px">
    <h3 id="cf-title" style="margin:0 0 10px;font-size:15px">确认操作</h3>
    <div id="cf-body" class="hint"></div>
    <input id="cf-input" hidden autocomplete="off" spellcheck="false">
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:18px">
      <button class="btn" id="cf-cancel">取消</button>
      <button class="btn" id="cf-ok" style="border-color:var(--danger);color:var(--danger)">确认</button>
    </div>
  </div>
</div>
<script src="/app.js"></script>
</body>
</html>
"""

JS = r"""
'use strict';

const state = {
  path: '/', view: 'overview', item: null,
  sel: new Set(),          // 选中条目的 ref
  anchor: null,            // Shift 连选的锚点
  rows: [],                // 当前目录条目（与显示顺序一致，连选靠它）
  dirs: [],                // 当前目录的子目录
  sort: { key: 'name', dir: 1 },
  clip: null,              // {mode:'copy'|'cut', refs:[], from:'/path'}
  bundleRefs: [],          // 浏览页选中、带到互联页导出的条目 [{ref,name,path}]
  stage: null,             // 已暂存待确认的 bundle 清单（stage id 在 preview.stage）
};
const VIEWS = ['overview','browse','timeline','ask','status','entities',
               'caps','egress','audit','sync','doctor','sessions','voice',
               'profiles','archive','interconnect','trade','settings'];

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

/* 错误也带上是哪个错误码：有些拒绝（比如 no-reshare）要按 code 分支处理，
   只看 message 就得做字符串匹配，一改文案前端就静默失效。 */
function enrich(body, status, msg) {
  const err = new Error(msg);
  const e = (body && body.error) || {};
  err.code = e.code || 'E_ERROR';
  err.status = status;
  err.hint = e.hint || '';
  err.details = e.details || null;
  return err;
}

async function api(path, params) {
  const qs = params ? '?' + new URLSearchParams(params).toString() : '';
  const res = await fetch(path + qs, { credentials: 'same-origin' });
  let body = null;
  try { body = await res.json(); } catch (e) { body = null; }
  if (!res.ok) {
    if (res.status === 401) { showFatal('会话已失效', '请回到终端重新运行 dsai ui，用新的一次性链接打开。'); }
    const msg = (body && body.error && body.error.message) || ('HTTP ' + res.status);
    throw enrich(body, res.status, msg);
  }
  // 服务端统一包成 {ok, data}；这里解包一次，所有视图都拿真实结构。
  // （v0.7.0 忘了这一步，页面能开、数据区全空——HTTP 200 不等于渲染正确。）
  if (body && body.ok === true && Object.prototype.hasOwnProperty.call(body, 'data')) {
    return body.data;
  }
  return body;
}

/* ---------- 写请求（受控） ---------- */

async function apiWrite(path, payload) {
  const res = await fetch(path, {
    method: 'POST', credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  let body = null;
  try { body = await res.json(); } catch (e) {}
  if (!res.ok) {
    const msg = (body && body.error && body.error.message) || ('HTTP ' + res.status);
    throw enrich(body, res.status, msg);
  }
  return body.data;
}

async function uploadFiles(files, vpath, policy) {
  const fd = new FormData();
  fd.append('path', vpath);
  // 策略跟着文件一起走：语音默认 gated，用户在录音面板显式选 never 时
  // 必须在**入库那一次**就生效，不能先存进去再补——那中间有一段时间是按
  // 默认档存着的。
  if (policy) fd.append('policy', policy);
  for (const f of files) fd.append('file', f, f.name);
  const res = await fetch('/api/write/upload', {
    method: 'POST', credentials: 'same-origin', body: fd,
  });
  let body = null;
  try { body = await res.json(); } catch (e) {}
  if (!res.ok) {
    const msg = (body && body.error && body.error.message) || ('HTTP ' + res.status);
    throw new Error(msg);
  }
  return body.data;
}

let confirmResolve = null;
let confirmExpect = null;      // 需要手输校验串时非空
let confirmSecret = false;     // 需要输入密码时 true（返回值即密码）
function askConfirm(title, text, okLabel, expect) {
  $('#cf-title').textContent = title;
  $('#cf-body').textContent = text;
  $('#cf-ok').textContent = okLabel || '确认';
  confirmExpect = expect || null;
  confirmSecret = false;
  const inp = $('#cf-input');
  inp.type = 'text';
  inp.hidden = !confirmExpect;
  inp.value = '';
  inp.placeholder = confirmExpect ? ('输入 ' + confirmExpect + ' 以确认') : '';
  $('#confirm').hidden = false;
  if (confirmExpect) setTimeout(() => inp.focus(), 30);
  return new Promise((resolve) => { confirmResolve = resolve; });
}

/* 需要密码的二次确认：返回输入的密码字符串，取消返回 false。
   密码只经请求体传给服务端，不写 localStorage、不进 URL、不打日志。 */
function askSecret(title, text, okLabel) {
  $('#cf-title').textContent = title;
  $('#cf-body').textContent = text;
  $('#cf-ok').textContent = okLabel || '确认';
  confirmExpect = null;
  confirmSecret = true;
  const inp = $('#cf-input');
  inp.hidden = false;
  inp.type = 'password';
  inp.value = '';
  inp.placeholder = '主密码';
  $('#confirm').hidden = false;
  setTimeout(() => inp.focus(), 30);
  return new Promise((resolve) => { confirmResolve = resolve; });
}
function closeConfirm(value) {
  // 需要密码时，返回值就是用户输入的密码本身（空密码一律当取消）
  if (value && confirmSecret) {
    const typed = $('#cf-input').value;
    value = typed.trim() ? typed : false;
    if (!value) toast('需要输入密码，已取消');
  }
  // 要求手输校验串时，输错一律当取消（不给出"差不多就行"的余地）
  if (value && confirmExpect && $('#cf-input').value.trim() !== confirmExpect) {
    toast('名称不匹配，已取消');
    value = false;
  }
  $('#confirm').hidden = true;
  const r = confirmResolve;
  confirmResolve = null;
  confirmExpect = null;
  confirmSecret = false;
  const inp = $('#cf-input');
  inp.type = 'text';
  inp.value = '';
  if (r) r(value);
}
$('#cf-cancel').onclick = () => closeConfirm(false);
$('#cf-ok').onclick = () => closeConfirm(true);
$('#cf-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') closeConfirm(true);
  if (e.key === 'Escape') closeConfirm(false);
});

function downloadData(data) {
  const bin = atob(data.data);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const url = URL.createObjectURL(new Blob([bytes], { type: data.mime || 'application/octet-stream' }));
  const a = document.createElement('a');
  a.href = url; a.download = data.name || 'download';
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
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

function makeDropTarget(node, targetPath) {
  node.ondragover = (e) => { e.preventDefault(); node.classList.add('drop-hover'); };
  node.ondragleave = () => node.classList.remove('drop-hover');
  node.ondrop = (e) => {
    e.preventDefault();
    e.stopPropagation();
    node.classList.remove('drop-hover');
    dropMove(targetPath);
  };
}

function renderCrumb(path) {
  const c = $('#crumb');
  c.innerHTML = '';
  const root = el('a', null, '根目录');
  root.onclick = () => loadDir('/');
  makeDropTarget(root, '/');          // 面包屑也是拖放目标：拖到「根目录」即移到 /
  c.appendChild(root);
  let acc = '';
  segments(path).forEach((seg) => {
    const sep = el('span', 'sep', '/');
    c.appendChild(sep);
    acc += '/' + seg;
    const a = el('a', null, seg);
    const target = acc;
    a.onclick = () => loadDir(target);
    makeDropTarget(a, target);
    c.appendChild(a);
  });
}

async function loadDir(path) {
  state.path = path;
  state.sel.clear();
  state.anchor = null;
  renderCrumb(path);
  if (state.view === 'browse') {
    try { history.replaceState(null, '', '#' + hashFor('browse')); } catch (e) {}
  }
  $('#dir-title').textContent = path;
  try {
    const data = await api('/api/tree', { path });
    state.items = data.items || [];
    state.dirs = data.dirs || [];
    renderDirs(data);
    renderItems(data);
    syncToolbar();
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
    up.ondragover = (e) => { e.preventDefault(); up.classList.add('drop-hover'); };
    up.ondragleave = () => up.classList.remove('drop-hover');
    up.ondrop = (e) => { e.preventDefault(); up.classList.remove('drop-hover'); dropMove(target); };
    box.appendChild(up);
  }
  const dirs = data.dirs || [];
  if (!dirs.length && state.path === '/') {
    box.appendChild(el('div', 'empty', '无子目录'));
    return;
  }
  dirs.forEach((d) => {
    const full = d.path || (state.path.replace(/\/$/, '') + '/' + d.name);
    const row = el('div', 'dir');
    row.appendChild(el('span', null, '📁'));
    row.appendChild(el('span', null, d.name));
    row.appendChild(el('span', 'n', d.item_count));
    row.dataset.path = full;
    row.onclick = () => loadDir(full);
    row.oncontextmenu = (e) => openDirMenu(e, full, d.name);
    // 目录也是拖放目标：把选中条目拖到目录上即移动
    row.ondragover = (e) => { e.preventDefault(); row.classList.add('drop-hover'); };
    row.ondragleave = () => row.classList.remove('drop-hover');
    row.ondrop = (e) => { e.preventDefault(); e.stopPropagation(); row.classList.remove('drop-hover'); dropMove(full); };
    box.appendChild(row);
  });
}

function policyChip(p) {
  if (!p || p === 'gated') return null;
  const cls = 'chip ' + (p === 'never' ? 'never' : 'open');
  return el('span', cls, p);
}

const SORT_COLS = [
  ['name', '名称'], ['schema', '类型'], ['classification', '分类'],
  ['size', '大小'], ['created', '时间'], ['mark', '标记'], ['act', '操作'],
];

function sortedItems(items) {
  const { key, dir } = state.sort;
  if (!key) return items.slice();
  const field = key === 'mark' ? 'egress_policy' : key;   // 标记列按出站策略排
  const out = items.slice();
  out.sort((a, b) => {
    let x = a[field], y = b[field];
    if (field === 'name') { x = String(x || '').toLowerCase(); y = String(y || '').toLowerCase(); }
    if (x === y) return 0;
    if (x === undefined || x === null || x === '') return 1;
    if (y === undefined || y === null || y === '') return -1;
    return (x > y ? 1 : -1) * dir;
  });
  return out;
}

function renderItems(data) {
  const box = $('#items');
  box.innerHTML = '';
  const items = sortedItems(data.items || []);
  state.rows = items;                 // 连选用：与显示顺序严格一致
  $('#items-h').textContent = `条目 ${items.length}`;
  if (!items.length) {
    box.appendChild(el('div', 'empty', '这个目录里没有条目'));
    return;
  }
  const table = el('table', 'items');
  const thead = el('thead');
  const htr = el('tr');
  // 表头全选框
  const thAll = el('th');
  thAll.style.width = '24px';
  const all = document.createElement('input');
  all.type = 'checkbox';
  all.title = '全选 / 取消（Ctrl+A）';
  all.onchange = () => { if (all.checked) selectAll(); else clearSel(); };
  all.dataset.role = 'select-all';
  thAll.appendChild(all);
  htr.appendChild(thAll);
  SORT_COLS.forEach(([key, label]) => {
    const th = el('th', null, label);
    if (state.sort.key === key) {
      th.appendChild(el('span', 'ar', state.sort.dir > 0 ? '▲' : '▼'));
    }
    if (key !== 'act') th.onclick = () => {
      state.sort = { key, dir: state.sort.key === key ? -state.sort.dir : 1 };
      renderItems({ items: data.items || [] });
      syncToolbar();
    };
    htr.appendChild(th);
  });
  thead.appendChild(htr);
  table.appendChild(thead);
  const tbody = el('tbody');
  items.forEach((it) => {
    const tr = el('tr');
    tr.dataset.ref = it.ref;
    tr.draggable = true;

    const ck = el('td', 'ck');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = state.sel.has(it.ref);
    cb.onclick = (e) => { e.stopPropagation(); toggleSel(it.ref, e); };
    ck.appendChild(cb);
    tr.appendChild(ck);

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

    const act = el('td');
    act.style.whiteSpace = 'nowrap';
    const dl = el('button', 'btn', '下载');
    dl.style.cssText = 'padding:3px 8px;margin-right:4px;font-size:12px';
    dl.title = '导出到本机';
    dl.onclick = (e) => { e.stopPropagation(); doDownload(it); };
    act.appendChild(dl);
    const more = el('button', 'btn', '⋯');
    more.style.cssText = 'padding:3px 7px;font-size:12px';
    more.title = '更多操作';
    more.onclick = (e) => { e.stopPropagation(); selectOnly(it.ref); openItemMenu(e, it); };
    act.appendChild(more);
    tr.appendChild(act);

    tr.onclick = (e) => clickRow(it, e);
    tr.ondblclick = () => openItem(it.ref);
    tr.oncontextmenu = (e) => {
      if (!state.sel.has(it.ref)) selectOnly(it.ref);
      openItemMenu(e, it);
    };
    tr.ondragstart = (e) => {
      if (!state.sel.has(it.ref)) selectOnly(it.ref);
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', Array.from(state.sel).join(','));
      tr.classList.add('dragging');
    };
    tr.ondragend = () => {
      tr.classList.remove('dragging');
      document.querySelectorAll('.drop-hover').forEach((n) => n.classList.remove('drop-hover'));
    };
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  box.appendChild(table);
  syncToolbar();
}

/* ---------- 选择 / 剪贴板 / 右键菜单 / 拖拽 ---------- */

function clickRow(it, e) {
  if (e.shiftKey && state.anchor) {
    const rows = state.rows || [];
    const a = rows.findIndex((r) => r.ref === state.anchor);
    const b = rows.findIndex((r) => r.ref === it.ref);
    if (a >= 0 && b >= 0) {
      const [lo, hi] = a <= b ? [a, b] : [b, a];
      for (let i = lo; i <= hi; i++) state.sel.add(rows[i].ref);
      paintSel();
      syncToolbar();
      return;
    }
  }
  if (e.ctrlKey || e.metaKey) {
    state.sel.has(it.ref) ? state.sel.delete(it.ref) : state.sel.add(it.ref);
    state.anchor = it.ref;
    paintSel(); syncToolbar();
    return;
  }
  selectOnly(it.ref);
}

function selectOnly(ref) {
  state.sel.clear();
  state.sel.add(ref);
  state.anchor = ref;
  paintSel(); syncToolbar();
}

function toggleSel(ref) {
  state.sel.has(ref) ? state.sel.delete(ref) : state.sel.add(ref);
  state.anchor = ref;
  paintSel(); syncToolbar();
}

function selectAll() {
  (state.rows || []).forEach((r) => state.sel.add(r.ref));
  paintSel(); syncToolbar();
}

function clearSel() {
  state.sel.clear();
  state.anchor = null;
  paintSel(); syncToolbar();
}

function paintSel() {
  document.querySelectorAll('#items tbody tr').forEach((tr) => {
    const on = state.sel.has(tr.dataset.ref);
    tr.classList.toggle('sel', on);
    const cb = tr.querySelector('td.ck input');
    if (cb) cb.checked = on;
  });
  const all = document.querySelector('th input[data-role="select-all"]');
  if (all) {
    const n = (state.rows || []).length;
    all.checked = n > 0 && state.sel.size === n;
    all.indeterminate = state.sel.size > 0 && state.sel.size < n;
  }
}

function syncToolbar() {
  const n = state.sel.size;
  const clip = state.clip;
  $('#tb-copy').disabled = n === 0;
  $('#tb-cut').disabled = n === 0;
  $('#tb-paste').disabled = !(clip && clip.refs.length);
  $('#tb-rename').disabled = n !== 1;
  $('#tb-delete').disabled = n === 0;
  $('#tb-bundle').disabled = n === 0;
  let txt = n ? `已选 ${n} 项` : '未选中';
  if (clip && clip.refs.length) {
    txt += `　·　剪贴板 ${clip.mode === 'copy' ? '复制' : '剪切'} ${clip.refs.length} 项`;
  }
  $('#selinfo').textContent = txt;
}

function selRefs() { return Array.from(state.sel); }

/* ---- 右键菜单 ---- */

function closeCtx() { $('#ctx').hidden = true; }

function openMenu(e, entries) {
  e.preventDefault();
  e.stopPropagation();
  const box = $('#ctx');
  box.innerHTML = '';
  entries.forEach((en) => {
    if (en === '-') { box.appendChild(el('div', 'div')); return; }
    const row = el('div', 'it' + (en.danger ? ' danger' : '') + (en.disabled ? ' dis' : ''));
    row.appendChild(el('span', null, en.icon || ''));
    row.appendChild(el('span', null, en.label));
    if (en.key) row.appendChild(el('span', 'k', en.key));
    if (!en.disabled) row.onclick = () => { closeCtx(); en.fn(); };
    box.appendChild(row);
  });
  box.hidden = false;
  // 贴边翻转，避免菜单跑出视口
  const r = box.getBoundingClientRect();
  const x = Math.min(e.clientX, window.innerWidth - r.width - 8);
  const y = Math.min(e.clientY, window.innerHeight - r.height - 8);
  box.style.left = Math.max(6, x) + 'px';
  box.style.top = Math.max(6, y) + 'px';
}

function openItemMenu(e, it) {
  openMenu(e, [
    { icon: '⤓', label: '下载到本机', fn: () => doDownload(it) },
    '-',
    { icon: '⧉', label: '复制', key: 'Ctrl+C', fn: () => setClip('copy') },
    { icon: '✂', label: '剪切', key: 'Ctrl+X', fn: () => setClip('cut') },
    { icon: '📋', label: '粘贴到当前目录', key: 'Ctrl+V',
      disabled: !(state.clip && state.clip.refs.length), fn: doPaste },
    '-',
    { icon: '✎', label: '重命名', key: 'F2',
      disabled: state.sel.size !== 1, fn: doRenameSelected },
    { icon: '↦', label: '移动到…', fn: doMoveSelected },
    { icon: 'ℹ', label: '属性', key: 'Enter', fn: () => openItem(it.ref) },
    '-',
    { icon: '🗑', label: `删除${state.sel.size > 1 ? ` ${state.sel.size} 项` : ''}`,
      key: 'Del', danger: true, fn: doDeleteSelected },
  ]);
}

function openDirMenu(e, path, name) {
  openMenu(e, [
    { icon: '📂', label: '打开', fn: () => loadDir(path) },
    { icon: '📋', label: '粘贴到此目录',
      disabled: !(state.clip && state.clip.refs.length), fn: () => pasteInto(path) },
    '-',
    { icon: '✎', label: '重命名目录', fn: () => doRenameDir(path, name) },
    { icon: '🗑', label: '删除目录…', danger: true, fn: () => doRemoveDir(path, name) },
  ]);
}

document.addEventListener('click', closeCtx);
document.addEventListener('scroll', closeCtx, true);
window.addEventListener('resize', closeCtx);

/* ---- 剪贴板 ---- */

function setClip(mode) {
  const refs = selRefs();
  if (!refs.length) return;
  state.clip = { mode, refs, from: state.path };
  toast(`已${mode === 'copy' ? '复制' : '剪切'} ${refs.length} 项`);
  syncToolbar();
}

function pasteInto(dst) {
  const clip = state.clip;
  if (!clip || !clip.refs.length) return;
  const uri = clip.mode === 'copy' ? '/api/write/copy' : '/api/write/mv';
  apiWrite(uri, { refs: clip.refs, dst })
    .then((res) => {
      const ok = (res.copied || res.moved || []).length;
      const bad = (res.failed || []).length;
      toast(`${clip.mode === 'copy' ? '已粘贴' : '已移动'} ${ok} 项` + (bad ? `，失败 ${bad} 项` : ''));
      if (clip.mode === 'cut') { state.clip = null; state.sel.clear(); }
      loadDir(state.path);
    })
    .catch((err) => toast('粘贴失败：' + err.message));
}

function doPaste() { pasteInto(state.path); }

/* ---- 重命名 / 移动 / 删除 ---- */

function doRenameSelected() {
  if (state.sel.size !== 1) { toast('一次只能重命名一项'); return; }
  const ref = selRefs()[0];
  const it = (state.rows || []).find((r) => r.ref === ref) || {};
  const old = it.name || '';
  const name = window.prompt('新名称：', old);
  if (!name || name === old) return;
  const dst = (state.path === '/' ? '' : state.path) + '/' + name.trim().replace(/^\/+/, '');
  apiWrite('/api/write/mv', { src: ref, dst })
    .then(() => { toast('已重命名'); loadDir(state.path); })
    .catch((err) => toast('重命名失败：' + err.message));
}

function doMoveSelected() {
  const refs = selRefs();
  if (!refs.length) return;
  const dst = window.prompt('移动到哪个虚拟目录？（输入完整路径，如 /归档/2027）', state.path);
  if (!dst) return;
  apiWrite('/api/write/mv', refs.length === 1 ? { src: refs[0], dst } : { refs, dst })
    .then((res) => {
      const ok = (res.moved || [res]).length;
      const bad = (res.failed || []).length;
      toast(`已移动 ${ok} 项` + (bad ? `，失败 ${bad} 项` : ''));
      state.sel.clear();
      loadDir(state.path);
    })
    .catch((err) => toast('移动失败：' + err.message));
}

async function doDeleteSelected() {
  const refs = selRefs();
  if (!refs.length) return;
  const label = refs.length === 1
    ? ((state.rows || []).find((r) => r.ref === refs[0]) || {}).name || refs[0].slice(0, 8)
    : `${refs.length} 个条目`;
  const ok = await askConfirm('不可逆删除',
    `将即时销毁「${label}」并写同步墓碑，无法恢复。确认继续？`, '销毁');
  if (!ok) return;
  try {
    const res = await apiWrite('/api/write/rm', { refs, confirm: true });
    const destroyed = Array.isArray(res.destroyed) ? res.destroyed.length : 1;
    const bad = (res.failed || []).length;
    toast(`已销毁 ${destroyed} 项` + (bad ? `，失败 ${bad} 项` : ''));
    state.sel.clear();
    loadDir(state.path);
  } catch (err) { toast('删除失败：' + err.message); }
}

function doRenameDir(path, name) {
  const next = window.prompt('目录新名称：', name);
  if (!next || next === name) return;
  const dst = path.replace(/\/[^/]+$/, '') + '/' + next.trim().replace(/^\/+/, '');
  apiWrite('/api/write/mv', { src: path, dst })
    .then(() => { toast('目录已重命名'); loadDir(state.path); })
    .catch((err) => toast('重命名失败：' + err.message));
}

async function doRemoveDir(path, name) {
  const ok = await askConfirm(
    '删除目录（不可逆）',
    `目录「${name}」及其中所有条目都会被立即销毁，无法恢复。请手输目录名确认：`,
    '销毁目录', name);
  if (!ok) return;
  try {
    const res = await apiWrite('/api/write/rmdir',
      { path, confirm: true, confirm_name: name });
    if (res.partial) {
      toast(`已销毁 ${res.destroyed} 项，但有 ${res.failed.length} 项失败，目录保留`);
    } else {
      toast(`目录已删除（销毁 ${res.destroyed} 个条目）`);
    }
    loadDir(state.path);
  } catch (err) { toast('删除目录失败：' + err.message); }
}

/* ---- 拖拽移动 ---- */

function dropMove(dst) {
  const refs = selRefs();
  if (!refs.length) return;
  const target = dst || state.path;
  if (target === state.path) return;      // 拖回原目录：无动作
  apiWrite('/api/write/mv', { refs, dst: target })
    .then((res) => {
      const ok = (res.moved || []).length;
      const bad = (res.failed || []).length;
      toast(`已移动 ${ok} 项到 ${target}` + (bad ? `，失败 ${bad} 项` : ''));
      state.sel.clear();
      loadDir(state.path);
    })
    .catch((err) => toast('移动失败：' + err.message));
}

/* ---- 工具栏与快捷键 ---- */

$('#tb-copy').onclick = () => setClip('copy');
$('#tb-cut').onclick = () => setClip('cut');
$('#tb-paste').onclick = doPaste;
$('#tb-rename').onclick = doRenameSelected;
$('#tb-delete').onclick = doDeleteSelected;
$('#tb-refresh').onclick = () => loadDir(state.path);

document.addEventListener('keydown', (e) => {
  if (state.view !== 'browse') return;
  const t = e.target;
  const typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
  if (typing || !$('#confirm').hidden) return;
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === 'a') { e.preventDefault(); selectAll(); return; }
  if (mod && e.key.toLowerCase() === 'c') { e.preventDefault(); setClip('copy'); return; }
  if (mod && e.key.toLowerCase() === 'x') { e.preventDefault(); setClip('cut'); return; }
  if (mod && e.key.toLowerCase() === 'v') { e.preventDefault(); doPaste(); return; }
  if (e.key === 'Delete') { e.preventDefault(); doDeleteSelected(); return; }
  if (e.key === 'F2') { e.preventDefault(); doRenameSelected(); return; }
  if (e.key === 'Escape') { clearSel(); closeCtx(); return; }
  if (e.key === 'Enter' && state.sel.size === 1) {
    e.preventDefault();
    openItem(selRefs()[0]);
  }
});

/* ---------- 文件操作 ---------- */

async function doDownload(it) {
  try {
    toast('正在导出…');
    const data = await apiWrite('/api/write/export', { ref: it.ref });
    downloadData(data);
    toast('已下载 ' + data.name);
  } catch (e) { toast('下载失败：' + e.message); }
}

$('#btn-upload').onclick = () => { $('#file-input').value = ''; $('#file-input').click(); };
$('#file-input').addEventListener('change', async (e) => {
  const files = Array.from(e.target.files || []);
  if (!files.length) return;
  toast('上传中…');
  try {
    const res = await uploadFiles(files, state.path);
    if (res && (res.uploaded || res.failed)) {
      const ok = (res.uploaded || []).length;
      const bad = res.failed || [];
      toast(bad.length
        ? ('已入库 ' + ok + ' 个，失败 ' + bad.length + ' 个（' + bad[0].name + '：' + bad[0].message + '）')
        : ('已入库 ' + ok + ' 个文件'));
    } else {
      toast('已入库 1 个文件');
    }
    loadDir(state.path);
  } catch (err) { toast('上传失败：' + err.message); }
});

$('#btn-mkdir').onclick = () => {
  const name = window.prompt('新目录名称（当前目录 ' + state.path + ' 下）：');
  if (!name) return;
  const target = (state.path === '/' ? '' : state.path) + '/' + name.trim().replace(/^\/+/, '');
  apiWrite('/api/write/mkdir', { path: target })
    .then(() => { toast('已创建'); loadDir(state.path); })
    .catch((e) => toast('创建失败：' + e.message));
};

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

/* ---------- v2 只读视图 ---------- */

function renderKpis(wrap, pairs) {
  wrap.innerHTML = '';
  pairs.forEach(([label, value]) => {
    const c = el('div', 'card');
    const lab = el('div', 'sub', label);
    lab.style.cssText = 'color:var(--fg-3);font-size:12px';
    c.appendChild(lab);
    const big = el('div', 'kpi', value);
    c.appendChild(big);
    wrap.appendChild(c);
  });
}

function miniCard(title) {
  const c = el('div', 'panel');
  c.appendChild(el('div', 'panel-h', title));
  const body = el('div');
  body.style.padding = '12px 14px';
  c.appendChild(body);
  return [c, body];
}

function kvRows(rows) {
  const box = el('div', 'rows');
  rows.forEach(([k, v]) => {
    const r = el('div', 'row');
    r.appendChild(el('span', 'k', k));
    r.appendChild(el('span', null, v === undefined || v === null ? '—' : v));
    box.appendChild(r);
  });
  return box;
}

async function refreshBadges() {
  // 顶栏徽章是常驻安全信号，不能只在概览页才刷新——深链直接进别的视图会显示成 —
  try {
    const o = await api('/api/overview');
    $('#badge-version').textContent = o.version ? ('v' + o.version) : '—';
    $('#badge-profile').textContent = '档案 ' + (o.profile || 'default');
    $('#badge-policy').textContent = '下限 ' + (o.default_policy || 'open');
  } catch (e) { /* 徽章不是关键路径 */ }
}

async function loadOverview() {
  try {
    const o = await api('/api/overview');
    $('#ov-sub').textContent = o.version ? ('v' + o.version + ' · ' + short(o.did || '', 16)) : '';
    $('#badge-version').textContent = o.version ? ('v' + o.version) : '—';
    $('#badge-profile').textContent = '档案 ' + (o.profile || 'default');
    $('#badge-policy').textContent = '下限 ' + (o.default_policy || 'open');
    renderKpis($('#ov-cards'), [
      ['条目总数', o.stats.total_items ?? 0],
      ['加密体积', fmtSize(o.stats.total_size)],
      ['知识实体', o.entities.total ?? 0],
      ['有效凭证', o.caps ?? 0],
    ]);
    const mid = $('#ov-mid');
    mid.innerHTML = '';
    const [ec, eb] = miniCard('出站策略');
    eb.appendChild(kvRows([['gated / 需凭证', o.egress.gated ?? 0],
                           ['never / 不外传', o.egress.never ?? 0],
                           ['open / 本机', o.egress.open ?? 0]]));
    mid.appendChild(ec);
    const [sc, sb] = miniCard('同步');
    if (!o.sync || !o.sync.configured) {
      sb.appendChild(el('div', 'k', '未配置远端 · 仅本机'));
    } else {
      sb.appendChild(kvRows([['本地 / 远端', (o.sync.local_count ?? '-') + ' / ' + (o.sync.remote_count ?? '-')],
                             ['待上传 / 待拉取', (o.sync.ahead ?? 0) + ' / ' + (o.sync.behind ?? 0)],
                             ['墓碑 / 冲突', (o.sync.tombstones ?? 0) + ' / ' + (o.sync.conflicts ?? 0)]]));
    }
    mid.appendChild(sc);
    const rec = $('#ov-recent');
    rec.innerHTML = '';
    try {
      const tl = await api('/api/timeline', { limit: 5 });
      const items = (tl.groups || []).flatMap(g => g.items || []).slice(0, 5);
      if (!items.length) { rec.appendChild(el('div', 'empty', '还没有条目')); }
      items.forEach(it => {
        const r = el('div', 'row');
        r.style.cursor = 'pointer';
        r.appendChild(el('span', null, it.name || ('<' + it.ref.slice(0, 8) + '>')));
        r.appendChild(el('span', 'k', (it.created || '').slice(5, 16)));
        r.onclick = () => openItem(it.ref);
        rec.appendChild(r);
      });
    } catch (e) { rec.appendChild(el('div', 'k', '时间线暂不可用')); }
  } catch (e) { toast(e.message); }
}
$('#ov-more').onclick = () => switchView('timeline');

async function loadEntities() {
  const box = $('#entities-out');
  box.replaceChildren(el('div', 'empty', '加载中…'));
  try {
    const d = await api('/api/entities', { limit: 100 });
    box.innerHTML = '';
    const s = d.stats || {};
    const card = el('div', 'panel');
    const body = el('div');
    body.style.padding = '14px';
    box.appendChild(card);
    card.appendChild(el('div', 'panel-h', '提炼规模'));
    body.appendChild(kvRows([['实体数', s.entities ?? 0], ['关系数', s.links ?? 0],
                             ['人工关联', s.manual_links ?? 0], ['纠正数', s.corrections ?? 0],
                             ['已提炼条目', s.extracted_items ?? 0]]));
    card.appendChild(body);
    const list = el('div', 'panel');
    list.style.marginTop = '14px';
    list.appendChild(el('div', 'panel-h', '实体列表'));
    const lb = el('div');
    lb.style.padding = '6px';
    (d.entities || []).forEach(en => {
      const r = el('div', 'dir');
      r.appendChild(el('span', null, en.name));
      r.appendChild(el('span', 'n', en.kind + ' · ' + en.item_count));
      lb.appendChild(r);
    });
    if (!(d.entities || []).length) lb.appendChild(el('div', 'empty', '还没有提炼出实体'));
    list.appendChild(lb);
    box.appendChild(list);
  } catch (e) { box.replaceChildren(el('div', 'warn', e.message)); }
}

async function loadCaps() {
  const box = $('#caps-out');
  box.replaceChildren(el('div', 'empty', '加载中…'));
  let d, ix = null;
  try {
    d = await api('/api/caps');
    try { ix = await api('/api/interconnect'); } catch (e) { ix = null; }
    box.innerHTML = '';
    const dc = d.device_cap;
    const p = el('div', 'panel');
    p.appendChild(el('div', 'panel-h', '设备凭证'));
    const b = el('div');
    b.style.padding = '14px';
    if (!dc) {
      b.appendChild(el('div', 'k', '未签发 · 终端运行 egress cap issue 签发'));
    } else {
      b.appendChild(kvRows([['凭证 ID', dc.cap_id], ['受众', dc.aud],
                            ['过期', dc.exp || '不过期'], ['上限', dc.limit ?? '不限'],
                            ['已用', dc.used ?? 0], ['有效', dc.valid ? '是' : '否']]));
      const row = el('div');
      row.style.cssText = 'margin-top:10px';
      row.appendChild(ixRevokeBtn(dc.cap_id, '设备凭证'));
      b.appendChild(row);
    }
    p.appendChild(b);
    box.appendChild(p);

    const lp = el('div', 'panel');
    lp.style.marginTop = '14px';
    lp.appendChild(el('div', 'panel-h', '租约 ' + (d.leases || []).length));
    const lb = el('div');
    lb.style.padding = '6px';
    (d.leases || []).forEach((l) => {
      const r = el('div', 'ix-pick');
      const nm = el('span', 'nm', l.purpose || String(l.id).slice(0, 12));
      nm.title = `${l.id}　→ ${l.aud || ''}`;
      r.appendChild(nm);
      r.appendChild(el('span', 'meta', (l.exp || '不过期') + ' · 余 ' + (l.limit ?? '∞')));
      r.appendChild(ixRevokeBtn(l.id, '租约 ' + (l.purpose || String(l.id).slice(0, 8))));
      lb.appendChild(r);
    });
    if (!(d.leases || []).length) lb.appendChild(el('div', 'empty', '无有效租约'));
    lp.appendChild(lb);
    box.appendChild(lp);

    const rp = el('div', 'panel');
    rp.style.marginTop = '14px';
    const revoked = (ix && ix.revoked) || [];
    rp.appendChild(el('div', 'panel-h', '已撤销 ' + revoked.length));
    const rb = el('div');
    rb.style.cssText = 'padding:10px 14px;display:flex;gap:6px;flex-wrap:wrap';
    revoked.forEach((cid) => {
      const c = el('span', 'chip never', String(cid).slice(0, 12) + '…');
      c.title = cid;
      rb.appendChild(c);
    });
    if (!revoked.length) rb.appendChild(el('div', 'hint', '还没有撤销过任何凭证'));
    rp.appendChild(rb);
    box.appendChild(rp);
  } catch (e) { box.replaceChildren(el('div', 'warn', e.message)); }
}

async function loadEgress() {
  const box = $('#egress-out');
  box.replaceChildren(el('div', 'empty', '加载中…'));
  try {
    const d = await api('/api/egress-log', { limit: 80 });
    box.innerHTML = '';
    if (!(d.entries || []).length) { box.appendChild(el('div', 'empty', '暂无出站记录')); return; }
    const t = el('table');
    const htr = el('tr');
    ['时间', '动作', '策略', '判定', '原因', '目标'].forEach(x => htr.appendChild(el('th', null, x)));
    const thead = el('thead'); thead.appendChild(htr); t.appendChild(thead);
    const tb = el('tbody');
    d.entries.forEach(e => {
      const tr = el('tr');
      tr.appendChild(el('td', 'mut', (e.ts || '').slice(5, 16)));
      tr.appendChild(el('td', null, e.action));
      tr.appendChild(el('td', 'mut', e.policy));
      const dec = el('td', null, e.decision);
      if (e.reason_code && e.reason_code !== 'E_OK') dec.style.color = 'var(--danger)';
      tr.appendChild(dec);
      tr.appendChild(el('td', 'mut', e.reason_code || '—'));
      tr.appendChild(el('td', 'mut', e.target_type || '—'));
      tb.appendChild(tr);
    });
    t.appendChild(tb); box.appendChild(t);
  } catch (e) { box.replaceChildren(el('div', 'warn', e.message)); }
}

async function loadAudit() {
  const box = $('#audit-out');
  box.replaceChildren(el('div', 'empty', '加载中…'));
  try {
    const d = await api('/api/audit', { limit: 100 });
    box.innerHTML = '';
    if (!(d.entries || []).length) { box.appendChild(el('div', 'empty', '暂无审计记录')); return; }
    d.entries.forEach(a => {
      const r = el('div', 'row');
      r.appendChild(el('span', null, a.action + ' · ' + short(a.details || '', 60)));
      r.appendChild(el('span', 'k', (a.timestamp || '').slice(5, 16)));
      box.appendChild(r);
    });
  } catch (e) { box.replaceChildren(el('div', 'warn', e.message)); }
}

async function loadSync() {
  const box = $('#sync-out');
  box.replaceChildren(el('div', 'empty', '加载中…'));
  try {
    const s = await api('/api/sync');
    box.innerHTML = '';
    const p = el('div', 'panel');
    p.appendChild(el('div', 'panel-h', '同步状态'));
    const b = el('div'); b.style.padding = '14px';
    if (!s.configured) {
      b.appendChild(el('div', 'k', '未配置远端。同步需在终端设置远端后执行；此页只读查看。'));
    } else {
      b.appendChild(kvRows([['本地 / 远端条目', (s.local_count ?? '-') + ' / ' + (s.remote_count ?? '-')],
                            ['待上传 / 待拉取', (s.ahead ?? 0) + ' / ' + (s.behind ?? 0)],
                            ['版本向量', s.vv_status || '—'],
                            ['墓碑 / 冲突', (s.tombstones ?? 0) + ' / ' + (s.conflicts ?? 0)],
                            ['同设备', s.same_device ? '是' : '否']]));
    }
    p.appendChild(b); box.appendChild(p);
  } catch (e) { box.replaceChildren(el('div', 'warn', e.message)); }
}

async function loadDoctor() {
  const box = $('#doctor-out');
  const sub = $('#doctor-sub');
  box.replaceChildren(el('div', 'empty', '诊断中…'));
  try {
    const d = await api('/api/doctor');
    sub.textContent = d.status ? ('总体：' + d.status) : '';
    box.innerHTML = '';
    const g = d.summary || {};
    const head = el('div', 'panel');
    const hb = el('div'); hb.style.padding = '14px';
    head.appendChild(el('div', 'panel-h', '结果汇总'));
    hb.appendChild(kvRows([['正常', g.ok ?? 0], ['警告', g.warn ?? 0],
                           ['故障', g.fail ?? 0], ['跳过', g.skip ?? 0]]));
    head.appendChild(hb); box.appendChild(head);
    const list = el('div', 'panel'); list.style.marginTop = '14px';
    list.appendChild(el('div', 'panel-h', '检查项'));
    const lb = el('div'); lb.style.padding = '6px 14px';
    (d.checks || []).forEach(c => {
      const row = el('div', 'chk');
      const t = el('div', 't');
      t.appendChild(el('span', 'grade ' + c.level, c.level));
      t.appendChild(el('span', null, c.title));
      row.appendChild(t);
      if (c.detail) row.appendChild(el('div', 'd', c.detail));
      if (c.hint) row.appendChild(el('div', 'h', '→ ' + c.hint));
      lb.appendChild(row);
    });
    list.appendChild(lb); box.appendChild(list);
  } catch (e) { box.replaceChildren(el('div', 'warn', e.message)); }
}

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

function hashFor(view) {
  if (view === 'browse' && state.path && state.path !== '/') {
    return 'browse:' + encodeURIComponent(state.path);
  }
  return view;
}

/* ---------- AI 会话（v3 P2） ---------- */

let currentSession = null;

async function loadSessions() {
  const box = $('#sess-list');
  box.innerHTML = '';
  try {
    const data = await api('/api/sessions');
    const list = data.sessions || [];
    $('#sess-sub').textContent = list.length + ' 个会话';
    if (!list.length) {
      box.appendChild(el('div', 'empty', '还没有会话，点右上角新建'));
      $('#sess-title').textContent = '未选择会话';
      $('#chat-log').innerHTML = '';
      return;
    }
    list.forEach((s) => {
      const row = el('div');
      row.className = 'sess-row';
      row.dataset.path = s.path;
      row.style.cssText = 'padding:8px 10px;border-radius:8px;cursor:pointer;'
        + 'display:flex;gap:8px;align-items:center;font-size:13px;'
        + (currentSession === s.path ? 'background:var(--bg-3)' : '');
      row.appendChild(el('span', null, '✎'));
      const nm = el('span', null, s.name);
      nm.style.cssText = 'flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
      row.appendChild(nm);
      row.appendChild(el('span', 'n', s.count));
      row.onclick = () => openSession(s.path, s.name);
      box.appendChild(row);
    });
    if (!currentSession || !list.some((s) => s.path === currentSession)) {
      openSession(list[0].path, list[0].name);
    }
  } catch (e) { toast('加载会话失败：' + e.message); }
}

async function openSession(path, name) {
  currentSession = path;
  $('#sess-title').textContent = name || path;
  document.querySelectorAll('#sess-list .sess-row').forEach((r) => {
    r.style.background = (r.dataset.path === path) ? 'var(--bg-3)' : '';
  });
  const log = $('#chat-log');
  log.innerHTML = '';
  try {
    const data = await api('/api/session', { path });
    const msgs = data.messages || [];
    if (!msgs.length) {
      log.appendChild(el('div', 'hint',
        '空会话。消息与回复都会加密入库，可随时销毁或同步。'));
    }
    msgs.forEach((m) => appendBubble(m.role, m.content || '（附件）', m.created));
    log.scrollTop = log.scrollHeight;
    const rules = msgs.some((m) => (m.content || '').indexOf('规则模式') >= 0);
    $('#chat-mode').textContent = rules
      ? '规则模式：本地神经网络模型未就绪，回复来自规则引擎（不生成答案）'
      : '本地推理 · 内容不出机';
  } catch (e) { toast(e.message); }
}

function appendBubble(role, text, created) {
  const mine = role === '用户';
  const wrap = el('div');
  wrap.style.cssText = 'display:flex;flex-direction:column;gap:3px;align-items:'
    + (mine ? 'flex-end' : 'flex-start');
  const bubble = el('div', null, text);
  bubble.style.cssText = 'max-width:82%;padding:8px 11px;border-radius:10px;'
    + 'white-space:pre-wrap;word-break:break-word;font-size:13px;line-height:1.65;'
    + (mine ? 'background:var(--accent);color:#fff'
            : 'background:var(--bg-3);color:var(--fg)');
  wrap.appendChild(bubble);
  if (created) {
    const t = el('span', null, String(created).slice(0, 16));
    t.style.cssText = 'font-size:11px;color:var(--fg-3)';
    wrap.appendChild(t);
  }
  $('#chat-log').appendChild(wrap);
}

async function sendChat() {
  const input = $('#chat-input');
  const text = input.value.trim();
  if (!text) return;
  if (!currentSession) { toast('先新建或选择一个会话'); return; }
  input.value = '';
  appendBubble('用户', text);
  $('#chat-log').scrollTop = $('#chat-log').scrollHeight;
  $('#btn-send').disabled = true;
  try {
    const res = await apiWrite('/api/chat', { session: currentSession, text });
    appendBubble('助手', res.reply, '');
    $('#chat-log').scrollTop = $('#chat-log').scrollHeight;
    $('#chat-mode').textContent = res.mode === 'model'
      ? '本地推理 · ' + res.backend + ' · ' + String(res.tier).toUpperCase()
      : '规则模式：本地神经网络模型未就绪，回复来自规则引擎（不生成答案）';
    loadSessions();
  } catch (e) {
    toast('发送失败：' + e.message);
  } finally {
    $('#btn-send').disabled = false;
  }
}

async function newSession() {
  try {
    const res = await apiWrite('/api/sessions', { title: '' });
    currentSession = res.path;
    await loadSessions();
    await openSession(res.path, res.name || res.title);
    $('#chat-input').focus();
  } catch (e) { toast('新建失败：' + e.message); }
}

/* ---------- 档案（v3 P1） ---------- */

async function loadProfiles() {
  const box = $('#prof-list');
  box.innerHTML = '';
  try {
    const data = await api('/api/profiles');
    // active = 这个界面正在用的档案；current = 下次启动默认会用的。
    // --profile 只是本次覆盖，两者可以不同，必须分开显示，否则用户以为已经切过去了。
    const active = data.active || data.current;
    $('#prof-sub').textContent = (active === data.current)
      ? '当前 ' + active
      : '当前 ' + active + '（下次启动默认 ' + data.current + '）';
    (data.profiles || []).forEach((p) => {
      const row = el('div');
      row.style.cssText = 'display:flex;align-items:center;gap:12px;padding:11px 2px;'
        + 'border-bottom:1px solid var(--line)';
      const info = el('div');
      info.style.cssText = 'flex:1;min-width:0';
      const name = el('div', null, p.slug);
      name.style.cssText = 'font-size:13px;font-weight:500';
      const meta = el('div', null,
        (p.did8 ? 'DID…' + p.did8 : '未初始化') + ' · ' + p.path);
      meta.style.cssText = 'font-size:11px;color:var(--fg-3);word-break:break-all';
      info.appendChild(name);
      info.appendChild(meta);
      row.appendChild(info);
      if (p.slug === active) {
        row.appendChild(el('span', 'chip', '当前'));
      } else {
        const btn = el('button', 'btn', '切换');
        btn.style.fontSize = '12px';
        btn.onclick = () => switchProfile(p.slug);
        row.appendChild(btn);
      }
      box.appendChild(row);
    });
  } catch (e) { toast(e.message); }
}

async function switchProfile(slug) {
  const pw = await askSecret('切换档案',
    '切到「' + slug + '」需要该档案的主密码。切换后当前界面立即指向另一个保险库。',
    '切换');
  if (!pw) return;
  try {
    await apiWrite('/api/profile/switch', { slug: slug, password: pw });
    toast('已切换到 ' + slug);
    currentSession = null;
    switchView('overview');
  } catch (e) { toast('切换失败：' + e.message); }
}

/* ---------- 设置（v3 P1） ---------- */

async function loadSettings() {
  const box = $('#set-groups');
  box.innerHTML = '';
  state.settingValues = {};
  try {
    const data = await api('/api/settings');
    const titles = { general: '常规', security: '安全', interconnect: '互联' };
    const notes = { security: '修改需主密码', interconnect: '修改需主密码' };
    const groups = data.groups || {};
    ['general', 'security', 'interconnect'].forEach((tier) => {
      const items = groups[tier] || [];
      if (!items.length) return;
      const panel = el('div', 'panel');
      panel.style.marginBottom = '12px';
      panel.appendChild(el('div', 'panel-h',
        titles[tier] + (notes[tier] ? ' · ' + notes[tier] : '')));
      items.forEach((item) => {
        state.settingValues[item.key] = item.value;
        const row = el('div');
        row.style.cssText = 'display:flex;align-items:center;gap:12px;padding:9px 2px;'
          + 'border-bottom:1px solid var(--line)';
        const lab = el('div');
        lab.style.cssText = 'flex:1;min-width:0';
        lab.appendChild(el('div', null, item.label));
        const key = el('div', null, item.key);
        key.style.cssText = 'font-size:11px;color:var(--fg-3)';
        lab.appendChild(key);
        // 设置项的说明必须显示在选项旁边：「下限」这种词不解释就是歧义，
        // 用户按错误理解调档位，比没有这个设置项更糟。
        if (item.hint) {
          const hint = el('div', null, item.hint);
          hint.style.cssText = 'font-size:11px;color:var(--fg-3);margin-top:3px;line-height:1.5';
          lab.appendChild(hint);
        }
        row.appendChild(lab);
        let input;
        if (item.type === 'enum') {
          input = el('select');
          (item.choices || []).forEach((c) => {
            const o = el('option', null, c);
            o.value = c;
            if (c === item.value) o.selected = true;
            input.appendChild(o);
          });
        } else if (item.type === 'bool') {
          input = el('select');
          [['true', '开启'], ['false', '关闭']].forEach((pair) => {
            const o = el('option', null, pair[1]);
            o.value = pair[0];
            if (String(item.value) === pair[0]) o.selected = true;
            input.appendChild(o);
          });
        } else {
          input = el('input');
          input.type = 'number';
          if (item.min != null) input.min = item.min;
          if (item.max != null) input.max = item.max;
          input.value = item.value;
          input.style.width = '96px';
        }
        input.dataset.key = item.key;
        input.dataset.type = item.type;
        row.appendChild(input);
        panel.appendChild(row);
      });
      box.appendChild(panel);
    });
    $('#set-sub').textContent = '设置加密存放在本机';
  } catch (e) { toast(e.message); }
}

async function saveSettings() {
  const updates = {};
  const initial = state.settingValues || {};
  document.querySelectorAll('#set-groups [data-key]').forEach((inp) => {
    const key = inp.dataset.key;
    const type = inp.dataset.type;
    let v = inp.value;
    if (type === 'bool') v = (v === 'true');
    else if (type === 'int') v = parseInt(v, 10);
    if (String(v) !== String(initial[key])) updates[key] = v;
  });
  if (!Object.keys(updates).length) { toast('没有改动'); return; }
  const needsPw = Object.keys(updates).some((k) => /^(security|interconnect)\./.test(k));
  let password = null;
  if (needsPw) {
    password = await askSecret('保存安全设置',
      '修改安全或互联项需要主密码。新条目出站下限只允许往严改。', '保存');
    if (!password) return;
  }
  try {
    await apiWrite('/api/settings', { updates: updates, password: password });
    toast('已保存 ' + Object.keys(updates).length + ' 项');
    loadSettings();
  } catch (e) { toast('保存失败：' + e.message); }
}

/* ---------- 网页归档（v3 P3） ---------- */

/* ---------- 语音 ---------- */

/* 单条上限。前端这份是**体验**（到点自动停、进度条），
   规则在服务端 dsai/core/audio.py —— 删掉这段 JS，上限照样生效。 */
const REC_MAX = 600;

const rec = {
  active: false, ctx: null, stream: null, src: null, node: null, sink: null,
  chunks: [], samples: 0, rate: 16000, timer: null, blob: null, url: null,
};

function fmtClock(sec) {
  const t = Math.max(0, Math.round(Number(sec) || 0));
  return Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0');
}

/* Float32 帧 → 16bit PCM WAV。
   为什么不用 MediaRecorder：它给的是 webm/opus，服务端要算时长就得先解码，
   而纯 Python 解 opus 是另一个工程。这里直接出 WAV，服务端读 44 字节头
   就知道时长——不解码、没有解码器攻击面。 */
function encodeWav(chunks, rate) {
  const total = chunks.reduce((a, c) => a + c.length, 0);
  const buf = new ArrayBuffer(44 + total * 2);
  const v = new DataView(buf);
  const ws = (off, s) => { for (let i = 0; i < s.length; i++) v.setUint8(off + i, s.charCodeAt(i)); };
  ws(0, 'RIFF'); v.setUint32(4, 36 + total * 2, true); ws(8, 'WAVE');
  ws(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true);
  v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  ws(36, 'data'); v.setUint32(40, total * 2, true);
  let off = 44;
  for (const c of chunks) {
    for (let i = 0; i < c.length; i++) {
      const s = Math.max(-1, Math.min(1, c[i]));
      v.setInt16(off, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
      off += 2;
    }
  }
  return new Blob([buf], { type: 'audio/wav' });
}

function recTeardown() {
  clearInterval(rec.timer);
  rec.timer = null;
  if (rec.src) { try { rec.src.disconnect(); } catch (e) {} }
  if (rec.node) { try { rec.node.disconnect(); } catch (e) {} }
  if (rec.sink) { try { rec.sink.disconnect(); } catch (e) {} }
  if (rec.stream) rec.stream.getTracks().forEach((t) => t.stop());
  if (rec.ctx) { try { rec.ctx.close(); } catch (e) {} }
  rec.active = false;
  rec.ctx = rec.stream = rec.src = rec.node = rec.sink = null;
}

function recTick() {
  const sec = rec.samples / (rec.rate || 16000);
  const pct = Math.min(100, (sec / REC_MAX) * 100);
  const bar = $('#rec-bar');
  if (bar) {
    bar.style.width = pct + '%';
    bar.classList.toggle('warn', pct >= 95);
  }
  const label = $('#rec-time');
  if (label && rec.active) label.textContent = fmtClock(sec) + ' / 10:00';
}

async function recStart() {
  const btn = $('#btn-rec');
  const msg = $('#rec-msg');
  msg.className = 'hint';
  msg.textContent = '';

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    msg.className = 'warn';
    msg.textContent = '这个浏览器不支持录音（需要安全上下文：127.0.0.1 或 localhost）。';
    return;
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });

    // 请求 16kHz：语音模型的标准采样率，省掉服务端重采样。
    // 部分浏览器会忽略这个请求，那就按实际采样率存——WAV 头里写的就是真值。
    let ctx;
    try { ctx = new AudioContext({ sampleRate: 16000 }); }
    catch (e) { ctx = new AudioContext(); }

    await ctx.audioWorklet.addModule('/audio-worklet.js');
    const src = ctx.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(ctx, 'dsai-recorder');
    const sink = ctx.createGain();
    sink.gain.value = 0;                       // 不把麦克风回放到扬声器
    src.connect(node); node.connect(sink); sink.connect(ctx.destination);

    rec.chunks = [];
    rec.samples = 0;
    rec.rate = ctx.sampleRate;
    rec.active = true;
    Object.assign(rec, { ctx, stream, src, node, sink });

    node.port.onmessage = (ev) => {
      if (!rec.active) return;
      const frame = ev.data;
      if (!frame || !frame.length) return;
      rec.chunks.push(frame);
      rec.samples += frame.length;
      if (rec.samples >= rec.rate * REC_MAX) {
        recStop();                              // 到点自动停
        const m = $('#rec-msg');
        m.className = 'hint';
        m.textContent = '已到 10 分钟上限，自动停止。要录更长请分段。';
      }
    };

    btn.textContent = '停止录音';
    $('#rec-review').hidden = true;
    $('#rec-hint').textContent = '录制中 · 到 10:00 自动停止';
    $('#rec-time').classList.add('on');
    rec.timer = setInterval(recTick, 200);
    recTick();
  } catch (e) {
    stream_panic(e);
  }

  function stream_panic(e) {
    recTeardown();
    msg.className = 'warn';
    const why = e && e.name === 'NotAllowedError' ? '麦克风权限被拒绝'
      : e && e.message ? e.message : '设备不可用';
    msg.textContent = '无法开始录音：' + why;
    $('#btn-rec').textContent = '开始录音';
    $('#rec-time').classList.remove('on');
  }
}

function recStop() {
  if (!rec.active) return;
  // 先把状态关掉，避免 onmessage 在收尾期间继续往 chunks 里塞
  const seconds = rec.samples / (rec.rate || 16000);
  const blob = encodeWav(rec.chunks, rec.rate || 16000);
  recTeardown();

  rec.blob = blob;
  if (rec.url) URL.revokeObjectURL(rec.url);
  rec.url = URL.createObjectURL(blob);

  $('#rec-audio').src = rec.url;
  $('#rec-review').hidden = false;
  $('#btn-rec').textContent = '重新录制';
  $('#rec-hint').textContent =
    '已就绪 · ' + fmtClock(seconds) + ' · ' + (blob.size / 1048576).toFixed(1) + ' MB';
  $('#rec-time').classList.remove('on');
  $('#rec-time').textContent = fmtClock(seconds) + ' / 10:00';
  recTick();
}

/* 丢弃当前录音（切走视图时也走这里——宁可丢掉，也不留一个看不见的录音）。 */
function recAbort() {
  if (rec.active) {
    rec.chunks = [];
    rec.samples = 0;
    recTeardown();
    const btn = $('#btn-rec');
    if (btn) btn.textContent = '开始录音';
    const t = $('#rec-time');
    if (t) { t.classList.remove('on'); t.textContent = '0:00 / 10:00'; }
    const bar = $('#rec-bar');
    if (bar) { bar.style.width = '0'; bar.classList.remove('warn'); }
  }
}

function recDiscard() {
  rec.chunks = [];
  rec.samples = 0;
  rec.blob = null;
  if (rec.url) { URL.revokeObjectURL(rec.url); rec.url = null; }
  const a = $('#rec-audio');
  if (a) a.removeAttribute('src');
  const box = $('#rec-review');
  if (box) box.hidden = true;
  const btn = $('#btn-rec');
  if (btn) btn.textContent = '开始录音';
  const t = $('#rec-time');
  if (t) { t.classList.remove('on'); t.textContent = '0:00 / 10:00'; }
  const bar = $('#rec-bar');
  if (bar) { bar.style.width = '0'; bar.classList.remove('warn'); }
  const hint = $('#rec-hint');
  if (hint) hint.textContent = '单条上限 10 分钟，到点自动停止';
}

async function recSave() {
  if (!rec.blob) return;
  const btn = $('#btn-rec-save');
  const msg = $('#rec-msg');
  btn.disabled = true;
  msg.className = 'hint';
  msg.textContent = '保存中…';
  try {
    const vpath = ($('#voice-path').value || '').trim() || '/语音';
    const policy = $('#voice-policy').value || '';
    const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
    const file = new File([rec.blob], 'rec-' + stamp + '.wav', { type: 'audio/wav' });
    const res = await uploadFiles([file], vpath, policy);
    const failed = (res && res.failed) || [];
    if (failed.length) throw new Error(failed[0].error || '保存失败');
    toast('已保存到 ' + vpath);
    recDiscard();
    loadVoice();
  } catch (e) {
    msg.className = 'warn';
    msg.textContent = '保存失败：' + (e.message || e);
  } finally {
    btn.disabled = false;
  }
}

function voiceRow(it) {
  const mm = it.media_meta || {};
  const row = el('div', 'voice-row');

  const nm = el('div', 'nm', it.name || it.ref.slice(0, 8));
  nm.title = (it.name || '') + ' · ' + it.ref.slice(0, 12);

  const bits = [];
  bits.push(mm.duration ? fmtClock(mm.duration) : '时长未知');
  if (mm.sample_rate) bits.push(mm.sample_rate + 'Hz');
  if (mm.channels === 1) bits.push('单声道');
  else if (mm.channels) bits.push(mm.channels + '声道');
  const meta = el('span', 'meta', bits.join(' · '));

  const audio = document.createElement('audio');
  audio.controls = true;
  // 不预取：一次列 20 条会把整库解密一遍。代价是播放前控件显示 0:00/0:00，
  // 所以时长另用文字给（上面那行 meta 里的 1:03 就是真值，取自 media_meta）。
  audio.preload = 'none';
  audio.title = '点击播放后再加载';
  audio.src = '/api/media/' + encodeURIComponent(it.ref);

  const chip = policyChip(it.egress_policy) || el('span', 'chip', it.egress_policy || 'gated');

  const del = el('button', 'btn', '销毁');
  del.onclick = async () => {
    const ok = await askConfirm('即时销毁语音',
      '这条语音会被立即销毁（三次覆写 + 写同步墓碑），无法恢复。确认继续？', '销毁');
    if (!ok) return;
    try {
      await apiWrite('/api/write/rm', { refs: [it.ref], confirm: true });
      toast('已销毁');
      loadVoice();
    } catch (e) { toast('销毁失败：' + e.message); }
  };

  row.append(nm, meta, chip, audio, del);
  return row;
}

async function loadVoice() {
  const box = $('#voice-list');
  if (!box) return;
  box.replaceChildren(el('div', 'empty', '加载中…'));
  try {
    const d = await api('/api/tree', { path: '/语音' });
    const items = (d.items || []).filter((it) => it.schema === 'audio');
    const sub = $('#voice-sub');
    if (sub) sub.textContent = items.length ? items.length + ' 条' : '';
    if (!items.length) {
      box.replaceChildren(el('div', 'empty',
        '还没有语音。上面录一段；wav / m4a / flac 也可以直接拖到「目录」页上传。'));
      return;
    }
    box.replaceChildren();
    items.forEach((it) => box.appendChild(voiceRow(it)));
  } catch (e) {
    box.replaceChildren(el('div', 'warn', e.message));
  }
}

async function loadArchive() {
  let enabled = false;
  try {
    const data = await api('/api/settings');
    enabled = !!(data.values || {})['interconnect.archive_enabled'];
  } catch (e) {
    enabled = false;      // 读不到设置就当没开：不能靠猜给自己放行
  }
  $('#arch-sub').textContent = enabled ? '已启用' : '未启用';
  $('#btn-archive').disabled = !enabled;
  if (!enabled) {
    const box = $('#arch-msg');
    box.textContent = '网页归档默认关闭：到「设置 · 互联」打开「允许网页归档抓取」（需主密码）。';
    const go = el('a', null, '去设置');
    go.href = '#settings';
    go.style.marginLeft = '6px';
    go.onclick = (e) => { e.preventDefault(); switchView('settings'); };
    box.appendChild(go);
  }

  const list = $('#arch-list');
  list.innerHTML = '';
  let data;
  try {
    data = await api('/api/tree', { path: '/网页' });
  } catch (e) {
    list.appendChild(el('div', 'hint', '还没有归档内容。'));
    return;
  }
  const items = (data.items || []).slice().sort((a, b) =>
    String(b.created || '').localeCompare(String(a.created || '')));
  if (!items.length) {
    list.appendChild(el('div', 'hint', '还没有归档内容。'));
    return;
  }
  items.forEach((it) => {
    const row = el('div');
    row.style.cssText = 'display:flex;align-items:center;gap:10px;padding:9px 14px;'
      + 'border-bottom:1px solid var(--line);cursor:pointer';
    row.onclick = () => openItem(it.ref);
    const name = el('div', null, it.name);
    name.style.cssText = 'flex:1;min-width:0;font-size:13px;overflow:hidden;'
      + 'text-overflow:ellipsis;white-space:nowrap';
    row.appendChild(name);
    // 策略在这个列表里是显式选择的结果，gated 也要显示出来；
    // policyChip('gated') 返回 null（浏览页把它当默认省略），appendChild(null) 会抛错。
    row.appendChild(policyChip(it.egress_policy)
      || el('span', 'chip', it.egress_policy || 'gated'));
    const meta = el('div', null, (it.created || '').slice(0, 16) + ' · ' + fmtSize(it.size));
    meta.style.cssText = 'font-size:11.5px;color:var(--fg-3);white-space:nowrap';
    row.appendChild(meta);
    list.appendChild(row);
  });
}

async function doArchive() {
  const url = ($('#arch-url').value || '').trim();
  if (!url) { toast('先填一个 URL'); return; }
  const btn = $('#btn-archive');
  btn.disabled = true;
  $('#arch-msg').textContent = '抓取中…（最多 15 秒；不执行脚本，SPA 站点可能拿不到正文）';
  try {
    const res = await apiWrite('/api/write/archive', {
      url: url,
      path: ($('#arch-path').value || '').trim() || '/网页',
      policy: $('#arch-policy').value || null,
    });
    const msg = '已入库：' + (res.name || '') + ' · ' + res.chars + ' 字'
      + (res.truncated ? '（响应超过 5MB，已截断）' : '')
      + ' · 策略 ' + res.policy;
    toast('已归档 ' + (res.title || res.host));
    $('#arch-url').value = '';
    await loadArchive();
    $('#arch-msg').textContent = msg;
  } catch (e) {
    $('#arch-msg').textContent = '归档失败：' + e.message;
  } finally {
    btn.disabled = false;
  }
}

/* ---------- 互联（bundle 导入 / 导出、凭证撤销） ---------- */

let ixNoReshare = null;      // 后端给的「不可再转发」条目快照

async function loadInterconnect() {
  ixRenderPicked();
  let d;
  try {
    d = await api('/api/interconnect');
  } catch (e) {
    $('#ix-sub').textContent = e.message;
    return;
  }
  ixNoReshare = d.no_reshare || { count: 0, items: [] };
  ixRenderPicked();
  $('#ix-sub').textContent =
    `本机身份 ${d.identity}…　租约 ${(d.leases || []).length} 张　入站来源 ${(d.sources || []).length} 个`;
  ixRenderSources(d);
  ixRenderPorts(d);
}

function ixRenderPicked() {
  const box = $('#ix-picked');
  box.innerHTML = '';
  const refs = state.bundleRefs || [];
  if (!refs.length) {
    box.appendChild(el('div', 'hint',
      '还没选中条目：到「目录」多选后点工具栏的「打包导出」，选择会带到这里。'));
  } else {
    box.appendChild(el('div', 'hint', `待导出 ${refs.length} 条`));
    const wrap = el('div');
    wrap.style.cssText = 'display:flex;gap:6px;flex-wrap:wrap;margin-top:8px';
    refs.forEach((r) => {
      const chip = el('span', 'chip', r.name || r.ref.slice(0, 8));
      chip.title = r.path || '';
      if (r.blocked) chip.classList.add('never');
      const x = el('span', null, ' ×');
      x.style.cssText = 'cursor:pointer;margin-left:4px;opacity:.75';
      x.onclick = () => {
        state.bundleRefs = state.bundleRefs.filter((v) => v.ref !== r.ref);
        ixRenderPicked();
      };
      chip.appendChild(x);
      wrap.appendChild(chip);
    });
    box.appendChild(wrap);
  }
  if (ixNoReshare && ixNoReshare.count) {
    const w = el('div', 'warn',
      `本机有 ${ixNoReshare.count} 条带 no-reshare 标签的条目（入站得到的数据默认如此）：`
      + '它们不能进任何 bundle，闸门不会有例外。');
    if ((ixNoReshare.items || []).length) {
      const names = ixNoReshare.items.slice(0, 4).map((i) => i.name || i.ref.slice(0, 8));
      w.textContent += ' 例如：' + names.join('、')
        + (ixNoReshare.count > names.length ? ' 等' : '');
    }
    box.appendChild(w);
  }
}

/* 拖进来的是文件夹：webkitGetAsEntry 拿到的目录要 readEntries 分批读
   （每次最多 100 条），读完一批还要再读，直到返回空数组。 */
function ixReadEntries(items) {
  const out = [];
  const readDir = (reader) => new Promise((resolve) => {
    const batch = [];
    const next = () => reader.readEntries((list) => {
      if (!list.length) return resolve(batch);
      batch.push(...list);
      next();
    }, () => resolve(batch));
    next();
  });
  const walk = async (entry, prefix) => {
    if (!entry) return;
    if (entry.isFile) {
      const file = await new Promise((resolve) => entry.file(resolve, () => resolve(null)));
      if (file) out.push({ path: prefix + entry.name, file });
      return;
    }
    if (entry.isDirectory) {
      const children = await readDir(entry.createReader());
      for (const child of children) await walk(child, prefix + entry.name + '/');
    }
  };
  const all = [];
  (items || []).forEach((it) => {
    const e = it.webkitGetAsEntry ? it.webkitGetAsEntry() : null;
    if (e) all.push(e);
  });
  return (async () => {
    for (const e of all) await walk(e, '');
    return out;
  })();
}

function ixStageFromInput(files) {
  const entries = Array.from(files || []).map((f) => ({
    path: f.webkitRelativePath || f.name, file: f,
  }));
  if (!entries.length) return;
  ixStage(entries);
}

async function ixStage(entries) {
  const box = $('#ix-preview');
  box.replaceChildren(el('div', 'empty', '校验中…（只看清单，还没落库）'));
  const fd = new FormData();
  // 字段按顺序对齐：paths[i] 就是 file #i 在 bundle 里的相对路径。
  // 服务器只认 MANIFEST.json / items/ / proofs/ 这几种形状，别的一律不落盘。
  fd.append('paths', JSON.stringify(entries.map((e) => e.path)));
  entries.forEach((e) => fd.append('file', e.file, e.file.name));
  let body = null;
  try {
    const res = await fetch('/api/write/bundle/stage',
      { method: 'POST', credentials: 'same-origin', body: fd });
    try { body = await res.json(); } catch (e) {}
    if (!res.ok) {
      throw enrich(body, res.status,
        (body && body.error && body.error.message) || ('HTTP ' + res.status));
    }
    state.stage = body.data;
    ixRenderPreview(state.stage);
  } catch (e) {
    state.stage = null;
    box.replaceChildren(el('div', 'warn',
      e.message + (e.hint ? '（' + e.hint + '）' : '')));
  }
}

function ixRenderPreview(p) {
  const box = $('#ix-preview');
  box.innerHTML = '';
  const head = el('div');
  head.style.cssText = 'margin-top:12px;display:flex;gap:6px;flex-wrap:wrap;align-items:center';
  head.appendChild(el('span', 'chip', p.count + ' 条'));
  head.appendChild(el('span', 'chip', fmtSize(p.bytes)));
  head.appendChild(el('span', 'chip', '来自 ' + (p.sender_short || '?')));
  head.appendChild(el('span', 'chip', '用途 ' + (p.purpose || '—')));
  if (p.no_reshare) head.appendChild(el('span', 'chip never', '禁止再分发'));
  if (!p.for_me) head.appendChild(el('span', 'chip never', '不是发给我'));
  box.appendChild(head);

  const list = el('div');
  list.style.cssText = 'margin-top:8px;border:1px solid var(--line);'
    + 'border-radius:8px;overflow:hidden;max-height:220px;overflow-y:auto';
  (p.items || []).forEach((it) => {
    const row = el('div', 'ix-pick');
    row.appendChild(el('span', 'nm', it.name || '(无名条目)'));
    row.appendChild(el('span', 'meta', fmtSize(it.bytes) + ' · ' + (it.mime || '')));
    list.appendChild(row);
  });
  if (!(p.items || []).length) list.appendChild(el('div', 'empty', '包里没有条目'));
  box.appendChild(list);

  if ((p.ignored || []).length) {
    box.appendChild(el('div', 'hint',
      `忽略了 ${p.ignored.length} 个不在 bundle 结构内的文件：`
      + p.ignored.slice(0, 5).join('、') + (p.ignored.length > 5 ? ' 等' : '')));
  }

  const act = el('div');
  act.style.cssText = 'margin-top:10px;display:flex;gap:10px;align-items:center;flex-wrap:wrap';
  const btn = el('button', 'btn', '确认导入');
  if (!p.for_me) btn.disabled = true;
  btn.onclick = () => ixImport(btn);
  act.appendChild(btn);
  act.appendChild(el('span', 'hint',
    p.no_reshare
      ? '这个包带「禁止再分发」：导入后这些条目也不能再进任何 bundle'
      : '导入后策略固定 gated：对方声称的「可公开」不算数'));
  box.appendChild(act);
}

async function ixImport(btn) {
  const p = state.stage;
  if (!p) return;
  const ok = await askConfirm(
    '导入 bundle',
    `来源 ${p.sender_short}…，${p.count} 条，${fmtSize(p.bytes)}。`
    + `落库到 /ingress/${p.sender_short}，策略固定 gated，标签带 no-reshare。`,
    '导入');
  if (!ok) return;
  btn.disabled = true;
  try {
    const d = await apiWrite('/api/write/bundle/import',
      { stage: p.stage, confirm: true });
    state.stage = null;
    $('#ix-preview').innerHTML = '';
    toast(`已导入 ${d.count} 条 → ${d.path}`);
    loadInterconnect();
  } catch (e) {
    btn.disabled = false;
    $('#ix-preview').appendChild(el('div', 'warn',
      e.message + (e.hint ? '（' + e.hint + '）' : '')));
  }
}

async function ixSaveBundle(d) {
  // 一次性下载令牌：取走即失效，链接不能重放
  const res = await fetch('/api/bundle/' + encodeURIComponent(d.download),
    { credentials: 'same-origin' });
  if (!res.ok) throw new Error('下载链接已失效，请重新生成一次');
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = d.name || 'bundle.zip';
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function ixShowBlocked(blocked) {
  // 硬拒就是硬拒：这里只提供「把这几条移出选择」，不提供「仍然继续」
  const box = $('#ix-picked');
  const panel = el('div', 'warn');
  panel.appendChild(el('div', null, `这 ${blocked.length} 条带 no-reshare 标签，不能导出：`));
  blocked.forEach((b) => {
    const row = el('div');
    row.style.cssText = 'margin-top:4px';
    row.appendChild(el('span', 'ix-flag', b.name || b.ref.slice(0, 8)));
    row.appendChild(el('span', null, '　' + (b.path || '/')));
    panel.appendChild(row);
  });
  const fix = el('a', null, '把这几条移出选择');
  fix.style.cssText = 'display:inline-block;margin-top:8px;cursor:pointer';
  fix.onclick = () => {
    const bad = new Set(blocked.map((b) => b.ref));
    state.bundleRefs = state.bundleRefs.filter((r) => !bad.has(r.ref));
    ixRenderPicked();
  };
  panel.appendChild(fix);
  box.appendChild(panel);
}

async function ixExport() {
  const msg = $('#ix-export-msg');
  const refs = (state.bundleRefs || []).map((r) => r.ref);
  if (!refs.length) { toast('先选中要导出的条目'); return; }
  const to = ($('#ix-to').value || '').trim();
  if (!to) { toast('填收件人 DID'); $('#ix-to').focus(); return; }
  const btn = $('#btn-ix-export');
  btn.disabled = true;
  msg.textContent = '过闸门 → 脱敏 → 加密…';
  try {
    const d = await apiWrite('/api/write/bundle/export', {
      refs, to, purpose: $('#ix-purpose').value,
      cap: $('#ix-cap').value, no_reshare: $('#ix-noreshare').checked,
    });
    await ixSaveBundle(d);
    msg.textContent = `已生成 ${d.items} 条 · ${fmtSize(d.size)}（浏览器已开始下载）`;
    $('#ix-cap').value = '';
    state.bundleRefs = [];
    ixRenderPicked();
  } catch (e) {
    msg.textContent = e.message + (e.hint ? '（' + e.hint + '）' : '');
    if (e.code === 'E_RESHARE_FORBIDDEN' && e.details && e.details.blocked) {
      ixShowBlocked(e.details.blocked);
    }
  } finally {
    btn.disabled = false;
  }
}

function ixRenderSources(d) {
  const box = $('#ix-sources');
  box.innerHTML = '';
  const sources = d.sources || [];
  if (!sources.length) {
    box.appendChild(el('div', 'empty', '还没有入站数据：收到的 bundle 会落在 /ingress/<来源> 下。'));
    return;
  }
  sources.forEach((s) => {
    const row = el('div', 'ix-pick');
    row.style.cursor = 'pointer';
    row.appendChild(el('span', 'nm', s.did8));
    row.appendChild(el('span', 'meta', `${s.items} 条 · ${s.path}`));
    row.onclick = () => {
      state.path = s.path;
      switchView('browse');
    };
    box.appendChild(row);
  });
}

function ixRenderPorts(d) {
  const box = $('#ix-ports');
  box.innerHTML = '';
  (d.ports || []).forEach((p) => {
    const row = el('div', 'ix-pick');
    row.appendChild(el('span', 'nm', p.name));
    const rule = el('span', 'meta', p.rule);
    rule.style.whiteSpace = 'normal';
    rule.style.textAlign = 'right';
    row.appendChild(rule);
    box.appendChild(row);
  });
}

/* ---------- 交易（T3）：界面只撤销不签发，不展示视图内容 ---------- */

let tradeData = null;

function trNumVal(sel) {
  const raw = ($(sel).value || '').trim();
  if (!raw) return null;
  const n = Number(raw);
  return Number.isInteger(n) ? n : NaN;
}

function trViewSpec(kindSel, mingSel, epsSel) {
  const kind = $(kindSel).value;
  if (!kind) return null;
  const spec = { kind: kind };
  const mgRaw = ($(mingSel).value || '').trim();
  if (mgRaw) {
    const mg = Number(mgRaw);
    if (Number.isInteger(mg) && mg > 0) spec.min_group = mg;
  }
  const epsRaw = ($(epsSel).value || '').trim();
  if (epsRaw) {
    const eps = Number(epsRaw);
    if (Number.isFinite(eps) && eps > 0) spec.dp = { enabled: true, epsilon: eps };
  }
  return spec;
}

function tradeResultBox(title, res) {
  const passed = !!res.passed;
  const box = el('div', 'tr-find' + (passed ? '' : ' bad'));
  const head = el('div', null, (passed ? '✓ ' : '✗ ') + title);
  head.style.fontWeight = '600';
  box.appendChild(head);
  const blocks = res.blocks || [];
  if (blocks.length) {
    box.appendChild(el('div', 'hint', '拦截原因（blocks）'));
    const ol = el('ol');
    blocks.forEach((b) => ol.appendChild(el('li', null, b)));
    box.appendChild(ol);
  }
  const findings = res.findings || [];
  if (findings.length) {
    box.appendChild(el('div', 'hint', '审查发现（findings）'));
    const ul = el('ul');
    findings.forEach((f) => ul.appendChild(el('li', null, f)));
    box.appendChild(ul);
  }
  (res.warnings || []).forEach((w) => box.appendChild(el('div', 'warn', '⚠️ ' + w)));
  return box;
}

function tradeErrBox(e, title) {
  const det = (e && e.details) || {};
  const box = tradeResultBox(
    (title || '操作失败') + '：' + ((e && e.message) || String(e))
      + (e && e.code ? ' [' + e.code + ']' : ''),
    { passed: false, blocks: det.blocks || [], findings: det.findings || [],
      warnings: det.warnings || [] });
  if (e && e.hint) box.appendChild(el('div', 'hint', e.hint));
  return box;
}

function tradeShowError(e, title) {
  const box = $('#tr-action-out');
  if (!box) return;
  box.replaceChildren(tradeErrBox(e, title));
}

function tradeFormPayload() {
  const ref = $('#tr-ref').value;
  if (!ref) throw new Error('先选一条可挂牌条目');
  const ttl = trNumVal('#tr-ttl');
  const limit = trNumVal('#tr-limit');
  if (Number.isNaN(ttl) || Number.isNaN(limit)) {
    throw new Error('期限与次数须为整数（留空=不限）');
  }
  const payload = {
    ref: ref,
    purpose: $('#tr-purpose').value,
    terms: $('#tr-terms').value,
  };
  if (ttl !== null) payload.ttl = ttl;
  if (limit !== null) payload.limit = limit;
  const view = trViewSpec('#tr-vkind', '#tr-ming', '#tr-eps');
  if (view) payload.view = view;
  return payload;
}

async function tradeReview(refArg) {
  const out = $('#tr-review-out');
  const action = $('#tr-action-out');
  if (action) action.replaceChildren();
  let payload;
  try {
    if (refArg) $('#tr-ref').value = refArg;
    payload = tradeFormPayload();
  } catch (e) {
    out.replaceChildren(el('div', 'warn', e.message));
    return;
  }
  out.replaceChildren(el('div', 'hint', '合规审查中…'));
  try {
    const r = await apiWrite('/api/write/trade/review', payload);
    out.replaceChildren(tradeResultBox(
      r.passed ? '合规审查通过（可以挂牌）' : '合规审查拦截（不能挂牌）', r));
  } catch (e) {
    out.replaceChildren(tradeErrBox(e, '合规审查请求失败'));
  }
}

async function tradeOffer() {
  const out = $('#tr-review-out');
  const msg = $('#tr-offer-msg');
  const action = $('#tr-action-out');
  if (action) action.replaceChildren();
  let payload;
  try {
    payload = tradeFormPayload();
  } catch (e) {
    out.replaceChildren(el('div', 'warn', e.message));
    return;
  }
  msg.textContent = '提交中…';
  try {
    const r = await apiWrite('/api/write/trade/offer', payload);
    msg.textContent = '已挂牌：' + String(r.offer_id || '').slice(0, 22) + '…';
    out.replaceChildren(tradeResultBox('挂牌成功（' + r.offer_id + '）', r.review || {}));
    toast('已挂牌 ' + String(r.offer_id || '').slice(0, 12) + '…');
    await loadTrade();
  } catch (e) {
    msg.textContent = '被拦截：' + e.message;
    // 合规拦下：只显示具体 blocks / findings，不提供覆盖拦截的逃生按钮
    out.replaceChildren(tradeErrBox(e, '挂牌被拦截'));
    if (e.code === 'E_TRADE_BLOCKED') {
      if (action) action.replaceChildren(tradeErrBox(e, '挂牌被拦截'));
    }
    toast(e.message);
  }
}

async function withdrawListing(lid) {
  const ok = await askConfirm(
    '撤回挂牌',
    `撤回挂牌 ${String(lid).slice(0, 20)}… 后不再接受需求；已成交的授权凭证不受影响。`,
    '撤回');
  if (!ok) return;
  try {
    await apiWrite('/api/write/trade/withdraw', { listing_id: lid });
    toast('已撤回 ' + String(lid).slice(0, 12) + '…');
    await loadTrade();
  } catch (e) {
    toast(e.message);
    tradeShowError(e, '撤回挂牌失败');
  }
}

async function tradeDemand() {
  const msg = $('#tr-demand-msg');
  const action = $('#tr-action-out');
  if (action) action.replaceChildren();
  const to = ($('#tr-d-to').value || '').trim();
  if (!to) { msg.textContent = '请填写受权方 DID'; return; }
  const payload = {
    to: to,
    purpose: $('#tr-d-purpose').value,
    accepts: {
      attribution: $('#tr-d-attr').checked,
      reciprocal: $('#tr-d-recip').checked,
    },
  };
  const lid = $('#tr-d-listing').value;
  if (lid) payload.listing_id = lid;
  const ttl = trNumVal('#tr-d-ttl');
  const uses = trNumVal('#tr-d-uses');
  if (Number.isNaN(ttl) || Number.isNaN(uses)) {
    msg.textContent = '期限与次数须为正整数（留空=不限）';
    return;
  }
  if (ttl !== null) payload.ttl = ttl;
  if (uses !== null) payload.uses = uses;
  const vk = $('#tr-d-vkind').value;
  if (vk) {
    const v = { kind: vk };
    if (vk === 'aggregate') v.min_group = 20;
    v.dp = { enabled: true, epsilon: 1.0 };
    payload.view = v;
  }
  msg.textContent = '登记中…';
  try {
    const r = await apiWrite('/api/write/trade/demand', payload);
    msg.textContent = '已登记需求：' + String(r.demand_id || '').slice(0, 22) + '…';
    toast('需求已登记（无价格）');
    await loadTrade();
  } catch (e) {
    msg.textContent = '登记失败：' + e.message;
    toast(e.message);
    tradeShowError(e, '登记需求失败');
  }
}

async function acceptDeal(lid, oid) {
  const action = $('#tr-action-out');
  if (action) action.replaceChildren();
  const order = ((tradeData && tradeData.demands) || [])
    .find((x) => x.order_id === oid);
  const ok = await askConfirm(
    '受理需求并授权',
    `受理需求 ${String(oid).slice(0, 20)}… 会对挂牌 ${String(lid).slice(0, 20)}… `
    + '签发授权凭证并记录成交。签发是放宽方向；确认后凭证立即生效（之后可在下方撤销）。',
    '受理并授权');
  if (!ok) return;
  const payload = { listing_id: lid, demand_id: oid, confirm: true };
  if (order) {
    if (order.ttl_hours !== null && order.ttl_hours !== undefined) payload.ttl = order.ttl_hours;
    if (order.uses !== null && order.uses !== undefined) payload.limit = order.uses;
  }
  try {
    const r = await apiWrite('/api/write/trade/accept', payload);
    toast('已成交：凭证 ' + String(r.cap_id || '').slice(0, 12) + '…');
    await loadTrade();
  } catch (e) {
    toast(e.message);
    tradeShowError(e, '受理并授权失败');
  }
}

async function revokeTradeCap(capId) {
  const sid = String(capId).slice(0, 8);
  const ok = await askConfirm(
    '撤销授权凭证',
    `撤销凭证 ${sid}… 后，下一次使用（交付 / 校验 / 出站）会被直接拒绝。这只会收紧权限，不会放宽。`,
    '撤销', sid);
  if (!ok) return;
  const action = $('#tr-action-out');
  if (action) action.replaceChildren();
  try {
    await apiWrite('/api/write/trade/cap/revoke', { cap_id: capId, confirm_id: sid });
    toast('已撤销 ' + sid + '…');
    await loadTrade();
  } catch (e) {
    toast(e.message);
    tradeShowError(e, '撤销授权凭证失败');
  }
}

function renderTradeTradable(d) {
  const box = $('#tr-tradable');
  const items = d.tradable_items || [];
  $('#tr-tradable-h').textContent = `可授权条目（${items.length}）· 预检结论 + 价值档`;
  const sel = $('#tr-ref');
  const prev = sel.value;
  sel.innerHTML = '';
  if (!items.length) {
    const opt = el('option', null, '（暂无可挂牌条目）');
    opt.value = '';
    sel.appendChild(opt);
  } else {
    items.forEach((it) => {
      const opt = el('option', null,
        `${it.name || String(it.ref).slice(0, 10)} · ${it.classification || '?'}`
        + ` · ${it.value_label || it.value_band || '价值档 —'}`);
      opt.value = it.ref;
      sel.appendChild(opt);
    });
    if (Array.from(sel.options).some((o) => o.value === prev)) sel.value = prev;
  }
  box.innerHTML = '';
  if (!items.length) {
    box.appendChild(el('div', 'empty', '没有预检通过、可挂牌的条目（never 条目需先在目录里改档，或先入库新条目）'));
    return;
  }
  const t = el('table');
  const head = el('tr');
  ['条目', '分类', '出站', '价值档', '预检', ''].forEach((x) => head.appendChild(el('th', null, x)));
  const thead = el('thead'); thead.appendChild(head); t.appendChild(thead);
  const tb = el('tbody');
  items.forEach((it) => {
    const tr = el('tr');
    const nm = el('td', 'name', it.name || String(it.ref).slice(0, 12));
    nm.title = `${it.ref} · ${it.path || '/'}`;
    tr.appendChild(nm);
    const c = el('td');
    c.appendChild(el('span', 'chip' + (it.classification === 'sensitive' ? ' pii' : ''),
      it.classification || '—'));
    tr.appendChild(c);
    const eg = el('td');
    eg.appendChild(el('span', 'chip' + (it.egress_policy === 'never' ? ' never' : ''),
      it.egress_policy || 'gated'));
    tr.appendChild(eg);
    const vb = el('td', 'mut', it.value_label || it.value_band || '—');
    if (it.value_score !== null && it.value_score !== undefined) vb.title = 'value_score=' + it.value_score;
    tr.appendChild(vb);
    tr.appendChild(el('td', 'mut', '可挂牌 ✓'));
    const act = el('td');
    const b1 = el('button', 'btn', '看合规');
    b1.style.cssText = 'padding:3px 9px;font-size:11.5px;margin-right:6px';
    b1.onclick = (e) => { e.stopPropagation(); tradeReview(it.ref); };
    const b2 = el('button', 'btn', '选它挂牌');
    b2.style.cssText = 'padding:3px 9px;font-size:11.5px';
    b2.onclick = (e) => {
      e.stopPropagation();
      $('#tr-ref').value = it.ref;
      $('#tr-offer-panel').scrollIntoView({ behavior: 'smooth', block: 'start' });
      toast('已选中：' + (it.name || String(it.ref).slice(0, 10)));
    };
    act.appendChild(b1); act.appendChild(b2);
    tr.appendChild(act);
    tb.appendChild(tr);
  });
  t.appendChild(tb); box.appendChild(t);
}

function renderTradeBlocked(d) {
  const box = $('#tr-blocked');
  const items = d.blocked_items || [];
  $('#tr-blocked-h').textContent = `暂不可挂牌（${items.length}）· 列出具体原因`;
  box.innerHTML = '';
  if (!items.length) {
    box.appendChild(el('div', 'empty', '没有被拦下的条目'));
    return;
  }
  items.forEach((it) => {
    const r = el('div');
    r.style.cssText = 'padding:10px 14px;border-bottom:1px solid var(--line)';
    const top = el('div', 'tr-row');
    const nm = el('span', null, it.name || String(it.ref).slice(0, 12));
    nm.style.fontWeight = '550';
    top.appendChild(nm);
    top.appendChild(el('span', 'chip' + (it.egress_policy === 'never' ? ' never' : ''),
      `出站 ${it.egress_policy || 'gated'}`));
    if (it.classification) top.appendChild(el('span', 'chip', it.classification));
    const path = el('span', 'hint', `${it.path || '/'} · ${String(it.ref).slice(0, 18)}…`);
    path.title = it.ref;
    top.appendChild(path);
    r.appendChild(top);
    (it.blocks || []).forEach((b) => r.appendChild(el('div', 'warn', '✗ ' + b)));
    box.appendChild(r);
  });
}

function renderTradeForms(d) {
  const sel = $('#tr-d-listing');
  const prev = sel.value;
  sel.innerHTML = '';
  const o0 = el('option', null, '不指定（按相容条件匹配）');
  o0.value = '';
  sel.appendChild(o0);
  (d.listings || []).filter((l) => l.status === 'open').forEach((l) => {
    const opt = el('option', null,
      `${String(l.listing_id).slice(0, 16)} · ${l.classification} · ${l.purpose || '—'}`);
    opt.value = l.listing_id;
    sel.appendChild(opt);
  });
  if (Array.from(sel.options).some((o) => o.value === prev)) sel.value = prev;
}

function renderTradeListings(d) {
  const box = $('#tr-listings');
  const ls = d.listings || [];
  $('#tr-listings-h').textContent = `我的挂牌（${ls.length}）· 条件设置（无价格）`;
  box.innerHTML = '';
  if (!ls.length) { box.appendChild(el('div', 'empty', '还没有挂牌')); return; }
  ls.forEach((l) => {
    const r = el('div');
    r.style.cssText = 'padding:10px 14px;border-bottom:1px solid var(--line)';
    const top = el('div', 'tr-row');
    const id = el('span', null, String(l.listing_id));
    id.style.cssText = 'font-weight:600;font-family:ui-monospace,Consolas,monospace;font-size:12.5px';
    top.appendChild(id);
    const stCls = l.status === 'open' ? ' open'
      : (l.status === 'withdrawn' || l.status === 'closed' ? ' never' : ' pii');
    top.appendChild(el('span', 'chip' + stCls, l.status || '—'));
    top.appendChild(el('span', 'chip', '分类 ' + (l.classification || '—')));
    top.appendChild(el('span', 'chip', '条款 ' + ((l.terms || {}).basis || 'none')));
    top.appendChild(el('span', 'hint', `用途 ${l.purpose || '—'}`));
    if (l.status === 'open' || l.status === 'matched') {
      const b = el('button', 'btn', '撤回');
      b.style.cssText = 'padding:3px 9px;font-size:11.5px;margin-left:auto';
      b.onclick = () => withdrawListing(l.listing_id);
      top.appendChild(b);
    }
    r.appendChild(top);

    const con = l.constraints || {};
    const meta = el('div', 'hint', `约束：期限 ≤ ${con.max_ttl_hours ?? '不限'}h · `
      + `次数 ≤ ${con.max_uses ?? '不限'} · 条目 ${String(l.data_ref || '').slice(0, 14)}…`);
    meta.title = l.data_ref || '';
    r.appendChild(meta);
    const rep = l.disclosure_report || {};
    const dp = rep.dp || {};
    const dpText = dp.required ? `必开（ε ≤ ${dp.epsilon_max ?? 1.0}）` : '未强制';
    r.appendChild(el('div', 'hint',
      `披露报告：kinds ${(rep.kinds || []).join(' / ') || '—'}`
      + ` · min_group ${rep.min_group ?? '—'} · DP ${dpText}`));
    box.appendChild(r);
  });
}

function renderTradeDemands(d) {
  const box = $('#tr-demands');
  const orders = d.demands || [];
  const matches = d.matches || [];
  $('#tr-demands-h').textContent = `收到的需求（${orders.length}）· 无价格、无金额`;
  box.innerHTML = '';
  if (!orders.length) { box.appendChild(el('div', 'empty', '还没有收到需求')); return; }
  orders.forEach((o) => {
    const r = el('div', 'ix-pick');
    r.style.flexWrap = 'wrap';
    const nm = el('span', 'nm', String(o.order_id || '').slice(0, 18) + '…');
    nm.title = o.order_id || '';
    nm.style.fontFamily = 'ui-monospace,Consolas,monospace';
    r.appendChild(nm);
    const stCls = o.status === 'open' ? ' open'
      : (o.status === 'withdrawn' || o.status === 'closed' ? ' never' : ' pii');
    r.appendChild(el('span', 'chip' + stCls, o.status || '—'));
    const buyer = el('span', 'meta', '受权方 ' + String(o.buyer_did || '').slice(0, 20) + '…');
    buyer.title = o.buyer_did || '';
    r.appendChild(buyer);
    r.appendChild(el('span', 'chip', '用途 ' + (o.purpose || '—')));
    r.appendChild(el('span', 'meta', `期限 ${o.ttl_hours ?? '不限'}h · 次数 ${o.uses ?? '不限'}`));
    r.appendChild(el('span', 'meta', '期望视图 ' + (o.wanted_view_kind || '未指定')
      + (o.wanted_view_digest
        ? ' · ' + String(o.wanted_view_digest).replace('sha256:', '').slice(0, 10) + '…' : '')));
    const acc = o.accepts || {};
    const obligations = [];
    if (acc.attribution) obligations.push('署名');
    if (acc.reciprocal) obligations.push('互惠');
    r.appendChild(el('span', 'meta', '接受义务 ' + (obligations.length ? obligations.join(' / ') : '无')));
    if (o.listing_id) r.appendChild(el('span', 'meta', '定向挂牌 ' + String(o.listing_id).slice(0, 16) + '…'));
    if (o.status === 'open' && matches.some((m) => m.order_id === o.order_id)) {
      r.appendChild(el('span', 'chip open', '有相容挂牌'));
    }
    box.appendChild(r);
  });
}

function renderTradeMatches(d) {
  const box = $('#tr-matches');
  const ms = d.matches || [];
  $('#tr-matches-h').textContent = `条件相容匹配（${ms.length}）· 不排序、无价格`;
  box.innerHTML = '';
  if (!ms.length) {
    box.appendChild(el('div', 'empty',
      '暂无相容匹配：用途 / 期限 / 次数 / 披露规格 / 义务 / 领域须全部相容'));
    return;
  }
  ms.forEach((m) => {
    const r = el('div', 'ix-pick');
    r.style.flexWrap = 'wrap';
    const nm = el('span', 'nm',
      `${String(m.listing_id).slice(0, 16)}… ↔ ${String(m.order_id).slice(0, 16)}…`);
    nm.title = `${m.listing_id} ↔ ${m.order_id}`;
    nm.style.fontFamily = 'ui-monospace,Consolas,monospace';
    r.appendChild(nm);
    const ref = el('span', 'meta', '条目 ' + String(m.data_ref || '').slice(0, 12) + '…');
    ref.title = m.data_ref || '';
    r.appendChild(ref);
    const by = el('span', 'meta', '受权方 ' + String(m.buyer_did || '').slice(0, 16) + '…');
    by.title = m.buyer_did || '';
    r.appendChild(by);
    r.appendChild(el('span', 'meta', '用途 ' + (m.purpose || '—')));
    r.appendChild(el('span', 'meta', '条款 ' + ((m.terms || {}).basis || 'none')));
    const b = el('button', 'btn', '受理并授权');
    b.style.cssText = 'padding:3px 9px;font-size:11.5px;margin-left:auto';
    b.onclick = () => acceptDeal(m.listing_id, m.order_id);
    r.appendChild(b);
    box.appendChild(r);
  });
}

function renderTradeDeals() {
  const box = $('#tr-deals');
  const d = tradeData || {};
  const deals = d.deals || [];
  $('#tr-deals-h').textContent = `成交记录（${deals.length}）· 按条目 / 对手方 / 时间可查`;
  const partySel = $('#tr-deal-party');
  const prev = partySel.value;
  const parties = new Set();
  deals.forEach((x) => {
    if (x.buyer_did) parties.add(x.buyer_did);
    if (x.seller_did) parties.add(x.seller_did);
  });
  partySel.innerHTML = '';
  const all = el('option', null, '全部对手方');
  all.value = '';
  partySel.appendChild(all);
  Array.from(parties).sort().forEach((p) => {
    const o = el('option', null, p.length > 26 ? p.slice(0, 26) + '…' : p);
    o.value = p;
    o.title = p;
    partySel.appendChild(o);
  });
  if (Array.from(partySel.options).some((o) => o.value === prev)) partySel.value = prev;

  const kw = ($('#tr-deal-kw').value || '').trim().toLowerCase();
  const party = partySel.value;
  const days = Number($('#tr-deal-time').value || 0);
  const cutoff = days > 0 ? (Date.now() - days * 86400000) : null;
  const list = deals.filter((x) => {
    if (party && x.buyer_did !== party && x.seller_did !== party) return false;
    if (cutoff !== null) {
      const ts = Date.parse(x.recorded_at || '');
      if (!Number.isFinite(ts) || ts < cutoff) return false;
    }
    if (kw) {
      const hay = [x.deal_id, x.listing_id, x.order_id, x.credential_id,
                   x.data_ref, x.buyer_did, x.seller_did, x.purpose, x.view_digest]
        .filter(Boolean).join(' ').toLowerCase();
      if (!hay.includes(kw)) return false;
    }
    return true;
  });
  box.innerHTML = '';
  if (!deals.length) { box.appendChild(el('div', 'empty', '暂无成交记录')); return; }
  if (!list.length) { box.appendChild(el('div', 'empty', '没有符合筛选条件的成交记录')); return; }
  const t = el('table');
  const head = el('tr');
  ['时间', '成交 ID', '条目', '受权方', '凭证', '用途', '条款', '视图摘要']
    .forEach((x) => head.appendChild(el('th', null, x)));
  const thead = el('thead'); thead.appendChild(head); t.appendChild(thead);
  const tb = el('tbody');
  list.slice().reverse().forEach((x) => {
    const tr = el('tr');
    tr.appendChild(el('td', 'mut', String(x.recorded_at || '').slice(0, 19).replace('T', ' ')));
    const did = el('td', 'mut', String(x.deal_id || '').slice(0, 14) + '…');
    did.title = x.deal_id || '';
    tr.appendChild(did);
    const ref = el('td', 'mut', String(x.data_ref || '').slice(0, 12) + '…');
    ref.title = x.data_ref || '';
    tr.appendChild(ref);
    const by = el('td', 'mut', String(x.buyer_did || '').slice(0, 18) + (x.buyer_did ? '…' : ''));
    by.title = x.buyer_did || '';
    tr.appendChild(by);
    const cap = el('td', 'mut', x.credential_id ? String(x.credential_id).slice(0, 14) + '…' : '—');
    cap.title = x.credential_id || '';
    tr.appendChild(cap);
    tr.appendChild(el('td', 'mut', x.purpose || '—'));
    tr.appendChild(el('td', 'mut', ((x.terms || {}).basis) || 'none'));
    const vd = el('td', 'mut', x.view_digest
      ? String(x.view_digest).replace('sha256:', '').slice(0, 12) + '…' : '—');
    vd.title = x.view_digest || '';
    tr.appendChild(vd);
    tb.appendChild(tr);
  });
  t.appendChild(tb);
  box.appendChild(t);
}

function renderTradeCaps(d) {
  const box = $('#tr-caps');
  const caps = d.credentials || [];
  $('#tr-caps-h').textContent = `授权凭证（${caps.length}）· 剩余次数 / 到期 / 撤销`;
  box.innerHTML = '';
  if (!caps.length) {
    box.appendChild(el('div', 'empty', '还没有授权凭证：成交或在终端签发后出现在这里'));
    return;
  }
  caps.forEach((c) => {
    const r = el('div', 'ix-pick');
    r.style.flexWrap = 'wrap';
    const nm = el('span', 'nm', String(c.cap_id).slice(0, 16) + '…');
    nm.title = c.cap_id;
    nm.style.fontFamily = 'ui-monospace,Consolas,monospace';
    r.appendChild(nm);
    const st = c.revoked ? '已撤销' : (c.expired ? '已过期' : (c.active ? '有效' : '—'));
    const stCls = c.revoked ? ' never' : (c.active ? ' open' : '');
    r.appendChild(el('span', 'chip' + stCls, st));
    r.appendChild(el('span', 'chip', c.purpose || '—'));
    const rem = (c.remaining === null || c.remaining === undefined) ? '不限' : c.remaining;
    r.appendChild(el('span', 'meta',
      `已用 ${c.delivered ?? 0} / 上限 ${c.limit ?? '不限'} · 剩余 ${rem}`));
    r.appendChild(el('span', 'meta',
      '到期 ' + (c.exp ? String(c.exp).slice(0, 19).replace('T', ' ') : '不限时')));
    r.appendChild(el('span', 'meta',
      '视图 ' + (c.view_kind || '—') + ' · '
      + (c.view_digest ? String(c.view_digest).replace('sha256:', '').slice(0, 10) + '…' : '—')));
    if (c.refusals) r.appendChild(el('span', 'chip pii', '拒绝 ' + c.refusals));
    const aud = el('span', 'meta', '受权方 ' + String(c.aud || '').slice(0, 18) + '…');
    aud.title = c.aud || '';
    r.appendChild(aud);
    if (c.active) {
      const b = el('button', 'btn', '撤销');
      b.style.cssText = 'padding:3px 9px;font-size:11.5px';
      b.onclick = () => revokeTradeCap(c.cap_id);
      r.appendChild(b);
    }
    box.appendChild(r);
  });
}

const TR_EVENT_LABEL = { issued: '签发', delivered: '交付', refused: '拒绝', revoked: '撤销' };

function renderTradeLedger(d) {
  const box = $('#tr-ledger');
  const rows = (d.ledger || []).slice().reverse();
  $('#tr-ledger-h').textContent = `授权台账时间线（${rows.length}）· issued / delivered / refused / revoked`;
  box.innerHTML = '';
  if (!rows.length) { box.appendChild(el('div', 'empty', '暂无台账事件')); return; }
  const tl = el('div', 'tl');
  tl.style.cssText = 'padding:10px 14px';
  rows.forEach((ev) => {
    const kind = ev.event || '';
    const item = el('div', 'ev');
    const line = el('div', 't');
    const cls = (kind === 'revoked' || kind === 'refused') ? ' never'
      : (kind === 'issued' ? ' open' : '');
    line.appendChild(el('span', 'chip' + cls, TR_EVENT_LABEL[kind] || kind || '—'));
    line.appendChild(document.createTextNode(' ' + String(ev.id || '').slice(0, 16) + '…'));
    item.appendChild(line);
    const parts = [];
    if (ev.purpose) parts.push('用途 ' + ev.purpose);
    if (ev.view_kind) parts.push('视图 ' + ev.view_kind);
    if (ev.view_digest) parts.push('摘要 ' + String(ev.view_digest).replace('sha256:', '').slice(0, 12) + '…');
    if (ev.terms) parts.push('条款 ' + ((ev.terms || {}).basis || '—'));
    if (ev.reason) parts.push('原因 ' + ev.reason);
    if (ev.seq !== undefined) parts.push('第 ' + ev.seq + ' 次');
    if (ev.remaining !== undefined) parts.push('剩余 ' + (ev.remaining === null ? '不限' : ev.remaining));
    const at = ev.at || ev.issued_at || ev.delivered_at || ev.revoked_at || '';
    parts.push('时间 ' + String(at).slice(0, 19).replace('T', ' '));
    item.appendChild(el('div', 's', parts.join(' · ')));
    tl.appendChild(item);
  });
  box.appendChild(tl);
}

async function loadTrade() {
  const sub = $('#trade-sub');
  sub.textContent = '加载中…';
  const action = $('#tr-action-out');
  if (action) action.replaceChildren();
  let d;
  try {
    d = await api('/api/trade');
  } catch (e) {
    sub.textContent = '';
    ['#tr-tradable', '#tr-blocked', '#tr-listings', '#tr-demands',
     '#tr-matches', '#tr-deals', '#tr-caps', '#tr-ledger'].forEach((s) => {
      const n = $(s);
      if (n) n.replaceChildren(el('div', 'warn', '加载失败：' + e.message));
    });
    return;
  }
  tradeData = d;
  const c = d.counts || {};
  sub.textContent = `可挂牌 ${c.tradable ?? 0} · 不可挂牌 ${c.blocked ?? 0}`
    + ` · 挂牌 ${c.listings ?? 0} · 需求 ${c.demands ?? 0} · 匹配 ${c.matches ?? 0}`
    + ` · 成交 ${c.deals ?? 0} · 有效凭证 ${c.active_credentials ?? 0}`;
  renderTradeTradable(d);
  renderTradeBlocked(d);
  renderTradeForms(d);
  renderTradeListings(d);
  renderTradeDemands(d);
  renderTradeMatches(d);
  renderTradeDeals();
  renderTradeCaps(d);
  renderTradeLedger(d);
}

$('#trade-refresh').onclick = () => loadTrade();
$('#tr-review-btn').onclick = () => tradeReview();
$('#tr-offer-btn').onclick = tradeOffer;
$('#tr-demand-btn').onclick = tradeDemand;
$('#tr-deal-kw').oninput = renderTradeDeals;
$('#tr-deal-party').onchange = renderTradeDeals;
$('#tr-deal-time').onchange = renderTradeDeals;

async function revokeCap(capId, label) {
  const shortId = (capId || '').slice(0, 8);
  const ok = await askConfirm(
    '撤销凭证',
    `${label}（${shortId}…）撤销后，下一次用它出站会被直接拒绝。`
    + '这只会收紧权限，不会放宽。',
    '撤销', shortId);
  if (!ok) return;
  try {
    await apiWrite('/api/write/cap/revoke', { cap_id: capId, confirm_id: shortId });
    toast('已撤销 ' + shortId + '…');
    loadCaps();
  } catch (e) {
    toast(e.message);
  }
}

function ixRevokeBtn(capId, label) {
  const b = el('button', 'btn', '撤销');
  b.style.cssText = 'padding:3px 9px;font-size:11.5px';
  b.onclick = () => revokeCap(capId, label);
  return b;
}

function switchView(view) {  state.view = view;
  // 离开语音页就把麦克风关掉：一个还在录音的会话留在后台，用户看不见、
  // 也不知道它在录什么。宁可丢掉这段录音，也不留一个隐形的采集器。
  if (view !== 'voice') recAbort();
  VIEWS.forEach((v) => {
    const node = document.getElementById('view-' + v);
    if (node) node.hidden = (v !== view);
  });
  document.querySelectorAll('#sidebar .nav-i').forEach((b) => {
    b.classList.toggle('active', b.dataset.view === view);
  });
  // 深链：#browse 这样刷新后仍停在同一页；用 replaceState 避免污染会话历史
  try { history.replaceState(null, '', '#' + hashFor(view)); } catch (e) {}
  if (view === 'overview') loadOverview();
  if (view === 'timeline') loadTimeline();
  if (view === 'ask') $('#ask-q').focus();
  if (view === 'status') loadStatus();
  if (view === 'browse') loadDir(state.path);
  if (view === 'entities') loadEntities();
  if (view === 'caps') loadCaps();
  if (view === 'egress') loadEgress();
  if (view === 'audit') loadAudit();
  if (view === 'sync') loadSync();
  if (view === 'doctor') loadDoctor();
  if (view === 'sessions') loadSessions();
  if (view === 'voice') loadVoice();
  if (view === 'profiles') loadProfiles();
  if (view === 'archive') loadArchive();
  if (view === 'interconnect') loadInterconnect();
  if (view === 'trade') loadTrade();
  if (view === 'settings') loadSettings();
}

document.querySelectorAll('#sidebar .nav-i').forEach((b) => {
  b.onclick = () => switchView(b.dataset.view);
});

$('#btn-new-session').onclick = newSession;
$('#btn-send').onclick = sendChat;
$('#chat-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    sendChat();
  }
});
$('#btn-set-save').onclick = saveSettings;
$('#btn-rec').onclick = () => {
  if (rec.active) { recStop(); return; }
  if (rec.blob) recDiscard();      // 「重新录制」先把上一段丢掉，免得存错
  recStart();
};
$('#btn-rec-save').onclick = recSave;
$('#btn-rec-discard').onclick = recDiscard;

$('#btn-archive').onclick = doArchive;
$('#arch-url').addEventListener('keydown', (e) => { if (e.key === 'Enter') doArchive(); });

/* 互联：浏览页多选 → 打包导出；拖文件夹 → 先看清单再导入 */
$('#btn-ix-export').onclick = ixExport;
$('#tb-bundle').onclick = () => {
  state.bundleRefs = (state.rows || [])
    .filter((r) => state.sel.has(r.ref))
    .map((r) => ({ ref: r.ref, name: r.name, path: r.path }));
  switchView('interconnect');
};
const ixDrop = $('#ix-drop');
const ixDirInput = $('#ix-dir');
ixDrop.onclick = (e) => {
  // 选择框在拖放区里，直接冒泡会让 click() 互相触发成死循环
  if (e.target === ixDirInput) return;
  ixDirInput.click();
};
ixDrop.addEventListener('dragover', (e) => {
  e.preventDefault();
  ixDrop.classList.add('drop-hover');
});
ixDrop.addEventListener('dragleave', () => ixDrop.classList.remove('drop-hover'));
ixDrop.addEventListener('drop', async (e) => {
  e.preventDefault();
  e.stopPropagation();
  ixDrop.classList.remove('drop-hover');
  const entries = await ixReadEntries(Array.from((e.dataTransfer || {}).items || []));
  if (!entries.length) {
    toast('没读到文件：请拖整个 bundle 文件夹（含 MANIFEST.json）');
    return;
  }
  ixStage(entries);
});
ixDirInput.onchange = (e) => ixStageFromInput(e.target.files);

$('#ask-go').addEventListener('click', doAsk);
$('#ask-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') doAsk(); });

const initialView = (location.hash || '').replace('#', '');
const _hp = initialView.split(':');
if (_hp[0] === 'browse' && _hp.length > 1) {
  try { state.path = decodeURIComponent(_hp.slice(1).join(':')); } catch (e) {}
}
refreshBadges();
switchView(VIEWS.includes(_hp[0]) ? _hp[0] : 'overview');
"""

#: 录音处理器。必须作为同源静态资源提供——CSP 是 ``script-src 'self'``，
#: ``AudioWorklet.addModule(blobURL)`` 会被拦掉。这不是可以「顺手放宽 CSP」
#: 解决的事：放宽 script-src 等于把整个界面的 XSS 防线拆掉。
WORKLET = r"""
// 把每一帧 float32 PCM 原样送回主线程。不做编码、不做压缩：
// 主线程拼一个 44 字节的 WAV 头就是完整文件，服务端读头即得时长。
class DSAIRecorder extends AudioWorkletProcessor {
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch && ch.length) {
      // slice() 是必须的：input 缓冲区会被复用，直接传引用会读到后面的帧
      this.port.postMessage(ch.slice(0));
    }
    return true;
  }
}
registerProcessor('dsai-recorder', DSAIRecorder);
"""
