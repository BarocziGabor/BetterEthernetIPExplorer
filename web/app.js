"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const hex = (n, w = 0) => "0x" + n.toString(16).toUpperCase().padStart(w, "0");

/* ---------- API ---------- */
async function api(method, url, body) {
  let r;
  try {
    r = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined });
  } catch (e) { throw new Error("explorer server not reachable: " + e.message); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || j.detail || r.statusText);
  return j;
}
const get = (u) => api("GET", u);
const post = (u, b) => api("POST", u, b || {});

/* ---------- log ---------- */
let lastLog = 0;
function uiLog(level, msg) {
  const d = document.createElement("div");
  d.className = level;
  d.innerHTML = `<span class="t">${new Date().toTimeString().slice(0, 8)}</span> ${esc(msg)}`;
  $("log").append(d); $("log").scrollTop = 1e9;
}
async function pollLog() {
  try {
    const { items } = await get("/api/log?since=" + lastLog);
    for (const i of items) {
      lastLog = i.id;
      const d = document.createElement("div"); d.className = i.level;
      d.innerHTML = `<span class="t">${i.time}</span> ${esc(i.message)}`;
      $("log").append(d);
    }
    if (items.length) $("log").scrollTop = 1e9;
  } catch { /* server gone; ignore */ }
}
setInterval(pollLog, 1000);
$("btn-clearlog").onclick = () => ($("log").innerHTML = "");

/* ---------- tree ---------- */
const nodes = new Map();                       // "host|key" -> TreeNode (for in-place updates)
const seenKeys = {};                           // host -> Set of profile keys seen in the tree this session
let selected = null, selectedHost = null;
const devices = new Map();                     // host -> {identity, writes_enabled, name, root}
const nodeId = (host, key) => host + "|" + key;
const seen = (host, key) => (seenKeys[host] ??= new Set()).add(key);

class TreeNode {
  /** spec: {host, kind, key, icon, label, sub, tag, load: async()=>[spec], select: ()=>void, error} */
  constructor(spec, parentEl) {
    this.spec = spec; this.loaded = false; this.open = false; this.children = [];
    this.el = document.createElement("div"); this.el.className = "node";
    this.row = document.createElement("div"); this.row.className = "row";
    this.kids = document.createElement("div"); this.kids.className = "kids"; this.kids.hidden = true;
    this.el.append(this.row, this.kids); parentEl.append(this.el);
    this.paint();
    this.row.onclick = (e) => { if (e.target.classList.contains("tog")) { e.stopPropagation(); this.toggle(); return; } this.select(); };
    this.row.ondblclick = () => this.toggle();
    this.row.oncontextmenu = (e) => { e.preventDefault(); this.select(true); showMenu(e.clientX, e.clientY, this); };
    if (spec.key) { nodes.set(nodeId(spec.host, spec.key), this); seen(spec.host, spec.key); }
  }
  paint() {
    const s = this.spec;
    this.el.classList.toggle("err", !!s.error);
    this.row.innerHTML = `<span class="tog">${s.load ? (this.open ? "⊟" : "⊞") : ""}</span><span class="ico">${s.icon || ""}</span>` +
      `<span class="lbl">${esc(s.label)}${s.sub ? `<small>${esc(s.sub)}</small>` : ""}${s.tag ? `<span class="tag" title="decoder assigned">◆ ${esc(s.tag)}</span>` : ""}</span>`;
  }
  select(noAction) {
    selected?.row.classList.remove("sel"); selected = this; this.row.classList.add("sel");
    if (selectedHost !== this.spec.host) { selectedHost = this.spec.host; setWritesUI(); }
    if (!noAction && this.spec.select) this.spec.select();
  }
  async toggle(force) {
    if (!this.spec.load) return;
    const want = force ?? !this.open;
    if (want && !this.loaded) {
      this.kids.hidden = false;
      this.kids.innerHTML = '<div class="busy">reading…</div>';
      try {
        const specs = await this.spec.load();
        this.kids.innerHTML = "";
        this.children = specs.map((s) => new TreeNode(s, this.kids));
        if (!specs.length) this.kids.innerHTML = '<div class="busy">(nothing found)</div>';
        this.loaded = true;
      } catch (e) {
        this.kids.innerHTML = `<div class="busy bad">${esc(e.message)}</div>`;
        uiLog("error", e.message); return;
      }
    }
    this.open = want; this.kids.hidden = !want; this.paint();
  }
  clearKids() {
    for (const [k, n] of nodes) if (n !== this && this.el.contains(n.el)) nodes.delete(k);
    this.children = []; this.kids.innerHTML = ""; this.loaded = false;
  }
  reload() { this.clearKids(); return this.toggle(true); }
  /** Reload from the device but re-open whatever was open below (used when scan ranges change). */
  async reloadKeepOpen() {
    const open = new Set();
    const walk = (n) => { for (const c of n.children) { if (c.open && c.spec.key) open.add(c.spec.key); walk(c); } };
    walk(this);
    await this.reload();
    const reopen = async (n) => { for (const c of n.children) if (open.has(c.spec.key)) { await c.toggle(true); await reopen(c); } };
    await reopen(this);
  }
  remove() {
    for (const [k, n] of nodes) if (this.el.contains(n.el)) nodes.delete(k);
    this.el.remove(); if (selected && !document.contains(selected.el)) selected = null;
  }
}
function warnStale(host, where, stale) {
  if (stale?.length) uiLog("warn", `[${host}] ${stale.length} saved name/assignment(s) under ${where} not found on the device (kept, see Profile…): ${stale.join(", ")}`);
}
const rq = (host, k) => encodeURIComponent(devices.get(host)?.ranges?.[k] ?? "");
const hq = (host) => "host=" + encodeURIComponent(host);

function attrSpecs(host, classId, inst) {
  return async () => {
    const r = await get(`/api/classes/${classId}/instances/${inst}/attributes?${hq(host)}&ranges=${rq(host, "attributes")}`);
    warnStale(host, `${classId}/${inst}`, r.stale);
    return r.attributes.map((a) => ({
      host, kind: "attr", key: a.key, classId, inst, attr: a.attribute, icon: "🟣", custom: a.label_name, defLabel: a.label, info: a.unverified ? "not read yet" : a.status ? a.status_text : `${a.size} bytes`,
      label: a.label_name || a.label, sub: (a.label_name ? a.label + ", " : "") + (a.unverified ? "not read yet" : a.status ? a.status_text : `${a.size} bytes`),
      tag: a.decoder, error: a.status !== 0,
      select: () => showAttribute(host, classId, inst, a.attribute),
    }));
  };
}
function classSpecs(host, classes) {
  return classes.map((c) => ({
    host, kind: "class", key: c.key, classId: c.class_id, icon: "📦", custom: c.label, stdName: `${c.name} #${c.class_id}`,
    label: c.label || `${c.name} #${c.class_id}`, sub: c.label ? `${c.name} #${c.class_id}` : hex(c.class_id),
    load: async () => {
      const r = await get(`/api/classes/${c.class_id}/instances?${hq(host)}&ranges=${rq(host, "instances")}`);
      warnStale(host, `class ${c.class_id}`, r.stale);
      const list = safeMode ? [] : [{ host, kind: "classattrs", key: `${c.class_id}/0`, icon: "ℹ️", label: "Class attributes (instance 0)", load: attrSpecs(host, c.class_id, 0) }];
      for (const i of r.instances) list.push({
        host, kind: "instance", key: i.key, classId: c.class_id, inst: i.instance, icon: "✏️", custom: i.label,
        label: i.label || `Instance #${i.instance}`, sub: i.label ? `#${i.instance} ${hex(i.instance)}` : hex(i.instance),
        load: attrSpecs(host, c.class_id, i.instance),
      });
      return list;
    },
  }));
}
function deviceSpec(dev) {
  const host = dev.host, id = dev.identity;
  return {
    host, kind: "device", key: "device", icon: "🤖", custom: dev.name,
    label: `${dev.name || host} - ${id.product_name}`, sub: dev.name ? host : `vendor ${id.vendor_id}, S/N ${id.serial_number}`,
    load: async () => {
      const r = await get(`/api/classes?${hq(host)}&probe=${rq(host, "classes")}`);
      warnStale(host, "the device class list", r.stale);
      return classSpecs(host, r.classes);
    },
    select: () => showDevice(host),
  };
}

$("btn-addclass").onclick = () => {
  const dev = devices.get(selectedHost); if (!dev) { alert("select a device in the tree first"); return; }
  const t = prompt(`Class ID on ${selectedHost} (decimal or 0x..):`); if (t === null || t.trim() === "") return;
  const id = Number(t.trim()); if (!Number.isInteger(id) || id < 0 || id > 0xffff) { alert("not a valid class ID"); return; }
  const names = { 1: "Identity", 2: "MessageRouter", 4: "Assembly", 6: "ConnectionManager", 245: "TCPIPInterface", 246: "EtherNetLink" };
  dev.root.toggle(true).then(() => new TreeNode(classSpecs(selectedHost, [{ class_id: id, name: names[id] || "Class", key: String(id), label: null }])[0], dev.root.kids));
};

