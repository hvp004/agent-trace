"""agent-trace HTML waterfall: one self-contained, offline page per session.

Stdlib only. The page loads nothing from the network; its data is embedded as JSON.
Bars inside a turn are drawn on that turn's own timeline, so long idle gaps between turns don't
squash every bar to a sliver. Turn rows themselves are a bar chart of turn durations.
"""
import html
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # sibling imports, also under `python -I`
import rollup  # noqa: E402
import tracer  # noqa: E402

EPS = 0.001  # seconds; timestamps are millisecond precision


def default_path(session_id):
    return os.path.join(os.path.expanduser("~"), ".claude", "agent-trace", "%s.html" % session_id[:8])


# --- critical path ---------------------------------------------------------------------------

def mark_critical(children, end):
    """Mark the chain of spans that determines when a parent finishes: walking back from `end`, repeatedly take
    the span that ends last before the current point. Recurses into sub-agents on the path."""
    crit = set()
    cur = end
    pool = [c for c in children if c.start is not None and c.end is not None]
    while cur is not None:
        cands = [c for c in pool if id(c) not in crit and (c.end - cur).total_seconds() <= EPS]
        if not cands:
            break
        nxt = max(cands, key=lambda c: (c.end, c.duration))
        crit.add(id(nxt))
        if nxt.start >= cur:  # zero-length span at the current point; keep walking from it
            pool = [c for c in pool if c is not nxt]
        cur = nxt.start
    for c in children:
        if id(c) in crit:
            c.attrs["claude.critical"] = True
            for sub in c.children:  # a tool's sub-agent, or a sub-agent's own spans
                sub.attrs["claude.critical"] = True
                mark_critical(sub.children, sub.end)
    return crit


# --- data ------------------------------------------------------------------------------------

def _ms(root, t):
    return int(round((t - root.start).total_seconds() * 1000)) if (t and root.start) else 0


def span_cost(s, prices):
    if s.kind == "request":
        return rollup.request_cost(s.attrs, prices)
    costs = [rollup.request_cost(x.attrs, prices) for x in s.walk() if x.kind == "request"]
    known = [c for c in costs if c is not None]
    return sum(known) if known else None


def compact_attrs(s, prices):
    a = s.attrs
    out = {}
    if s.kind in ("request", "subagent", "turn"):
        reqs = [s] if s.kind == "request" else [x for x in s.walk() if x.kind == "request"]
        out["in"] = sum(tracer.tokens_in(x.attrs) for x in reqs)
        out["cached"] = sum(x.attrs.get("gen_ai.usage.cache_read_input_tokens", 0) for x in reqs)
        out["out"] = sum(x.attrs.get("gen_ai.usage.output_tokens", 0) for x in reqs)
        if s.kind != "request":
            out["requests"] = len(reqs)
        c = span_cost(s, prices)
        if c is not None:
            out["cost"] = round(c, 5)
    pairs = (
        ("gen_ai.request.model", "model"), ("claude.thinking_ms", "thinking_ms"), ("claude.skill", "skill"),
        ("claude.plugin", "plugin"), ("claude.caused_by_mcp_server", "after_mcp"), ("claude.agent", "agent"),
        ("claude.latency_source", "latency"), ("error.type", "error"), ("http.response.status_code", "status"),
        ("mcp.server", "mcp"), ("mcp.tool", "mcp_tool"), ("claude.agent_type", "agent_type"),
        ("claude.result", "result"), ("claude.permission", "permission"), ("claude.waited_on_user", "waited"),
        ("claude.reported_duration_ms", "reported_ms"), ("claude.compaction.trigger", "trigger"),
        ("claude.compaction.preTokens", "pre_tokens"), ("claude.prompt", "prompt"),
        ("claude.description", "description"), ("claude.cache_creation_1h_tokens", "cache_write_1h"),
        ("claude.cache_creation_5m_tokens", "cache_write_5m"),
    )
    for src, dst in pairs:
        v = a.get(src)
        if v not in (None, "", 0, False):
            out[dst] = v
    if s.kind == "turn" and a.get("claude.turn") == 0:
        out["pre"] = True
    return out


