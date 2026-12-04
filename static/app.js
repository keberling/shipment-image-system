const $ = (id) => document.getElementById(id);

const feed = $("feed");
const viewport = $("viewport");
const overlay = $("overlay");
const roiBox = $("roi");
const hitBox = $("hit");
const dragBox = $("drag");
const panel = $("panel");
const dock = $("dock");
const banner = $("banner");
const modal = $("modal");
const demoBar = $("demo-bar");

let state = null;
let uiMode = "packing";

function showingTraining() {
  return uiMode === "training" || Boolean(state && state.training);
}
let calibrating = false;
let quadPoints = [];
let drag = null;
let seenItems = new Set();
let primed = false;
let shotKey = "";
let shots = [];
let lastPanel = "";
let lastDock = "";
let lastDemo = "";
let muted = localStorage.getItem("sis-mute") === "1";
let audioCtx = null;

feed.src = "/api/stream";
viewport.addEventListener("click", (event) => {
  if (calibrating || event.target.closest("button")) return;
  showInspect();
});
document.addEventListener("submit", async (event) => {
  const form = event.target;
  if (!form || form.id !== "cam-form") return;
  event.preventDefault();
  const data = new FormData(form);
  const body = {};
  if (String(data.get("focus") || "") !== "") body.focus = Number(data.get("focus"));
  if (String(data.get("exposure") || "") !== "") body.exposure = Number(data.get("exposure"));
  if (String(data.get("white_balance") || "") !== "") body.white_balance = Number(data.get("white_balance"));
  await act("/api/camera/controls", { method: "POST", body: JSON.stringify(body) });
});

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

async function api(path, options) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const text = await response.text();
  let body = null;
  if (text) {
    try { body = JSON.parse(text); } catch { body = { detail: text }; }
  }
  if (!response.ok) {
    const detail = body && body.detail ? body.detail : `Request failed (${response.status})`;
    throw new Error(typeof detail === "string" ? detail : "Request failed");
  }
  return body;
}

function beep(ok) {
  if (muted) return;
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return;
  if (!audioCtx) audioCtx = new Ctx();
  const osc = audioCtx.createOscillator();
  const gain = audioCtx.createGain();
  osc.frequency.value = ok ? 880 : 196;
  osc.connect(gain);
  gain.connect(audioCtx.destination);
  const now = audioCtx.currentTime;
  gain.gain.setValueAtTime(0.05, now);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.15);
  osc.start(now);
  osc.stop(now + 0.16);
}

