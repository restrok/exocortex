# ruff: noqa: E501
"""Interactive client-side JavaScript for the Exocortex Operational Console."""

from __future__ import annotations

CONSOLE_JS = r"""
    let activeFilter = null;
    let activeTab = 'overview';
    let triageState = 'all';
    let showAdmin = false;
    let graphAnimId = null;
    let graphNodes = [];
    let graphEdges = [];
    let selectedNode = null;
    let hoveredNode = null;
    let draggedNode = null;
    let isPanning = false;
    let panStart = { x: 0, y: 0 };
    let view = { x: 0, y: 0, scale: 1 };

    const COLORS = {
      project: '#f59e0b', repository: '#94a3b8', decision: '#10b981',
      incident: '#f43f5e', pattern: '#8b5cf6', workflow: '#06b6d4',
      task: '#3b82f6', system: '#22d3ee', command: '#ec4899'
    };
    const EDGE_COLORS = {
      LINKS_TO: '#10b981',
      JUSTIFIES_WORKFLOW: '#06b6d4',
      CONTRADICTS: '#f43f5e',
      SHARED_LABEL: 'rgba(148,163,184,0.34)'
    };

    function esc(v) {
      return String(v ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;')
        .replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
    }
    function colorOf(k) { return COLORS[k] || '#6366f1'; }

    function switchTab(tab) {
      activeTab = tab;
      document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
      ['overview','triage','debugger','graph'].forEach(t => {
        document.getElementById('tab-' + t).classList.toggle('panel-hidden', t !== tab);
      });
      if (tab === 'graph') { loadGraph(); }
      else if (graphAnimId) { cancelAnimationFrame(graphAnimId); graphAnimId = null; }
      if (tab === 'triage') { loadTriage(); }
    }

    function toggleAdmin() {
      showAdmin = document.getElementById('admin-toggle').checked;
      refreshOverview();
    }

    function renderOverview(data) {
      currentData = data;
      const ok = data.status === 'ok';
      const sb = document.getElementById('status-badge');
      sb.className = ok ? 'badge badge-ok' : 'badge badge-bad';
      sb.textContent = ok ? 'SYSTEM OPERATIONAL' : 'SYSTEM DEGRADED';
      document.getElementById('last-sync').textContent = 'Synced ' + new Date().toLocaleTimeString();
      document.getElementById('kpi-total').textContent = String(data.vault.total_notes ?? 0);
      document.getElementById('kpi-active').textContent = String((data.vault.by_state || {}).active || 0);
      const emb = (data.components || {}).ollama_local || {};
      const llm = (data.components || {}).ollama_cloud || {};
      document.getElementById('kpi-emb').textContent = emb.model || 'unconfigured';
      document.getElementById('kpi-emb-sub').textContent = emb.base_url === '[redacted]' ? 'Endpoint hidden (admin toggle)' : (emb.base_url || 'default');
      document.getElementById('kpi-llm').textContent = llm.model || 'unconfigured';

      const sg = document.getElementById('services-grid');
      sg.textContent = '';
      Object.entries(data.components || {}).forEach(([k, comp]) => {
        const card = document.createElement('div');
        card.className = 'card';
        const compOk = comp.status === 'ok' || comp.status === 'online';
        card.innerHTML = `<div class="row"><strong>${esc(comp.label || k)}</strong><span class="badge ${compOk ? 'badge-ok' : 'badge-bad'}">${esc(comp.status)}</span></div><div class="mono" style="margin-top:6px;">${esc(comp.uri || comp.base_url || comp.path || '')}</div>`;
        sg.appendChild(card);
      });

      const bar = document.getElementById('treemap-bar');
      const chips = document.getElementById('breakdown-chips');
      bar.textContent = ''; chips.textContent = '';
      const types = data.vault.by_type || {};
      const states = data.vault.by_state || {};
      Object.entries(types).forEach(([t, c]) => {
        const seg = document.createElement('div');
        seg.className = 'bar-seg'; seg.style.flex = String(c); seg.style.background = colorOf(t);
        seg.style.opacity = (!activeFilter || activeFilter === t) ? '1' : '0.25';
        seg.onclick = () => { activeFilter = activeFilter === t ? null : t; renderOverview(currentData); };
        bar.appendChild(seg);
        const ch = document.createElement('button');
        ch.className = 'chip' + (activeFilter === t ? ' active' : '');
        ch.textContent = `${t}: ${c}`;
        ch.onclick = () => { activeFilter = activeFilter === t ? null : t; renderOverview(currentData); };
        chips.appendChild(ch);
      });
      Object.entries(states).forEach(([s, c]) => {
        const ch = document.createElement('button');
        ch.className = 'chip' + (activeFilter === s ? ' active' : '');
        ch.textContent = `state:${s} (${c})`;
        ch.onclick = () => { activeFilter = activeFilter === s ? null : s; renderOverview(currentData); };
        chips.appendChild(ch);
      });

      const list = document.getElementById('notes-list');
      list.textContent = '';
      let notes = data.recent_notes || [];
      if (activeFilter) notes = notes.filter(n => n.type === activeFilter || n.state === activeFilter);
      if (!notes.length) {
        const empty = document.createElement('div');
        empty.className = 'card notice'; empty.textContent = 'No memories match the current filter.';
        list.appendChild(empty); return;
      }
      notes.forEach(n => {
        const el = document.createElement('div');
        el.className = 'list-item'; el.style.cursor = 'pointer';
        el.onclick = () => openNoteModal(n.id);
        const tags = (n.labels || []).map(l => `<span class="badge">#${esc(l)}</span>`).join(' ');
        el.innerHTML = `<div class="row"><strong>${esc(n.title)}</strong><div><span class="badge">${esc(n.type)}</span> <span class="badge badge-warn">${esc(n.state)}</span> <span class="badge">${esc(n.confidence)}</span></div></div><div class="sub" style="margin-top:6px;">${esc((n.preview || '').replace(/<!--.*?-->/g,''))}</div><div style="margin-top:8px;">${tags}</div>`;
        list.appendChild(el);
      });
    }

    async function signOut() {
      await fetch('/api/auth/logout', { method: 'POST' });
      window.location.href = '/login';
    }

    async function refreshOverview() {
      const url = showAdmin ? '/api/dashboard?admin=1' : '/api/dashboard';
      const res = await fetch(url);
      if (res.status === 401) { window.location.href = '/login'; return; }
      if (res.ok) renderOverview(await res.json());
    }

    async function openNoteModal(id) {
      const res = await fetch('/api/notes/' + encodeURIComponent(id));
      if (!res.ok) return;
      const n = await res.json();
      document.getElementById('modal-title').textContent = n.title;
      document.getElementById('modal-meta').textContent =
        `type=${n.type} | space_id=${n.space_id} | state=${n.state} | conf=${n.confidence} | evidence=${n.evidence_status} | claims=${n.claim_count}`;
      document.getElementById('modal-tags').innerHTML = (n.labels || []).map(l => `<span class="badge">#${esc(l)}</span>`).join(' ');
      document.getElementById('modal-body').textContent = n.content || '(empty)';
      const acts = document.getElementById('modal-actions');
      acts.textContent = '';
      [['Promote', () => noteAction(n.id, 'promote', 'POST', null, true)],
       ['Archive', () => noteAction(n.id, 'archive', 'POST', null, true)],
       ['Delete', () => { if (confirm('Delete note permanently?')) noteAction(n.id, '', 'DELETE', null, true); }]
      ].forEach(([lbl, fn]) => {
        const b = document.createElement('button');
        b.className = 'btn btn-sm' + (lbl === 'Delete' ? ' btn-danger' : '');
        b.textContent = lbl; b.onclick = fn; acts.appendChild(b);
      });
      document.getElementById('note-modal').classList.remove('panel-hidden');
    }
    function closeNoteModal() { document.getElementById('note-modal').classList.add('panel-hidden'); }

    async function loadTriage() {
      const filters = document.getElementById('triage-filters');
      filters.textContent = '';
      ['all','quarantined','penalized','superseded','obsolete_task'].forEach(s => {
        const b = document.createElement('button');
        b.className = 'chip' + (triageState === s ? ' active' : '');
        b.textContent = s;
        b.onclick = () => { triageState = s; loadTriage(); };
        filters.appendChild(b);
      });
      const q = (document.getElementById('triage-q').value || '').trim();
      let url = '/api/triage?limit=60&state=' + encodeURIComponent(triageState);
      if (q) url += '&q=' + encodeURIComponent(q);
      const res = await fetch(url);
      if (res.status === 401) { window.location.href = '/login'; return; }
      if (!res.ok) return;
      const payload = await res.json();
      const c = payload.counts || {};
      document.getElementById('triage-summary').textContent =
        `quarantined: ${c.quarantined||0} | penalized: ${c.penalized||0} | superseded: ${c.superseded||0} | obsolete_tasks: ${c.obsolete_task||0} (showing ${(payload.items||[]).length} of ${payload.total_count||0})`;
      const list = document.getElementById('triage-list');
      list.textContent = '';
      (payload.items || []).forEach(item => {
        const el = document.createElement('div');
        el.className = 'list-item';
        const tags = (item.labels || []).slice(0, 6).map(l => `<span class="badge">#${esc(l)}</span>`).join(' ');
        const dt = item.updated_at ? new Date(item.updated_at).toLocaleDateString() : '';
        const head = document.createElement('div');
        head.className = 'row';
        head.innerHTML = `<div style="flex:1;min-width:260px;"><strong>${esc(item.title)}</strong> <span class="badge">${esc(item.type)}</span> <span class="badge badge-warn">${esc(item.state)}</span> <span class="badge">${esc(item.evidence_status)}</span><div class="sub" style="margin-top:6px;">${esc(item.preview || '')}</div><div class="mono" style="margin-top:6px;">reason: ${esc(item.reason)} | conf: ${esc(item.confidence)} | ${esc(dt)}</div><div style="margin-top:6px;display:flex;gap:4px;flex-wrap:wrap;">${tags}</div></div>`;
        const btns = document.createElement('div');
        btns.style.display = 'flex'; btns.style.gap = '6px'; btns.style.flexWrap = 'wrap';
        [['Inspect', () => openNoteModal(item.id)],
         ['Promote', () => noteAction(item.id, 'promote', 'POST')],
         ['Archive', () => noteAction(item.id, 'archive', 'POST')],
         ['Tags', () => promptTags(item.id, item.manual_labels || [])],
         ['Delete', () => { if (confirm('Delete note permanently?')) noteAction(item.id, '', 'DELETE'); }]
        ].forEach(([lbl, fn]) => {
          const bt = document.createElement('button');
          bt.className = 'btn btn-sm' + (lbl === 'Delete' ? ' btn-danger' : (lbl === 'Inspect' ? ' btn-primary' : ''));
          bt.textContent = lbl; bt.onclick = fn; btns.appendChild(bt);
        });
        head.appendChild(btns);
        el.appendChild(head);
        list.appendChild(el);
      });
    }

    async function runAutoCurate() {
      const pre = await fetch('/api/admin/curate', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({apply: false})
      });
      if (!pre.ok) return;
      const plan = await pre.json();
      const c = plan.counts || {};
      const msg = `Auto-Curator preview:\n- Promote to active: ${c.promoted}\n- Retitle generic: ${c.retitled}\n- Archive low-signal: ${c.archived_low_signal}\n- Archive duplicates: ${c.archived_duplicate}\n- Keep quarantined (security): ${c.kept_quarantined_security}\n\nApply now?`;
      if (!confirm(msg)) return;
      const res = await fetch('/api/admin/curate', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({apply: true})
      });
      if (res.ok) { loadTriage(); refreshOverview(); }
    }

    async function runPruneOrphans() {
      const pre = await fetch('/api/admin/reconcile-orphans', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({dry_run: true})
      });
      if (!pre.ok) return;
      const plan = await pre.json();
      if (!plan.orphan_count) { alert('No orphan Neo4j nodes found.'); return; }
      if (!confirm(`Delete ${plan.orphan_count} orphan Neo4j node(s) not present in Vault?`)) return;
      const res = await fetch('/api/admin/reconcile-orphans', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({dry_run: false})
      });
      if (res.ok) { alert(`Deleted ${plan.orphan_count} orphan node(s).`); refreshOverview(); }
    }

    async function noteAction(id, action, method, body, closeModal) {
      const path = action ? `/api/notes/${encodeURIComponent(id)}/${action}` : `/api/notes/${encodeURIComponent(id)}`;
      const res = await fetch(path, {
        method,
        headers: body ? {'Content-Type':'application/json'} : {},
        body: body ? JSON.stringify(body) : undefined
      });
      if (res.ok) {
        if (closeModal) closeNoteModal();
        loadTriage(); refreshOverview();
      }
    }
    function promptTags(id, current) {
      const raw = prompt('Comma-separated tags:', current.join(', '));
      if (raw !== null) noteAction(id, 'tags', 'PATCH', {tags: raw.split(',').map(s => s.trim()).filter(Boolean)});
    }

    async function runDebugSearch() {
      const query = document.getElementById('dbg-query').value.trim();
      if (!query) return;
      const space = document.getElementById('dbg-space').value.trim() || null;
      const mode = document.getElementById('dbg-mode').value;
      const res = await fetch('/api/debug/search', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({query, space_id: space, answer_mode: mode})
      });
      if (!res.ok) return;
      const data = await res.json();
      const t = data.timings_ms || {};
      document.getElementById('dbg-timings').innerHTML =
        `<span class="badge badge-ok">total ${esc(t.total_ms ?? 0)} ms</span> ` +
        `<span class="badge">embed ${esc(t.embed_ms ?? 0)} ms</span> ` +
        `<span class="badge">neo4j_ft ${esc(t.neo4j_fulltext_ms ?? 0)} ms</span> ` +
        `<span class="badge">neo4j_vec ${esc(t.neo4j_vector_ms ?? 0)} ms</span> ` +
        `<span class="badge">vault ${esc(t.vault_hydrate_ms ?? 0)} ms</span>`;
      document.getElementById('dbg-meta').textContent =
        `status=${data.status} | embedding_model=${data.embedding_model} | degraded=${data.embedding_degraded} | candidates=${(data.candidates||[]).length}`;
      const tbody = document.getElementById('dbg-rows');
      tbody.textContent = '';
      (data.candidates || []).forEach(r => {
        const tr = document.createElement('tr');
        tr.style.cursor = 'pointer';
        tr.onclick = () => openNoteModal(r.note_id);
        tr.innerHTML = `<td><strong>${esc(r.title)}</strong></td><td>${esc(r.type)}</td><td>${esc(r.space_id)}</td><td>${esc(r.state)}</td><td>${esc(r.semantic_score)}</td><td>${esc(r.lexical_score)}</td><td>${esc(r.graph_hops)}</td><td>${esc(r.final_score)}</td><td><span class="badge ${r.included ? 'badge-ok' : 'badge-bad'}">${esc(r.bucket)}</span></td><td class="mono">${esc((r.reasons||[]).join(', '))}</td>`;
        tbody.appendChild(tr);
      });
    }

    function zoomGraph(factor) {
      view.scale = Math.max(0.4, Math.min(2.8, view.scale * factor));
      drawGraphFrame();
    }
    function resetGraphView() { view = { x: 0, y: 0, scale: 1 }; drawGraphFrame(); }

    async function loadGraph() {
      const topicSel = document.getElementById('graph-topic');
      const focusSel = document.getElementById('graph-focus');
      const topic = topicSel.value;
      const focus = focusSel.value;
      const params = new URLSearchParams();
      if (focus) params.set('focus_id', focus);
      else if (topic) params.set('topic_label', topic);
      const url = '/api/graph' + (params.toString() ? '?' + params.toString() : '');
      const res = await fetch(url);
      if (res.status === 401) { window.location.href = '/login'; return; }
      if (!res.ok) return;
      const data = await res.json();
      document.getElementById('graph-source').textContent =
        `${data.source || 'vault'} | ${data.nodes.length} nodes | ${data.edges.length} edges`;
      const prevTopic = data.active_label || topic;
      topicSel.textContent = '';
      (data.available_topics || []).forEach(tp => {
        const o = document.createElement('option');
        o.value = tp.label; o.textContent = `${tp.label} (${tp.count})`;
        topicSel.appendChild(o);
      });
      if (prevTopic) topicSel.value = prevTopic;
      const prevFocus = focus;
      focusSel.textContent = '';
      const def = document.createElement('option');
      def.value = ''; def.textContent = 'Focus by topic hub';
      focusSel.appendChild(def);
      (data.available_focuses || []).forEach(f => {
        const o = document.createElement('option');
        o.value = f.id; o.textContent = `${f.title} (${f.type})`;
        focusSel.appendChild(o);
      });
      focusSel.value = prevFocus;
      initRealGraph(data.nodes || [], data.edges || []);
    }

    function screenToWorld(canvas, ev) {
      const b = canvas.getBoundingClientRect();
      return {
        x: (ev.clientX - b.left - view.x) / view.scale,
        y: (ev.clientY - b.top - view.y) / view.scale
      };
    }

    function drawGraphFrame() {
      const canvas = document.getElementById('graph-canvas');
      if (!canvas) return;
      const ctx = canvas.getContext('2d');
      const w = canvas._logicalW || 800, h = canvas._logicalH || 480;
      const byId = Object.fromEntries(graphNodes.map(n => [n.id, n]));
      ctx.clearRect(0, 0, w, h);
      ctx.save();
      ctx.translate(view.x, view.y);
      ctx.scale(view.scale, view.scale);

      graphEdges.forEach(e => {
        const a = byId[e.source], b = byId[e.target];
        if (!a || !b) return;
        const hi = selectedNode && (selectedNode.id === a.id || selectedNode.id === b.id);
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
        ctx.strokeStyle = hi ? '#f8fafc' : (EDGE_COLORS[e.relation] || 'rgba(148,163,184,0.3)');
        ctx.lineWidth = hi ? 2.2 : Math.min(2.2, 0.8 + (e.weight || 1) * 0.25);
        ctx.stroke();
      });

      const topIds = new Set([...graphNodes].sort((a,b)=>(b.degree||0)-(a.degree||0)).slice(0, 8).map(n=>n.id));
      graphNodes.forEach(n => {
        const isSel = selectedNode && selectedNode.id === n.id;
        const isHov = hoveredNode && hoveredNode.id === n.id;
        ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
        ctx.fillStyle = colorOf(n.type); ctx.fill();
        ctx.strokeStyle = (isSel || isHov) ? '#ffffff' : 'rgba(255,255,255,0.28)';
        ctx.lineWidth = (isSel || isHov) ? 2.5 : 1; ctx.stroke();

        if (isSel || isHov || topIds.has(n.id) || view.scale >= 1.45) {
          const text = n.title.length > 28 ? n.title.slice(0, 27) + '…' : n.title;
          ctx.font = (isSel || isHov) ? 'bold 11px sans-serif' : '10px sans-serif';
          const tw = ctx.measureText(text).width + 10;
          const lx = n.x - tw / 2, ly = n.y - n.r - 20;
          ctx.fillStyle = 'rgba(9,9,11,0.86)';
          ctx.fillRect(lx, ly, tw, 16);
          ctx.strokeStyle = 'rgba(255,255,255,0.16)'; ctx.lineWidth = 0.8;
          ctx.strokeRect(lx, ly, tw, 16);
          ctx.fillStyle = '#f4f4f5'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
          ctx.fillText(text, n.x, ly + 8);
        }
      });
      ctx.restore();
    }

    function initRealGraph(nodes, edges) {
      const canvas = document.getElementById('graph-canvas');
      const rect = canvas.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      const w = Math.max(rect.width, 360), h = 480;
      canvas._logicalW = w; canvas._logicalH = h;
      canvas.width = w * dpr; canvas.height = h * dpr;
      canvas.getContext('2d').setTransform(dpr, 0, 0, dpr, 0, 0);
      view = { x: 0, y: 0, scale: 1 };
      selectedNode = null; hoveredNode = null;

      graphNodes = nodes.map((n, i) => {
        const ang = (Math.PI * 2 * i) / (nodes.length || 1);
        const rad = Math.min(w, h) * (0.28 + (i % 3) * 0.08);
        return {...n, x: w/2 + Math.cos(ang)*rad, y: h/2 + Math.sin(ang)*rad, vx: 0, vy: 0,
          r: Math.max(10, Math.min(22, 10 + Math.sqrt(n.degree || 0) * 2.2))};
      });
      const byId = Object.fromEntries(graphNodes.map(n => [n.id, n]));
      graphEdges = edges.filter(e => byId[e.source] && byId[e.target]);

      canvas.onwheel = (ev) => {
        ev.preventDefault();
        zoomGraph(ev.deltaY < 0 ? 1.12 : 0.89);
      };
      canvas.onmousedown = (ev) => {
        const pt = screenToWorld(canvas, ev);
        const hit = graphNodes.find(n => Math.hypot(n.x - pt.x, n.y - pt.y) <= n.r + 5);
        if (hit) { draggedNode = hit; selectedNode = hit; showGraphInspector(hit); drawGraphFrame(); }
        else { isPanning = true; panStart = { x: ev.clientX - view.x, y: ev.clientY - view.y }; }
      };
      canvas.onmousemove = (ev) => {
        if (draggedNode) {
          const pt = screenToWorld(canvas, ev);
          draggedNode.x = pt.x; draggedNode.y = pt.y; drawGraphFrame(); return;
        }
        if (isPanning) {
          view.x = ev.clientX - panStart.x; view.y = ev.clientY - panStart.y; drawGraphFrame(); return;
        }
        const pt = screenToWorld(canvas, ev);
        const hit = graphNodes.find(n => Math.hypot(n.x - pt.x, n.y - pt.y) <= n.r + 5) || null;
        if (hit !== hoveredNode) {
          hoveredNode = hit;
          canvas.style.cursor = hit ? 'pointer' : 'grab';
          drawGraphFrame();
        }
      };
      window.onmouseup = () => { draggedNode = null; isPanning = false; };

      if (graphAnimId) cancelAnimationFrame(graphAnimId);
      let step = 0;
      function tick() {
        step += 1;
        let energy = 0;
        for (let i = 0; i < graphNodes.length; i++) {
          const a = graphNodes[i];
          a.vx += (w/2 - a.x) * 0.004; a.vy += (h/2 - a.y) * 0.004;
          for (let j = i + 1; j < graphNodes.length; j++) {
            const b = graphNodes[j];
            const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
            const rep = 2200 / (d * d);
            a.vx -= (dx / d) * rep; a.vy -= (dy / d) * rep;
            b.vx += (dx / d) * rep; b.vy += (dy / d) * rep;
          }
        }
        graphEdges.forEach(e => {
          const a = byId[e.source], b = byId[e.target];
          const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
          const f = (d - 125) * 0.014;
          a.vx += (dx / d) * f; a.vy += (dy / d) * f;
          b.vx -= (dx / d) * f; b.vy -= (dy / d) * f;
        });
        graphNodes.forEach(n => {
          if (n === draggedNode) return;
          n.vx *= 0.78; n.vy *= 0.78;
          n.x += n.vx; n.y += n.vy;
          energy += Math.abs(n.vx) + Math.abs(n.vy);
        });
        drawGraphFrame();
        if (activeTab === 'graph' && step < 180 && energy > 0.35) {
          graphAnimId = requestAnimationFrame(tick);
        } else {
          graphAnimId = null;
        }
      }
      graphAnimId = requestAnimationFrame(tick);
    }

    async function showGraphInspector(node) {
      const box = document.getElementById('graph-inspector');
      box.textContent = `Loading ${node.title}...`;
      const res = await fetch('/api/notes/' + encodeURIComponent(node.id));
      if (!res.ok) {
        box.textContent = `${node.title} | type=${node.type} | state=${node.state}`; return;
      }
      const n = await res.json();
      const bodyPreview = (n.content || '').replace(/\s+/g, ' ').slice(0, 320);
      const tags = (n.labels || []).slice(0, 8).map(l => `<span class="badge">#${esc(l)}</span>`).join(' ');
      box.innerHTML = `<div class="row"><div><strong>${esc(n.title)}</strong> <span class="badge">${esc(n.type)}</span> <span class="badge badge-warn">${esc(n.state)}</span> <span class="badge">${esc(n.confidence)}</span></div><button class="btn btn-sm btn-primary" onclick="openNoteModal('${esc(n.id)}')">Open Full Note</button></div><div class="sub" style="margin-top:8px;">${esc(bodyPreview)}</div><div style="margin-top:8px;display:flex;gap:4px;flex-wrap:wrap;">${tags}</div>`;
    }

    renderOverview(currentData);
    setInterval(() => { if (activeTab === 'overview') refreshOverview(); }, 15000);
"""