/* ---------- context menu ---------- */
function showMenu(x, y, node) {
  closeMenu();
  const s = node.spec, items = [];
  if (["device", "class", "instance", "attr"].includes(s.kind)) items.push(["Rename…", () => renameNode(node)]);
  if (s.kind === "attr") {
    items.push(["Assign decoder…", () => assignDialog(node)]);
    if (s.tag) items.push(["Clear decoder assignment", () => clearAssign(node)]);
  }
  if (s.load) items.push(["Reload", () => node.reload()]);
  if (s.kind === "device") { items.push(["Profile (saved names)…", () => openProfile(s.host)]); items.push(["Disconnect", () => disconnect(s.host)]); }
  if (!items.length) return;
  const m = document.createElement("div"); m.id = "ctx"; m.className = "ctx";
  for (const [label, fn] of items) { const b = document.createElement("div"); b.textContent = label; b.onclick = () => { closeMenu(); fn(); }; m.append(b); }
  document.body.append(m);
  m.style.left = Math.min(x, innerWidth - m.offsetWidth - 4) + "px"; m.style.top = Math.min(y, innerHeight - m.offsetHeight - 4) + "px";
}
function closeMenu() { $("ctx")?.remove(); }
addEventListener("click", closeMenu); addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenu(); });
$("tree").addEventListener("keydown", (e) => { if (e.key === "F2" && selected) renameNode(selected); });

async function renameNode(node) {
  const s = node.spec;
  const t = prompt(`Name for this ${s.kind} (empty = back to the default):`, s.custom || ""); if (t === null) return;
  try {
    await post("/api/profile/name", { host: s.host, key: s.key, name: t });
    applyName(node, t.trim() || null);
  } catch (e) { uiLog("error", e.message); alert(e.message); }
}
function applyName(node, name) {
  const s = node.spec; s.custom = name;
  if (s.kind === "device") {
    const d = devices.get(s.host); d.name = name; const id = d.identity;
    s.label = `${name || s.host} - ${id.product_name}`; s.sub = name ? s.host : `vendor ${id.vendor_id}, S/N ${id.serial_number}`;
  } else if (s.kind === "class") {
    s.label = name || s.stdName; s.sub = name ? s.stdName : hex(s.classId);
  } else if (s.kind === "instance") {
    s.label = name || `Instance #${s.inst}`; s.sub = name ? `#${s.inst} ${hex(s.inst)}` : hex(s.inst);
  } else if (s.kind === "attr") {
    s.label = name || s.defLabel; s.sub = (name ? s.defLabel + ", " : "") + s.info;
  }
  node.paint();
}

/* ---------- decoder assignment ---------- */
let assignJob = null;
async function assignDialog(node) {
  const s = node.spec, d = await get("/api/decoders");
  const names = [...new Set([...d.decoders.map((x) => x.name), ...d.generic])];
  const cur = nodes.get(nodeId(s.host, s.key))?.spec.tag;
  $("as-target").textContent = `${s.host}  class ${s.classId} / instance ${s.inst}` + (s.kind === "attr" ? ` / attribute ${s.attr ?? "all"}` : "");
  $("as-dec").innerHTML = names.map((n) => `<option>${esc(n)}</option>`).join("");
  if (cur && names.includes(cur.split(", ")[0])) $("as-dec").value = cur.split(", ")[0];
  assignJob = node; $("as-msg").textContent = ""; $("dlg-assign").showModal();
}
$("as-cancel").onclick = () => $("dlg-assign").close();
$("as-ok").onclick = async () => {
  const node = assignJob, s = node.spec;
  try {
    await post("/api/profile/assign", { host: s.host, key: s.key, decoder: $("as-dec").value });
    $("dlg-assign").close(); await afterAssignChange(node);
  } catch (e) { $("as-msg").textContent = e.message; }
};
async function clearAssign(node) {
  const s = node.spec;
  try {
    await post("/api/profile/assign", { host: s.host, key: s.key, decoder: null });
    await afterAssignChange(node);
  } catch (e) { uiLog("error", e.message); }
}
/** An assignment of attribute `key` on `host` changed: forget the temporary dropdown choice, refresh tag + view. */
async function afterAssignChange(node) {
  const s = node.spec;
  delete decoderChoice[`${s.host}|${s.key}`];
  await syncTags(s.host);
  if (cur && cur.host === s.host) refreshAttribute();
}

/* ---------- profile dialog ---------- */
async function openProfile(host) {
  const p = await get(`/api/profile?${hq(host)}`);
  $("pf-host").textContent = host;
  const tb = $("pf-table").tBodies[0]; tb.innerHTML = "";
  for (const e of p.entries) {
    const tr = document.createElement("tr");
    const isSeen = seenKeys[host]?.has(e.key);
    tr.innerHTML = `<td><code>${esc(e.key)}</code></td><td>${esc(e.name || "")}</td><td>${esc(e.decoder || "")}${e.decoder_missing ? ' <span class="bad">(decoder missing)</span>' : ""}</td>` +
      `<td class="${isSeen ? "ok" : "dim"}">${isSeen ? "seen in tree" : "not seen yet"}</td><td><button>remove</button></td>`;
    tr.querySelector("button").onclick = async () => { await api("DELETE", `/api/profile?${hq(host)}&key=${encodeURIComponent(e.key)}`); openProfile(host); };
    tb.append(tr);
  }
  if (!p.entries.length) tb.innerHTML = '<tr><td colspan="5" class="hint">Nothing saved for this device yet. Right-click a tree node to rename it or assign a decoder.</td></tr>';
  if (!$("dlg-profile").open) $("dlg-profile").showModal();
}
$("btn-profile").onclick = () => selectedHost ? openProfile(selectedHost) : alert("select a device in the tree first");

/* ---------- connections ---------- */
function activeDevice() { return devices.get(selectedHost); }
const RANGE_FIELDS = { classes: "rng-class", instances: "rng-inst", attributes: "rng-attr" };
let defaultRanges = null;
function showRanges() {
  const d = activeDevice(), r = d?.ranges || defaultRanges;
  if (r) for (const [k, id] of Object.entries(RANGE_FIELDS)) { $(id).value = r[k]; $(id).disabled = !d; }
}
function setWritesUI() {
  showRanges();
  const d = activeDevice(), on = !!d?.writes_enabled;
  writesOn = on; if (!on) instantWrite = false;
  $("allow-writes").disabled = !d; $("allow-writes").checked = on;
  document.querySelector("label.writes").classList.toggle("on", on);
  document.body.classList.toggle("writing", on);
  $("btn-disconnect").disabled = !d;
  const n = devices.size;
  $("conn-state").textContent = n ? `${n} connected` : "not connected"; $("conn-state").title = d ? `selected: ${selectedHost}` : "";
  $("conn-state").className = "state " + (n ? "on" : "off");
  for (const [h, dev] of devices) dev.root?.row.classList.toggle("wr", !!dev.writes_enabled);
}
let writesOn = false, lastRawHex = "", instantWrite = false;    // instantWrite: every edit is sent to the device at once