function age(iso) {
  if (!iso) return "";
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return "";
  const seconds = Math.max(0, (Date.now() - then) / 1000);
  if (seconds < 8) return "just now";
  if (seconds < 60) return `${Math.round(seconds)}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  return `${Math.round(seconds / 3600)}h ago`;
}

let lastToast = "";
function setBanner(message) {
  const text = message && message.text ? String(message.text) : "";
  if (text === lastToast) return;
  lastToast = text;
  if (!text) return;
  const host = $("toasts");
  if (!host) return;
  const el = document.createElement("div");
  el.className = `toast ${message.level || "info"}`;
  el.textContent = text;
  host.appendChild(el);
  requestAnimationFrame(() => el.classList.add("in"));
  setTimeout(() => {
    el.classList.remove("in");
    setTimeout(() => el.remove(), 240);
  }, 4200);
}

function showModal(html) {
  modal.innerHTML = `<div class="sheet" role="dialog">${html}</div>`;
  modal.hidden = false;
  const field = modal.querySelector("input");
  if (field) field.focus();
}

function closeModal() {
  modal.hidden = true;
  modal.innerHTML = "";
}

modal.addEventListener("click", (event) => {
  if (event.target === modal) closeModal();
});

async function act(path, options) {
  try {
    await api(path, options);
    await refresh();
  } catch (error) {
    setBanner({ text: error.message, level: "warn" });
  }
}

function layoutFrame() {
  if (!state) return;
  const ratio = state.frame.width / state.frame.height;
  viewport.style.setProperty("--ar", String(ratio));
  const roi = state.roi;
  if (roi) {
    roiBox.hidden = false;
    roiBox.style.left = `${roi.x * 100}%`;
    roiBox.style.top = `${roi.y * 100}%`;
    roiBox.style.width = `${roi.w * 100}%`;
    roiBox.style.height = `${roi.h * 100}%`;
  }
  const hit = state.hit;
  if (hit) {
    hitBox.hidden = false;
    hitBox.className = `hit ${state.hit_status || ""}`;
    const score = state.hit_score == null ? 0 : Math.max(0, Math.min(1, Number(state.hit_score)));
    hitBox.style.setProperty("--score", String(score));
    hitBox.style.left = `${hit.x * 100}%`;
    hitBox.style.top = `${hit.y * 100}%`;
    hitBox.style.width = `${hit.w * 100}%`;
    hitBox.style.height = `${hit.h * 100}%`;
  } else {
    hitBox.hidden = true;
  }
}

function phaseLabel(phase, watching) {
  if (phase === "hand") return "Hand detected, waiting...";
  if (phase === "analyzing") return "Analyzing";
  if (state && state.training) {
    if (phase === "motion") return "Turn it";
    if (phase === "settling") return "Hold still";
    if (state.training.status) return state.training.status;
    return "Ready to capture";
  }
  if (!watching) return "Not watching";
  if (phase === "motion") return "Hand in frame";
  if (phase === "settling") return "Hold still";
  if (phase === "watching") return "Watching";
  return "Idle";
}

const SIDES = ["Top", "Bottom", "Front", "Back", "Left", "Right", "Tilt", "Tilt"];
const fpsHist = [];
const countHist = [];

function pushHist(list, value) {
  list.push(Number(value) || 0);
  if (list.length > 28) list.shift();
}

function sparkline(list) {
  if (list.length < 2) return "";
  const max = Math.max(...list, 1);
  const width = 88;
  const height = 28;
  const points = list.map((value, index) => {
    const x = (index / (list.length - 1)) * width;
    const y = height - (value / max) * (height - 3) - 1;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
  return `<svg class="spark" viewBox="0 0 ${width} ${height}" aria-hidden="true"><polyline points="${points}" /></svg>`;
}

function coverageSvg(shots) {
  const count = Math.max(0, Math.min(SIDES.length, Number(shots) || 0));
  const radius = 46;
  const cx = 56;
  const cy = 56;
  const gap = 0.08;
  const arcs = SIDES.map((_, index) => {
    const a0 = -Math.PI / 2 + index * (Math.PI * 2 / SIDES.length) + gap;
    const a1 = -Math.PI / 2 + (index + 1) * (Math.PI * 2 / SIDES.length) - gap;
    const p0 = [cx + radius * Math.cos(a0), cy + radius * Math.sin(a0)];
    const p1 = [cx + radius * Math.cos(a1), cy + radius * Math.sin(a1)];
    const color = index < count ? "#3cefff" : "rgba(255,255,255,0.12)";
    return `<path d="M ${p0[0].toFixed(1)} ${p0[1].toFixed(1)} A ${radius} ${radius} 0 0 1 ${p1[0].toFixed(1)} ${p1[1].toFixed(1)}" fill="none" stroke="${color}" stroke-width="8" stroke-linecap="round" />`;
  }).join("");
  return `<svg viewBox="0 0 112 112" aria-hidden="true">${arcs}<text x="56" y="60" text-anchor="middle" fill="#f4f7fb" font-size="16" font-family="Inter, sans-serif">${count}/${SIDES.length}</text></svg>`;
}

function renderChrome() {
  const trainingOn = uiMode === "training" || Boolean(state && state.training && uiMode !== "lab");
  $("mode-pack").classList.toggle("is-on", !trainingOn && uiMode !== "lab");
  $("mode-train").classList.toggle("is-on", trainingOn);
  const cam = state.camera === "synthetic"
    ? "Demo feed"
    : `${(state.camera_backend || "camera").toUpperCase()} ${state.camera_index ?? ""}`.trim();
  $("cam-chip").textContent = state.camera_ok ? cam : "No camera";
  const modelBanner = $("model-banner");
  if (modelBanner) {
    const missing = state.model_ready === false;
    modelBanner.hidden = !missing;
    modelBanner.textContent = missing ? "Recognition model not loaded" : "";
  }
  $("version").textContent = state.version ? `v${state.version}` : "";
  $("fps").textContent = state.fps ? `${state.fps.toFixed(0)} fps` : "– fps";
  const phase = $("phase");
  phase.textContent = phaseLabel(state.phase, state.watching);
  phase.className = `phase ${state.phase || ""}`;
  const lat = state.latency || {};
  const p50 = state.latency_p50 != null ? ` · recent ${state.latency_p50.toFixed(0)} ms` : "";
  const provider = state.provider ? ` · ${state.provider}` : "";
  const stages = state.stages || lat;
  $("latency").textContent = stages.frame_ms || lat.total_ms
    ? `hands ${(stages.hands_ms || 0).toFixed(0)} · scene ${(stages.scene_ms || lat.detect_ms || 0).toFixed(0)} · embed ${(stages.embed_ms || 0).toFixed(0)} · match ${(stages.match_ms || 0).toFixed(0)} · verify ${(stages.verify_ms || 0).toFixed(0)} · frame ${(stages.frame_ms || lat.total_ms || 0).toFixed(0)} ms${p50}${provider}`
    : `${state.model || "Recognition"} on ${state.provider || "CPU"} · runs when an item settles`;
  const health = $("health");
  if (health) {
    const gpu = (state.providers && state.providers.gpu) || {};
    const gpuLabel = gpu.cuda12 ? `GPU ${gpu.driver || ""}` : (gpu.driver ? `CPU · driver ${gpu.driver}` : (state.provider || "CPU"));
    const loop = Number(stages.loop_ms || lat.total_ms || 0);
    const cap = state.capture || {};
    const mode = cap.width ? `${cap.width}×${cap.height} ${cap.pixel_format || ""}`.trim() : "camera";
    const capFps = cap.fps ? `${cap.fps} fps` : (state.fps ? `${state.fps.toFixed(0)} fps` : "– fps");
    const runtime = state.runtime || (state.provider === "CUDA" ? "GPU" : "CPU");
    const onGpu = runtime === "GPU" || state.provider === "CUDA";
    const gpuShort = onGpu ? "GPU" : (String(runtime).toLowerCase().includes("fallback") ? "CPU fallback" : "CPU");
    health.innerHTML = `
      <span class="pill" title="${esc(mode)}"><i class="dot ${state.camera_ok ? "live" : "dead"}"></i>${esc(mode)}</span>
      <span class="pill"><i class="dot live"></i>${esc(capFps)}</span>
      <span class="pill">${esc(loop.toFixed(0))} ms</span>
      <span class="pill" title="${esc(runtime)}"><i class="dot ${onGpu ? "live" : ""}"></i>${esc(gpuShort)}</span>`;
  }
  const session = state.session || {};
  pushHist(fpsHist, state.fps || 0);
  pushHist(countHist, session.lines || (state.box && state.box.active_count) || 0);
  const stats = $("stats");
  if (stats) {
    stats.innerHTML = `<div class="stats">
      <article><strong>${esc(session.items_per_min ?? 0)}</strong><span>items/min</span>${sparkline(countHist)}</article>
      <article><strong>${esc(session.minutes ?? 0)}</strong><span>minutes</span>${sparkline(fpsHist)}</article>
      <article><strong>${esc(session.unsure ?? 0)}</strong><span>unsure</span></article>
      <article><strong>${esc(session.named ?? 0)}</strong><span>named</span></article>
    </div>`;
  }
  viewport.classList.toggle("is-watch", Boolean(state.watching) && state.phase !== "hand");
  reportPreviewSize();
  viewport.classList.toggle("hand-in", Boolean(state.hands_in_frame));
  $("mute").textContent = muted ? "Sound off" : "Sound on";
  $("mute").setAttribute("aria-pressed", muted ? "true" : "false");
  $("cal-hint").hidden = !calibrating;
  overlay.classList.toggle("calibrating", calibrating);
  setBanner(state.message);
  layoutFrame();
  noteNewItems();
}

function renderDemo() {
  const flag = state && state.demo ? "yes" : "no";
  if (!state) return;
  demoBar.hidden = !state.demo;
  if (flag === lastDemo) return;
  lastDemo = flag;
  demoBar.innerHTML = state.demo ? `
      <button type="button" class="primary" data-act="demo-play">Play packing demo</button>
      <button type="button" data-act="demo-samples">Load sample catalog</button>
      <button type="button" data-act="place" data-name="Northline Amber Jar">Place amber jar</button>
      <button type="button" data-act="place" data-name="Northline Navy Mailer">Place navy mailer</button>
      <button type="button" data-act="place" data-name="Harbor Red Bottle">Place red bottle</button>
      <button type="button" data-act="place" data-name="Cedar Tea Tin">Place cedar tea</button>
      <button type="button" data-act="place" data-name="unknown">Place unknown item</button>
      <button type="button" data-act="hand">Wave a hand</button>
    ` : "";
}

function noteNewItems() {
  const items = (state.box && state.box.items) || [];
  if (!primed) {
    items.forEach((item) => seenItems.add(item.id));
    primed = true;
    return;
  }
  for (const item of items) {
    if (seenItems.has(item.id)) continue;
    seenItems.add(item.id);
    beep(item.status === "matched" || item.status === "confirmed" || item.status === "corrected");
  }
}

function itemRow(item) {
  const score = item.score == null ? "" : `score ${item.score.toFixed(2)}`;
  const alt = item.alt_name && item.status === "low_confidence"
    ? ` · also ${esc(item.alt_name)}`
    : "";
  const from = item.corrected_from_name ? ` · was ${esc(item.corrected_from_name)}` : "";
  const ms = item.latency_ms != null ? ` · ${item.latency_ms.toFixed(0)} ms` : "";
  const thumb = item.crop ? `<img src="${esc(item.crop)}" alt="" />` : `<img alt="" />`;
  let actions = "";
  if (item.status !== "dismissed") {
    if (item.status === "unknown") {
      const guesses = (item.candidates || []).slice(0, 3).map((cand) => `
        <button type="button" class="primary" data-act="assign" data-item="${item.id}" data-id="${cand.product_id}">
          Use ${esc(cand.name)} (${Number(cand.score).toFixed(2)})
        </button>`).join("");
      actions = `
        ${guesses}
        <button type="button" data-act="train-item" data-id="${item.id}">Train it</button>
        <button type="button" data-act="dismiss" data-id="${item.id}">Dismiss</button>`;
    } else if (item.status === "low_confidence") {
      actions = `
        <button type="button" class="primary" data-act="confirm" data-id="${item.id}">Confirm</button>
        <button type="button" data-act="wrong" data-id="${item.id}">Wrong item</button>
        <button type="button" data-act="dismiss" data-id="${item.id}">Remove</button>`;
    } else {
      actions = `
        <button type="button" data-act="wrong" data-id="${item.id}">Wrong item</button>
        <button type="button" data-act="dismiss" data-id="${item.id}">Remove</button>`;
    }
  }
  return `
    <article class="line ${esc(item.status)}">
      ${thumb}
      <div>
        <div class="who">${esc(item.display_name)}</div>
        <div class="meta">${esc(item.status === "low_confidence" ? "Unrecognized, confirm" : item.status === "unknown" ? "Unrecognized" : item.status.replaceAll("_", " "))} · ${score}${alt}${from}${ms} · ${esc(age(item.created_at))}</div>
        <div class="row-actions">${actions}</div>
      </div>
    </article>`;
}

function setupCard() {
  if (!state || state.setup_done) return "";
  const camera = state.camera === "webcam" ? "Camera selected." : "Choose the webcam that looks into the box.";
  const region = state.roi_set ? "Box region saved." : "Drag a rectangle on the inside floor of the carton.";
  const trained = state.product_count ? "At least one product is trained." : "Train the first product (about a minute).";
  return `
    <section class="setup">
      <h2>First-time setup</h2>
      <ol>
        <li>${esc(camera)}</li>
        <li>${esc(region)}</li>
        <li>${esc(trained)}</li>
      </ol>
      <div class="row-actions">
        <button type="button" data-act="cameras">Choose camera</button>
        <button type="button" data-act="cal">Mark box region</button>
        <button type="button" data-act="go-train">Train a product</button>
        <button type="button" class="primary" data-act="setup-done">Finish setup</button>
      </div>
    </section>`;
}

const seenCards = new Set();
function inventoryHtml(box) {
  const rows = box.inventory || [];
  if (!rows.length) return `<div class="empty-state"><h2>Nothing in the box</h2><p>Put one trained item in, then take your hand all the way out.</p></div>`;
  return `<div class="lines">${rows.map((item) => {
    const fresh = !seenCards.has(item.id);
    seenCards.add(item.id);
    const score = item.score == null ? 0 : Math.max(0, Math.min(1, Number(item.score)));
    return `
    <article class="line ${esc(item.state)} ${fresh ? "enter" : ""}">
      ${item.crop ? `<img src="${esc(item.crop)}" alt="" />` : `<img alt="" />`}
      <div>
        <div class="who">${esc(item.name)}</div>
        <div class="meta">${esc(item.state === "covered" ? "Covered" : "In the box")}</div>
        <div class="conf" style="--p:${score}"><i></i></div>
        <div class="row-actions">
          <button type="button" data-act="inv-remove" data-id="${item.id}">Mark removed</button>
          <button type="button" data-act="inv-reassign" data-id="${item.id}">Reassign</button>
          <button type="button" data-act="inv-delete" data-id="${item.id}">Delete</button>
        </div>
      </div>
    </article>`;
  }).join("")}</div>`;
}

function eventHtml(box) {
  const rows = box.events || [];
  if (!rows.length) return "";
  const bits = rows.slice().reverse().map((row) => `<li>${esc(row.type)} · ${esc(row.name)}</li>`).join("");
  return `<h3>Timeline</h3><ol class="timeline">${bits}</ol>`;
}

function statsHtml() { return ""; }

function renderPacking() {
  const box = state.box;
  const setup = setupCard();
  if (!box) {
    const none = state.product_count
      ? "Empty the carton, set it under the camera, then start a new box."
      : "Nothing is trained yet. Load the sample catalog, or switch to Training and teach a product. It only stores photos — there is no long retraining step.";
    panel.innerHTML = `
      ${setup}
      <div class="empty-state">
        <h2>Ready for a carton</h2>
        <p>${none}</p>
      </div>
      ${historyHtml()}`;
    return;
  }
  const counts = box.counts.length
    ? `<ul class="counts">${box.counts.map((row) => `<li>${esc(row.name)}<strong>×${row.count}</strong></li>`).join("")}</ul>`
    : "";
  const lines = box.items.length
    ? `<div class="lines">${[...box.items].reverse().map(itemRow).join("")}</div>`
    : `<p class="empty">${box && state.watching ? "Watching the box. Put one trained item in, then take your hand all the way out." : "Watching is paused. Resume when the carton matches the list."}</p>`;
  const watch = state.watching ? "Watching" : "Paused";
  panel.innerHTML = `
    ${setup}
    <h2>In the box now</h2>
    <p class="sub">Box ${box.id} · ${watch} · ${box.active_count} present · ${state.product_count} products trained</p>
    ${statsHtml()}
    ${counts}
    ${inventoryHtml(box)}
    ${eventHtml(box)}
    ${lines}
    ${historyHtml()}`;
}

function historyHtml() {
  const rows = state.recent_boxes || [];
  if (!rows.length) return "";
  return `
    <div class="history">
      <h3>Recent boxes</h3>
      ${rows.map((box) => `
        <button type="button" data-act="box" data-id="${box.id}">
          Box ${box.id} · ${esc(box.status)} · ${box.item_count} items · ${esc(age(box.closed_at || box.started_at))}
        </button>`).join("")}
    </div>`;
}

function sideList(shots) {
  return `<ul class="side-list">${SIDES.map((name, index) =>
    `<li class="${index < shots ? "got" : ""}">${esc(name)}</li>`).join("")}</ul>`;
}

function renderTraining() {
  const session = state.training;
  if (!session) {
    const cards = state.products.length
      ? state.products.map((product) => `
          <article class="product-card">
            ${coverageSvg(product.shots)}
            <div>
              <div class="name">${esc(product.name)}</div>
              <div class="meta">${product.shots} shots · ${esc(product.status)}</div>
            </div>
            <div class="actions">
              <button type="button" data-act="retrain" data-id="${product.id}">Retrain</button>
              <button type="button" class="danger" data-act="delete" data-id="${product.id}" data-name="${esc(product.name)}">Delete</button>
            </div>
          </article>`).join("")
      : `<div class="empty-state"><h2>No products yet</h2><p>Name one and show each side. The ring fills as those sides are captured.</p></div>`;
    panel.innerHTML = `
      <h2>Products</h2>
      <p class="sub">Each wedge is a side. Filled wedges are already captured.</p>
      <div class="products">${cards}</div>`;
    return;
  }
  const thumbs = shots.map((src) => `<img src="${esc(src)}" alt="" />`).join("");
  const styleLine = session.style === "hold"
    ? "Hold it up. The hand is painted out of the saved crop."
    : "Place it down. Take your hand away before the photo is saved.";
  panel.innerHTML = `
    <h2>${esc(session.name)}</h2>
    <div class="coverage">${coverageSvg(session.shots)}${sideList(session.shots)}</div>
    <p class="sub">${esc(session.status || `Captured ${session.shots}/${session.recommended}`)}</p>
    <p class="sub">${styleLine}</p>
    <div class="prompt">
      <p class="side">${esc(session.side)}</p>
      <p>${esc(session.prompt)}</p>
    </div>
    <div class="shots">${thumbs}</div>`;
}

function dockButton(label, action, extra = "") {
  return `<button type="button" data-act="${action}" ${extra}>${label}</button>`;
}

function renderDock() {
  const more = [];
  let primary = `<button type="button" class="primary" data-act="start">Start box</button>`;
  if (calibrating) {
    primary = `<button type="button" class="primary" data-act="cal-cancel">Cancel region</button>`;
  } else if (uiMode === "lab") {
    primary = `<button type="button" class="primary" data-act="probe-model">Time this model</button>`;
    more.push(dockButton("Back to packing", "to-pack"));
  } else if (showingTraining() && state.training) {
    const session = state.training;
    primary = `<button type="button" class="primary" data-act="capture" data-id="${session.id}">Capture</button>`;
    more.push(dockButton("Test recognition", "probe"));
    more.push(dockButton("Place it down", "train-style", 'data-style="place"'));
    more.push(dockButton("Hold it up", "train-style", 'data-style="hold"'));
    more.push(dockButton(`Auto capture ${session.auto ? "on" : "off"}`, "auto", `data-id="${session.id}"`));
    if (state.demo) more.push(dockButton("Show next angle", "pose"));
    more.push(dockButton("Finish product", "finish", `data-id="${session.id}"`));
    more.push(dockButton("Back to products", "train-cancel"));
  } else if (showingTraining()) {
    primary = `<button type="button" class="primary" data-act="new-product">New product</button>`;
    more.push(dockButton("Name from a description", "label"));
    more.push(dockButton("Load sample catalog", "demo-samples"));
    more.push(dockButton("Back to packing", "to-pack"));
  } else if (!state.box) {
    primary = `<button type="button" class="primary" data-act="start">Start box</button>`;
  } else if (!state.watching) {
    primary = `<button type="button" class="primary" data-act="resume">Resume</button>`;
    more.push(dockButton("Close box", "close-ask"));
  } else {
    primary = `<button type="button" class="primary" data-act="close-ask">Close box</button>`;
    more.push(dockButton("New box", "rebaseline"));
  }
  if (!calibrating && uiMode !== "lab") {
    more.push(dockButton("Mark box region", "cal"));
    more.push(dockButton("Four corners", "quad"));
    more.push(dockButton("Cameras", "cameras"));
    more.push(dockButton("Model lab", "models"));
    more.push(dockButton("Diagnostics", "diag"));
    more.push(dockButton("Check accuracy", "accuracy"));
    more.push(dockButton("Install update", "update-ask"));
    more.push(dockButton(muted ? "Sound off" : "Sound on", "mute-toggle"));
    if (state.camera === "synthetic") more.push(dockButton("Use webcam", "webcam"));
    else more.push(dockButton("Use demo feed", "synthetic"));
    if (state.demo) {
      more.push(dockButton("Play packing demo", "demo-play"));
      more.push(dockButton("Place amber jar", "place", 'data-name="Northline Amber Jar"'));
      more.push(dockButton("Place navy mailer", "place", 'data-name="Northline Navy Mailer"'));
      more.push(dockButton("Place red bottle", "place", 'data-name="Harbor Red Bottle"'));
      more.push(dockButton("Place cedar tea", "place", 'data-name="Cedar Tea Tin"'));
      more.push(dockButton("Place unknown item", "place", 'data-name="unknown"'));
      more.push(dockButton("Wave a hand", "hand"));
    }
  }
  dock.innerHTML = `
    ${primary}
    <button type="button" class="ghost" data-act="palette">Commands <kbd>Ctrl K</kbd></button>
    <button type="button" class="ghost" data-act="overflow">More</button>`;
  $("overflow").innerHTML = more.join("");
}

async function loadShots() {
  if (!state || !state.training) {
    shots = [];
    shotKey = "";
    return;
  }
  const key = `${state.training.id}:${state.training.shots}`;
  if (key === shotKey) return;
  shotKey = key;
  try {
    const body = await api(`/api/products/${state.training.id}/shots`);
    shots = body.shots || [];
  } catch {
    shots = [];
  }
}

async function refresh() {
  try {
    state = await api("/api/state");
    await loadShots();
    if (state.training && uiMode !== "lab") uiMode = "training";
    renderChrome();
    renderDemo();
    const panelSnap = JSON.stringify({
      view: uiMode,
      trainingView: showingTraining(),
      box: state.box,
      products: state.products,
      training: state.training,
      shots,
      recent: state.recent_boxes,
      setup: state.setup_done,
      roi: state.roi_set,
    });
    if (panelSnap !== lastPanel) {
      lastPanel = panelSnap;
      const top = panel.scrollTop;
      if (uiMode === "lab") renderLab();
      else if (showingTraining()) renderTraining();
      else renderPacking();
      panel.scrollTop = top;
    }
    const dockSnap = JSON.stringify({
      cal: calibrating,
      view: uiMode,
      training: state.training,
      watching: state.watching,
      box: state.box && state.box.id,
      camera: state.camera,
    });
    if (dockSnap !== lastDock) {
      lastDock = dockSnap;
      renderDock();
    }
  } catch (error) {
    setBanner({ text: `Station disconnected. ${error.message}`, level: "warn" });
  }
}

function askName(title, detail, onsubmit) {
  showModal(`
    <h2>${esc(title)}</h2>
    <p>${esc(detail)}</p>
    <form id="name-form">
      <input name="name" maxlength="60" placeholder="Product name" autocomplete="off" />
      <div class="row">
        <button type="button" class="quiet" data-act="modal-close">Cancel</button>
        <button type="submit" class="primary">Save</button>
      </div>
    </form>`);
  modal.querySelector("#name-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = new FormData(event.target).get("name");
    closeModal();
    await onsubmit(String(name || ""));
  });
}

function askWrong(itemId) {
  const buttons = (state.products || []).map((product) =>
    `<button type="button" data-act="correct" data-item="${itemId}" data-id="${product.id}">${esc(product.name)}</button>`
  ).join("");
  showModal(`
    <h2>What is actually in the box?</h2>
    <p>The crop is added to that product, so the next one is more likely to hit.</p>
    <div class="choices">${buttons || "<p>No products yet.</p>"}</div>
    <div class="row"><button type="button" class="quiet" data-act="modal-close">Cancel</button></div>`);
}

function askClose() {
  const box = state.box;
  if (!box) return;
  showModal(`
    <h2>Close box ${box.id}?</h2>
    <p>Saves a snapshot and the item log. ${box.active_count} item${box.active_count === 1 ? "" : "s"} will be kept.</p>
    <div class="row">
      <button type="button" class="quiet" data-act="modal-close">Keep packing</button>
      <button type="button" class="primary" data-act="close">Close box</button>
    </div>`);
}

async function showBox(id) {
  try {
    const body = await api(`/api/boxes/${id}`);
    const snap = body.box.snapshot ? `<img class="snap" src="${esc(body.box.snapshot)}" alt="Snapshot of box ${id}" />` : "";
    const items = body.items.map((item) => `<li>${esc(item.display_name)} · ${esc(item.status)}</li>`).join("");
    showModal(`
      <h2>Box ${body.box.id}</h2>
      <p>${esc(body.box.status)} · ${body.items.length} lines</p>
      ${snap}
      <ul>${items || "<li>Empty</li>"}</ul>
      <div class="row"><button type="button" class="quiet" data-act="modal-close">Close</button></div>`);
  } catch (error) {
    setBanner({ text: error.message, level: "warn" });
  }
}

async function openCameras() {
  let body;
  try {
    body = await api("/api/cameras");
  } catch (error) {
    setBanner({ text: error.message, level: "warn" });
    return;
  }
  const cams = body.cameras || [];
  const buttons = cams.length
    ? cams.map((cam) => `
        <button type="button" data-act="pick-cam" data-index="${cam.index}">
          ${cam.index}: ${esc(cam.name)} · ${esc(cam.backend)}${cam.ok ? "" : " · no picture yet"}
        </button>`).join("")
    : `<p>${esc(body.hint || "No webcam was found.")}</p>`;
  showModal(`
    <h2>Which camera looks into the box?</h2>
    <p>Windows uses DirectShow. Ubuntu uses the USB camera list (V4L2). Pick the overhead camera. If the picture is wrong, open this again and try the next number.</p>
    <div class="choices">${buttons}</div>
    <p>Picture size. 4K MJPG is tried first. The live view is a sharp 1920px JPEG (wider if this screen is). Tap the picture for the full frame. If the picture stutters, pick 1440 or 1080.</p>
    <div class="row">
      <button type="button" data-act="res" data-resolution="auto">Auto 4K</button>
      <button type="button" data-act="res" data-resolution="4k">4K</button>
      <button type="button" data-act="res" data-resolution="1440">1440p</button>
      <button type="button" data-act="res" data-resolution="1080">1080p</button>
    </div>
    ${cameraControls()}
    <div class="row">
      <button type="button" class="quiet" data-act="modal-close">Cancel</button>
      <button type="button" data-act="cameras">Refresh</button>
      <button type="button" data-act="use-demo">Use demo pictures</button>
    </div>`);
}

function cameraControls() {
  const controls = (state && state.capture && state.capture.controls) || null;
  const quality = (state && state.capture && state.capture.preview_quality) || 88;
  if (!controls) {
    return `<p>Focus, exposure, and white balance appear when a webcam is open. The demo pictures do not have them.</p>
      <div class="row">
        <button type="button" data-act="preview-q" data-quality="75">Preview fast</button>
        <button type="button" data-act="preview-q" data-quality="88">Preview crisp</button>
        <button type="button" data-act="preview-q" data-quality="92">Preview finest</button>
      </div>
      <p>Preview quality is ${quality}.</p>`;
  }
  return `<p>Logitech and other UVC cameras take these through DirectShow when the driver allows it. Lock keeps the bench lights from changing the picture.</p>
    <div class="row">
      <button type="button" data-act="cam-af" data-on="1">Autofocus on</button>
      <button type="button" data-act="cam-af" data-on="0">Autofocus off</button>
      <button type="button" data-act="cam-lock" data-on="${controls.locked ? "0" : "1"}">${controls.locked ? "Unlock settings" : "Lock settings"}</button>
    </div>
    <form id="cam-form">
      <input name="focus" type="number" step="1" placeholder="Manual focus" value="${controls.focus ?? ""}" />
      <input name="exposure" type="number" step="any" placeholder="Exposure" value="${controls.exposure ?? ""}" />
      <input name="white_balance" type="number" step="1" placeholder="White balance" value="${controls.white_balance ?? ""}" />
      <div class="row">
        <button type="button" data-act="cam-exp" data-on="${controls.auto_exposure ? "0" : "1"}">Exposure ${controls.auto_exposure ? "auto" : "manual"}</button>
        <button type="button" data-act="cam-wb" data-on="${controls.auto_white_balance ? "0" : "1"}">White balance ${controls.auto_white_balance ? "auto" : "manual"}</button>
        <button type="submit" class="primary">Apply numbers</button>
      </div>
    </form>
    <div class="row">
      <button type="button" data-act="preview-q" data-quality="75">Preview fast</button>
      <button type="button" data-act="preview-q" data-quality="88">Preview crisp</button>
      <button type="button" data-act="preview-q" data-quality="92">Preview finest</button>
    </div>`;
}

let previewSent = 0;
function reportPreviewSize() {
  const px = Math.round((feed.clientWidth || 0) * (window.devicePixelRatio || 1));
  if (!px || Math.abs(px - previewSent) < 32) return;
  previewSent = px;
  api("/api/preview", { method: "POST", body: JSON.stringify({ width: px }) }).catch(() => {});
}

function showInspect() {
  showModal(`
    <h2>Full frame</h2>
    <p>This is the camera's whole picture, not the live preview.</p>
    <img class="inspect-still" src="/api/inspect?t=${Date.now()}" alt="Full resolution still" />
    <div class="row"><button type="button" class="quiet" data-act="modal-close">Close</button></div>`);
}

function openPalette() {
  const box = $("palette");
  box.hidden = false;
  box.innerHTML = `
    <div class="palette-card" role="dialog">
      <h2>Jump to</h2>
      <div class="choices">
        <button type="button" data-act="start">Start a box</button>
        <button type="button" data-act="go-train">Training</button>
        <button type="button" data-act="to-pack">Packing</button>
        <button type="button" data-act="cameras">Cameras</button>
        <button type="button" data-act="models">Model lab</button>
        <button type="button" data-act="diag">Diagnostics</button>
        <button type="button" data-act="accuracy">Check accuracy</button>
        <button type="button" class="quiet" data-act="palette-close">Close</button>
      </div>
    </div>`;
}

function askLabel() {
  showModal(`
    <h2>Name it in words</h2>
    <p>One description can be a prior when a CLIP or SigLIP text file is installed. Without that file, this only creates the product and asks for one photo. An untrained look still stays unrecognized.</p>
    <form id="label-form">
      <input name="name" maxlength="60" placeholder="Product name" autocomplete="off" />
      <input name="description" maxlength="200" placeholder="Short description" autocomplete="off" />
      <div class="row">
        <button type="button" class="quiet" data-act="modal-close">Cancel</button>
        <button type="submit" class="primary">Save</button>
      </div>
    </form>`);
  modal.querySelector("#label-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(event.target);
    closeModal();
    await act("/api/products/label", {
      method: "POST",
      body: JSON.stringify({ name: String(data.get("name") || ""), description: String(data.get("description") || "") }),
    });
  });
}

let labBody = null;
async function renderLab() {
  try {
    if (!labBody) labBody = await api("/api/models");
    const body = labBody;
    const rows = (body.models || []).map((model) => `
      <div class="model-row ${model.id === body.active_id ? "is-on" : ""}">
        <div>
          <div class="who">${esc(model.title)}${model.id === body.active_id ? " · in use" : ""}</div>
          <div class="meta">${esc(model.kind)} · ${model.present ? "ready" : "not installed"} · ${esc(model.summary)}</div>
        </div>
        ${model.kind === "embed" && model.present ? `<button type="button" data-act="pick-model" data-id="${esc(model.id)}">Use</button>` : ""}
      </div>`).join("");
    panel.innerHTML = `
      <h2>Model lab</h2>
      <p class="sub">${esc(body.active_name || "")} on ${esc(body.provider || "CPU")}. VRAM cap ${body.vram_cap_mb} MB. Text prior ${body.text_prior ? "on" : "off"}.</p>
      ${rows}`;
  } catch (error) {
    panel.innerHTML = `<div class="empty-state"><h2>Model lab</h2><p>${esc(error.message)}</p></div>`;
  }
}

function openModels() {
  uiMode = "lab";
  labBody = null;
  lastPanel = "";
  lastDock = "";
  if (location.hash !== "#models") location.hash = "models";
  else if (state) refresh();
}

async function probeModel() {
  try {
    const body = await api("/api/models/probe", { method: "POST" });
    setBanner({ text: `${body.name} · ${body.latency_ms} ms · ${body.provider} · ${body.dim}-d`, level: "info" });
  } catch (error) {
    setBanner({ text: error.message, level: "warn" });
  }
}

document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    openPalette();
  }
  if (event.key === "Escape") {
    const box = $("palette");
    if (box) box.hidden = true;
  }
});

document.body.addEventListener("click", async (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  const action = button.dataset.act;
  if (!action) return;
  if (action === "palette-close") {
    $("palette").hidden = true;
    return;
  }
  if (action === "overflow") {
    const menu = $("overflow");
    menu.hidden = !menu.hidden;
    return;
  }
  if ($("overflow")) $("overflow").hidden = true;
  if ($("palette")) $("palette").hidden = true;
  if (action === "modal-close") return closeModal();
  if (action === "demo-play") return act("/api/demo/play", { method: "POST" });
  if (action === "demo-samples") return act("/api/demo/samples", { method: "POST" });
  if (action === "place") {
    return act("/api/demo/place", { method: "POST", body: JSON.stringify({ name: button.dataset.name }) });
  }
  if (action === "hand") return act("/api/demo/hand", { method: "POST" });
  if (action === "pose") return act("/api/demo/pose", { method: "POST" });
  if (action === "start") return act("/api/box/start", { method: "POST" });
  if (action === "resume") return act("/api/box/resume", { method: "POST" });
  if (action === "rebaseline") return act("/api/box/rebaseline", { method: "POST" });
  if (action === "close-ask") return askClose();
  if (action === "close") {
    closeModal();
    return act("/api/box/close", { method: "POST" });
  }
  if (action === "cal") {
    calibrating = true;
    renderDock();
    $("cal-hint").hidden = false;
    overlay.classList.add("calibrating");
    return;
  }
  if (action === "cal-cancel") {
    calibrating = false;
    dragBox.hidden = true;
    renderDock();
    $("cal-hint").hidden = true;
    overlay.classList.remove("calibrating");
    return;
  }
  if (action === "webcam") return openCameras();
  if (action === "synthetic") return act("/api/camera", { method: "POST", body: JSON.stringify({ kind: "synthetic" }) });
  if (action === "cameras") return openCameras();
  if (action === "palette") return openPalette();
  if (action === "models") return openModels();
  if (action === "label") return askLabel();
  if (action === "pick-model") return act("/api/models/select", { method: "POST", body: JSON.stringify({ id: button.dataset.id }) });
  if (action === "probe-model") return probeModel();
  if (action === "pick-cam") {
    closeModal();
    return act("/api/camera", {
      method: "POST",
      body: JSON.stringify({ kind: "webcam", index: Number(button.dataset.index) }),
    });
  }
  if (action === "use-demo") {
    closeModal();
    return act("/api/camera", { method: "POST", body: JSON.stringify({ kind: "synthetic" }) });
  }
  if (action === "mute-toggle") {
    muted = !muted;
    localStorage.setItem("sis-mute", muted ? "1" : "0");
    renderDock();
    return;
  }
  if (action === "go-train") {
    uiMode = "training";
    renderChrome();
    renderTraining();
    renderDock();
    return;
  }
  if (action === "setup-done") return act("/api/setup/done", { method: "POST" });
  if (action === "update-ask") return openUpdate();
  if (action === "save-update-source") return saveUpdateSource(button.dataset.mode || "github");
  if (action === "update-go") {
    closeModal();
    try {
      const body = await api("/api/system/update", { method: "POST" });
      setBanner({ text: body.message || "Update started.", level: "info" });
    } catch (error) {
      setBanner({ text: error.message, level: "warn" });
    }
    return;
  }
  if (action === "to-pack") {
    uiMode = "packing";
    location.hash = "packing";
    if (state && state.training) return act("/api/training/cancel", { method: "POST" });
    renderChrome();
    renderPacking();
    renderDock();
    return;
  }
  if (action === "new-product") {
    return askName("New product", "Use the name packers already say out loud.", async (name) => {
      await act("/api/products", { method: "POST", body: JSON.stringify({ name }) });
    });
  }
  if (action === "capture") return act(`/api/products/${button.dataset.id}/capture`, { method: "POST" });
  if (action === "auto") {
    const session = state.training;
    return act(`/api/products/${button.dataset.id}/auto`, {
      method: "POST",
      body: JSON.stringify({ enabled: session ? !session.auto : true }),
    });
  }
  if (action === "finish") return act(`/api/products/${button.dataset.id}/finish`, { method: "POST" });
  if (action === "train-cancel") return act("/api/training/cancel", { method: "POST" });
  if (action === "retrain") return act(`/api/products/${button.dataset.id}/retrain`, { method: "POST" });
  if (action === "delete") {
    const name = button.dataset.name;
    if (button.dataset.sure !== "1") {
      button.dataset.sure = "1";
      button.textContent = `Delete ${name}?`;
      return;
    }
    return act(`/api/products/${button.dataset.id}`, { method: "DELETE" });
  }
  if (action === "confirm") return act(`/api/items/${button.dataset.id}/confirm`, { method: "POST" });
  if (action === "dismiss") return act(`/api/items/${button.dataset.id}/dismiss`, { method: "POST" });
  if (action === "wrong") return askWrong(button.dataset.id);
  if (action === "correct") {
    closeModal();
    return act(`/api/items/${button.dataset.item}/correct`, {
      method: "POST",
      body: JSON.stringify({ product_id: Number(button.dataset.id), add_training: true }),
    });
  }
  if (action === "probe") return showProbe();
  if (action === "train-style") {
    return act("/api/training/style", { method: "POST", body: JSON.stringify({ style: button.dataset.style }) });
  }
  if (action === "assign") {
    return act(`/api/items/${button.dataset.item}/correct`, {
      method: "POST",
      body: JSON.stringify({ product_id: Number(button.dataset.id), add_training: true }),
    });
  }
  if (action === "diag") return showDiagnostics();
  if (action === "accuracy") return showAccuracy();
  if (action === "inv-remove") return act(`/api/inventory/${button.dataset.id}/remove`, { method: "POST" });
  if (action === "inv-delete") return act(`/api/inventory/${button.dataset.id}/delete`, { method: "POST" });
  if (action === "inv-reassign") {
    const id = button.dataset.id;
    return showModal(`
      <h2>Which product is this?</h2>
      <div class="choices">${(state.products || []).map((product) =>
        `<button type="button" data-act="inv-pick" data-item="${id}" data-id="${product.id}">${esc(product.name)}</button>`).join("") || "<p>No products are trained yet.</p>"}</div>
      <div class="row"><button type="button" class="quiet" data-act="modal-close">Cancel</button></div>`);
  }
  if (action === "inv-pick") {
    closeModal();
    return act(`/api/inventory/${button.dataset.item}/reassign`, {
      method: "POST",
      body: JSON.stringify({ product_id: Number(button.dataset.id) }),
    });
  }
  if (action === "quad") {
    quadPoints = [];
    calibrating = "quad";
    setBanner({ text: "Click the four inside corners of the carton, in order.", level: "info" });
    return;
  }
  if (action === "preview-q") {
    return act("/api/preview", { method: "POST", body: JSON.stringify({ quality: Number(button.dataset.quality) }) });
  }
  if (action === "cam-af") {
    return act("/api/camera/controls", { method: "POST", body: JSON.stringify({ autofocus: button.dataset.on === "1" }) });
  }
  if (action === "cam-lock") {
    return act("/api/camera/controls", { method: "POST", body: JSON.stringify({ lock: button.dataset.on === "1" }) });
  }
  if (action === "cam-exp") {
    return act("/api/camera/controls", { method: "POST", body: JSON.stringify({ auto_exposure: button.dataset.on === "1" }) });
  }
  if (action === "cam-wb") {
    return act("/api/camera/controls", { method: "POST", body: JSON.stringify({ auto_white_balance: button.dataset.on === "1" }) });
  }
  if (action === "res") {
    closeModal();
    return act("/api/camera/resolution", {
      method: "POST",
      body: JSON.stringify({ resolution: button.dataset.resolution }),
    });
  }
  if (action === "profile") {
    return act("/api/settings/embed-profile", {
      method: "POST",
      body: JSON.stringify({ profile: button.dataset.profile }),
    });
  }
  if (action === "train-item") {
    const id = button.dataset.id;
    return askName("Train this item", "The crop becomes the first shot. Keep turning it for the other sides.", async (name) => {
      await act(`/api/items/${id}/train`, { method: "POST", body: JSON.stringify({ name }) });
    });
  }
  if (action === "box") return showBox(button.dataset.id);
});

async function openUpdate() {
  let info = updateInfo;
  if (!info) {
    try { info = await api("/api/system/update-check"); updateInfo = info; } catch { info = null; }
  }
  const offer = info && info.available ? info.label : "No newer version was found online. You can still install a zip from this PC.";
  const source = (info && info.source) || {};
  const url = source.zip_url || "";
  showModal(`
    <h2>Install an update?</h2>
    <p>${esc(offer)}</p>
    <p>The station restarts. Photos and settings are copied to a backup first. If the new version does not start, the previous version is put back. Do not unplug the computer.</p>
    <label>Update address<input id="update-url" value="${esc(url)}" /></label>
    <label>Or a zip already on this PC<input id="update-zip" placeholder="C:\\sis\\shipment-image-system.zip" value="${esc(source.local_zip || "")}" /></label>
    <div class="row">
      <button type="button" data-act="save-update-source" data-mode="github">Use the web address</button>
      <button type="button" data-act="save-update-source" data-mode="zip">Use the local zip</button>
    </div>
    <div class="row">
      <button type="button" class="quiet" data-act="modal-close">Cancel</button>
      <button type="button" class="primary" data-act="update-go">Update now</button>
    </div>`);
}

async function saveUpdateSource(mode) {
  const zipUrl = ($("update-url") && $("update-url").value) || "";
  const localZip = ($("update-zip") && $("update-zip").value) || "";
  try {
    const body = await api("/api/system/update-source", {
      method: "POST",
      body: JSON.stringify({ mode, zip_url: zipUrl, local_zip: localZip, version_url: "" }),
    });
    updateInfo = await api("/api/system/update-check");
    renderUpdateOffer();
    setBanner({ text: mode === "zip" ? "Updates will use the zip on this PC." : "Updates will use the public web address.", level: "info" });
    if (body.source) closeModal();
  } catch (error) {
    setBanner({ text: error.message, level: "warn" });
  }
}

async function showProbe() {
  try {
    const body = await api("/api/training/probe", { method: "POST" });
    const rows = (body.alternatives || []).map((cand) =>
      `<li>${esc(cand.name)} · ${Number(cand.score).toFixed(2)}</li>`).join("");
    showModal(`
      <h2>Test recognition</h2>
      <p>${esc(body.status)} ${body.name ? "· " + esc(body.name) : ""} · ${body.latency_ms} ms</p>
      <ul>${rows || "<li>Nothing is trained yet.</li>"}</ul>
      <div class="row"><button type="button" class="quiet" data-act="modal-close">Close</button></div>`);
  } catch (error) {
    setBanner({ text: error.message, level: "warn" });
  }
}

async function showAccuracy() {
  try {
    const body = await api("/api/accuracy");
    if (!body.ready) {
      setBanner({ text: body.error || "Recognition model not loaded", level: "warn" });
      return;
    }
    const rows = (body.products || []).map((row) =>
      `<li>${esc(row.name)}: ${row.correct}/${row.views} views recalled</li>`).join("");
    const pairs = (body.pairs || []).map((pair) =>
      `<li>${esc(pair.left)} can look like ${esc(pair.right)} (${pair.score})</li>`).join("");
    showModal(`
      <h2>Check accuracy</h2>
      <p>Leave-one-out on the saved views. A name is not accepted in packing unless a saved photo lines up with the new crop.</p>
      <ul>${rows || "<li>No trained views yet.</li>"}</ul>
      <h3>Confusable pairs</h3>
      <ul>${pairs || "<li>None in this check.</li>"}</ul>
      <div class="row"><button type="button" class="quiet" data-act="modal-close">Close</button></div>`);
  } catch (error) {
    setBanner({ text: error.message, level: "warn" });
  }
}

async function showDiagnostics() {
  try {
    const body = await api("/api/diagnostics");
    const providers = body.providers || {};
    const line = (key) => {
      const row = providers[key] || {};
      return `<li>${esc(key)}: ${esc(row.model || "")} on ${esc(row.provider || "CPU")}${row.latency_ms ? " · " + row.latency_ms + " ms" : ""}</li>`;
    };
    const crops = (body.items || []).slice(0, 6).map((item) =>
      `<figure><img src="${esc(item.url)}" alt="" /><figcaption>${esc(item.name || item.status)} · ${item.score}</figcaption></figure>`
    ).join("");
    showModal(`
      <h2>Diagnostics</h2>
      <p>GPU numbers below are from this PC. CUDA 12 needs an NVIDIA driver of 527.41 or newer. This build machine has no GPU, so a CUDA time was not measured.</p>
      <ul>${line("embedder")}${line("hands")}${line("segmenter")}</ul>
      <p>${esc((providers.gpu && providers.gpu.driver) ? `NVIDIA driver ${providers.gpu.driver}` : "NVIDIA driver was not read.")}${providers.gpu && providers.gpu.cuda12 ? " CUDA 12 can run." : ""}</p>
      ${providers.gpu && providers.gpu.message ? `<p class="warn">${esc(providers.gpu.message)}</p>` : ""}
      <p>${esc((providers.segmenter && providers.segmenter.note) || "")}</p>
      <div class="shots">${crops || "<p>No crops yet. Pack or test an item first.</p>"}</div>
      <div class="row">
        <button type="button" data-act="profile" data-profile="fast">Fast</button>
        <button type="button" data-act="profile" data-profile="accurate">Accurate</button>
        <button type="button" data-act="profile" data-profile="auto">Auto</button>
        <button type="button" class="quiet" data-act="modal-close">Close</button>
      </div>`);
  } catch (error) {
    setBanner({ text: error.message, level: "warn" });
  }
}

let updateInfo = null;
function renderUpdateOffer() {
  const el = $("update-offer");
  if (!el) return;
  if (!updateInfo || !updateInfo.available) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  el.hidden = false;
  el.textContent = updateInfo.label;
}
async function checkUpdate() {
  try {
    updateInfo = await api("/api/system/update-check");
    renderUpdateOffer();
  } catch {
    /* offline is normal */
  }
}
checkUpdate();
setInterval(checkUpdate, 60000);

function applyHash() {
  const hash = (location.hash || "").replace("#", "");
  if (hash === "training" || hash === "train") uiMode = "training";
  else if (hash === "models" || hash === "lab") uiMode = "lab";
  else if (hash === "packing" || hash === "pack") uiMode = "packing";
  lastPanel = "";
  lastDock = "";
}
applyHash();
window.addEventListener("hashchange", () => {
  applyHash();
  if (state) refresh();
});

$("mode-pack").addEventListener("click", async () => {
  uiMode = "packing";
  location.hash = "packing";
  if (state && state.training) await act("/api/training/cancel", { method: "POST" });
  else if (state) {
    renderChrome();
    renderPacking();
    renderDock();
  }
});
$("mode-train").addEventListener("click", () => {
  uiMode = "training";
  location.hash = "training";
  if (!state) return;
  renderChrome();
  renderTraining();
  renderDock();
});

$("mute").addEventListener("click", async () => {
  muted = !muted;
  localStorage.setItem("sis-mute", muted ? "1" : "0");
  if (!muted && audioCtx) await audioCtx.resume();
  if (state) renderChrome();
});

function point(event) {
  const rect = viewport.getBoundingClientRect();
  return {
    x: Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width)),
    y: Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height)),
  };
}

overlay.addEventListener("pointerdown", (event) => {
  if (calibrating === "quad") {
    quadPoints.push(point(event));
    setBanner({ text: `Corner ${quadPoints.length} of 4.`, level: "info" });
    if (quadPoints.length >= 4) {
      const points = quadPoints.slice(0, 4);
      quadPoints = [];
      calibrating = false;
      act("/api/roi", { method: "POST", body: JSON.stringify({ points }) });
    }
    return;
  }
  if (!calibrating) return;
  drag = point(event);
  overlay.setPointerCapture(event.pointerId);
  dragBox.hidden = false;
});
overlay.addEventListener("pointermove", (event) => {
  if (!drag) return;
  const now = point(event);
  const x = Math.min(drag.x, now.x);
  const y = Math.min(drag.y, now.y);
  const w = Math.abs(now.x - drag.x);
  const h = Math.abs(now.y - drag.y);
  dragBox.style.left = `${x * 100}%`;
  dragBox.style.top = `${y * 100}%`;
  dragBox.style.width = `${w * 100}%`;
  dragBox.style.height = `${h * 100}%`;
});
overlay.addEventListener("pointerup", async (event) => {
  if (!drag) return;
  const now = point(event);
  const x = Math.min(drag.x, now.x);
  const y = Math.min(drag.y, now.y);
  const w = Math.abs(now.x - drag.x);
  const h = Math.abs(now.y - drag.y);
  drag = null;
  dragBox.hidden = true;
  calibrating = false;
  overlay.classList.remove("calibrating");
  if (w < 0.05 || h < 0.05) {
    setBanner({ text: "That region is too small. Drag across the inside of the carton.", level: "warn" });
    renderDock();
    return;
  }
  await act("/api/roi", { method: "POST", body: JSON.stringify({ x, y, w, h }) });
});

document.addEventListener("keydown", (event) => {
  if (event.target.matches("input, textarea")) return;
  if (event.key === "n") {
    event.preventDefault();
    act("/api/box/start", { method: "POST" });
  } else if (event.key === " " && state && state.training) {
    event.preventDefault();
    act(`/api/products/${state.training.id}/capture`, { method: "POST" });
  }
});

refresh();
setInterval(refresh, 250);