def build_data(root, stats, prices):
    for t in root.children:
        mark_critical(t.children, t.end)
    spans = []

    def add(s, parent, turn_no):
        i = len(spans)
        spans.append({
            "i": i, "p": parent, "k": s.kind, "n": s.name, "s": _ms(root, s.start), "d": int(round(s.duration * 1000)),
            "e": 1 if s.error else 0, "t": turn_no, "c": 1 if s.attrs.get("claude.critical") else 0,
            "a": compact_attrs(s, prices),
        })
        for c in s.children:
            add(c, i, turn_no)

    for t in root.children:
        add(t, -1, t.attrs.get("claude.turn", 0))

    reqs = [x for x in spans if x["k"] == "request"]
    top = sorted(reqs, key=lambda x: (-(x["a"].get("cost") or 0), -x["a"].get("in", 0)))[:10]
    itemized = rollup.itemized_cost(root, prices)
    a = root.attrs
    facets = {
        "skill": sorted({x["a"]["skill"] for x in spans if x["a"].get("skill")}),
        "mcp": sorted({x["a"].get("mcp") or rollup.mcp_key(x["a"]["after_mcp"]) for x in spans
                       if x["a"].get("mcp") or x["a"].get("after_mcp")}),
        "agent": sorted({x["n"] for x in spans if x["k"] == "subagent"}),
    }
    return {
        "session": {
            "id": root.name, "title": root.title, "start": root.start.isoformat() if root.start else None,
            "duration_ms": int(round(root.duration * 1000)), "turns": a["claude.turns"],
            "requests": a["claude.requests"], "tools": a["claude.tool_calls"], "tool_errors": a["claude.tool_errors"],
            "subagents": a["claude.subagents"], "in": tracer.tokens_in(a), "out": a["gen_ai.usage.output_tokens"],
            "cost_logged": a.get("claude.cost_usd"), "cost_itemized": round(itemized, 4),
            "background": round(rollup.background_cost([root], prices), 4),
            "unpriced": sorted(rollup.unpriced_models([root], prices)),
        },
        "stats": stats,
        "spans": spans,
        "top": [x["i"] for x in top],
        "facets": facets,
    }


def render_html(data):
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("</", "<\\/")
    s = data["session"]
    title = html.escape("agent-trace %s" % s["id"][:8] + (" (%s)" % s["title"] if s.get("title") else ""))
    return TEMPLATE.replace("__TITLE__", title).replace("__DATA__", payload)


