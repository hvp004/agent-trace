"""agent-trace rollup page: every session in a range on one self-contained, offline page.

Stdlib only. The page has a sessions table (newest first, sortable, filterable), each row linking to that
session's waterfall page, and the same skill / plugin / MCP / sub-agent / model / tool tables as the text
rollup, with a cost-share bar per row. Data is embedded as JSON; nothing is loaded from the network.
"""
import html
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # sibling import, also under `python -I`
import rollup  # noqa: E402
import tracer  # noqa: E402


def default_path():
    return os.path.join(os.path.expanduser("~"), ".claude", "agent-trace", "rollup.html")


def session_row(root, path, prices, page=None):
    """One row of the sessions table. Numbers are for the whole session, like its waterfall page."""
    a = root.attrs
    logged = a.get("claude.cost_usd")
    return {
        "id": root.name, "title": root.title, "project": os.path.basename(os.path.dirname(path)),
        "start": root.start.isoformat() if root.start else None,
        "duration_ms": int(round(root.duration * 1000)), "turns": a["claude.turns"],
        "requests": a["claude.requests"], "tools": a["claude.tool_calls"], "tool_errors": a["claude.tool_errors"],
        "subagents": a["claude.subagents"], "in": tracer.tokens_in(a), "out": a["gen_ai.usage.output_tokens"],
        "cost": round(logged if logged is not None else rollup.itemized_cost(root, prices), 4),
        "cost_logged": logged is not None, "page": page,
    }


def build_data(sessions, table, total, title, background=0.0, unpriced=(), all_projects=False):
    return {
        "title": title, "all_projects": all_projects, "sessions": sessions,
        "total": {"sessions": len(sessions), "requests": total.requests, "in": total.tin, "out": total.tout,
                  "cost": round(total.cost, 4), "background": round(background, 4)},
        "headline": rollup.headline(table), "unpriced": sorted(unpriced),
        "tables": [{"dim": d, "title": rollup.TITLES[d], "rows": table[d]} for d in rollup.DIMENSIONS if table[d]],
    }


def render_html(data):
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.replace("__TITLE__", html.escape("agent-trace " + data["title"])).replace("__DATA__", payload)


def write_html(data, path):
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_html(data))
    return path


