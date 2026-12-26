# ruff: noqa: E501
"""Standalone dark-mode HTML/CSS/JS renderer for the Exocortex Console."""

from __future__ import annotations

import json
from typing import Any


def _safe_script_json(payload: dict[str, Any]) -> str:
    """Serialize JSON safely for inline <script> blocks (prevent script breakout)."""
    return (
        json.dumps(payload)
        .replace("</", "<\\/")
        .replace("<script", "<\\u0073cript")
        .replace("<SCRIPT", "<\\u0053CRIPT")
    )


def render_console_html(initial_data: dict[str, Any]) -> str:
    """Render the zero-CDN, XSS-safe Exocortex operational console."""
    initial_json = _safe_script_json(initial_data)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Exocortex // Operational Console</title>
  <style>
    :root {{
      --bg: #09090b; --card: #121215; --hover: #18181b; --border: #27272a;
      --text: #f4f4f5; --muted: #a1a1aa; --dim: #71717a;
      --emerald: #10b981; --indigo: #6366f1; --amber: #f59e0b;
      --blue: #3b82f6; --violet: #8b5cf6; --rose: #f43f5e; --cyan: #06b6d4;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      background: var(--bg); color: var(--text); padding: 24px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.5; min-height: 100vh;
    }}
    .container {{ max-width: 1240px; margin: 0 auto; }}
    header {{
      display: flex; justify-content: space-between; align-items: center;
      padding-bottom: 18px; border-bottom: 1px solid var(--border); margin-bottom: 18px;
      flex-wrap: wrap; gap: 12px;
    }}
    .brand {{ display: flex; align-items: center; gap: 12px; }}
    .logo {{
      width: 38px; height: 38px; border-radius: 10px; display: flex;
      align-items: center; justify-content: center; font-weight: 800;
      background: linear-gradient(135deg, #4f46e5, #7c3aed);
    }}
    .title {{ font-size: 1.05rem; font-weight: 700; letter-spacing: -0.02em; }}
    .sub {{ font-size: 0.78rem; color: var(--muted); }}
    .actions {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
    .badge {{
      display: inline-flex; align-items: center; gap: 6px; padding: 3px 9px;
      border-radius: 999px; font-size: 0.7rem; font-weight: 600;
      border: 1px solid var(--border); background: #18181b; color: var(--muted);
    }}
    .badge-ok {{ color: var(--emerald); border-color: rgba(16,185,129,.3); background: rgba(16,185,129,.1); }}
    .badge-bad {{ color: var(--rose); border-color: rgba(244,63,94,.3); background: rgba(244,63,94,.1); }}
    .badge-warn {{ color: var(--amber); border-color: rgba(245,158,11,.3); background: rgba(245,158,11,.1); }}
    .btn {{
      background: var(--card); border: 1px solid var(--border); color: var(--text);
      padding: 6px 12px; border-radius: 8px; font-size: 0.78rem; cursor: pointer;
    }}
    .btn:hover {{ background: var(--hover); border-color: #52525b; }}
    .btn-sm {{ padding: 3px 8px; font-size: 0.7rem; border-radius: 6px; }}
    .btn-danger {{ color: var(--rose); border-color: rgba(244,63,94,.35); }}
    .btn-primary {{ background: #4f46e5; border-color: #6366f1; color: #fff; }}
    .tabs {{
      display: flex; gap: 6px; margin-bottom: 20px; border-bottom: 1px solid var(--border);
      padding-bottom: 10px; flex-wrap: wrap;
    }}
    .tab {{
      background: transparent; border: 1px solid transparent; color: var(--muted);
      padding: 7px 14px; border-radius: 8px; font-size: 0.82rem; font-weight: 600; cursor: pointer;
    }}
    .tab.active {{ background: var(--card); border-color: var(--border); color: #fff; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-bottom: 20px; }}
    .card {{
      background: var(--card); border: 1px solid var(--border); border-radius: 12px;
      padding: 16px; margin-bottom: 14px;
    }}
    .kpi-label {{ font-size: 0.72rem; text-transform: uppercase; color: var(--muted); letter-spacing: 0.05em; }}
    .kpi-val {{ font-size: 1.9rem; font-weight: 800; margin: 6px 0; }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.74rem; color: var(--dim); }}
    .bar {{ display: flex; height: 14px; border-radius: 7px; overflow: hidden; gap: 2px; background: #1c1c21; margin-bottom: 12px; }}
    .bar-seg {{ height: 100%; cursor: pointer; }}
    .chips {{ display: flex; flex-wrap: wrap; gap: 8px; }}
    .chip {{
      background: #18181b; border: 1px solid var(--border); color: var(--muted);
      padding: 4px 10px; border-radius: 8px; font-size: 0.75rem; cursor: pointer;
    }}
    .chip.active {{ border-color: var(--indigo); color: #fff; background: rgba(99,102,241,.15); }}
    .list-item {{
      background: var(--card); border: 1px solid var(--border); border-radius: 10px;
      padding: 14px; margin-bottom: 10px;
    }}
    .row {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; flex-wrap: wrap; }}
    .input, select {{
      background: #18181b; border: 1px solid var(--border); color: var(--text);
      padding: 7px 10px; border-radius: 8px; font-size: 0.82rem;
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.78rem; }}
    th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
    th {{ color: var(--muted); font-size: 0.7rem; text-transform: uppercase; }}
    #graph-canvas {{
      width: 100%; height: 420px; border-radius: 10px; display: block;
      background: radial-gradient(circle at center, #18181f 0%, #0c0c0e 100%);
      border: 1px solid var(--border);
    }}
    .panel-hidden {{ display: none; }}
    .notice {{ font-size: 0.76rem; color: var(--muted); margin-top: 6px; }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div class="brand">
        <div class="logo">EX</div>
        <div>
          <div class="title">EXOCORTEX // COGNITIVE LAB</div>
          <div class="sub">Operational Memory Console</div>
        </div>
      </div>
      <div class="actions">
        <span id="status-badge" class="badge badge-ok">OPERATIONAL</span>
        <label class="sub" style="display:flex;align-items:center;gap:5px;cursor:pointer;">
          <input id="admin-toggle" type="checkbox" onchange="toggleAdmin()" /> Admin details
        </label>
        <button class="btn" onclick="refreshOverview()">Refresh</button>
        <span id="last-sync" class="mono"></span>
      </div>
    </header>

    <div class="tabs">
      <button class="tab active" data-tab="overview" onclick="switchTab('overview')">Overview</button>
      <button class="tab" data-tab="triage" onclick="switchTab('triage')">Triage Queue</button>
      <button class="tab" data-tab="debugger" onclick="switchTab('debugger')">Search Debugger</button>
      <button class="tab" data-tab="graph" onclick="switchTab('graph')">Knowledge Graph</button>
    </div>

    <section id="tab-overview">
      <div class="grid">
        <div class="card"><div class="kpi-label">Total Memories</div><div id="kpi-total" class="kpi-val">-</div><div class="sub">Canonical Markdown Vault</div></div>
        <div class="card"><div class="kpi-label">Active State</div><div id="kpi-active" class="kpi-val" style="color:var(--emerald);">-</div><div class="sub">Eligible for inference</div></div>
        <div class="card"><div class="kpi-label">Vector Embeddings</div><div id="kpi-emb" class="kpi-val" style="font-size:1.15rem;">-</div><div id="kpi-emb-sub" class="sub">Configurable local backend</div></div>
        <div class="card"><div class="kpi-label">Reasoning LLM</div><div id="kpi-llm" class="kpi-val" style="font-size:1.15rem;">-</div><div class="sub">Structured JSON extraction</div></div>
      </div>
      <div class="grid" id="services-grid"></div>
      <div class="card">
        <div class="kpi-label" style="margin-bottom:10px;">Taxonomy & Lifecycle Breakdown</div>
        <div id="treemap-bar" class="bar"></div>
        <div id="breakdown-chips" class="chips"></div>
      </div>
      <div id="notes-list"></div>
    </section>

    <section id="tab-triage" class="panel-hidden">
      <div class="card">
        <div class="row">
          <div class="chips" id="triage-filters"></div>
          <button class="btn btn-sm" onclick="loadTriage()">Reload Queue</button>
        </div>
        <div id="triage-summary" class="notice"></div>
      </div>
      <div id="triage-list"></div>
    </section>

    <section id="tab-debugger" class="panel-hidden">
      <div class="card">
        <div class="row" style="align-items:center;">
          <input id="dbg-query" class="input" style="flex:1;min-width:220px;" placeholder="Test query through Exocortex hybrid pipeline..." />
          <input id="dbg-space" class="input" style="width:140px;" placeholder="space_id (opt)" />
          <select id="dbg-mode">
            <option value="conservative">conservative</option>
            <option value="exploration">exploration</option>
          </select>
          <button class="btn btn-primary" onclick="runDebugSearch()">Trace Search</button>
        </div>
        <div id="dbg-meta" class="notice"></div>
      </div>
      <div class="card" style="overflow-x:auto;">
        <table>
          <thead><tr><th>Title</th><th>Type</th><th>space_id</th><th>State</th><th>Vector</th><th>Lexical</th><th>Hops</th><th>Final</th><th>Outcome</th><th>Reasons</th></tr></thead>
          <tbody id="dbg-rows"></tbody>
        </table>
      </div>
    </section>

    <section id="tab-graph" class="panel-hidden">
      <div class="card">
        <div class="row" style="align-items:center;">
          <select id="graph-focus" onchange="loadGraph()"><option value="">All projects & repositories</option></select>
          <span id="graph-source" class="badge">vault</span>
          <button class="btn btn-sm" onclick="loadGraph()">Reload Graph</button>
        </div>
      </div>
      <canvas id="graph-canvas"></canvas>
      <div id="graph-inspector" class="card notice">Click a node to inspect its details and linked context.</div>
    </section>
  </div>

  <script>
    let currentData = {initial_json};
    let activeFilter = null;
    let activeTab = 'overview';
    let triageState = 'all';
    let showAdmin = false;
    let graphAnimId = null;
    let graphNodes = [];
    let graphEdges = [];
    let selectedNode = null;

    const COLORS = {{
      project: '#f59e0b', repository: '#64748b', decision: '#10b981',
      incident: '#f43f5e', pattern: '#8b5cf6', workflow: '#06b6d4',
      task: '#3b82f6', system: '#06b6d4', command: '#ec4899'
    }};

    function esc(v) {{
      return String(v ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;')
        .replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
    }}
    function colorOf(k) {{ return COLORS[k] || '#6366f1'; }}

    function switchTab(tab) {{
      activeTab = tab;
      document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
      ['overview','triage','debugger','graph'].forEach(t => {{
        document.getElementById('tab-' + t).classList.toggle('panel-hidden', t !== tab);
      }});
      if (tab === 'graph') {{ loadGraph(); }}
      else if (graphAnimId) {{ cancelAnimationFrame(graphAnimId); graphAnimId = null; }}
      if (tab === 'triage') {{ loadTriage(); }}
    }}

    function toggleAdmin() {{
      showAdmin = document.getElementById('admin-toggle').checked;
      refreshOverview();
    }}

    function renderOverview(data) {{
      currentData = data;
      const ok = data.status === 'ok';
      const sb = document.getElementById('status-badge');
      sb.className = ok ? 'badge badge-ok' : 'badge badge-bad';
      sb.textContent = ok ? 'SYSTEM OPERATIONAL' : 'SYSTEM DEGRADED';
      document.getElementById('last-sync').textContent = 'Synced ' + new Date().toLocaleTimeString();
      document.getElementById('kpi-total').textContent = String(data.vault.total_notes ?? 0);
      document.getElementById('kpi-active').textContent = String((data.vault.by_state || {{}}).active || 0);
      const emb = (data.components || {{}}).ollama_local || {{}};
      const llm = (data.components || {{}}).ollama_cloud || {{}};
      document.getElementById('kpi-emb').textContent = emb.model || 'unconfigured';
      document.getElementById('kpi-emb-sub').textContent = emb.base_url === '[redacted]' ? 'Endpoint hidden (admin toggle)' : (emb.base_url || 'default');
      document.getElementById('kpi-llm').textContent = llm.model || 'unconfigured';

      const sg = document.getElementById('services-grid');
      sg.textContent = '';
      Object.entries(data.components || {{}}).forEach(([k, comp]) => {{
        const card = document.createElement('div');
        card.className = 'card';
        const compOk = comp.status === 'ok' || comp.status === 'online';
        card.innerHTML = `<div class="row"><strong>${{esc(comp.label || k)}}</strong><span class="badge ${{compOk ? 'badge-ok' : 'badge-bad'}}">${{esc(comp.status)}}</span></div><div class="mono" style="margin-top:6px;">${{esc(comp.uri || comp.base_url || comp.path || '')}}</div>`;
        sg.appendChild(card);
      }});

      const bar = document.getElementById('treemap-bar');
      const chips = document.getElementById('breakdown-chips');
      bar.textContent = ''; chips.textContent = '';
      const types = data.vault.by_type || {{}};
      const states = data.vault.by_state || {{}};
      Object.entries(types).forEach(([t, c]) => {{
        const seg = document.createElement('div');
        seg.className = 'bar-seg';
        seg.style.flex = String(c);
        seg.style.background = colorOf(t);
        seg.style.opacity = (!activeFilter || activeFilter === t) ? '1' : '0.25';
        seg.onclick = () => {{ activeFilter = activeFilter === t ? null : t; renderOverview(currentData); }};
        bar.appendChild(seg);
        const ch = document.createElement('button');
        ch.className = 'chip' + (activeFilter === t ? ' active' : '');
        ch.textContent = `${{t}}: ${{c}}`;
        ch.onclick = () => {{ activeFilter = activeFilter === t ? null : t; renderOverview(currentData); }};
        chips.appendChild(ch);
      }});
      Object.entries(states).forEach(([s, c]) => {{
        const ch = document.createElement('button');
        ch.className = 'chip' + (activeFilter === s ? ' active' : '');
        ch.textContent = `state:${{s}} (${{c}})`;
        ch.onclick = () => {{ activeFilter = activeFilter === s ? null : s; renderOverview(currentData); }};
        chips.appendChild(ch);
      }});

      const list = document.getElementById('notes-list');
      list.textContent = '';
      let notes = data.recent_notes || [];
      if (activeFilter) notes = notes.filter(n => n.type === activeFilter || n.state === activeFilter);
      if (!notes.length) {{
        const empty = document.createElement('div');
        empty.className = 'card notice';
        empty.textContent = 'No memories match the current filter.';
        list.appendChild(empty);
        return;
      }}
      notes.forEach(n => {{
        const el = document.createElement('div');
        el.className = 'list-item';
        const tags = (n.labels || []).map(l => `<span class="badge">#${{esc(l)}}</span>`).join(' ');
        el.innerHTML = `<div class="row"><strong>${{esc(n.title)}}</strong><div><span class="badge">${{esc(n.type)}}</span> <span class="badge badge-warn">${{esc(n.state)}}</span> <span class="badge">${{esc(n.confidence)}}</span></div></div><div class="sub" style="margin-top:6px;">${{esc(n.preview || '')}}</div><div style="margin-top:8px;">${{tags}}</div>`;
        list.appendChild(el);
      }});
    }}

    async function refreshOverview() {{
      const url = showAdmin ? '/api/dashboard?admin=1' : '/api/dashboard';
      const res = await fetch(url);
      if (res.ok) renderOverview(await res.json());
    }}

    async function loadTriage() {{
      const filters = document.getElementById('triage-filters');
      filters.textContent = '';
      ['all','quarantined','penalized','superseded','obsolete_task'].forEach(s => {{
        const b = document.createElement('button');
        b.className = 'chip' + (triageState === s ? ' active' : '');
        b.textContent = s;
        b.onclick = () => {{ triageState = s; loadTriage(); }};
        filters.appendChild(b);
      }});
      const res = await fetch('/api/triage?state=' + encodeURIComponent(triageState));
      if (!res.ok) return;
      const payload = await res.json();
      const c = payload.counts || {{}};
      document.getElementById('triage-summary').textContent =
        `quarantined: ${{c.quarantined||0}} | penalized: ${{c.penalized||0}} | superseded: ${{c.superseded||0}} | obsolete_tasks: ${{c.obsolete_task||0}} (of ${{c.total_tasks||0}} tasks)`;
      const list = document.getElementById('triage-list');
      list.textContent = '';
      (payload.items || []).forEach(item => {{
        const el = document.createElement('div');
        el.className = 'list-item';
        const head = document.createElement('div');
        head.className = 'row';
        head.innerHTML = `<div><strong>${{esc(item.title)}}</strong> <span class="badge">${{esc(item.type)}}</span> <span class="badge badge-warn">${{esc(item.state)}}</span> <span class="badge">${{esc(item.space_id)}}</span><div class="mono" style="margin-top:4px;">reason: ${{esc(item.reason)}} | conf: ${{esc(item.confidence)}}</div></div>`;
        const btns = document.createElement('div');
        btns.style.display = 'flex'; btns.style.gap = '6px';
        [['Promote', () => noteAction(item.id, 'promote', 'POST')],
         ['Archive', () => noteAction(item.id, 'archive', 'POST')],
         ['Tags', () => promptTags(item.id, item.manual_labels || [])],
         ['Delete', () => {{ if (confirm('Delete note permanently?')) noteAction(item.id, '', 'DELETE'); }}]
        ].forEach(([lbl, fn]) => {{
          const bt = document.createElement('button');
          bt.className = 'btn btn-sm' + (lbl === 'Delete' ? ' btn-danger' : '');
          bt.textContent = lbl;
          bt.onclick = fn;
          btns.appendChild(bt);
        }});
        head.appendChild(btns);
        el.appendChild(head);
        list.appendChild(el);
      }});
    }}

    async function noteAction(id, action, method, body) {{
      const path = action ? `/api/notes/${{encodeURIComponent(id)}}/${{action}}` : `/api/notes/${{encodeURIComponent(id)}}`;
      const res = await fetch(path, {{
        method,
        headers: body ? {{'Content-Type':'application/json'}} : {{}},
        body: body ? JSON.stringify(body) : undefined
      }});
      if (res.ok) {{ loadTriage(); refreshOverview(); }}
    }}
    function promptTags(id, current) {{
      const raw = prompt('Comma-separated tags:', current.join(', '));
      if (raw !== null) noteAction(id, 'tags', 'PATCH', {{tags: raw.split(',').map(s => s.trim()).filter(Boolean)}});
    }}

    async function runDebugSearch() {{
      const query = document.getElementById('dbg-query').value.trim();
      if (!query) return;
      const space = document.getElementById('dbg-space').value.trim() || null;
      const mode = document.getElementById('dbg-mode').value;
      const res = await fetch('/api/debug/search', {{
        method: 'POST', headers: {{'Content-Type':'application/json'}},
        body: JSON.stringify({{query, space_id: space, answer_mode: mode}})
      }});
      if (!res.ok) return;
      const data = await res.json();
      document.getElementById('dbg-meta').textContent = `status=${{data.status}} | embedding_model=${{data.embedding_model}} | degraded=${{data.embedding_degraded}} | candidates=${{(data.candidates||[]).length}}`;
      const tbody = document.getElementById('dbg-rows');
      tbody.textContent = '';
      (data.candidates || []).forEach(r => {{
        const tr = document.createElement('tr');
        tr.innerHTML = `<td>${{esc(r.title)}}</td><td>${{esc(r.type)}}</td><td>${{esc(r.space_id)}}</td><td>${{esc(r.state)}}</td><td>${{esc(r.semantic_score)}}</td><td>${{esc(r.lexical_score)}}</td><td>${{esc(r.graph_hops)}}</td><td>${{esc(r.final_score)}}</td><td><span class="badge ${{r.included ? 'badge-ok' : 'badge-bad'}}">${{esc(r.bucket)}}</span></td><td class="mono">${{esc((r.reasons||[]).join(', '))}}</td>`;
        tbody.appendChild(tr);
      }});
    }}

    async function loadGraph() {{
      const focus = document.getElementById('graph-focus').value;
      const url = focus ? '/api/graph?focus_id=' + encodeURIComponent(focus) : '/api/graph';
      const res = await fetch(url);
      if (!res.ok) return;
      const data = await res.json();
      document.getElementById('graph-source').textContent = 'source: ' + (data.source || 'vault');
      const sel = document.getElementById('graph-focus');
      const prev = sel.value;
      sel.textContent = '';
      const def = document.createElement('option');
      def.value = ''; def.textContent = 'All projects & repositories';
      sel.appendChild(def);
      (data.available_focuses || []).forEach(f => {{
        const o = document.createElement('option');
        o.value = f.id; o.textContent = `${{f.title}} (${{f.type}})`;
        sel.appendChild(o);
      }});
      sel.value = prev;
      initRealGraph(data.nodes || [], data.edges || []);
    }}

    function initRealGraph(nodes, edges) {{
      const canvas = document.getElementById('graph-canvas');
      const ctx = canvas.getContext('2d');
      const rect = canvas.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const w = Math.max(rect.width, 320), h = 420;
      canvas.width = w * dpr; canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      graphNodes = nodes.map((n, i) => {{
        const ang = (Math.PI * 2 * i) / (nodes.length || 1);
        const rad = Math.min(w, h) * 0.32;
        return {{...n, x: w/2 + Math.cos(ang)*rad, y: h/2 + Math.sin(ang)*rad, vx: 0, vy: 0, r: (n.type==='project'||n.type==='repository') ? 22 : 14}};
      }});
      const byId = Object.fromEntries(graphNodes.map(n => [n.id, n]));
      graphEdges = edges.filter(e => byId[e.source] && byId[e.target]);
      canvas.onclick = (ev) => {{
        const b = canvas.getBoundingClientRect();
        const mx = ev.clientX - b.left, my = ev.clientY - b.top;
        selectedNode = graphNodes.find(n => Math.hypot(n.x-mx, n.y-my) <= n.r + 6) || null;
        const insp = document.getElementById('graph-inspector');
        if (selectedNode) {{
          insp.textContent = `${{selectedNode.title}} | type=${{selectedNode.type}} | space_id=${{selectedNode.space_id}} | state=${{selectedNode.state}} | conf=${{selectedNode.confidence}}`;
        }}
      }};
      if (graphAnimId) cancelAnimationFrame(graphAnimId);
      function tick() {{
        for (let i=0;i<graphNodes.length;i++) {{
          const a = graphNodes[i];
          a.vx += (w/2 - a.x)*0.002; a.vy += (h/2 - a.y)*0.002;
          for (let j=i+1;j<graphNodes.length;j++) {{
            const b = graphNodes[j];
            const dx=b.x-a.x, dy=b.y-a.y, d=Math.hypot(dx,dy)||1;
            if (d<90) {{ const f=(90-d)*0.04; a.vx-=(dx/d)*f; a.vy-=(dy/d)*f; b.vx+=(dx/d)*f; b.vy+=(dy/d)*f; }}
          }}
        }}
        graphEdges.forEach(e => {{
          const a=byId[e.source], b=byId[e.target];
          const dx=b.x-a.x, dy=b.y-a.y, d=Math.hypot(dx,dy)||1, f=(d-110)*0.015;
          a.vx+=(dx/d)*f; a.vy+=(dy/d)*f; b.vx-=(dx/d)*f; b.vy-=(dy/d)*f;
        }});
        ctx.clearRect(0,0,w,h);
        graphEdges.forEach(e => {{
          const a=byId[e.source], b=byId[e.target];
          ctx.beginPath(); ctx.moveTo(a.x,a.y); ctx.lineTo(b.x,b.y);
          ctx.strokeStyle='rgba(148,163,184,0.35)'; ctx.stroke();
        }});
        graphNodes.forEach(n => {{
          n.vx*=0.85; n.vy*=0.85;
          n.x=Math.max(n.r,Math.min(w-n.r,n.x+n.vx)); n.y=Math.max(n.r,Math.min(h-n.r,n.y+n.vy));
          ctx.beginPath(); ctx.arc(n.x,n.y,n.r,0,Math.PI*2);
          ctx.fillStyle=colorOf(n.type); ctx.fill();
          ctx.strokeStyle = selectedNode===n ? '#fff' : 'rgba(255,255,255,0.3)';
          ctx.lineWidth = selectedNode===n ? 2.5 : 1; ctx.stroke();
          ctx.fillStyle='#fff'; ctx.font='10px sans-serif'; ctx.textAlign='center';
          ctx.fillText(n.title.slice(0,18), n.x, n.y - n.r - 4);
        }});
        if (activeTab === 'graph') graphAnimId = requestAnimationFrame(tick);
      }}
      graphAnimId = requestAnimationFrame(tick);
    }}

    renderOverview(currentData);
    setInterval(() => {{ if (activeTab === 'overview') refreshOverview(); }}, 15000);
  </script>
</body>
</html>
"""