/** Make the tree match the server's list of connected devices. */
let safeMode = false;                      // server-side safe mode: no probing, no instance-0 reads
function applyState(s) {
  defaultRanges = s.defaults;
  safeMode = !!s.safe; $("safe-mode").checked = safeMode; document.querySelector("label.safe").classList.toggle("on", safeMode);
  const now = new Set(s.devices.map((d) => d.host));
  for (const [h, d] of [...devices]) if (!now.has(h)) { d.root.remove(); devices.delete(h); if (selectedHost === h) { selectedHost = null; selected = null; stopAuto(); $("props").innerHTML = '<p class="hint">Select a device or attribute.</p>'; } }
  for (const dev of s.devices) {
    const have = devices.get(dev.host);
    if (have) { have.writes_enabled = dev.writes_enabled; have.name = dev.name; continue; }
    const rec = { identity: dev.identity, writes_enabled: dev.writes_enabled, name: dev.name, ranges: dev.ranges };
    devices.set(dev.host, rec);
    rec.root = new TreeNode(deviceSpec(dev), $("tree"));
    rec.root.toggle(true);
  }
  if (!selectedHost && devices.size) { const first = [...devices.values()][0].root; first.select(); }
  setWritesUI();
}
async function connect(host) {
  host = host.trim(); if (!host) return;
  $("btn-connect").disabled = true;
  try {
    applyState(await post("/api/connect", { host }));
    devices.get(host)?.root.select();
  } catch (e) { uiLog("error", e.message); alert(e.message); }
  $("btn-connect").disabled = false;
}
async function disconnect(host) {
  if (!host) return;
  try { applyState(await post("/api/disconnect", { host })); } catch (e) { uiLog("error", e.message); }
}
$("btn-connect").onclick = () => connect($("host").value);
$("host").onkeydown = (e) => { if (e.key === "Enter") connect($("host").value); };
$("btn-disconnect").onclick = () => disconnect(selectedHost);
$("safe-mode").onchange = async (e) => {
  try {
    applyState(await post("/api/safe", { enabled: e.target.checked }));
    for (const d of devices.values()) d.root.reload();          // rebuild the tree without (or with) the instance-0 nodes
  } catch (err) { uiLog("error", err.message); e.target.checked = safeMode; }
};
$("allow-writes").onchange = async (e) => {
  const want = e.target.checked, host = selectedHost;
  if (!host) { e.target.checked = false; return; }
  if (want && !confirm(`Enable writing on ${host}?\n\nThis lets the explorer change values on that device (Set_Attribute_Single). Writing the wrong attribute can move a robot or stop a process.`)) { e.target.checked = false; return; }
  try { applyState(await post("/api/writes", { host, enabled: want })); if (cur) refreshAttribute(); }
  catch (err) { uiLog("error", err.message); e.target.checked = !want; }
};
for (const [kind, id] of Object.entries(RANGE_FIELDS)) {
  $(id).onchange = async () => {
    const host = selectedHost, d = devices.get(host); if (!d) return;
    const old = d.ranges, next = { ...old, [kind]: $(id).value.trim() };
    if (next[kind] === old[kind]) return;
    try { await post("/api/ranges", { host, ...next }); }
    catch (e) { uiLog("error", e.message); alert(e.message); $(id).value = old[kind]; return; }     // bad range: keep the old one
    d.ranges = next;
    const kinds = { classes: ["device"], instances: ["class"], attributes: ["instance", "classattrs"] }[kind];
    const targets = [...nodes.values()].filter((n) => n.spec.host === host && kinds.includes(n.spec.kind) && n.loaded);
    if (targets.length) uiLog("info", `[${host}] re-scanning ${targets.length} node(s) with the new ${kind} range`);
    for (const n of targets) await n.reloadKeepOpen();
  };
  $(id).onkeydown = (e) => { if (e.key === "Enter") e.target.blur(); };
}
$("btn-help").onclick = () => $("dlg-help").showModal();
$("btn-discover").onclick = async () => {
  $("btn-discover").disabled = true;
  try {
    const { devices: found } = await post("/api/discover", { target: "255.255.255.255", timeout: 1.5 });
    const box = $("discover-list"); box.innerHTML = "";
    if (!found.length) box.innerHTML = '<p class="hint">No device answered (broadcast may be blocked; type the IP instead).</p>';
    for (const d of found) {
      const el = document.createElement("div"); el.className = "dev";
      el.innerHTML = `<b>${esc(d.host)}</b> - ${esc(d.product_name)} <small>vendor ${d.vendor_id}, type ${d.device_type}, S/N ${d.serial_number}</small>${d.connected ? ' <span class="ok">connected</span>' : ""}`;
      el.onclick = () => { $("host").value = d.host; $("dlg-discover").close(); connect(d.host); };
      box.append(el);
    }
    $("dlg-discover").showModal();
  } catch (e) { uiLog("error", e.message); alert(e.message); }
  $("btn-discover").disabled = false;
};

/* ---------- properties ---------- */
let cur = null, autoTimer = null;
const decoderChoice = {};
function stopAuto() { clearInterval(autoTimer); autoTimer = null; cur = null; }

function showDevice(host) {
  stopAuto();
  const d = devices.get(host); if (!d) return;
  const i = d.identity;
  $("props").innerHTML = `<table class="kv">${[
    ["Name", d.name || "(none, right-click > Rename)"], ["Host", host], ["Product name", i.product_name], ["Vendor ID", i.vendor_id], ["Device type", i.device_type],
    ["Product code", i.product_code], ["Revision", i.revision], ["Serial number", i.serial_number],
    ["Status word", hex(i.status_word, 4)], ["State", i.state], ["Writes", d.writes_enabled ? "ENABLED" : "disabled"],
  ].map(([k, v]) => `<tr><td>${k}</td><td>${esc(v)}</td></tr>`).join("")}</table>`;
}

async function showAttribute(host, classId, inst, attr) {
  stopAuto(); view = null; writeMsg = null;
  cur = { host, classId, inst, attr, key: `${host}|${classId}/${inst}/${attr ?? "all"}` };
  delete decoderChoice[cur.key];                     // a dropdown choice is only for looking, per selection; assignments persist
  await refreshAttribute();
}
async function refreshAttribute(quiet) {
  if (!cur) return;
  // never overwrite what the user is editing (unsent edits, or a text box with focus)
  if (quiet && (dirty() || document.activeElement?.matches?.("#props input:not([type=checkbox]), #props select"))) return;
  const c = cur;
  let u = `/api/read?${hq(c.host)}&class_id=${c.classId}&instance=${c.inst}` + (c.attr != null ? `&attribute=${c.attr}` : "");
  if (decoderChoice[c.key]) u += "&decoder=" + encodeURIComponent(decoderChoice[c.key]);
  try {
    const r = await get(u);
    if (cur === c) renderProps(r, c);
  } catch (e) {
    if (!quiet) uiLog("error", e.message);
    if (cur === c) { $("props").innerHTML = `<p class="bad">${esc(e.message)}</p>`; stopAuto(); }
  }
}

/* The bytes being edited are the single source of truth: view.work. Decoded fields and raw cells are
   two ways to change it, and after every change both are redrawn from it (decoding through the server). */
let view = null;                                   // {c, orig:[bytes], work:[bytes], decoder, decoded, writable}
const hexOf = (a) => a.map((b) => b.toString(16).padStart(2, "0")).join(" ");
const dirty = () => !!view && (view.work.length !== view.orig.length || view.work.some((b, i) => b !== view.orig[i]));
const changedCount = () => view ? Array.from({ length: Math.max(view.work.length, view.orig.length) }, (_, i) => i).filter((i) => view.work[i] !== view.orig[i]).length : 0;
let writeMsg = null;                               // {cls, text}: result of the last write

function renderProps(r, c) {
  const auto = !!autoTimer;
  const keep = { dec: $("sec-dec")?.dataset.closed, raw: $("sec-raw")?.dataset.closed };
  const st = r.ok ? `<span class="ok">${esc(r.status_text)}</span>` : `<span class="bad">${esc(r.status_text)} (0x${r.status.toString(16)})</span>`;
  const attrLabel = c.attr == null ? "Get_Attributes_All" : c.attr;
  view = r.ok ? { c, orig: r.raw.slice(), work: r.raw.slice(), decoder: r.decoded.decoder, decoded: r.decoded, writable: writesOn && c.attr != null } : null;
  lastRawHex = view ? hexOf(view.orig) : "";
  let h = `<table class="kv">` + [
    ["Device", esc(c.host)], ["Class", `${esc(r.class_name)} ${c.classId} (${hex(c.classId)})`], ["Instance", c.inst], ["Attribute", attrLabel],
    ["Status", st], ["Size", r.size + " bytes"], ["Read time", r.elapsed_ms + " ms"],
  ].map(([k, v]) => `<tr><td>${k}</td><td>${v}</td></tr>`).join("") + "</table>";
  h += `<div class="toolrow"><button id="p-refresh">Refresh</button>
        <label><input type="checkbox" id="p-auto" ${auto ? "checked" : ""}> auto-refresh (500 ms)</label>`;
  if (r.ok) {
    h += `<label>decoder <select id="p-dec">${r.decoders.map((d) =>
      `<option ${d.name === r.decoded?.decoder ? "selected" : ""} value="${esc(d.name)}">${d.assigned ? "◆ " : d.custom ? "★ " : ""}${esc(d.name)}</option>`).join("")}</select></label>
      <button id="p-assign" title="Remember this decoder for this attribute">◆ Assign</button>`;
  }
  h += "</div>";
  if (view?.writable) {
    h += `<div class="toolrow wrow"><button id="w-go" class="danger" disabled>Write</button><button id="w-discard" disabled>Discard edits</button>
          <label class="instant" title="Every change (a tick box, a value, a raw byte) is written to the device immediately. Careful: the robot acts on it."><input type="checkbox" id="w-instant" ${instantWrite ? "checked" : ""}> ⚡ instant write</label>
          <span id="w-msg" class="msg"></span><span class="dim">edit decoded values or raw bytes below; both stay in sync</span></div>`;
  }
  if (r.assigned_missing) h += `<p class="warn">Assigned decoder "${esc(r.assigned)}" no longer exists, showing the automatic one. Re-assign or restore the decoder.</p>`;
  if (r.ok) {
    h += `<div class="sec" id="sec-dec" data-closed="${keep.dec || ""}">${keep.dec ? "▸" : "▾"} DecodedMembers</div><div ${keep.dec ? "hidden" : ""}><div class="vtree" id="vt"></div><div id="vt-notes"></div></div>`;
    h += `<div class="sec" id="sec-raw" data-closed="${keep.raw || ""}">${keep.raw ? "▸" : "▾"} RawData (${r.size} bytes)</div><div ${keep.raw ? "hidden" : ""} id="rawbox"></div>`;
  }
  $("props").innerHTML = h;
  $("p-refresh").onclick = () => refreshAttribute();
  $("p-auto").onchange = (e) => {
    clearInterval(autoTimer); autoTimer = e.target.checked ? setInterval(() => refreshAttribute(true), 500) : null;
  };
  if ($("p-dec")) $("p-dec").onchange = (e) => changeDecoder(c, e.target.value);
  if ($("p-assign")) $("p-assign").onclick = async () => {
    const name = $("p-dec").value, key = `${c.classId}/${c.inst}/${c.attr ?? "all"}`;
    try {
      await post("/api/profile/assign", { host: c.host, key, decoder: name });
      uiLog("info", `[${c.host}] ${key} now uses decoder "${name}"`);
      delete decoderChoice[c.key];
      await syncTags(c.host);
      refreshAttribute();
    } catch (e) { uiLog("error", e.message); alert(e.message); }
  };
  for (const id of ["sec-dec", "sec-raw"]) {
    const s = $(id); if (!s) continue;
    s.onclick = () => {
      const body = s.nextElementSibling, closed = !body.hidden;
      body.hidden = closed; s.dataset.closed = closed ? "1" : ""; s.firstChild.textContent = (closed ? "▸" : "▾") + s.firstChild.textContent.slice(1);
    };
  }
  if (view) { drawViews(); showWriteMsg(); }
}

