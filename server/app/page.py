"""The HTML view: what a wall should be showing, without touching the wall.

Two self-contained pages — no external CSS, JS or fonts — so they work on a
phone on the LAN with nothing else reachable:

    /                 list of every device that has ever polled
    /preview/{id}     one wall: the picture it should show, live

No authentication, on purpose: they show what is already lit up on a wall in
the room, and a token over plaintext HTTP would not hide it from anyone who
could read the wire anyway. The page fetches the same unauthenticated preview
routes; nothing writable is reachable from here.
"""

from __future__ import annotations

import html
import json


def index_shell() -> str:
    return (
        _head("LED walls")
        + _AGE_JS
        + """<h1>LED walls</h1>
<p class=dim style="margin-top:-.4rem">read-only view &middot; <a href="/manage">manage content &amp; devices</a></p>
<ul id=list class=list><li class=dim>loading…</li></ul>
<p id=err class=err hidden></p>
<script>
async function load() {
  try {
    const r = await fetch('/api/v1/preview/devices');
    if (!r.ok) throw new Error(r.status + ' ' + (await r.text()).replace(/<[^>]+>/g, ''));
    const devices = await r.json();
    const list = document.getElementById('list');
    list.innerHTML = devices.map(d => `<li><a href="/preview/${encodeURIComponent(d.id)}"><b>${esc(d.id)}</b></a>
      <span class=dim>${d.width}x${d.height} &middot; ${esc(d.assignment ?? 'no assignment')}</span>
      <span class=state data-age="${esc(d.last_seen)}" data-online="${d.online}"></span>
      <a class=thumb href="/preview/${encodeURIComponent(d.id)}">
        <img src="/api/v1/device/${encodeURIComponent(d.id)}/preview.png" alt=""
             style="aspect-ratio:${d.width}/${d.height}"
             onerror="this.closest('.thumb').hidden=true"></a></li>`).join('')
      || '<li class=dim>no devices have polled yet</li>';
    document.querySelectorAll('.state[data-age]').forEach(el => {
      const t = Date.parse(el.dataset.age);
      if (isNaN(t)) { el.textContent = 'never seen'; return; }
      const s = Math.max(0, (Date.now() - t) / 1000);
      const online = el.dataset.online === 'true';  // server knows this device's poll interval
      el.classList.toggle('off', !online);
      el.textContent = (online ? 'online' : 'offline') + ' · ' + AGE(s);
    });
  } catch (e) {
    document.getElementById('err').hidden = false;
    document.getElementById('err').textContent = String(e.message || e);
  }
}
load();
</script>
"""
    )


