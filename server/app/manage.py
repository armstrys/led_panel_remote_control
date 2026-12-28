"""The edit page: manage devices, playlists, content and assignments.

Reads are public on purpose (same argument as the preview page): a human at the
wall should never need a key to see what is there, even when the board is off.
Writing needs a publish token, asked for above and kept in this tab
(`sessionStorage`) — never in the markup, never in the URL. Every write goes
through the same publish-scoped API as curl.

One self-contained page, no external CSS/JS, for a phone on the LAN.
"""

from __future__ import annotations

_CSS = """
:root { color-scheme: dark; }
body { background:#0b0b0d; color:#e8e8ea; font:14px/1.45 -apple-system,BlinkMacSystemFont,
       "Segoe UI",Helvetica,Arial,sans-serif; margin:0 auto; max-width:56rem; padding:1rem; }
h1 { font-size:1.05rem; font-weight:600; color:#cfd0d4; }
h1 a { color:#cfd0d4; text-decoration:none; }
h2 { font-size:.95rem; font-weight:600; color:#cfd0d4; margin:1.6rem 0 .5rem; }
label { color:#8b8c94; }
input, select, button, textarea { font:inherit; color:#e8e8ea; background:#15161a;
  border:1px solid #2a2b32; border-radius:5px; padding:.3rem .45rem; }
button { background:#23252c; cursor:pointer; }
button:hover { background:#2e3139; }
button.danger { color:#ff9a9a; }
.row { display:flex; flex-wrap:wrap; gap:.4rem; align-items:center; }
.token { display:flex; gap:.5rem; align-items:center; margin:.6rem 0 1rem; }
.token input { flex:1; min-width:12rem; }
table { width:100%; border-collapse:collapse; margin:.3rem 0 0; }
th, td { text-align:left; padding:.4rem .35rem; border-bottom:1px solid #1c1d22;
         vertical-align:middle; }
th { color:#8b8c94; font-weight:500; font-size:.85em; }
td.num { font-variant-numeric:tabular-nums; }
.state { font-size:.85em; color:#9bd69b; }
.state.off { color:#8b8c94; }
.dim { color:#8b8c94; }
.err { color:#ff9a9a; }
.thumb img { width:6rem; image-rendering:pixelated; background:#000; border-radius:3px;
             box-shadow:0 0 0 1px #23242a; display:block; }
.items td { padding:.25rem .35rem; }
@media (max-width:40rem) { th.c, td.c { display:none; } }
"""