function showWriteMsg() {
  const el = $("w-msg"); if (!el) return;
  el.className = "msg " + (writeMsg?.cls || ""); el.textContent = writeMsg?.text || "";
}

/** Redraw decoded members + raw data + write buttons from view.work, keeping the focused box focused. */
function drawViews() {
  if (!view) return;
  const a = document.activeElement;
  const focus = a?.matches?.("input.vedit") ? { sel: `input.vedit[data-path="${CSS.escape(a.dataset.path)}"]`, pos: a.selectionStart }
    : a?.matches?.("input.rawcell") ? { sel: `input.rawcell[data-i="${a.dataset.i}"]`, pos: a.selectionStart }
    : a?.id === "raw-hex" ? { sel: "#raw-hex", pos: a.selectionStart } : null;
  const d = view.decoded;
  $("vt").innerHTML = renderFields(d.fields, 0, view.writable);
  $("vt-notes").innerHTML = (d.error ? `<div class="vrow warn"><div class="vname" style="--d:0">decoder</div><div>${esc(d.error)}</div></div>` : "") +
    (d.leftover ? `<div class="vrow"><div class="vname" style="--d:0">undecoded bytes</div><div class="vval">${esc(d.leftover)}</div></div>` : "");
  const w = view.work, ed = view.writable;
  const cells = w.map((b, i) => {
    const ch = b !== view.orig[i] ? " changed" : "";
    return `<tr><td>[${i}]</td><td>${ed ? `<input class="rawcell${ch}" data-i="${i}" value="${b}" spellcheck="false">` : b}</td></tr>`;
  }).join("");
  $("rawbox").innerHTML = (ed ? `<input class="raw${dirty() ? " changed" : ""}" id="raw-hex" spellcheck="false" value="${hexOf(w)}" title="hex bytes; edit freely">`
    : `<div class="rawhex">${hexOf(w)}</div>`) + `<table class="kv">${cells}</table>`;
  const n = changedCount();
  if ($("w-go")) { $("w-go").disabled = !n; $("w-go").textContent = n ? `Write ${n} changed byte${n === 1 ? "" : "s"}` : "Write"; $("w-discard").disabled = !n; }
  wireEdits();
  if (focus) { const el = document.querySelector(focus.sel); if (el) { el.focus(); try { el.setSelectionRange(focus.pos, focus.pos); } catch {} } }
}

function wireEdits() {
  if (!view?.writable) return;
  const c = view.c;
  if ($("w-instant")) $("w-instant").onchange = (e) => {
    instantWrite = e.target.checked; document.body.classList.toggle("instant", instantWrite);
    uiLog(instantWrite ? "warn" : "info", `instant write ${instantWrite ? "ON: every edit is sent to the device at once" : "off"}`);
  };
  document.body.classList.toggle("instant", instantWrite);
  for (const inp of document.querySelectorAll("#vt input.vedit")) {
    inp.onchange = async () => {
      const text = inp.type === "checkbox" ? (inp.checked ? "1" : "0") : inp.value;
      if (instantWrite) { await instantField(c, inp.dataset.path, text); return; }
      try {
        const r = await post("/api/encode", { decoder: view.decoder, base: hexOf(view.work), edits: { [inp.dataset.path]: text } });
        view.work = r.data.split(" ").map((x) => parseInt(x, 16)); writeMsg = null;
      } catch (e) { writeMsg = { cls: "err", text: e.message }; }
      await commit();
    };
  }
  for (const inp of document.querySelectorAll("#rawbox input.rawcell")) {
    inp.onchange = async () => {
      const v = Number(inp.value.trim());
      if (!Number.isInteger(v) || v < 0 || v > 255) writeMsg = { cls: "err", text: `byte ${inp.dataset.i}: enter 0-255 (or 0x00-0xFF)` };
      else { view.work[Number(inp.dataset.i)] = v; writeMsg = null; }
      await commit(); await maybeInstant();
    };
  }
  if ($("raw-hex")) $("raw-hex").onchange = async (e) => {
    const t = e.target.value.trim().replace(/0x/gi, "").replace(/[,;]/g, " ");
    if (!/^([0-9a-fA-F]{2}\s*)+$/.test(t)) writeMsg = { cls: "err", text: "hex bytes, e.g. 01 00 ff" };
    else { view.work = t.split(/\s+/).map((x) => parseInt(x, 16)); writeMsg = null; }
    await commit(); await maybeInstant();
  };
  if ($("w-discard")) $("w-discard").onclick = async () => { view.work = view.orig.slice(); writeMsg = null; await commit(); };
  if ($("w-go")) $("w-go").onclick = () => doWrite(c, hexOf(view.orig), hexOf(view.work));
}

/** Instant write of one decoded field: read the attribute again first, change just that field, write it back,
    so bits the robot changed since the last refresh are not overwritten with stale values. */
async function instantField(c, path, text) {
  try {
    const r = await get(`/api/read?${hq(c.host)}&class_id=${c.classId}&instance=${c.inst}&attribute=${c.attr}`);
    if (!r.ok) throw new Error(`cannot read before writing: ${r.status_text}`);
    const base = hexOf(r.raw);
    const e = await post("/api/encode", { decoder: view.decoder, base, edits: { [path]: text } });
    await doWrite(c, base, e.data);
  } catch (err) { writeMsg = { cls: "err", text: err.message }; uiLog("error", err.message); await refreshAttribute(); }
}
/** Instant mode, after a raw-byte edit: send it unless it was rejected. */
async function maybeInstant() {
  if (instantWrite && view && dirty() && writeMsg?.cls !== "err") await doWrite(view.c, hexOf(view.orig), hexOf(view.work));
}

/** Re-decode the working bytes so decoded members follow raw edits (and vice versa), then redraw. */
async function commit() {
  const v = view; if (!v) return;
  try { v.decoded = await post("/api/decode", { decoder: v.decoder, data: hexOf(v.work) }); }
  catch (e) { writeMsg = { cls: "err", text: e.message }; }
  if (view !== v) return;
  drawViews(); showWriteMsg();
}

async function changeDecoder(c, name) {
  decoderChoice[c.key] = name;
  if (!dirty()) { refreshAttribute(); return; }
  view.decoder = name; await commit();                       // keep unsent edits, just view them through another decoder
}