def device_shell(device_id: str) -> str:
    title = html.escape(device_id)
    js_id = json.dumps(device_id).replace("</", "<\\/")
    return (
        _head(f"{title} · LED wall")
        + _AGE_JS
        + f"""<h1><a href="/">LED walls</a> / {title}</h1>
<div class=stage><img id=shot alt="what this wall should be showing" hidden></div>
<p id=empty class="dim" hidden>Nothing is assigned to this wall.</p>
<dl>
  <dt>playlist</dt><dd id=playlist>&mdash;</dd>
  <dt>clip</dt><dd id=clip>&mdash;</dd>
  <dt>brightness</dt><dd id=bright>&mdash;</dd>
  <dt>panel</dt><dd id=panel>&mdash;</dd>
  <dt>wall</dt><dd id=wall>&mdash;</dd>
  <dt>served</dt><dd id=clock>&mdash;</dd>
</dl>
<p id=err class=err hidden></p>
<script>
const ID = {js_id};
let shown = null, timer = null;
async function refresh() {{
  try {{
    const r = await fetch(`/api/v1/device/${{encodeURIComponent(ID)}}/preview`);
    if (!r.ok) throw new Error(r.status + ' ' + (await r.text()).replace(/<[^>]+>/g, ''));
    const p = await r.json();
    document.getElementById('err').hidden = true;
    document.getElementById('playlist').textContent = p.playlist || 'none assigned';
    document.getElementById('clip').textContent = p.clip
      ? `${{p.clip.frame_count}} frame${{p.clip.frame_count == 1 ? '' : 's'}}, ${{p.clip.duration_ms}} ms, hash ${{p.clip.hash.slice(0, 12)}}${{p.truncated ? ' · TRUNCATED' : ''}}${{p.missing ? ' · MISSING ' + p.missing : ''}}`
      : 'no clip';
    document.getElementById('bright').textContent = `${{p.brightness}} · fade ${{p.fade_ms}} ms`;
    document.getElementById('panel').textContent = p.geometry;
    const age = p.age_s == null ? 'never' : AGE(p.age_s);
    document.getElementById('wall').innerHTML = `<span class="state${{p.online ? '' : ' off'}}">${{p.online ? 'online' : 'offline'}}</span> · seen ${{age}}`;
    document.getElementById('clock').textContent = 'checked ' + new Date().toLocaleTimeString();
    document.getElementById('empty').hidden = !!p.clip;
    if (p.clip && p.version !== shown) {{
      const img = await fetch(`/api/v1/device/${{encodeURIComponent(ID)}}/preview.gif?t=${{encodeURIComponent(p.version)}}`);
      if (!img.ok) throw new Error(img.status + ' ' + (await img.text()).replace(/<[^>]+>/g, ''));
      const url = URL.createObjectURL(await img.blob());
      const shot = document.getElementById('shot');
      if (shot.dataset.url) URL.revokeObjectURL(shot.dataset.url);
      shot.dataset.url = url;
      shot.src = url;
      shot.hidden = false;
      shown = p.version;
    }}
    if (!p.clip) {{ document.getElementById('shot').hidden = true; shown = null; }}
    clearTimeout(timer);
    timer = setTimeout(refresh, 2000);
  }} catch (e) {{
    document.getElementById('err').hidden = false;
    document.getElementById('err').textContent = String(e.message || e);
    clearTimeout(timer);
    timer = setTimeout(refresh, 10000);
  }}
}}
refresh();
</script>
"""
    )


_AGE_JS = """<script>
// device ids and playlist names come from the API: never put them in HTML raw
function esc(s) {
  return String(s ?? '').replace(/[&<>"]/g, c =>
    ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
}
function AGE(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 90) return s + ' s ago';
  const m = Math.floor(s / 60);
  if (m < 90) return m + ' min ago';
  const h = Math.floor(m / 60);
  if (h < 48) return h + ' h ago';
  return Math.floor(h / 24) + ' days ago';
}
</script>
"""

_CSS = """
:root { color-scheme: dark; }
body { background:#0b0b0d; color:#e8e8ea; font:15px/1.5 -apple-system,BlinkMacSystemFont,
       "Segoe UI",Helvetica,Arial,sans-serif; margin:0 auto; max-width:44rem; padding:1.25rem; }
h1 { font-size:1.05rem; font-weight:600; letter-spacing:.02em; color:#cfd0d4; }
h1 a { color:#cfd0d4; text-decoration:none; }
h1 a:hover { color:#fff; }
.stage { display:flex; justify-content:center; margin:1.25rem 0 1rem; }
#shot { width:min(86vw,34rem,50vh); height:auto; image-rendering:pixelated;
        background:#000; border-radius:6px; box-shadow:0 0 0 1px #23242a, 0 8px 30px #000a; }
p.dim, .dim { color:#8b8c94; }
dl { display:grid; grid-template-columns:max-content 1fr; gap:.3rem .9rem; margin:0; }
dt { color:#8b8c94; }
dd { margin:0; font-variant-numeric:tabular-nums; }
.state { font-size:.85em; color:#9bd69b; }
.state.off { color:#8b8c94; }
.list { list-style:none; padding:0; }
.list li { padding:.45rem 0; border-bottom:1px solid #1c1d22; }
.thumb { display:block; margin:.4rem 0 0; }
.thumb img { width:min(100%,18rem); height:auto; image-rendering:pixelated; background:#000;
             border-radius:4px; box-shadow:0 0 0 1px #23242a; }
.list a { color:#e8e8ea; text-decoration:none; }
.err { color:#ff9a9a; }
"""


def _head(title: str) -> str:
    return f"""<!doctype html>
<html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>{_CSS}</style>
"""