def manage_shell() -> str:
    return (
        """<!doctype html>
<html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Manage LED walls</title>
<style>"""
        + _CSS
        + """</style>
<h1><a href="/">LED walls</a> / manage</h1>

<div class=token>
  <input id=tok type=password placeholder="publish token" autocomplete=off>
  <button id=use>Use</button>
  <span id=tokstate class=dim>read-only &middot; paste a token to edit</span>
  </div>
  <p class=dim style="margin:-.6rem 0 1rem; font-size:.9em">
  Looking needs no token. A token is kept in this tab only (sessionStorage) and
  is only needed to change something.
  </p>
<p id=err class=err hidden></p>

<div id=body>

<h2>Devices</h2>
<table id=devices><thead><tr>
  <th>device</th><th>geometry</th><th class=c>state</th><th>playlist</th>
  <th>bright</th><th>fade ms</th><th>actions</th>
</tr></thead><tbody><tr><td colspan=7 class=dim>loading&hellip;</td></tr></tbody></table>
<p class=dim style="margin:.4rem 0 0">
  A device assignment overrides the <b>default</b> row. A human pick is written
  as a manual claim (priority 1000, no expiry) so the switchboard keeps it;
  <b>Resume automatic</b> drops that claim. Deleting a device drops its own
  assignment with it; a board that polls again re-registers itself.
</p>
<div class=row style="margin:.8rem 0 0; padding:.5rem 0; border-bottom:1px solid #1c1d22">
  <b class=dim>default</b>
  <select id=defplay></select>
  <label>bright <input id=defbright type=number step=.05 min=0 max=1 style="width:5rem"></label>
  <label>fade <input id=deffade type=number step=100 min=0 style="width:6rem"></label>
  <button id=defsave>Save default</button>
  <button id=defclear class=danger>Clear</button>
</div>

<h2>Who wants the wall</h2>
<table id=claims><thead><tr>
  <th>claim</th><th>playlist</th><th>priority</th><th>time left</th><th>note</th>
</tr></thead><tbody><tr><td colspan=5 class=dim>loading&hellip;</td></tr></tbody></table>
<p class=dim style="margin:.4rem 0 0">Live claims, read-only. Highest priority wins; manual beats every service.</p>

<h2>Upload content</h2>
<div class=row>
  <input id=upfile type=file accept=".png,.gif,.zip,image/png,image/gif,application/zip">
  <label>name <input id=upname placeholder="optional" size=14></label>
  <button id=upbtn>Upload</button>
</div>
<p class=dim style="margin:.4rem">
  PNG or GIF still/animation, or a zip of <code>frame_00.png, frame_01.png …</code>
  (zero-padded, consecutive — the board plays them in name order).
</p>

<h2>Content</h2>
<table id=content><thead><tr>
  <th>preview</th><th>name</th><th>frames</th><th class=c>id</th><th></th>
</tr></thead><tbody></tbody></table>

<h2>Playlists</h2>
<div id=playlists></div>
<div class=row style="margin-top:.6rem">
  <input id=newpl placeholder="new playlist name" size=16>
  <button id=newplbtn>Create</button>
</div>

<h2>Assignments</h2>
<table id=assigned><thead><tr>
  <th>target</th><th>playlist</th><th>bright</th><th>fade ms</th><th>poll ms</th><th></th>
</tr></thead><tbody></tbody></table>

</div>
<script>
const KEY = 'led-panel-token';
let token = sessionStorage.getItem(KEY) || '';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

function fail(e) { const el = $('#err'); el.hidden = false; el.textContent = String(e.message || e); }
function ok() { $('#err').hidden = true; }
function tokenOk() {
  if (token) return true;
  fail('paste a publish token above to make changes');
  $('#tok').focus();
  return false;
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (token) headers.Authorization = 'Bearer ' + token;
  const r = await fetch(path, { ...opts, headers });
  if (!r.ok) {
    const t = await r.text();
    let msg = t;
    try { msg = JSON.parse(t).detail || t; } catch {}
    throw new Error(r.status + ' ' + msg);
  }
  return r.headers.get('content-type')?.includes('json') ? r.json() : r;
}

function age(iso) {
  if (!iso) return 'never';
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  if (s < 90) return Math.floor(s) + ' s ago';
  const m = Math.floor(s / 60);
  if (m < 90) return m + ' min ago';
  const h = Math.floor(m / 60);
  if (h < 48) return h + ' h ago';
  return Math.floor(h / 24) + ' days ago';
}

function hhmm(iso) {
  if (!iso) return 'just now';
  const d = new Date(iso);
  return isNaN(d) ? 'just now' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

function fmtPoll(ms) {
  if (!ms) return '—';
  const s = ms / 1000;
  if (s % 60 === 0) return (s / 60) + ' min';
  if (Number.isInteger(s)) return s + ' s';
  return ms + ' ms';
}

function framesBudget(d) {
  return Math.max(0, Math.floor(((d.max_clip_bytes || 0) - 8) / (4 + d.width * d.height)));
}

function frameTotal(p) {
  let n = 0;
  for (const it of p.items) {
    const c = content.find(c => c.id === it.content_id);
    if (c) n += c.frame_count;
  }
  return n;
}

function timeLeft(c) {
  if (c.expires_at == null) return 'permanent';
  const s = Math.max(0, Math.round(c.expires_at - Date.now() / 1000));
  if (s < 90) return s + ' s';
  const m = Math.round(s / 60);
  if (m < 90) return m + ' min';
  return Math.round(m / 60) + ' h';
}

function manualClaim() { return claims.find(c => c.name === 'manual'); }

function topClaim() {
  const expiry = c => c.expires_at == null ? Number.MAX_VALUE : c.expires_at;
  return [...claims].sort((a, b) => (b.priority - a.priority)
    || (expiry(b) - expiry(a)) || a.name.localeCompare(b.name))[0] || null;
}

let devices = [], playlists = [], content = [], assignments = [], claims = [], previews = {};

function options(selected) {
  const names = playlists.map(p => p.name);
  // an assignment can outlive its playlist (deleted content, edited rows): show
  // it rather than pretending the wall has nothing, which is how it stays
  // broken without anyone noticing
  const stale = selected && !names.includes(selected)
    ? `<option selected value="${esc(selected)}">${esc(selected)} &mdash; missing</option>`
    : '';
  return ['<option value="">&mdash; none &mdash;</option>', stale]
    .concat(names.map(n => `<option${n === selected ? ' selected' : ''}>${esc(n)}</option>`))
    .join('');
}

function renderDevices() {
  const over = Object.fromEntries(assignments.map(a => [a.target, a]));
  const fallback = over['default'] || {};
  const manual = manualClaim();
  const winner = topClaim();
  $('#devices tbody').innerHTML = devices.map(d => {
    const mine = over['device:' + d.id] || {};
    const pl = mine.playlist ?? fallback.playlist ?? '';
    const br = mine.brightness ?? fallback.brightness ?? '';
    const fd = mine.fade_ms ?? fallback.fade_ms ?? '';
    const offline = !d.online;
    const p = previews[d.id] || {};
    const held = manual && manual.playlist === pl
      ? `held by you since ${hhmm(manual.created_at)}`
      : `auto: ${winner ? winner.name + ' p' + winner.priority : 'none'}`;
    const flags = (p.truncated ? ' <span class=err>TRUNCATED</span>' : '')
      + (p.missing ? ` <span class=err>${p.missing} missing</span>` : '');
    return `<tr data-id="${esc(d.id)}">
      <td><b>${esc(d.id)}</b> <a class=dim href="/preview/${encodeURIComponent(d.id)}">view</a>
        <div class=dim>${esc(held)}</div></td>
      <td class=num>${d.width}x${d.height} &middot; ${framesBudget(d)} frames
        <div class=dim>poll ${esc(fmtPoll(d.poll_interval_ms))}</div></td>
      <td class="c state${offline ? ' off' : ''}">${offline ? 'offline' : 'online'} &middot; ${age(d.last_seen)}</td>
      <td><select name=play>${options(pl)}</select>${flags}</td>
      <td><input name=bright type=number step=.05 min=0 max=1 value="${br}" style="width:4.5rem"></td>
      <td><input name=fade type=number step=100 min=0 value="${fd}" style="width:5rem"></td>
      <td><button name=save>Save</button>${manual ? ' <button name=auto>Resume automatic</button>' : ''} <button name=del class=danger>Delete</button></td>
    </tr>`;
  }).join('') || '<tr><td colspan=7 class=dim>no devices have polled yet</td></tr>';

  const dp = $('#defplay');
  dp.innerHTML = options(fallback.playlist || '');
  $('#defbright').value = fallback.brightness ?? '';
  $('#deffade').value = fallback.fade_ms ?? '';
}

function renderClaims() {
  $('#claims tbody').innerHTML = claims.map(c => `<tr data-name="${esc(c.name)}">
    <td><b>${esc(c.name)}</b></td>
    <td>${esc(c.playlist)}</td>
    <td class=num>${c.priority}</td>
    <td class=num>${esc(timeLeft(c))}</td>
    <td class=dim>${esc(c.note || '')}</td>
  </tr>`).join('') || '<tr><td colspan=5 class=dim>no live claims</td></tr>';
}

function renderContent() {
  $('#content tbody').innerHTML = content.map(c => `<tr data-id="${esc(c.id)}">
    <td class=thumb><img alt="" src="/api/v1/content/${encodeURIComponent(c.id)}/thumb.png"></td>
    <td>${esc(c.name)}</td>
    <td class=num>${c.frame_count}</td>
    <td class="c dim">${esc(c.id)}</td>
    <td><button name=del class=danger>Delete</button></td>
  </tr>`).join('') || '<tr><td colspan=5 class=dim>no content</td></tr>';
}

function renderPlaylists() {
  $('#playlists').innerHTML = playlists.map(p => {
    const total = frameTotal(p);
    const overBudget = devices.filter(d => d.assignment === p.name && total > framesBudget(d));
    const warn = overBudget.length
      ? `<div class=err>${total} frames exceeds ${esc(overBudget.map(d => d.id + ' (' + framesBudget(d) + ')').join(', '))}</div>`
      : '';
    return `<details data-name="${esc(p.name)}" style="margin:.35rem 0">
    <summary><b>${esc(p.name)}</b> <span class=dim>${p.items.length} item${p.items.length === 1 ? '' : 's'} &middot; ${total} frame${total === 1 ? '' : 's'}</span></summary>
    ${warn}
    <table class=items><tbody>${p.items.map((it, i) => {
      const c = content.find(c => c.id === it.content_id);
      const name = c ? esc(c.name) : `<span class=err>missing &mdash; ${esc(it.content_id)}</span>`;
      return `<tr data-i="${i}" data-cid="${esc(it.content_id)}">
      <td>${name}</td>
      <td><input name=ms type=number min=20 step=500 style="width:6rem"
           value="${it.duration_ms ?? ''}" placeholder="whole"></td>
      <td class=dim>ms</td>
      <td><button name=rm class=danger>&times;</button></td>
    </tr>`;
    }).join('')}</tbody></table>
    <div class=row style="margin:.4rem 0">
      <select name=add>${content.map(c => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('')}</select>
      <input name=addms type=number min=20 step=500 placeholder="ms (blank = whole)" style="width:9rem">
      <button name=addbtn>Add</button>
      <button name=savepl>Save</button>
      <button name=delpl class=danger>Delete playlist</button>
    </div>
  </details>`;
  }).join('') || '<p class=dim>no playlists</p>';
}

function renderAssignments() {
  $('#assigned tbody').innerHTML = assignments.map(a => `<tr data-target="${esc(a.target)}">
    <td><b>${esc(a.target)}</b></td>
    <td>${esc(a.playlist ?? '—')}</td>
    <td class=num>${a.brightness ?? ''}</td>
    <td class=num>${a.fade_ms ?? ''}</td>
    <td class=num>${a.poll_interval_ms ?? ''}</td>
    <td><button name=clear class=danger>Clear</button></td>
  </tr>`).join('') || '<tr><td colspan=6 class=dim>no assignments</td></tr>';
}

async function load() {
  [devices, playlists, content, assignments, claims] = await Promise.all([
    api('/api/v1/preview/devices'), api('/api/v1/playlists'), api('/api/v1/content'),
    api('/api/v1/assignments'), api('/api/v1/claims'),
  ]);
  previews = {};
  await Promise.all(devices.map(async d => {
    try { previews[d.id] = await api('/api/v1/device/' + encodeURIComponent(d.id) + '/preview'); }
    catch (e) { /* device gone or preview failed: keep the row without detail */ }
  }));
  renderDevices(); renderClaims(); renderContent(); renderPlaylists(); renderAssignments();
  $('#tokstate').textContent = token ? 'token set' : 'read-only — paste a token to edit';
  $('#tokstate').style.color = token ? '#9bd69b' : '';
}

async function guard(fn) {
  try { ok(); await fn(); await load(); }
  catch (e) { fail(e); }
}

// -- token ---------------------------------------------------------------
$('#use').onclick = () => guard(() => {
  token = $('#tok').value.trim();
  if (token) sessionStorage.setItem(KEY, token);
  else sessionStorage.removeItem(KEY);
  $('#tok').value = '';
});
$('#tok').value = '';

// -- devices -------------------------------------------------------------
$('#devices').onclick = e => {
  const tr = e.target.closest('tr[data-id]');
  if (!tr) return;
  const id = tr.dataset.id;
  if (e.target.name === 'del') {
    if (!tokenOk()) return;
    if (!confirm('Delete device ' + id + ' and its assignment?')) return;
    guard(() => api('/api/v1/devices/' + encodeURIComponent(id), { method: 'DELETE' }));
  } else if (e.target.name === 'auto') {
    if (!tokenOk()) return;
    guard(() => api('/api/v1/claims/manual', { method: 'DELETE' }));
  } else if (e.target.name === 'save') {
    if (!tokenOk()) return;
    const pl = tr.querySelector('[name=play]').value;
    const br = tr.querySelector('[name=bright]').value;
    const fd = tr.querySelector('[name=fade]').value;
    const target = '/api/v1/assign/device:' + encodeURIComponent(id);
    if (!pl) {
      // no playlist chosen means "this device inherits the default row"
      guard(() => api(target, { method: 'DELETE' }));
      return;
    }
    const body = { playlist: pl };
    if (br !== '') body.brightness = Number(br);
    if (fd !== '') body.fade_ms = Number(fd);
    guard(async () => {
      // the human override lives as a permanent claim so the switchboard
      // (which owns assignment) keeps this pick instead of overwriting it
      await api('/api/v1/claims/manual', { method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ playlist: pl, priority: 1000, ttl_s: null,
          note: 'picked on /manage' }) });
      return api(target, { method: 'PUT',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    });
  }
};

$('#defsave').onclick = () => {
  if (!tokenOk()) return;
  guard(() => {
    const body = {};
    const pl = $('#defplay').value;
    const br = $('#defbright').value;
    const fd = $('#deffade').value;
    if (pl) body.playlist = pl;
    if (br !== '') body.brightness = Number(br);
    if (fd !== '') body.fade_ms = Number(fd);
    return api('/api/v1/assign/default', { method: 'PUT',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  });
};
$('#defclear').onclick = () => {
  if (!tokenOk()) return;
  if (!confirm('Clear the default assignment?')) return;
  guard(() => api('/api/v1/assign/default', { method: 'DELETE' }));
};

// -- upload and content --------------------------------------------------
$('#upbtn').onclick = () => {
  if (!tokenOk()) return;
  guard(async () => {
    const f = $('#upfile').files[0];
    if (!f) throw new Error('choose a file first');
    const fd = new FormData();
    fd.append('file', f);
    const name = $('#upname').value.trim();
    if (name) fd.append('name', name);
    await api('/api/v1/content', { method: 'POST', body: fd });
    $('#upfile').value = ''; $('#upname').value = '';
  });
};

$('#content').onclick = e => {
  const tr = e.target.closest('tr[data-id]');
  if (!tr || e.target.name !== 'del') return;
  if (!tokenOk()) return;
  const id = tr.dataset.id;
  if (!confirm('Delete content ' + id + '?')) return;
  guard(async () => {
    try {
      return await api('/api/v1/content/' + encodeURIComponent(id), { method: 'DELETE' });
    } catch (err) {
      const msg = String(err.message || err);
      if (!msg.startsWith('409')) throw err;
      const m = msg.match(/used by playlists:\\s*(.*?)(?=;\\s*pass|$)/);
      const names = m ? m[1].trim() : msg.replace(/^409\\s*/, '');
      if (!confirm('It is used by: ' + names + '. Remove it from those playlists and delete?')) return;
      return api('/api/v1/content/' + encodeURIComponent(id) + '?remove_from_playlists=true',
        { method: 'DELETE' });
    }
  });
};

// -- playlists -----------------------------------------------------------

function items(name) {
  return [...document.querySelectorAll(`details[data-name="${name}"] tbody tr`)].map(tr => {
    const ms = tr.querySelector('[name=ms]').value;
    return { content_id: tr.dataset.cid, duration_ms: ms === '' ? null : Number(ms) };
  });
}

$('#playlists').onclick = e => {
  if (!tokenOk()) return;
  const el = e.target.closest('details[data-name]');
  if (!el) return;
  const name = el.dataset.name;
  const tr = e.target.closest('tr[data-i]');
  if (e.target.name === 'rm' && tr) {
    el.querySelector(`tbody tr[data-i="${tr.dataset.i}"]`).remove();
    guard(() => api('/api/v1/playlists/' + encodeURIComponent(name), { method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items: items(name) }) }));
  } else if (e.target.name === 'savepl') {
    guard(() => api('/api/v1/playlists/' + encodeURIComponent(name), { method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items: items(name) }) }));
  } else if (e.target.name === 'delpl') {
    if (!confirm('Delete playlist ' + name + '?')) return;
    guard(() => api('/api/v1/playlists/' + encodeURIComponent(name), { method: 'DELETE' }));
  } else if (e.target.name === 'addbtn') {
    const cid = el.querySelector('[name=add]').value;
    const ms = el.querySelector('[name=addms]').value;
    if (!cid) return;
    guard(() => api('/api/v1/playlists/' + encodeURIComponent(name), { method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items: items(name).concat([{ content_id: cid,
        duration_ms: ms === '' ? null : Number(ms) }]) }) }));
  }
};

$('#newplbtn').onclick = () => {
  if (!tokenOk()) return;
  const name = $('#newpl').value.trim();
  if (!name) return;
  const first = content[0]?.id;
  if (!first) { fail('upload some content first'); return; }
  guard(() => api('/api/v1/playlists/' + encodeURIComponent(name), { method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ items: [{ content_id: first, duration_ms: null }] }) }));
};

// -- assignments ---------------------------------------------------------
$('#assigned').onclick = e => {
  const tr = e.target.closest('tr[data-target]');
  if (!tr || e.target.name !== 'clear') return;
  if (!tokenOk()) return;
  if (!confirm('Clear ' + tr.dataset.target + '?')) return;
  guard(() => api('/api/v1/assign/' + encodeURIComponent(tr.dataset.target),
    { method: 'DELETE' }));
};

load().catch(fail);
</script>
"""
    )