function renderFields(fields, depth, editable) {
  return fields.map((f) => {
    const style = `style="--d:${depth}"`;
    if (f.children?.length && !(editable && f.editable)) {
      const head = `<div class="vrow grp" ${style} onclick="toggleGroup(this)"><div class="vname" ${style}>${esc(f.name)}</div>` +
        `${f.value !== undefined && f.value !== null ? `<div class="vval">${esc(f.value)}</div>` : ""}<div class="vtype">${esc(f.type)}</div></div>`;
      return head + `<div class="gbody">${renderFields(f.children, depth + 1, editable)}</div>`;
    }
    const v = typeof f.value === "boolean" ? (f.value ? "true" : "false") : f.value;
    if (typeof f.value === "boolean") {                     // BOOL / BIT / flag: a tick box (live when editable)
      const live = editable && f.editable;
      const ch = live && view && f.offset >= 0 && (f.bit != null
        ? ((view.work[f.offset] ^ view.orig[f.offset]) >> f.bit & 1) === 1
        : view.work.slice(f.offset, f.offset + f.size).some((b, i) => b !== view.orig[f.offset + i]));
      return `<div class="vrow" ${style}><div class="vname" ${style}>${esc(f.name)}</div><div class="vval"><label class="vcheck${ch ? " changed" : ""}"><input type="checkbox" ${live ? `class="vedit" data-path="${esc(f.path)}"` : "disabled"} ${f.value ? "checked" : ""}> ${v}</label></div><div class="vtype">${esc(f.type)}</div></div>` +
        (f.children?.length ? renderFields(f.children, depth + 1, false) : "");
    }
    if (editable && f.editable) {
      const ch = view && f.offset >= 0 && (f.bit != null
        ? ((view.work[f.offset] ^ view.orig[f.offset]) >> f.bit & 1) === 1
        : view.work.slice(f.offset, f.offset + f.size).some((b, i) => b !== view.orig[f.offset + i]));
      return `<div class="vrow" ${style}><div class="vname" ${style}>${esc(f.name)}</div><div class="vval"><input class="vedit${ch ? " changed" : ""}" data-path="${esc(f.path)}" value="${esc(v)}" spellcheck="false">${f.unit ? `<span class="vunit">${esc(f.unit)}</span>` : ""}</div><div class="vtype">${esc(f.type)}</div></div>` +
        (f.children?.length ? renderFields(f.children, depth + 1, false) : "");
    }
    return `<div class="vrow" ${style}><div class="vname" ${style}>${esc(f.name)}</div><div class="vval">${esc(v)}${f.unit ? `<span class="vunit">${esc(f.unit)}</span>` : ""}</div><div class="vtype">${esc(f.type)}</div></div>`;
  }).join("");
}
window.toggleGroup = (row) => { row.classList.toggle("closed"); row.nextElementSibling.hidden = row.classList.contains("closed"); };

/* ---------- writing ---------- */
async function doWrite(c, before, after) {
  const bs = before.split(" "), as = after.split(" ");
  if (as.length !== bs.length && !confirm(`The new value has ${as.length} bytes, the current one ${bs.length}. Write anyway?`)) return;
  try {
    const r = await post("/api/write", { host: c.host, class_id: c.classId, instance: c.inst, attribute: c.attr, data: after });
    if (r.ok) {
      writeMsg = r.verified === false
        ? { cls: "warn", text: `written, but read-back differs: ${r.read_back} (the device may change the value itself)` }
        : { cls: "ok", text: `written and verified: ${r.written}` };
      uiLog(r.verified === false ? "warn" : "info", `[${c.host}] write ${c.classId}/${c.inst}/${c.attr}: ${writeMsg.text}`);
    } else {
      writeMsg = { cls: "err", text: `device refused: ${r.status_text} (0x${r.status.toString(16)})` };
      uiLog("error", `[${c.host}] write ${c.classId}/${c.inst}/${c.attr}: ${writeMsg.text}`);
    }
  } catch (e) { writeMsg = { cls: "err", text: e.message }; uiLog("error", e.message); }
  await refreshAttribute();                                   // shows what the device holds now (edits are reset)
}

/* ---------- decoder editor (table) ---------- */
const TYPES = ["BOOL", "BIT", "SINT", "USINT", "BYTE", "INT", "UINT", "WORD", "DINT", "UDINT", "DWORD", "LINT", "ULINT", "LWORD",
  "REAL", "LREAL", "SHORT_STRING", "STRING", "BYTES", "IPADDR", "MAC"];
let decFile = null, decList = [], decIdx = 0, decJsonMode = false, savedText = "";   // savedText: the file as last loaded/saved, to see unsaved changes

const pairsToText = (o) => Object.entries(o || {}).map(([k, v]) => `${k}=${v}`).join(", ");
function textToPairs(t) {
  const o = {};
  for (const part of t.split(",")) {
    const s = part.trim(); if (!s) continue;
    const i = s.indexOf("="); if (i < 1) throw new Error(`"${s}": use  number=label`);
    o[s.slice(0, i).trim()] = s.slice(i + 1).trim();
  }
  return Object.keys(o).length ? o : undefined;
}
function setMsg(t, err) { $("dec-msg").textContent = t; $("dec-msg").className = "msg " + (t ? (err ? "err" : "ok") : ""); }
const numOrUndef = (t) => { t = t.trim(); if (!t) return undefined; const n = Number(t); if (!Number.isInteger(n) || n < 0) throw new Error(`"${t}" is not a whole number`); return n; };

function newSpec() { return { name: "New decoder", byte_order: "little", fields: [{ name: "field1", type: "UINT" }] }; }
const origNames = new WeakMap();                  // decoder spec -> the name it had when loaded/saved (to keep assignments on rename)

/** Save is only enabled when the file differs from what is on disk; a changed name gets its own Save button. */
function updateSaveState() {
  let now = null;
  try {
    if (decJsonMode) { const j = JSON.parse($("dec-text").value); now = JSON.stringify(Array.isArray(j) ? j : [j], null, 2); }
    else { formToModel(); now = fileText(); }
  } catch { now = null; }                                   // half-typed values count as unsaved
  const dirty = now === null || now !== savedText;
  $("dec-save").disabled = !dirty; $("dec-save").textContent = dirty ? "Save file ●" : "Save file";
  const d = decList[decIdx], old = d && origNames.get(d), changed = !decJsonMode && !!d && !!old && d.name !== old;
  $("d-rename").hidden = !changed;
  if (changed) $("d-rename").textContent = `Save new name (was "${old}")`;
}
$("d-name").addEventListener("input", (e) => {
  const d = decList[decIdx]; if (!d) return;
  d.name = e.target.value.trim();
  const o = $("dec-which").options[decIdx]; if (o) o.text = d.name || "(unnamed)";
  updateSaveState();
});
$("d-rename").onclick = () => saveDecoderFile();
for (const id of ["dec-form", "dec-text"]) { $(id).addEventListener("input", updateSaveState); $(id).addEventListener("change", updateSaveState); }
function renderDecoderForm() {
  const d = decList[decIdx];
  $("dec-which").innerHTML = decList.map((x, i) => `<option value="${i}">${esc(x.name || "(unnamed)")}</option>`).join("");
  $("dec-which").value = decIdx;
  $("dec-form").hidden = !d || decJsonMode;
  if (!d) return;
  $("d-name").value = d.name || ""; $("d-order").value = d.byte_order || "little"; $("d-bitorder").value = d.bit_order || "lsb";
  const m = d.match || {}, parts = [m.class != null && `class ${m.class}`, m.instance != null && `instance ${m.instance}`, m.attribute != null && `attribute ${m.attribute}`, m.all && "Get_Attributes_All"].filter(Boolean);
  $("d-matchnote").hidden = !parts.length;
  $("d-matchnote").innerHTML = parts.length ? `This decoder also applies by itself to ${esc(parts.join(" / "))}. <button id="d-clearmatch">Remove automatic match</button> <span class="dim">(assign it in the tree or below instead)</span>` : "";
  if (parts.length) $("d-clearmatch").onclick = () => { delete decList[decIdx].match; renderDecoderForm(); };
  refreshUsage();
  const tb = $("dec-table").tBodies[0]; tb.innerHTML = "";
  d.fields.forEach((f, i) => tb.append(fieldRow(f, i, d.fields.length)));
  scheduleTest(); updateSaveState();
}

function fieldRow(f, i, n) {
  const tr = document.createElement("tr");
  const skip = "skip" in f, nested = "fields" in f;
  tr.className = skip ? "skip" : nested ? "nested" : "";
  const cell = (html) => { const td = document.createElement("td"); td.innerHTML = html; tr.append(td); return td; };
  cell(String(i + 1)).className = "n";
  if (skip) {
    cell('<span class="dim">skip bytes</span>'); cell(""); cell(`<input data-k="skip" value="${f.skip}">`);
    cell(""); cell(""); cell(""); cell(""); cell("");
  } else {
    cell(`<input data-k="name" value="${esc(f.name || "")}">`);
    cell(nested ? '<span class="dim" title="Nested struct: edit in JSON view">struct (JSON view)</span>'
      : `<select data-k="type" title="${esc(typeHelp(f.type))}">${TYPES.map((t) => `<option ${t === f.type ? "selected" : ""} title="${esc(typeHelp(t))}">${t}</option>`).join("")}</select>`);
    cell(`<input data-k="count" value="${f.count ?? ""}" placeholder="1">`);
    cell(`<input data-k="offset" value="${esc(f.offset ?? "")}" placeholder="auto" title="byte, or byte.bit like 2.3">`);
    cell(nested ? "" : `<input data-k="scale" value="${f.scale ?? ""}">`);
    cell(nested ? "" : `<input data-k="unit" value="${esc(f.unit || "")}">`);
    cell(nested ? "" : `<input data-k="enum" value="${esc(pairsToText(f.enum))}" placeholder="0=idle, 1=busy">`);
    cell(nested ? "" : `<input data-k="bits" value="${esc(pairsToText(f.bits))}" placeholder="0=run, 3=fault">`);
  }
  const act = cell(`<button data-a="up" ${i === 0 ? "disabled" : ""}>↑</button><button data-a="down" ${i === n - 1 ? "disabled" : ""}>↓</button><button data-a="del">✕</button>`);
  act.className = "act";
  return tr;
}

