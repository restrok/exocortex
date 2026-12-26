# ruff: noqa: E501
"""Standalone dark-mode HTML/CSS renderer for the Exocortex Operational Console."""

from __future__ import annotations

import json
from typing import Any

from exocortex.dashboard_js import CONSOLE_JS


def _safe_script_json(payload: dict[str, Any]) -> str:
    """Serialize JSON safely for inline <script> blocks (prevent script breakout)."""
    return (
        json.dumps(payload)
        .replace("</", "<\\/")
        .replace("<script", "<\\u0073cript")
        .replace("<SCRIPT", "<\\u0053CRIPT")
    )


def render_login_html() -> str:
    """Render the zero-CDN dark-mode access-token login page."""
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Exocortex // Sign In</title>
  <style>
    :root {
      --bg: #09090b; --card: #111114; --border: #27272a;
      --text: #f4f4f5; --muted: #a1a1aa; --indigo: #6366f1; --rose: #f43f5e;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, sans-serif;
      background: radial-gradient(circle at top, #181827 0%, var(--bg) 55%);
      color: var(--text); min-height: 100vh; display: flex;
      align-items: center; justify-content: center; padding: 20px;
    }
    .card {
      width: 100%; max-width: 390px; background: var(--card);
      border: 1px solid var(--border); border-radius: 16px; padding: 28px;
      box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55);
    }
    .brand { display: flex; align-items: center; gap: 12px; margin-bottom: 20px; }
    .logo {
      width: 38px; height: 38px; border-radius: 10px;
      background: linear-gradient(135deg, var(--indigo), #8b5cf6);
      display: flex; align-items: center; justify-content: center; font-weight: 800;
    }
    .title { font-weight: 700; font-size: 0.98rem; letter-spacing: .04em; }
    .sub { font-size: 0.76rem; color: var(--muted); }
    label { display: block; font-size: 0.74rem; color: var(--muted); margin-bottom: 8px; }
    input {
      width: 100%; padding: 10px 12px; border-radius: 9px;
      border: 1px solid var(--border); background: #09090b; color: var(--text);
      font-size: 0.9rem; outline: none; margin-bottom: 14px;
    }
    input:focus { border-color: var(--indigo); }
    button {
      width: 100%; padding: 10px 14px; border-radius: 9px; border: 0;
      background: var(--indigo); color: #fff; font-weight: 600;
      font-size: 0.88rem; cursor: pointer;
    }
    button:hover { opacity: 0.92; }
    button:disabled { opacity: 0.5; cursor: default; }
    .error {
      color: #fda4af; background: rgba(244, 63, 94, 0.12);
      border: 1px solid rgba(244, 63, 94, 0.35);
      border-radius: 8px; padding: 8px 10px; font-size: 0.78rem;
      margin-bottom: 12px; display: none;
    }
  </style>
</head>
<body>
  <div class="card">
    <div class="brand">
      <div class="logo">EX</div>
      <div>
        <div class="title">EXOCORTEX // COGNITIVE LAB</div>
        <div class="sub">Operational Console Sign In</div>
      </div>
    </div>
    <div id="err" class="error"></div>
    <form id="login-form">
      <label for="token">Access token</label>
      <input id="token" type="password" autocomplete="current-password" placeholder="Enter access token" required autofocus />
      <button id="submit-btn" type="submit">Sign in</button>
    </form>
  </div>
  <script>
    const form = document.getElementById('login-form');
    const err = document.getElementById('err');
    const btn = document.getElementById('submit-btn');
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      err.style.display = 'none';
      btn.disabled = true;
      try {
        const token = document.getElementById('token').value.trim();
        const res = await fetch('/api/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ token }),
        });
        if (res.ok) {
          window.location.href = '/';
          return;
        }
        err.textContent = res.status === 401 ? 'Invalid token. Please try again.' : 'Login failed.';
        err.style.display = 'block';
      } catch (_e) {
        err.textContent = 'Connection error. Please try again.';
        err.style.display = 'block';
      } finally {
        btn.disabled = false;
      }
    });
  </script>