def write_html(root, stats, prices, path):
    path = os.path.abspath(os.path.expanduser(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_html(build_data(root, stats, prices)))
    return path


TEMPLATE = r"""<!doctype html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#0d1117;--panel:#161b22;--panel2:#1c2128;--line:#30363d;--text:#e6edf3;--muted:#8b949e;--accent:#4493f8;--req:#4493f8;--tool:#3fb950;--err:#f85149;--skill:#a371f7;--agent:#db6d28;--event:#d29922;--wait:#6e7681;--crit:#f0f6fc;--hl:rgba(56,139,253,.15);--trackbg:#0d1117}
html[data-theme="light"]{--bg:#ffffff;--panel:#f6f8fa;--panel2:#ffffff;--line:#d0d7de;--text:#1f2328;--muted:#59636e;--accent:#0969da;--req:#0969da;--tool:#1a7f37;--err:#cf222e;--skill:#8250df;--agent:#bc4c00;--event:#9a6700;--wait:#8c959f;--crit:#1f2328;--hl:rgba(9,105,218,.10);--trackbg:#eaeef2}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans",Helvetica,Arial,sans-serif}
.wrap{max-width:1280px;margin:0 auto;padding:24px 16px 120px}
header{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}
h1{font-size:24px;margin:0}
h1 .id{color:var(--accent);font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
h1 .stitle{color:var(--muted);font-weight:400;font-size:18px}
.sub{color:var(--muted);margin:4px 0 14px}
button,select,input{font:inherit;color:var(--text);background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:5px 10px}
button{cursor:pointer}
button:hover{border-color:var(--muted)}
button[aria-pressed="true"]{background:var(--hl);border-color:var(--accent)}
.stats{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:6px 12px}
.stat b{display:block;font-size:18px;font-variant-numeric:tabular-nums}
.stat span{color:var(--muted);font-size:12px}
.note{color:var(--muted);font-size:13px;margin:0 0 12px}
.controls{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0;position:sticky;top:0;z-index:3;background:var(--bg);padding:8px 0;border-bottom:1px solid var(--line)}
.controls .grow{flex:1;min-width:160px}
.legend{display:flex;flex-wrap:wrap;gap:14px;font-size:12px;color:var(--muted);margin:6px 0 10px}
.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:5px;vertical-align:-1px}
.layout{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:16px}
@media (max-width:980px){.layout{grid-template-columns:1fr}}
.wf{border:1px solid var(--line);border-radius:10px;background:var(--panel);overflow:hidden}
.row{display:grid;grid-template-columns:minmax(220px,38%) minmax(0,1fr) 150px;gap:10px;align-items:center;padding:3px 10px;border-bottom:1px solid var(--line);cursor:pointer;min-height:28px}
.row:last-child{border-bottom:none}
.row:hover{background:var(--hl)}
.row.sel{background:var(--hl);box-shadow:inset 3px 0 0 var(--accent)}
.row.turn{background:var(--panel2);font-weight:600}
.lab{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:13px}
.caret{display:inline-block;width:14px;color:var(--muted);font-size:11px}
.kind{color:var(--muted);font-weight:400}
.track{position:relative;height:14px;background:var(--trackbg);border-radius:4px}
.bar{position:absolute;top:0;height:14px;border-radius:3px;min-width:2px}
.bar.crit{outline:2px solid var(--crit);outline-offset:0}
.bar.wait{background:repeating-linear-gradient(45deg,var(--wait),var(--wait) 3px,transparent 3px,transparent 6px)!important;border:1px solid var(--wait)}
.meta{color:var(--muted);text-align:right;font-variant-numeric:tabular-nums;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.err{color:var(--err)}
@media (max-width:700px){.row{grid-template-columns:1fr auto}.track{grid-column:1/-1}}
aside{display:flex;flex-direction:column;gap:16px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card h3{margin:0 0 8px;font-size:13px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted)}
.top li{cursor:pointer;margin:3px 0;font-size:13px}
.top li:hover{color:var(--accent)}
.top ol{padding-left:22px;margin:0}
dl{display:grid;grid-template-columns:auto 1fr;gap:3px 10px;margin:0;font-size:13px}
dt{color:var(--muted)}
dd{margin:0;word-break:break-word;font-variant-numeric:tabular-nums}
.empty{padding:24px;color:var(--muted);text-align:center}
footer{color:var(--muted);font-size:12px;margin-top:24px}
</style>
</head>
<body>
<div class="wrap">
<header>
  <div>
    <h1>Session <span class="id" id="sid"></span> <span class="stitle" id="stitle"></span></h1>
    <div class="sub" id="when"></div>
  </div>
  <button id="theme" aria-label="Toggle light and dark theme"></button>
</header>
<div class="stats" id="stats"></div>
<p class="note" id="bgnote"></p>
<div class="controls">
  <button id="expand">Expand all</button><button id="collapse">Collapse all</button>
  <button data-kind="request" aria-pressed="true">Requests</button>
  <button data-kind="tool" aria-pressed="true">Tools</button>
  <button data-kind="subagent" aria-pressed="true">Sub-agents</button>
  <button data-kind="event" aria-pressed="true">Events</button>
  <button id="errors" aria-pressed="false">Errors only</button>
  <button id="critical" aria-pressed="false">Critical path only</button>
  <select id="skill" aria-label="Filter by skill"><option value="">Any skill</option></select>
  <select id="mcp" aria-label="Filter by MCP server"><option value="">Any MCP server</option></select>
  <input id="q" class="grow" type="search" placeholder="Filter by name (Bash, opus, web-fetch…)" aria-label="Filter by name">
</div>
<div class="legend">
  <span><i style="background:var(--req)"></i>API request</span><span><i style="background:var(--skill)"></i>skill-attributed request</span>
  <span><i style="background:var(--tool)"></i>tool</span><span><i style="background:var(--err)"></i>error</span>
  <span><i style="background:var(--agent)"></i>sub-agent</span><span><i style="background:var(--event)"></i>event</span>
  <span><i class="bar wait" style="position:static;display:inline-block"></i>waited on you</span>
  <span><i style="outline:2px solid var(--crit);background:transparent"></i>critical path</span>
</div>
<p class="note">Turn bars compare turn durations. Inside a turn, bars use that turn's own timeline.</p>
<div class="layout">
  <div class="wf" id="wf" role="tree"></div>
  <aside>
    <div class="card"><h3>Selected span</h3><div id="detail" class="note">Click a row.</div></div>
    <div class="card top"><h3>Slowest turns</h3><ol id="slow"></ol></div>
    <div class="card top"><h3>Most expensive requests</h3><ol id="top"></ol></div>
  </aside>
</div>
<footer>agent-trace · built from local Claude Code logs · nothing on this page was loaded from the network</footer>
</div>
<script id="data" type="application/json">__DATA__</script>
<script>
(function(){
  var D = JSON.parse(document.getElementById('data').textContent);
  var S = D.spans, kids = {}, open = {}, sel = -1;
  S.forEach(function(s){ (kids[s.p] = kids[s.p] || []).push(s.i); });
  var turns = kids[-1] || [];
  var turnOf = {};  // span index -> index of its turn
  S.forEach(function(s){ turnOf[s.i] = s.p === -1 ? s.i : turnOf[s.p]; });  // parents come before children
  function openAll(){ S.forEach(function(s){ if ((kids[s.i] || []).length) open[s.i] = true; }); }
  var maxTurn = Math.max.apply(null, [1].concat(turns.map(function(i){ return S[i].d; })));

  // theme: dark by default, remembered per viewer when storage works
  var root = document.documentElement, tbtn = document.getElementById('theme');
  try { var saved = localStorage.getItem('agent-trace-theme'); if (saved) root.setAttribute('data-theme', saved); } catch (e) {}
  function themeLabel(){ tbtn.textContent = root.getAttribute('data-theme') === 'dark' ? '☀ Light' : '☾ Dark'; }
  tbtn.onclick = function(){ var t = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    root.setAttribute('data-theme', t); try { localStorage.setItem('agent-trace-theme', t); } catch (e) {} themeLabel(); };
  themeLabel();

  function el(tag, cls, text){ var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function dur(ms){ var s = ms / 1000; if (s < 60) return s.toFixed(1) + 's';
    var m = Math.floor(s / 60), r = Math.round(s % 60); if (m < 60) return m + 'm ' + (r < 10 ? '0' : '') + r + 's';
    var h = Math.floor(m / 60); m = m % 60; return h + 'h ' + (m < 10 ? '0' : '') + m + 'm'; }
  function num(n){ n = n || 0; if (n >= 1e6) return (n / 1e6).toFixed(1) + 'M'; if (n >= 1e4) return Math.round(n / 1e3) + 'k';
    if (n >= 1e3) return (n / 1e3).toFixed(1) + 'k'; return String(n); }
  function usd(c){ return c == null ? '' : '$' + (c < 0.01 ? c.toFixed(4) : c.toFixed(2)); }

  // header
  var ss = D.session;
  document.getElementById('sid').textContent = ss.id.slice(0, 8);
  if (ss.title) document.getElementById('stitle').textContent = '(' + ss.title + ')';
  document.getElementById('when').textContent = (ss.start ? new Date(ss.start).toLocaleString() + ' · ' : '') + dur(ss.duration_ms) + ' from first to last record';
  var cost = ss.cost_logged != null ? usd(ss.cost_logged) : (ss.cost_itemized ? '~' + usd(ss.cost_itemized) : '–');
  [[ss.turns, 'turns'], [ss.requests, 'requests'], [ss.tools + (ss.tool_errors ? ' (' + ss.tool_errors + ' ✗)' : ''), 'tool calls'],
   [ss.subagents, 'sub-agents'], [num(ss.in), 'tokens in'], [num(ss.out), 'tokens out'], [cost, 'API-equivalent']].forEach(function(p){
    var d = el('div', 'stat'); d.appendChild(el('b', null, String(p[0]))); d.appendChild(el('span', null, p[1]));
    document.getElementById('stats').appendChild(d); });
  var notes = [];
  if (ss.background > 0.005) notes.push(usd(ss.background) + ' of the logged cost is background calls the log doesn’t itemize (likely the permission classifier, titles and summaries).');
  if (ss.unpriced.length) notes.push('No fitted price for ' + ss.unpriced.join(', ') + '; those requests show tokens but no cost.');
  notes.push('Cost is API-equivalent; a subscription isn’t billed extra.');
  document.getElementById('bgnote').textContent = notes.join(' ');

  // filters
  var F = {kinds: {request: 1, tool: 1, subagent: 1, event: 1}, errors: false, critical: false, skill: '', mcp: '', q: ''};
  function fill(id, vals){ var s = document.getElementById(id); vals.forEach(function(v){ var o = el('option', null, v); o.value = v; s.appendChild(o); });
    if (!vals.length) s.style.display = 'none'; }
  fill('skill', D.facets.skill); fill('mcp', D.facets.mcp);
  function narrowing(){ return F.errors || F.critical || F.skill || F.mcp || F.q; }
  function mcpOf(a){ return a.mcp || (a.after_mcp ? a.after_mcp.replace(/[^A-Za-z0-9_-]/g, '_') : ''); }
  function self(s){
    if (!F.kinds[s.k]) return false;
    if (F.errors && !s.e) return false;
    if (F.critical && !s.c) return false;
    if (F.skill && s.a.skill !== F.skill) return false;
    if (F.mcp && mcpOf(s.a) !== F.mcp) return false;
    if (F.q && (s.n + ' ' + (s.a.agent_type || '') + ' ' + (s.a.skill || '') + ' ' + (s.a.model || '')).toLowerCase().indexOf(F.q) < 0) return false;
    return true; }
  var memo = {};
  function anyMatch(i){ if (memo[i] != null) return memo[i]; var s = S[i];
    var r = (s.k !== 'turn' && self(s)) || (kids[i] || []).some(anyMatch); memo[i] = r; return r; }
  function visible(i){ var s = S[i]; if (s.k === 'turn') return !narrowing() || anyMatch(i);
    if (!F.kinds[s.k] && !(kids[i] || []).some(anyMatch)) return false;
    return !narrowing() ? true : anyMatch(i); }

  // rows
  var wf = document.getElementById('wf');
  function label(s){
    if (s.k === 'turn') return s.a.pre ? 'before first prompt' : s.n;
    if (s.k === 'request') return s.a.model || s.n;
    if (s.k === 'tool') return s.n + (s.a.agent_type ? ' ' + s.a.agent_type : '');
    if (s.k === 'subagent') return s.n + ' (' + (s.a.model || '?') + ')';
    return s.n; }
  function kindWord(s){ return {turn: '', request: 'request ', tool: 'tool ', subagent: 'sub-agent ', event: 'event '}[s.k]; }
  function color(s){ if (s.k === 'turn') return 'var(--muted)';  // a turn's ✗ marks an error inside it, not the whole turn
    if (s.e) return 'var(--err)'; if (s.k === 'request') return s.a.skill ? 'var(--skill)' : 'var(--req)';
    return {tool: 'var(--tool)', subagent: 'var(--agent)', event: 'var(--event)', turn: 'var(--muted)'}[s.k]; }
  function metaText(s){ var a = s.a, b = [dur(s.d)];
    if (a['in'] != null) b.push(num(a['in']) + '/' + num(a.out));
    if (a.cost != null && a.cost >= 0.001) b.push(usd(a.cost));
    if (a.waited) b.push('waited'); return b.join(' · '); }
  function row(i, depth){
    var s = S[i], t = S[turnOf[i]];
    var r = el('div', 'row' + (s.k === 'turn' ? ' turn' : '') + (i === sel ? ' sel' : ''));
    r.setAttribute('role', 'treeitem'); r.dataset.i = i;
    var lab = el('div', 'lab'); lab.style.paddingLeft = (depth * 16) + 'px';
    var has = (kids[i] || []).length; if (has) r.setAttribute('aria-expanded', open[i] ? 'true' : 'false');
    lab.appendChild(el('span', 'caret', has ? (open[i] ? '▾' : '▸') : ''));
    if (s.k !== 'turn') lab.appendChild(el('span', 'kind', kindWord(s)));
    lab.appendChild(document.createTextNode(label(s)));
    if (s.e) lab.appendChild(el('span', 'err', ' ✗'));
    if (s.k === 'turn' && s.a.prompt) lab.appendChild(el('span', 'kind', ' “' + s.a.prompt.replace(/\s+/g, ' ').slice(0, 60) + '”'));
    var track = el('div', 'track'), bar = el('div', 'bar' + (s.c ? ' crit' : '') + (s.a.waited ? ' wait' : ''));
    var left, width;
    if (s.k === 'turn') { left = 0; width = s.d / maxTurn; }
    else { var span = Math.max(t.d, 1); left = (s.s - t.s) / span; width = s.d / span; }
    bar.style.left = (Math.max(0, Math.min(1, left)) * 100) + '%';
    bar.style.width = (Math.max(0, Math.min(1 - Math.max(0, left), width)) * 100) + '%';
    bar.style.background = color(s); bar.title = label(s) + ' · ' + dur(s.d);
    track.appendChild(bar);
    r.appendChild(lab); r.appendChild(track); r.appendChild(el('div', 'meta', metaText(s)));
    return r; }
  function render(){
    memo = {}; wf.textContent = '';
    var frag = document.createDocumentFragment(), n = 0;
    (function walk(list, depth){ list.forEach(function(i){ if (!visible(i)) return; frag.appendChild(row(i, depth)); n++;
      if (open[i]) walk(kids[i] || [], depth + 1); }); })(turns, 0);
    if (!n) frag.appendChild(el('div', 'empty', 'No spans match these filters.'));
    wf.appendChild(frag); }

  function detail(i){
    var s = S[i], box = document.getElementById('detail'); box.textContent = '';
    var dl = el('dl'), add = function(k, v){ if (v == null || v === '') return; dl.appendChild(el('dt', null, k)); dl.appendChild(el('dd', null, String(v))); };
    add('kind', s.k); add('name', label(s)); add('turn', s.t); add('duration', dur(s.d)); add('starts at', '+' + dur(s.s));
    if (s.c) add('critical path', 'yes');
    var a = s.a;
    add('tokens in', a['in'] != null ? num(a['in']) + (a.cached ? ' (' + num(a.cached) + ' cached)' : '') : null);
    add('tokens out', a.out != null ? num(a.out) : null); add('requests', a.requests); add('cost', usd(a.cost));
    add('thinking', a.thinking_ms ? dur(a.thinking_ms) : null); add('cache write 1h', a.cache_write_1h ? num(a.cache_write_1h) : null);
    add('cache write 5m', a.cache_write_5m ? num(a.cache_write_5m) : null);
    ['skill', 'plugin', 'after_mcp', 'agent', 'mcp', 'mcp_tool', 'agent_type', 'result', 'permission', 'error', 'status', 'trigger', 'description', 'prompt'].forEach(function(k){ add(k.replace('_', ' '), a[k]); });
    add('waited on you', a.waited ? 'yes (an approval or a question)' : null);
    add('tool-reported duration', a.reported_ms ? dur(a.reported_ms) : null);
    if (a.latency === 'approx') add('start', 'approximate (no api-request record)');
    if (a.pre_tokens) add('tokens before', num(a.pre_tokens));
    box.appendChild(dl); }

  function reveal(i, expand){ var p = S[i].p; while (p !== -1) { open[p] = true; p = S[p].p; }
    if (expand) open[i] = true;
    sel = i; render(); detail(i);
    var r = wf.querySelector('[data-i="' + i + '"]'); if (r) r.scrollIntoView({block: 'nearest'}); }

  wf.addEventListener('click', function(ev){ var r = ev.target.closest('.row'); if (!r) return; var i = +r.dataset.i;
    if ((kids[i] || []).length) open[i] = !open[i]; sel = i; render(); detail(i); });
  document.getElementById('expand').onclick = function(){ openAll(); render(); };
  document.getElementById('collapse').onclick = function(){ open = {}; render(); };
  Array.prototype.forEach.call(document.querySelectorAll('[data-kind]'), function(b){ b.onclick = function(){
    var k = b.dataset.kind; F.kinds[k] = F.kinds[k] ? 0 : 1; b.setAttribute('aria-pressed', F.kinds[k] ? 'true' : 'false'); render(); }; });
  function toggle(id, key){ var b = document.getElementById(id); b.onclick = function(){ F[key] = !F[key]; b.setAttribute('aria-pressed', F[key] ? 'true' : 'false');
    if (F[key]) openAll(); render(); }; }
  toggle('errors', 'errors'); toggle('critical', 'critical');
  document.getElementById('skill').onchange = function(e){ F.skill = e.target.value; if (F.skill) openAll(); render(); };
  document.getElementById('mcp').onchange = function(e){ F.mcp = e.target.value; if (F.mcp) openAll(); render(); };
  document.getElementById('q').oninput = function(e){ F.q = e.target.value.trim().toLowerCase(); if (F.q) openAll(); render(); };

  var top = document.getElementById('top');
  D.top.forEach(function(i){ var s = S[i], li = el('li', null, (s.a.cost != null ? usd(s.a.cost) + ' · ' : '') + 'turn ' + s.t + ' · ' + num(s.a['in']) + ' in · ' + num(s.a.out) + ' out' + (s.a.skill ? ' · ' + s.a.skill : ''));
    li.onclick = function(){ reveal(i); }; top.appendChild(li); });
  if (!D.top.length) top.parentNode.style.display = 'none';

  var slowest = turns.filter(function(i){ return !S[i].a.pre; }).sort(function(a, b){ return S[b].d - S[a].d; }).slice(0, 5);
  var slowList = document.getElementById('slow');
  slowest.forEach(function(i){ var s = S[i], li = el('li', null, s.n + ' · ' + dur(s.d) + ' · ' + (s.a.requests || 0) + ' requests' + (s.a.cost != null ? ' · ' + usd(s.a.cost) : ''));
    li.onclick = function(){ reveal(i, true); }; slowList.appendChild(li); });
  if (!slowest.length) slowList.parentNode.style.display = 'none';

  // #turn=N opens and scrolls to that turn (shareable); otherwise the slowest turn starts open
  var m = /^#turn=(\d+)$/.exec(location.hash), target = null;
  if (m) turns.forEach(function(i){ if (S[i].t === +m[1]) target = i; });
  if (target != null) reveal(target, true);
  else { if (slowest.length) open[slowest[0]] = true; render(); }
})();
</script>
</body>
</html>
"""