/** Read the form back into the model (decList[decIdx]); throws Error with a readable message. */
function formToModel() {
  const d = decList[decIdx]; if (!d) return;
  d.name = $("d-name").value.trim(); d.byte_order = $("d-order").value;
  if ($("d-bitorder").value === "msb") d.bit_order = "msb"; else delete d.bit_order;
  [...$("dec-table").tBodies[0].rows].forEach((tr, i) => {
    const old = d.fields[i], v = (k) => tr.querySelector(`[data-k="${k}"]`)?.value.trim() ?? "";
    if ("skip" in old) { old.skip = Number(v("skip")) || 0; return; }
    old.name = v("name");
    if (!("fields" in old)) {
      old.type = v("type");
      for (const k of ["scale", "unit"]) { const x = v(k); if (x === "") delete old[k]; else old[k] = k === "scale" ? Number(x) : x; }
      for (const k of ["enum", "bits"]) { const x = textToPairs(v(k)); if (x) old[k] = x; else delete old[k]; }
    }
    const off = v("offset"); if (off === "") delete old.offset; else old.offset = /^\d+$/.test(off) ? Number(off) : off;
    const cnt = v("count"); if (cnt === "" || cnt === "1") delete old.count; else old.count = cnt === "rest" ? "rest" : Number(cnt);
  });
}
function syncModel() { try { formToModel(); setMsg(""); return true; } catch (e) { setMsg(e.message, true); return false; } }