</body>
</html>
"""


def render_console_html(
    initial_data: dict[str, Any],
    *,
    auth_enabled: bool = False,
) -> str:
    """Render the zero-CDN, XSS-safe Exocortex operational console."""
    initial_json = _safe_script_json(initial_data)
    sign_out_btn = (
        '<button class="btn" onclick="signOut()">Sign out</button>'
        if auth_enabled
        else ""
    )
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
    .container {{ max-width: 1280px; margin: 0 auto; }}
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
    .btn-sm {{ padding: 4px 9px; font-size: 0.72rem; border-radius: 6px; }}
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
      width: 100%; height: 480px; border-radius: 10px; display: block;
      background: radial-gradient(circle at center, #16161d 0%, #09090d 100%);
      border: 1px solid var(--border); cursor: grab;
    }}
    .legend {{ display: flex; gap: 12px; flex-wrap: wrap; font-size: 0.72rem; color: var(--muted); margin-top: 8px; }}
    .dot {{ display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 4px; }}
    .modal-backdrop {{
      position: fixed; inset: 0; background: rgba(0,0,0,0.72); display: flex;
      align-items: center; justify-content: center; padding: 20px; z-index: 50;
    }}
    .modal {{
      background: var(--card); border: 1px solid var(--border); border-radius: 14px;
      max-width: 780px; width: 100%; max-height: 82vh; overflow-y: auto; padding: 22px;
    }}
    .modal pre {{
      white-space: pre-wrap; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 0.78rem; color: #e4e4e7; background: #09090b; border: 1px solid var(--border);
      padding: 14px; border-radius: 8px; margin-top: 12px; line-height: 1.55;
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
        {sign_out_btn}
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
        <div class="row" style="align-items:center;">
          <div class="chips" id="triage-filters"></div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <input id="triage-q" class="input" style="width:180px;" placeholder="Filter text..." onkeydown="if(event.key==='Enter')loadTriage()" />
            <button class="btn btn-sm btn-primary" onclick="runAutoCurate()">Auto-Curate Vault</button>
            <button class="btn btn-sm" onclick="runPruneOrphans()">Prune Orphans</button>
            <button class="btn btn-sm" onclick="loadTriage()">Reload</button>
          </div>
        </div>
        <div id="triage-summary" class="notice"></div>
      </div>
      <div id="triage-list"></div>
    </section>

    <section id="tab-debugger" class="panel-hidden">
      <div class="card">
        <div class="row" style="align-items:center;">
          <input id="dbg-query" class="input" style="flex:1;min-width:220px;" placeholder="Test query through Exocortex hybrid pipeline..." onkeydown="if(event.key==='Enter')runDebugSearch()" />
          <input id="dbg-space" class="input" style="width:140px;" placeholder="space_id (opt)" />
          <select id="dbg-mode">
            <option value="conservative">conservative</option>
            <option value="exploration">exploration</option>
          </select>
          <button class="btn btn-primary" onclick="runDebugSearch()">Trace Search</button>
        </div>
        <div id="dbg-timings" style="margin-top:10px;display:flex;gap:6px;flex-wrap:wrap;"></div>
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
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <select id="graph-topic" onchange="document.getElementById('graph-focus').value='';loadGraph()"><option value="">Top topic...</option></select>
            <select id="graph-focus" onchange="loadGraph()"><option value="">Focus by topic hub</option></select>
            <span id="graph-source" class="badge">neo4j</span>
          </div>
          <div style="display:flex;gap:6px;">
            <button class="btn btn-sm" onclick="zoomGraph(1.2)">+</button>
            <button class="btn btn-sm" onclick="zoomGraph(0.83)">-</button>
            <button class="btn btn-sm" onclick="resetGraphView()">Reset</button>
            <button class="btn btn-sm" onclick="loadGraph()">Reload</button>
          </div>
        </div>
        <div class="legend">
          <span><i class="dot" style="background:#f59e0b;"></i>project</span>
          <span><i class="dot" style="background:#10b981;"></i>decision</span>
          <span><i class="dot" style="background:#f43f5e;"></i>incident</span>
          <span><i class="dot" style="background:#8b5cf6;"></i>pattern</span>
          <span><i class="dot" style="background:#06b6d4;"></i>workflow</span>
          <span><i class="dot" style="background:#3b82f6;"></i>task</span>
          <span class="mono">| drag bg to pan • scroll to zoom • click node to inspect</span>
        </div>
      </div>
      <canvas id="graph-canvas"></canvas>
      <div id="graph-inspector" class="card notice" style="margin-top:12px;">Click a node to inspect its content and relationships.</div>
    </section>
  </div>

  <div id="note-modal" class="modal-backdrop panel-hidden" onclick="if(event.target===this)closeNoteModal()">
    <div class="modal">
      <div class="row">
        <strong id="modal-title" style="font-size:1.05rem;"></strong>
        <button class="btn btn-sm" onclick="closeNoteModal()">Close</button>
      </div>
      <div id="modal-meta" class="mono" style="margin-top:6px;"></div>
      <div id="modal-tags" style="margin-top:8px;display:flex;gap:5px;flex-wrap:wrap;"></div>
      <div id="modal-actions" style="margin-top:10px;display:flex;gap:6px;"></div>
      <pre id="modal-body"></pre>
    </div>
  </div>

  <script>
    let currentData = {initial_json};
    {CONSOLE_JS}
  </script>
</body>
</html>
"""