TEMPLATE = r"""<!doctype html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#0d1117;--panel:#161b22;--panel2:#1c2128;--line:#30363d;--text:#e6edf3;--muted:#8b949e;--accent:#4493f8;--err:#f85149;--hl:rgba(56,139,253,.15);--trackbg:#21262d}
html[data-theme="light"]{--bg:#ffffff;--panel:#f6f8fa;--panel2:#ffffff;--line:#d0d7de;--text:#1f2328;--muted:#59636e;--accent:#0969da;--err:#cf222e;--hl:rgba(9,105,218,.10);--trackbg:#eaeef2}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans",Helvetica,Arial,sans-serif}
.wrap{max-width:1280px;margin:0 auto;padding:24px 16px 120px}
header{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}
h1{font-size:24px;margin:0}
h2{font-size:16px;margin:28px 0 8px}
.sub{color:var(--muted);margin:4px 0 14px}
button,input{font:inherit;color:var(--text);background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:5px 10px}
button{cursor:pointer}
button:hover{border-color:var(--muted)}
.stats{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:6px 12px}
.stat b{display:block;font-size:18px;font-variant-numeric:tabular-nums}
.stat span{color:var(--muted);font-size:12px}
.note{color:var(--muted);font-size:13px;margin:0 0 10px}
.headline{font-weight:600;margin:0 0 6px}
.box{border:1px solid var(--line);border-radius:10px;background:var(--panel);overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:5px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
th{color:var(--muted);font-weight:600;font-size:12px;background:var(--panel2);position:sticky;top:0}
th.sort{cursor:pointer;user-select:none}
th.sort:hover{color:var(--text)}
tr:last-child td{border-bottom:none}
tbody tr:hover{background:var(--hl)}
td.l,th.l{text-align:left}
td.name{max-width:420px;overflow:hidden;text-overflow:ellipsis}
.id{color:var(--accent);font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
a.id{text-decoration:none}
a.id:hover{text-decoration:underline}
.t{color:var(--muted)}
.err{color:var(--err)}
.share{display:flex;align-items:center;gap:8px;justify-content:flex-end}
.track{width:120px;height:8px;background:var(--trackbg);border-radius:4px;overflow:hidden}
.fill{height:8px;background:var(--accent);border-radius:0 4px 4px 0;min-width:2px}
.controls{display:flex;gap:8px;align-items:center;margin:0 0 8px}
.controls input{flex:1;max-width:420px}
.empty{padding:18px;color:var(--muted);text-align:center}
footer{color:var(--muted);font-size:12px;margin-top:24px}
</style>
</head>
<body>
<div class="wrap">
<header>
  <div>
    <h1 id="h1"></h1>
    <div class="sub" id="sub"></div>
  </div>
  <button id="theme" aria-label="Toggle light and dark theme"></button>
</header>
<div class="stats" id="stats"></div>
<p class="note" id="bgnote"></p>

<h2>Sessions</h2>
<p class="note">Newest first. Click a column to sort, and a session id to open its waterfall. Each row covers the whole session; the totals above and the tables below count only activity inside the range.</p>
<div class="controls"><input id="q" type="search" placeholder="Filter by id, name or project" aria-label="Filter sessions"><span class="note" id="count"></span></div>
<div class="box"><table id="sessions"><thead><tr id="shead"></tr></thead><tbody id="sbody"></tbody></table></div>

<h2>Where the time and tokens went</h2>
<p class="headline" id="headline"></p>
<div id="tables"></div>
<p class="note" id="unpriced"></p>
<p class="note">Cost is API-equivalent, priced from your own cost-state records; a subscription isn't billed extra.</p>
<footer>agent-trace · built from local Claude Code logs · nothing on this page was loaded from the network</footer>
</div>
<script id="data" type="application/json">__DATA__</script>
<script>
(function(){
  var D = JSON.parse(document.getElementById('data').textContent);

  var root = document.documentElement, tbtn = document.getElementById('theme');
  try { var saved = localStorage.getItem('agent-trace-theme'); if (saved) root.setAttribute('data-theme', saved); } catch (e) {}
  function themeLabel(){ tbtn.textContent = root.getAttribute('data-theme') === 'dark' ? '☀ Light' : '☾ Dark'; }
  tbtn.onclick = function(){ var t = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    root.setAttribute('data-theme', t); try { localStorage.setItem('agent-trace-theme', t); } catch (e) {} themeLabel(); };
  themeLabel();

  function el(tag, cls, text){ var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function dur(ms){ if (ms == null) return '–'; var s = ms / 1000; if (s < 60) return s.toFixed(1) + 's';
    var m = Math.floor(s / 60), r = Math.round(s % 60); if (m < 60) return m + 'm ' + (r < 10 ? '0' : '') + r + 's';
    var h = Math.floor(m / 60); return h + 'h ' + (m % 60) + 'm'; }
  function num(n){ if (n == null) return '–'; if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M';
    if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k'; return String(n); }
  function usd(c){ return c == null ? '–' : '$' + (c < 0.01 && c > 0 ? c.toFixed(4) : c.toFixed(2)); }
  function when(iso){ if (!iso) return '–'; var d = new Date(iso);
    return d.toLocaleDateString(undefined, {month: 'short', day: 'numeric'}) + ' ' + d.toLocaleTimeString(undefined, {hour: '2-digit', minute: '2-digit'}); }

  // header
  var T = D.total;
  document.getElementById('h1').textContent = 'Rollup';
  document.getElementById('sub').textContent = D.title.replace(/^Rollup · /, '');
  [[T.sessions, 'sessions'], [T.requests, 'requests'], [num(T.in), 'tokens in'], [num(T.out), 'tokens out'],
   [T.cost ? usd(T.cost) : '–', 'API-equivalent']].forEach(function(p){
    var d = el('div', 'stat'); d.appendChild(el('b', null, String(p[0]))); d.appendChild(el('span', null, p[1]));
    document.getElementById('stats').appendChild(d); });
  if (T.background >= 0.005) document.getElementById('bgnote').textContent = '+ ' + usd(T.background) +
    ' in background calls the log doesn’t itemize (likely the permission classifier, titles and summaries). Shares below are of the itemized cost.';

  // sessions table
  var cols = [
    {k: 'start', label: 'Started', l: true, v: function(s){ return s.start || ''; }},
    {k: 'id', label: 'Session', l: true, v: function(s){ return (s.title || '') + s.id; }},
  ];
  if (D.all_projects) cols.push({k: 'project', label: 'Project', l: true, v: function(s){ return s.project; }});
  cols = cols.concat([
    {k: 'duration_ms', label: 'Duration', v: function(s){ return s.duration_ms; }},
    {k: 'turns', label: 'Turns', v: function(s){ return s.turns; }},
    {k: 'requests', label: 'Requests', v: function(s){ return s.requests; }},
    {k: 'tools', label: 'Tool calls', v: function(s){ return s.tools; }},
    {k: 'tool_errors', label: 'Failed', v: function(s){ return s.tool_errors; }},
    {k: 'subagents', label: 'Sub-agents', v: function(s){ return s.subagents; }},
    {k: 'in', label: 'In', v: function(s){ return s.in; }},
    {k: 'out', label: 'Out', v: function(s){ return s.out; }},
    {k: 'cost', label: 'Cost', v: function(s){ return s.cost; }}]);
  var sortK = 'start', sortDesc = true, head = document.getElementById('shead');
  cols.forEach(function(c){ var th = el('th', 'sort' + (c.l ? ' l' : ''), c.label); th.dataset.k = c.k;
    th.onclick = function(){ if (sortK === c.k) sortDesc = !sortDesc; else { sortK = c.k; sortDesc = !c.l || c.k === 'start'; } draw(); };
    head.appendChild(th); });

  function cell(c, s){
    var td = el('td', c.l ? 'l' : null);
    if (c.k === 'start') td.textContent = when(s.start);
    else if (c.k === 'id') {
      td.className = 'l name';
      var id = s.page ? el('a', 'id', s.id.slice(0, 8)) : el('span', 'id', s.id.slice(0, 8));
      if (s.page) { id.href = s.page; id.title = 'Open the waterfall for ' + s.id; }
      td.appendChild(id);
      if (s.title) { td.appendChild(document.createTextNode(' ')); td.appendChild(el('span', 't', '(' + s.title + ')')); td.title = s.title; }
    }
    else if (c.k === 'project') td.textContent = s.project;
    else if (c.k === 'duration_ms') td.textContent = dur(s.duration_ms);
    else if (c.k === 'in' || c.k === 'out') td.textContent = num(s[c.k]);
    else if (c.k === 'cost') { td.textContent = (s.cost_logged ? '' : '~') + usd(s.cost);
      if (!s.cost_logged) td.title = 'No cost record in this log: estimated from the requests it itemizes'; }
    else if (c.k === 'tool_errors') { td.textContent = s.tool_errors; if (s.tool_errors) td.className = 'err'; }
    else td.textContent = s[c.k];
    return td;
  }
  function draw(){
    var q = document.getElementById('q').value.toLowerCase();
    var col = cols.filter(function(c){ return c.k === sortK; })[0];
    var rows = D.sessions.filter(function(s){ return !q || (s.id + ' ' + (s.title || '') + ' ' + s.project).toLowerCase().indexOf(q) >= 0; });
    rows.sort(function(a, b){ var x = col.v(a), y = col.v(b); var r = x < y ? -1 : x > y ? 1 : 0; return sortDesc ? -r : r; });
    var body = document.getElementById('sbody'); body.textContent = '';
    rows.forEach(function(s){ var tr = el('tr'); cols.forEach(function(c){ tr.appendChild(cell(c, s)); }); body.appendChild(tr); });
    if (!rows.length) { var tr = el('tr'), td = el('td', 'empty', 'No sessions match.'); td.colSpan = cols.length; tr.appendChild(td); body.appendChild(tr); }
    document.getElementById('count').textContent = rows.length + ' of ' + D.sessions.length;
    Array.prototype.forEach.call(head.children, function(th){
      th.textContent = th.textContent.replace(/ [▲▼]$/, '') + (th.dataset.k === sortK ? (sortDesc ? ' ▼' : ' ▲') : ''); });
  }
  document.getElementById('q').oninput = draw;
  draw();

  // rollup tables
  document.getElementById('headline').textContent = D.headline;
  var tables = document.getElementById('tables');
  D.tables.forEach(function(t){
    tables.appendChild(el('h2', null, t.title));
    var box = el('div', 'box'), table = el('table'), thead = el('thead'), tr = el('tr');
    var tool = t.dim === 'tool';
    var heads = tool ? ['', 'calls', 'p50', 'p95', 'errors'] : ['', 'calls', 'p50', 'p95', 'in', 'out', 'cost', 'share of cost', 'errors'];
    heads.forEach(function(h, i){ tr.appendChild(el('th', i === 0 ? 'l' : null, h)); });
    thead.appendChild(tr); table.appendChild(thead);
    var tb = el('tbody'), maxCalls = Math.max.apply(null, [1].concat(t.rows.map(function(r){ return r.calls; })));
    function bar(frac, label){
      var td = el('td'), wrap = el('div', 'share'), track = el('div', 'track'), fill = el('div', 'fill');
      fill.style.width = (100 * Math.max(0, Math.min(1, frac))) + '%'; track.appendChild(fill);
      wrap.appendChild(el('span', null, label)); wrap.appendChild(track); td.appendChild(wrap); td.title = label; return td;
    }
    t.rows.forEach(function(r){
      var row = el('tr'), name = el('td', 'l name', r.key); name.title = r.key; row.appendChild(name);
      row.appendChild(tool ? bar(r.calls / maxCalls, String(r.calls)) : el('td', null, String(r.calls)));
      row.appendChild(el('td', null, r.p50_s == null ? '–' : dur(r.p50_s * 1000)));
      row.appendChild(el('td', null, r.p95_s == null ? '–' : dur(r.p95_s * 1000)));
      if (tool) {
        row.appendChild(el('td', r.errors ? 'err' : null, String(r.errors)));
      } else {
        row.appendChild(el('td', null, num(r.tokens_in)));
        row.appendChild(el('td', null, num(r.tokens_out)));
        row.appendChild(el('td', null, r.cost_usd == null ? '–' : usd(r.cost_usd) + (r.cost_complete ? '' : '*')));
        row.appendChild(r.cost_share == null ? el('td', null, '–') : bar(r.cost_share, (100 * r.cost_share).toFixed(1) + '%'));
        row.appendChild(el('td', r.errors ? 'err' : null, String(r.errors)));
      }
      tb.appendChild(row);
    });
    table.appendChild(tb); box.appendChild(table); tables.appendChild(box);
  });
  if (D.unpriced.length) document.getElementById('unpriced').textContent =
    '* no fitted price for ' + D.unpriced.join(', ') + '; those requests count toward tokens, not cost.';
})();
</script>
</body>
</html>
"""