function fileText() { return JSON.stringify(decList, null, 2); }
async function openDecoderFile(name) {
  decFile = name;
  const t = (await get("/api/decoders/files/" + encodeURIComponent(name))).text;
  try { const j = JSON.parse(t); decList = Array.isArray(j) ? j : [j]; decList.forEach((x) => origNames.set(x, x.name)); }
  catch (e) { decList = []; setMsg("file is not valid JSON: " + e.message, true); }
  decIdx = 0; renderDecoderForm(); $("dec-text").value = t;
  try { formToModel(); } catch { /* keep the file as it is */ }
  savedText = fileText(); updateSaveState();
}
async function loadDecoderFiles(select) {
  const d = await get("/api/decoders");
  $("dec-file").innerHTML = d.files.map((f) => `<option>${esc(f)}</option>`).join("");
  if (d.errors.length) setMsg("load errors: " + d.errors.join("; "), true);
  const name = select || d.files[0];
  if (name) { $("dec-file").value = name; await openDecoderFile(name); }
  else { decFile = null; decList = []; renderDecoderForm(); }
}
$("btn-decoders").onclick = async () => { await loadDecoderFiles(); fillTestTargets(); $("dlg-decoders").showModal(); setTestMode(); };
$("dec-file").onchange = (e) => openDecoderFile(e.target.value);
$("dec-which").onchange = (e) => { if (syncModel()) { decIdx = Number(e.target.value); renderDecoderForm(); } };
$("dec-newfile").onclick = () => {
  const n = prompt("New file name (letters, digits, _ -):", "my_decoders"); if (!n) return;
  decFile = n.endsWith(".json") ? n : n + ".json"; decList = [newSpec()]; decIdx = 0; savedText = ""; renderDecoderForm(); setMsg(`${decFile}: not saved yet`);
  if (![...$("dec-file").options].some((o) => o.value === decFile)) $("dec-file").add(new Option(decFile, decFile));
  $("dec-file").value = decFile;
};
$("dec-add").onclick = () => { if (!syncModel()) return; decList.push(newSpec()); decIdx = decList.length - 1; renderDecoderForm(); };
$("dec-del").onclick = () => {
  if (!decList.length || !confirm(`Delete decoder "${decList[decIdx].name}" from this file?`)) return;
  decList.splice(decIdx, 1); decIdx = Math.max(0, decIdx - 1); renderDecoderForm();
};
$("dec-addrow").onclick = () => { if (!syncModel() || !decList[decIdx]) return; decList[decIdx].fields.push({ name: "field" + (decList[decIdx].fields.length + 1), type: "UINT" }); renderDecoderForm(); };
$("dec-addskip").onclick = () => { if (!syncModel() || !decList[decIdx]) return; decList[decIdx].fields.push({ skip: 2 }); renderDecoderForm(); };
$("dec-table").addEventListener("change", (e) => { if (e.target.dataset?.k === "type") e.target.title = typeHelp(e.target.value); });
$("dec-table").onclick = (e) => {
  const a = e.target.dataset?.a; if (!a || !syncModel()) return;
  const tr = e.target.closest("tr"), i = tr.sectionRowIndex, f = decList[decIdx].fields;
  if (a === "del") f.splice(i, 1); else if (a === "up" && i > 0) [f[i - 1], f[i]] = [f[i], f[i - 1]];
  else if (a === "down" && i < f.length - 1) [f[i + 1], f[i]] = [f[i], f[i + 1]];
  renderDecoderForm();
};
/* The bottom row of the table: describe a field once, say how many, and add them all. */
const TYPE_HELP = {
  BOOL: "BOOL = 1 BYTE (a whole byte, 0 = false, anything else = true). Eight BOOLs use eight bytes.",
  BIT: "BIT = 1 BIT. Consecutive BITs pack 8 per byte: the first 8 are byte 0, the next 8 byte 1 ...",
  SINT: "SINT = signed 8-bit number (1 byte)", USINT: "USINT = unsigned 8-bit number (1 byte)", BYTE: "BYTE = 8 bits as a number (1 byte)",
  INT: "INT = signed 16-bit (2 bytes)", UINT: "UINT = unsigned 16-bit (2 bytes)", WORD: "WORD = 16 bits (2 bytes)",
  DINT: "DINT = signed 32-bit (4 bytes)", UDINT: "UDINT = unsigned 32-bit (4 bytes)", DWORD: "DWORD = 32 bits (4 bytes)",
  LINT: "LINT = signed 64-bit (8 bytes)", ULINT: "ULINT = unsigned 64-bit (8 bytes)", LWORD: "LWORD = 64 bits (8 bytes)",
  REAL: "REAL = 32-bit float (4 bytes)", LREAL: "LREAL = 64-bit float (8 bytes)",
};
const typeHelp = (t) => TYPE_HELP[t] || t;
function buildGenerator() {
  const g = $("dec-gen"); g.innerHTML = "";
  const tr = document.createElement("tr"); tr.className = "gen";
  const cell = (html, cls) => { const td = document.createElement("td"); td.innerHTML = html; if (cls) td.className = cls; tr.append(td); return td; };
  cell("new", "n");
  cell('<input data-g="name" value="in_1" title="Name of the first generated field">');
  cell(`<select data-g="type" title="${esc(typeHelp("BIT"))}">${TYPES.map((t) => `<option ${t === "BIT" ? "selected" : ""} title="${esc(typeHelp(t))}">${t}</option>`).join("")}</select>`);
  for (const k of ["count", "offset", "scale", "unit", "enum", "bits"]) cell(`<input data-g="${k}" placeholder="${k === "count" ? "1" : k === "offset" ? "auto" : ""}">`);
  cell(`× <input data-g="n" value="8" size="3" title="How many fields to create"> <select data-g="mode" title="Names of the new fields"><option value="counter">add counter</option><option value="copy">copy the name</option></select> <button id="gen-add" class="primary">Add fields</button>`, "act");
  g.append(tr);
  tr.querySelector('[data-g=type]').onchange = (e) => { e.target.title = typeHelp(e.target.value); };
  $("gen-add").onclick = generateFields;
}
function generateFields() {
  const v = (k) => $("dec-gen").querySelector(`[data-g="${k}"]`).value.trim();
  try {
    if (!syncModel()) return;
    const n = Number(v("n")); if (!Number.isInteger(n) || n < 1 || n > 512) throw new Error("how many: a whole number from 1 to 512");
    const base = { name: v("name") || "field", type: v("type") };
    const cnt = v("count"); if (cnt !== "" && cnt !== "1") base.count = cnt === "rest" ? "rest" : Number(cnt);
    if (base.count !== undefined && base.count !== "rest" && !(base.count >= 1)) throw new Error(`count "${cnt}" is not a whole number`);
    for (const k of ["scale", "unit"]) { const x = v(k); if (x !== "") base[k] = k === "scale" ? Number(x) : x; }
    if (base.scale !== undefined && Number.isNaN(base.scale)) throw new Error("scale is not a number");
    for (const k of ["enum", "bits"]) { const x = textToPairs(v(k)); if (x) base[k] = x; }
    const m = /^(.*?)(\d+)$/.exec(base.name), mode = v("mode");
    const out = [];
    for (let k = 0; k < n; k++) {
      const f = JSON.parse(JSON.stringify(base));
      if (k === 0 && v("offset") !== "") f.offset = /^\d+$/.test(v("offset")) ? Number(v("offset")) : v("offset");   // only the first one is placed; the rest follow it
      if (mode === "counter") f.name = m ? m[1] + String(Number(m[2]) + k).padStart(m[2].length, "0") : `${base.name}_${k + 1}`;
      out.push(f);
    }
    decList[decIdx].fields.push(...out);
    renderDecoderForm(); setMsg(`${n} field(s) added`);
    const tb = $("dec-table").parentElement; tb.scrollTop = tb.scrollHeight;
  } catch (e) { setMsg(e.message, true); }
}
buildGenerator();
const COLS = ["name", "type", "count", "offset", "scale", "unit", "enum", "bits"];
$("dec-table").addEventListener("paste", (e) => {
  if (e.target.closest("tfoot")) return;
  const k0 = COLS.indexOf(e.target.dataset?.k), text = e.clipboardData?.getData("text") || "";
  if (k0 < 0 || !/[\t\n]/.test(text.replace(/\r?\n$/, ""))) return;          // a plain one-cell paste: let the browser do it
  e.preventDefault();
  if (!syncModel()) return;
  const rows = text.replace(/\r/g, "").replace(/\n$/, "").split("\n").map((l) => l.split("\t"));
  const fields = decList[decIdx].fields, r0 = e.target.closest("tr").sectionRowIndex;
  while (fields.length < r0 + rows.length) fields.push({ name: "", type: "UINT" });
  renderDecoderForm();
  const trs = $("dec-table").tBodies[0].rows;
  rows.forEach((cells, ri) => cells.forEach((v, ci) => {
    const inp = trs[r0 + ri]?.querySelector(`[data-k="${COLS[k0 + ci]}"]`);
    if (!inp) return;
    v = v.trim();
    if (inp.tagName === "SELECT") { const o = [...inp.options].find((x) => x.value.toUpperCase() === v.toUpperCase()); if (o) inp.value = o.value; else if (v) setMsg(`row ${r0 + ri + 1}: unknown type "${v}"`, true); }
    else inp.value = v;
  }));
  if (syncModel()) { renderDecoderForm(); setMsg(`pasted ${rows.length} row(s)`); scheduleTest(); }
});
$("dec-table").addEventListener("keydown", (e) => {                       // Tab out of the last cell adds a row
  if (e.key !== "Tab" || e.shiftKey || !e.target.dataset?.k || e.target.closest("tfoot")) return;
  const tr = e.target.closest("tr");
  if (tr.nextElementSibling || e.target.dataset.k !== "bits") return;
  if (!syncModel()) return;
  decList[decIdx].fields.push({ name: "field" + (decList[decIdx].fields.length + 1), type: "UINT" }); e.preventDefault();
  renderDecoderForm(); $("dec-table").tBodies[0].lastElementChild.querySelector('[data-k="name"]').focus();
});
const countBool = (fs) => fs.reduce((n, f) => n + (f.type === "BOOL" ? (f.count === "rest" ? 2 : f.count || 1) : 0) + (f.fields ? countBool(f.fields) : 0), 0);
function boolToBit(fs) { let n = 0; for (const f of fs) { if (f.type === "BOOL") { f.type = "BIT"; n++; } if (f.fields) n += boolToBit(f.fields); } return n; }
$("dec-bool2bit").onclick = () => {
  if (!syncModel()) return;
  const n = boolToBit(decList[decIdx].fields);
  setMsg(n ? `${n} BOOL row(s) are now BIT: packed 8 per byte, not one byte each. Check the bit grid below, then save.` : "no BOOL rows in this decoder");
  renderDecoderForm();
};
$("dec-copy").onclick = async () => {
  if (!syncModel()) return;
  const text = decList[decIdx].fields.map((f) => "skip" in f ? `skip\t${f.skip}` :
    [f.name, f.type || "(struct)", f.count ?? "", f.offset ?? "", f.scale ?? "", f.unit ?? "", pairsToText(f.enum), pairsToText(f.bits)].join("\t")).join("\n");
  try { await navigator.clipboard.writeText(text); setMsg("table copied (tab-separated)"); } catch { $("dec-text").hidden = false; $("dec-text").value = text; $("dec-text").select(); setMsg("copy it from the box below", true); }
};
$("dec-json").onchange = (e) => {
  if (e.target.checked) {                       // table -> JSON
    if (!syncModel()) { e.target.checked = false; return; }
    decJsonMode = true; $("dec-text").value = fileText();
  } else {                                      // JSON -> table
    try {
      const j = JSON.parse($("dec-text").value), prev = decList; decList = Array.isArray(j) ? j : [j]; decIdx = Math.min(decIdx, decList.length - 1);
      decList.forEach((x, i) => { if (prev.length === decList.length && origNames.get(prev[i])) origNames.set(x, origNames.get(prev[i])); });
    }
    catch (err) { setMsg("invalid JSON: " + err.message, true); e.target.checked = true; return; }
    decJsonMode = false; setMsg("");
  }
  $("dec-text").hidden = !decJsonMode; renderDecoderForm();
};
async function saveDecoderFile() {
  if (!decFile) { setMsg("use New file first", true); return false; }
  let text;
  if (decJsonMode) text = $("dec-text").value; else { if (!syncModel()) return false; text = fileText(); }
  try {
    const d = await api("PUT", "/api/decoders/files/" + encodeURIComponent(decFile), { text });
    let note = "";
    for (const x of decList) {                                   // keep assignments of renamed decoders
      const old = origNames.get(x);
      if (old && x.name && old !== x.name) { const r = await post("/api/decoders/rename", { old, new: x.name }); if (r.updated) note += `; ${r.updated} assignment(s) follow the new name`; }
      origNames.set(x, x.name);
    }
    setMsg(`saved ${decFile}: ${d.decoders.length} decoder(s) active` + note + (d.errors.length ? "; errors: " + d.errors.join("; ") : ""), d.errors.length > 0);
    if (!decJsonMode) $("dec-text").value = text;
    savedText = decJsonMode ? JSON.stringify([].concat(JSON.parse(text)), null, 2) : text;
    renderDecoderForm();
    for (const h of devices.keys()) syncTags(h);                 // tree tags show the new decoder name
    refreshUsage();
    if (cur) refreshAttribute();
    return true;
  } catch (e) { setMsg(e.message, true); return false; }
}
$("dec-save").onclick = saveDecoderFile;
$("dec-reload").onclick = async () => {
  const d = await post("/api/decoders/reload"); await loadDecoderFiles(decFile);
  setMsg(`${d.decoders.length} decoder(s) loaded` + (d.errors.length ? "; errors: " + d.errors.join("; ") : ""), d.errors.length > 0);
  if (cur) refreshAttribute();
};
/* ---- test on a device attribute, and assign (one decoder can serve many attributes) ---- */
const tmsg = (t, err) => { $("t-msg").textContent = t; $("t-msg").className = "msg " + (t ? (err ? "err" : "ok") : ""); };
function fillTestTargets() {
  $("t-host").innerHTML = [...devices.keys()].map((h) => `<option>${esc(h)}</option>`).join("");
  const seenAttrs = [...nodes.values()].filter((n) => n.spec.kind === "attr");
  $("t-pick").innerHTML = `<option value="">${seenAttrs.length ? "pick an attribute seen in the tree…" : "(expand the tree to pick attributes)"}</option>` +
    seenAttrs.map((n) => { const s = n.spec; return `<option value="${esc(JSON.stringify([s.host, s.classId, s.inst, s.attr]))}">${esc(s.host)}  ${s.classId}/${s.inst}/${s.attr ?? "all"}${s.custom ? "  " + esc(s.custom) : ""}</option>`; }).join("");
  if (cur) setTarget(cur.host, cur.classId, cur.inst, cur.attr);
  else if (selectedHost) $("t-host").value = selectedHost;
}
function setTarget(host, c, i, a) {
  if ([...$("t-host").options].some((o) => o.value === host)) $("t-host").value = host;
  $("t-class").value = c; $("t-inst").value = i; $("t-attr").value = a ?? "all";
}
$("t-pick").onchange = (e) => { if (e.target.value) { const [h, c, i, a] = JSON.parse(e.target.value); setTarget(h, c, i, a); } };
$("t-use").onclick = () => { if (cur) setTarget(cur.host, cur.classId, cur.inst, cur.attr); else tmsg("select an attribute in the tree first", true); };
function testTarget() {
  const host = $("t-host").value, c = Number($("t-class").value), i = Number($("t-inst").value), at = $("t-attr").value.trim().toLowerCase();
  if (!host) throw new Error("connect to a device first");
  if (!Number.isInteger(c) || !Number.isInteger(i) || c < 0 || i < 0 || $("t-class").value.trim() === "" || $("t-inst").value.trim() === "") throw new Error("class and instance must be numbers");
  if (!(at === "all" || /^\d+$/.test(at))) throw new Error('attribute: a number or "all"');
  return { host, c, i, attr: at === "all" ? null : Number(at), key: `${c}/${i}/${at}` };
}
/* ---- live test: decode live device bytes (or typed sample bytes) with the decoder as it is in the editor, unsaved ---- */
let testBytes = [], testTimer = null, testDebounce = null, testSeq = 0;
const testSource = () => document.querySelector('input[name="t-src"]:checked').value;
const hexByte = (b) => b.toString(16).padStart(2, "0");
const parseHexBytes = (t) => {
  const toks = t.trim().split(/[\s,;]+/).filter(Boolean);
  return toks.map((x) => { const h = x.replace(/^0x/i, ""); if (!/^[0-9a-f]{1,2}$/i.test(h)) throw new Error(`"${x}" is not a hex byte`); return parseInt(h, 16); });
};
function currentSpec() {
  if (decJsonMode) {
    const j = JSON.parse($("dec-text").value);
    return (Array.isArray(j) ? j[decIdx] : j);
  }
  formToModel(); return decList[decIdx];
}
function scheduleTest() { clearTimeout(testDebounce); testDebounce = setTimeout(runTest, 150); }
async function readLive() {
  const t = testTarget();
  const r = await get(`/api/read?${hq(t.host)}&class_id=${t.c}&instance=${t.i}` + (t.attr != null ? `&attribute=${t.attr}` : ""));
  if (!r.ok) throw new Error(`device answered ${r.status_text}`);
  testBytes = r.raw.slice(); tmsg(`${r.size} bytes from ${t.host} ${t.key}, ${new Date().toLocaleTimeString()}`);
}
/** Refresh the bytes (live: from the device) and redraw bit grid + decoded preview. */
async function runTest(fresh) {
  const box = $("dec-previewbox"), mine = ++testSeq;
  try {
    if (!$("dlg-decoders").open) return;
    if (testSource() === "live") { if (fresh !== false) await readLive(); }
    else { testBytes = parseHexBytes($("t-hex").value); tmsg(`${testBytes.length} sample byte(s)`); }
    if (mine !== testSeq) return;
    const spec = currentSpec(); if (!spec) { box.innerHTML = ""; drawBits({}); return; }
    if ($("dec-msg").classList.contains("err")) setMsg("");     // an old error is gone once the table parses; keep ok-messages (saved, added...)
    const p = await post("/api/decoders/preview", { spec, data: testBytes.map(hexByte).join(" ") });
    if (mine !== testSeq) return;
    const owners = {}; (function walk(fs) { for (const f of fs) { if (f.editable && f.bit != null) owners[`${f.offset}.${f.bit}`] = f.name; walk(f.children || []); } })(p.fields);
    drawBits(owners);
    const nb = countBool(spec.fields || []);
    box.innerHTML = (nb > 1 ? `<div class="vrow warn"><div class="vname" style="--d:0">hint</div><div>${nb} BOOL fields: each BOOL is a <b>whole byte</b>. For flags packed 8 per byte use type BIT (button "BOOL → BIT").</div></div>` : "") +
      renderFields(p.fields, 0, false) + (p.error ? `<div class="vrow warn"><div class="vname" style="--d:0">decoder</div><div>${esc(p.error)}</div></div>` : "") +
      (p.leftover ? `<div class="vrow"><div class="vname" style="--d:0">undecoded bytes</div><div class="vval">${esc(p.leftover)}</div></div>` : "");
  } catch (e) {
    if (mine !== testSeq) return;
    tmsg(e.message, true); box.innerHTML = "";
    if (testSource() === "live") stopTest();
  }
}
/** The bytes as bit checkboxes (bit 0 on the left, the order BIT fields are packed in). Editable for sample bytes. */
function drawBits(owners) {
  const live = testSource() === "live", g = $("t-bits");
  if (!testBytes.length) { g.innerHTML = ""; return; }
  let h = `<div class="bg"><span></span>${[0, 1, 2, 3, 4, 5, 6, 7].map((b) => `<span class="h">bit ${b}</span>`).join("")}<span></span>`;
  testBytes.forEach((v, i) => {
    h += `<span class="by">byte ${i}</span>`;
    for (let b = 0; b < 8; b++) h += `<span class="${v >> b & 1 ? "on" : ""}"><input type="checkbox" data-by="${i}" data-bi="${b}" ${v >> b & 1 ? "checked" : ""} ${live ? "disabled" : ""} title="${esc(owners[`${i}.${b}`] || "no BIT field here")}"></span>`;
    h += `<span class="by">${hexByte(v)}</span>`;
  });
  g.innerHTML = h + "</div>";
}
$("t-bits").addEventListener("change", (e) => {
  const i = Number(e.target.dataset.by), b = Number(e.target.dataset.bi); if (Number.isNaN(i)) return;
  testBytes[i] = e.target.checked ? testBytes[i] | 1 << b : testBytes[i] & ~(1 << b) & 0xff;
  $("t-hex").value = testBytes.map(hexByte).join(" "); runTest();
});
function stopTest() { clearInterval(testTimer); testTimer = null; $("t-auto").checked = false; }
function setTestMode() {
  const live = testSource() === "live";
  $("t-live-ctl").hidden = !live; $("t-hex").hidden = live;
  if (!live) { stopTest(); if (!$("t-hex").value.trim() && testBytes.length) $("t-hex").value = testBytes.map(hexByte).join(" "); }
  runTest();
}
document.querySelectorAll('input[name="t-src"]').forEach((r) => r.onchange = setTestMode);
$("t-hex").oninput = scheduleTest;
$("t-read").onclick = () => runTest();
$("t-auto").onchange = (e) => { clearInterval(testTimer); testTimer = e.target.checked ? setInterval(() => runTest(), 500) : null; };
$("t-freeze").onclick = () => { if (!testBytes.length) { tmsg("read the attribute first", true); return; } $("t-hex").value = testBytes.map(hexByte).join(" "); document.querySelector('input[name="t-src"][value="sample"]').checked = true; setTestMode(); };
for (const id of ["t-host", "t-class", "t-inst", "t-attr", "t-pick", "t-use"]) $(id).addEventListener("change", () => { if (testSource() === "live") runTest(); });
$("t-use").addEventListener("click", () => { if (testSource() === "live") runTest(); });
for (const id of ["dec-form", "dec-text"]) { $(id).addEventListener("input", scheduleTest); $(id).addEventListener("change", scheduleTest); }
$("dlg-decoders").addEventListener("close", stopTest);
$("t-assign").onclick = async () => {
  let t; try { t = testTarget(); } catch (e) { tmsg(e.message, true); return; }
  if (!(await saveDecoderFile())) return;                          // assign the saved version, under its current name
  const name = decList[decIdx].name;
  try {
    await post("/api/profile/assign", { host: t.host, key: t.key, decoder: name });
    uiLog("info", `[${t.host}] ${t.key} now uses decoder "${name}"`);
    tmsg(`"${name}" assigned to ${t.host} ${t.key}`);
    delete decoderChoice[`${t.host}|${t.key}`];
    await syncTags(t.host); refreshUsage(); if (cur) refreshAttribute();
  } catch (e) { tmsg(e.message, true); }
};
async function refreshUsage() {
  const box = $("t-usage"), name = decList[decIdx]?.name;
  if (!name) { box.innerHTML = ""; return; }
  try {
    const { uses } = await get("/api/decoders/usage?name=" + encodeURIComponent(name));
    box.innerHTML = uses.length ? "" : '<span class="dim">nowhere yet</span>';
    for (const u of uses) {
      const row = document.createElement("div"); row.className = "u";
      const n = nodes.get(nodeId(u.host, u.key));
      row.innerHTML = `<code>${esc(u.host)}  ${esc(u.key)}</code><span class="dim">${esc(n?.spec.custom || "")}</span><button>remove</button>`;
      row.querySelector("button").onclick = async () => { await post("/api/profile/assign", { host: u.host, key: u.key, decoder: null }); delete decoderChoice[`${u.host}|${u.key}`]; await syncTags(u.host); refreshUsage(); if (cur) refreshAttribute(); };
      box.append(row);
    }
  } catch { box.innerHTML = ""; }
}
/** Recompute the ◆ tags of the loaded instance/attribute nodes of a device from its saved assignments. */
async function syncTags(host) {
  const p = await get(`/api/profile?${hq(host)}`), a = Object.fromEntries(p.entries.filter((e) => e.decoder).map((e) => [e.key, e.decoder]));
  for (const n of nodes.values()) {
    const sp = n.spec; if (sp.host !== host) continue;
    if (sp.kind !== "attr") continue;
    sp.tag = a[sp.key] || ""; n.paint();
  }
}

/* ---------- panel resizing ---------- */
function drag(splitId, onMove) {
  $(splitId).onmousedown = (e) => {
    e.preventDefault();
    const mv = (ev) => onMove(ev), up = () => { removeEventListener("mousemove", mv); removeEventListener("mouseup", up); };
    addEventListener("mousemove", mv); addEventListener("mouseup", up);
  };
}
drag("split-v", (e) => { $("pane-tree").style.width = Math.max(150, e.clientX) + "px"; });
drag("split-h", (e) => { $("pane-log").style.height = Math.max(60, innerHeight - e.clientY) + "px"; });

/* ---------- start ---------- */
get("/api/state").then(applyState).catch((e) => uiLog("error", e.message));
