const $ = (s) => document.querySelector(s);
const STAGES = ['discover', 'ideate', 'generate', 'done'];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

async function api(path, opts = {}) {
  const r = await fetch(path, {headers: {'Content-Type': 'application/json'}, ...opts});
  if (r.status === 401) { location.href = '/login'; throw new Error('auth'); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { alert(data.detail || 'Request failed'); throw new Error(data.detail); }
  return data;
}

function pill(el, text, cls) { el.textContent = text; el.className = 'pill ' + (cls || ''); }

async function loadStatus() {
  const s = await api('/api/status');
  $('#mockBanner').hidden = !s.mock;
  pill($('#runningPill'), s.running ? 'running' : 'idle', s.running ? 'blue' : '');
  $('#runBtn').disabled = s.running;
  $('#nextRun').textContent = s.next_run ? 'Next run: ' + new Date(s.next_run).toLocaleString() : 'Schedule off';
  $('#tz').textContent = s.timezone;
  pill($('#ytStatus'), s.youtube.connected ? 'connected' : 'not connected', s.youtube.connected ? 'ok' : 'warn');
  $('#ytChannel').textContent = s.youtube.channel?.title ? 'Channel: ' + s.youtube.channel.title : '';
  $('#ytChannel').hidden = !s.youtube.channel?.title;
  $('#ytConnect').hidden = s.youtube.connected; $('#ytDisconnect').hidden = !s.youtube.connected || s.mock;
  pill($('#claudeStatus'), s.claude.configured ? s.claude.model : 'missing key', s.claude.configured ? 'ok' : 'err');
  const hf = s.higgsfield;
  if (s.settings.force_claude_fallback) pill($('#hfStatus'), 'off (Claude-only)', '');
  else if (hf.out_of_credits_until) pill($('#hfStatus'), 'out of credits → Claude fallback', 'warn');
  else pill($('#hfStatus'), hf.configured ? 'ready' : 'missing key → Claude fallback', hf.configured ? 'ok' : 'warn');
  $('#hfResetRow').hidden = !hf.out_of_credits_until;
  const veo = s.google_flow;
  if (s.settings.force_claude_fallback) pill($('#veoStatus'), 'off (Claude-only)', '');
  else if (veo.out_of_credits_until) pill($('#veoStatus'), 'out of quota → fallback', 'warn');
  else pill($('#veoStatus'), veo.configured ? veo.model : 'no GEMINI_API_KEY', veo.configured ? 'ok' : '');
  $('#veoResetRow').hidden = !veo.out_of_credits_until;
  const f = $('#settings');
  if (!f.dataset.loaded) {
    for (const [k, v] of Object.entries(s.settings)) {
      const el = f.elements[k]; if (!el) continue;
      if (el.type === 'checkbox') el.checked = v; else el.value = v;
    }
    f.dataset.loaded = '1';
    syncFormat();
  }
}

const CLIP_SECS = {higgsfield: 5, google_flow: 8};
function syncFormat() {
  const f = $('#settings'), long = f.elements.video_format.value === 'long';
  document.querySelectorAll('.fmt-long').forEach(e => e.hidden = !long);
  document.querySelectorAll('.fmt-short').forEach(e => e.hidden = long);
  const secs = CLIP_SECS[f.elements.video_engine.value] || 5;
  const clips = Math.max(4, Math.min(+f.elements.long_max_clips.value || 30,
                                     Math.round((+f.elements.long_minutes.value || 3) * 60 / secs)));
  $('#longCost').textContent = `≈ ${clips} clips × ${secs} s = ${Math.floor(clips * secs / 60)}:${String(clips * secs % 60).padStart(2, '0')} of paid AI video per long video`;
}

const statusCls = {uploaded:'ok', completed:'ok', awaiting_review:'warn', failed:'err', rejected:'err',
  running:'blue', generating:'blue', assembling:'blue', uploading:'blue', queued:''};

function videoCard(v) {
  const media = v.has_file
    ? `<video src="/media/${v.id}.mp4" controls preload="metadata" playsinline></video>`
    : `<div class="thumb">${v.status === 'failed' ? 'failed' : 'rendering…'}</div>`;
  const long = v.format === 'long';
  const ytUrl = long ? `https://www.youtube.com/watch?v=${esc(v.youtube_id)}` : `https://youtube.com/shorts/${esc(v.youtube_id)}`;
  const yt = v.youtube_id && !v.youtube_id.startsWith('mock_')
    ? `<a href="${ytUrl}" target="_blank" rel="noopener">View on YouTube ↗</a>`
    : (v.youtube_id ? `<span class="muted small">mock upload ${esc(v.youtube_id)}</span>` : '');
  const actions = v.status === 'awaiting_review' || (v.status === 'failed' && v.has_file)
    ? `<button class="ok" onclick="approve(${v.id})">Approve & upload</button>
       <button onclick="editVideo(${v.id})">Edit details</button>
       <button onclick="reject(${v.id})">Reject</button>` : `<button onclick="editVideo(${v.id})">Details</button>`;
  return `<div class="video ${long ? 'long' : ''}">${media}<div>
    <h3>${esc(v.title)}</h3>
    <span class="pill ${statusCls[v.status] || ''}">${esc(v.status.replace('_', ' '))}</span>
    <span class="pill">${long ? '🎞 Long-form' : '📱 Short'}</span>
    <span class="pill">${engineLabel(v.engine)}</span>
    <div class="bar"><i style="width:${Math.round((v.progress || 0) * 100)}%"></i></div>
    ${v.error ? `<p class="err small">${esc(v.error)}</p>` : ''}
    <div class="actions">${actions} ${yt}</div></div></div>`;
}

function engineLabel(e) {
  if (!e) return '…';
  if (e === 'claude') return '🎨 Claude cartoon';
  return '🎬 ' + e.split('+').map(x => ({higgsfield: 'Higgsfield', google_flow: 'Google Flow'}[x] || x)).join(' + ');
}

function runCard(r) {
  const live = r.status === 'running', failed = r.status === 'failed';
  const idx = live || failed ? STAGES.indexOf(r.stage) : STAGES.length;
  const bars = STAGES.map((s, i) => `<div class="stage ${i < idx ? 'done' : i === idx ? (failed ? 'fail' : 'active') : ''}"></div>`).join('');
  return `<div class="card" style="background:#12151b">
    <div class="row"><b>Run #${r.id}</b>
      <span class="muted small">${new Date(r.created_at * 1000).toLocaleString()} · ${esc(r.trigger)}</span>
      <span class="pill ${statusCls[r.status] || ''}">${esc(r.status.replace('_', ' '))}</span></div>
    <div class="stages">${bars}</div>
    <div class="stagenames">${STAGES.map(s => `<span>${s}</span>`).join('')}</div>
    ${r.error ? `<p class="err small">${esc(r.error)}</p>` : ''}
    <div class="actions"><button onclick="showTrends(${r.id})">Trends found</button></div>
    ${r.videos.map(videoCard).join('')}</div>`;
}

let lastRunsJson = '';
async function loadRuns() {
  const runs = await api('/api/runs');
  const j = JSON.stringify(runs);
  if (j === lastRunsJson) return;  // avoid resetting video players needlessly
  lastRunsJson = j;
  $('#runs').innerHTML = runs.length ? runs.map(runCard).join('') : '<p class="muted">No runs yet. Hit “Run now”.</p>';
}

async function approve(id) { await api(`/api/videos/${id}/approve`, {method: 'POST'}); refresh(); }
async function reject(id) { if (confirm('Reject this video?')) { await api(`/api/videos/${id}/reject`, {method: 'POST'}); refresh(); } }

async function editVideo(id) {
  const v = await api(`/api/videos/${id}`);
  const d = $('#dlg');
  d.innerHTML = `<h2 style="margin-top:0">Video #${v.id}</h2>
    <label>Title</label><input id="eTitle" maxlength="100" value="${esc(v.title)}">
    <label>Description</label><textarea id="eDesc" rows="5">${esc(v.description)}</textarea>
    <label>Tags (comma separated)</label><input id="eTags" value="${esc(v.tags.join(', '))}">
    <label>Why Claude picked it</label><p class="small muted">${esc(v.concept.why || '')}</p>
    ${(v.concept.chapters || []).length ? `<label>Chapters</label><ol class="small muted">${v.concept.chapters.map(c => `<li>${esc(c.title)}</li>`).join('')}</ol>` : ''}
    <label>Shot prompts</label><ol class="small muted">${(v.concept.shots || []).map(s => `<li>${v.concept.chapters ? `<b>[${(s.chapter ?? 0) + 1}]</b> ` : ''}${esc(s.prompt)}</li>`).join('')}</ol>
    <div class="actions"><button class="primary" id="eSave">Save</button><button id="eClose">Close</button></div>`;
  d.showModal();
  $('#eClose').onclick = () => d.close();
  $('#eSave').onclick = async () => {
    await api(`/api/videos/${id}`, {method: 'PATCH', body: JSON.stringify({
      title: $('#eTitle').value, description: $('#eDesc').value,
      tags: $('#eTags').value.split(',').map(t => t.trim()).filter(Boolean)})});
    d.close(); lastRunsJson = ''; refresh();
  };
}

async function showTrends(runId) {
  const t = await api(`/api/runs/${runId}/trends`);
  const d = $('#dlg');
  d.innerHTML = `<h2 style="margin-top:0">Trends found in run #${runId}</h2>
    <table><tr><th>Title</th><th>Source</th><th class="num">Views</th><th class="num">Views/hr</th></tr>
    ${t.map(x => `<tr><td><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a></td>
      <td>${esc(x.source)}</td><td class="num">${x.views.toLocaleString()}</td>
      <td class="num">${x.velocity.toLocaleString()}</td></tr>`).join('') || '<tr><td colspan=4 class="muted">none</td></tr>'}</table>
    <div class="actions"><button onclick="this.closest('dialog').close()">Close</button></div>`;
  d.showModal();
}

function addLog(l) {
  const el = document.createElement('div');
  el.className = l.level;
  el.innerHTML = `<span class="t">${new Date(l.ts * 1000).toLocaleTimeString()}</span> ` +
    `${l.run_id ? `<b>#${l.run_id}</b> ` : ''}${esc(l.msg)}`;
  const box = $('#log');
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 20;
  box.appendChild(el);
  if (atBottom) box.scrollTop = box.scrollHeight;
}

function refresh() { loadStatus(); loadRuns(); }

$('#runBtn').onclick = async () => { await api('/api/runs', {method: 'POST'}); refresh(); };
$('#logoutBtn').onclick = async () => { await api('/api/logout', {method: 'POST'}); location.href = '/login'; };
$('#ytDisconnect').onclick = async () => { if (confirm('Disconnect YouTube?')) { await api('/api/youtube/disconnect', {method: 'POST'}); refresh(); } };
$('#hfReset').onclick = async () => { await api('/api/higgsfield/reset-credits', {method: 'POST'}); refresh(); };
$('#veoReset').onclick = async () => { await api('/api/google-flow/reset-credits', {method: 'POST'}); refresh(); };
$('#settings').addEventListener('input', syncFormat);
$('#settings').onsubmit = async (ev) => {
  ev.preventDefault();
  const f = ev.target, body = {};
  for (const el of f.elements) if (el.name) body[el.name] = el.type === 'checkbox' ? el.checked : (el.type === 'number' ? +el.value : el.value);
  await api('/api/settings', {method: 'PUT', body: JSON.stringify(body)});
  $('#savedMsg').textContent = 'Saved ✓'; setTimeout(() => $('#savedMsg').textContent = '', 2000);
  loadStatus();
};

let refreshTimer;
const es = new EventSource('/api/events');
es.onmessage = (e) => { addLog(JSON.parse(e.data)); clearTimeout(refreshTimer); refreshTimer = setTimeout(refresh, 300); };
setInterval(refresh, 5000);
refresh();
