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

function setBanner(message) {
  banner.hidden = false;
  if (!message || !message.text) {
    banner.className = "banner is-empty";
    banner.textContent = "";
    return;
  }
  banner.className = `banner ${message.level || "info"}`;
  banner.textContent = message.text;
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

function renderChrome() {
  $("mode-pack").classList.toggle("is-on", !showingTraining());
  $("mode-train").classList.toggle("is-on", showingTraining());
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
  $("latency").textContent = lat.total_ms
    ? `hands ${(lat.hands_ms || 0).toFixed(1)} · detect ${lat.detect_ms.toFixed(1)} · embed ${lat.embed_ms.toFixed(1)} · match ${lat.match_ms.toFixed(1)} · total ${lat.total_ms.toFixed(1)} ms${p50}${provider}`
    : `${state.model || "Recognition"} on ${state.provider || "CPU"} · runs when an item settles`;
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
        <div class="meta">${esc(item.status.replaceAll("_", " "))} · ${score}${alt}${from}${ms} · ${esc(age(item.created_at))}</div>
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

function inventoryHtml(box) {
  const rows = box.inventory || [];
  if (!rows.length) return "";
  return `<div class="lines">${rows.map((item) => `
    <article class="line ${esc(item.state)}">
      ${item.crop ? `<img src="${esc(item.crop)}" alt="" />` : `<img alt="" />`}
      <div>
        <div class="who">${esc(item.name)}</div>
        <div class="meta">${esc(item.state === "covered" ? "covered" : "in the box")}${item.score == null ? "" : ` · ${Number(item.score).toFixed(2)}`}</div>
        <div class="row-actions">
          <button type="button" data-act="inv-remove" data-id="${item.id}">Mark removed</button>
          <button type="button" data-act="inv-reassign" data-id="${item.id}">Reassign</button>
          <button type="button" data-act="inv-delete" data-id="${item.id}">Delete</button>
        </div>
      </div>
    </article>`).join("")}</div>`;
}

function eventHtml(box) {
  const rows = box.events || [];
  if (!rows.length) return "";
  const bits = rows.slice().reverse().map((row) => `<li>${esc(row.type)} · ${esc(row.name)}</li>`).join("");
  return `<h3>What changed</h3><ul class="counts">${bits}</ul>`;
}

function renderPacking() {
  const box = state.box;
  const setup = setupCard();
  if (!box) {
    const none = state.product_count
      ? "Empty the carton, set it under the camera, then start a new box."
      : "Nothing is trained yet. Load the sample catalog, or switch to Training and teach a product. It only stores photos — there is no long retraining step.";
    panel.innerHTML = `
      ${setup}
      <h2>No box open</h2>
      <p class="empty">${none}</p>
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
    <h2>Box ${box.id} · ${watch}</h2>
    <p class="sub">${box.active_count} in this box · ${state.product_count} products trained</p>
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

function renderTraining() {
  const session = state.training;
  if (!session) {
    const cards = state.products.length
      ? state.products.map((product) => `
          <article class="product-card">
            <div>
              <div class="name">${esc(product.name)}</div>
              <div class="meta">${product.shots} shots · ${esc(product.status)}</div>
            </div>
            <div class="actions">
              <button type="button" data-act="retrain" data-id="${product.id}">Retrain</button>
              <button type="button" class="danger" data-act="delete" data-id="${product.id}" data-name="${esc(product.name)}">Delete</button>
            </div>
          </article>`).join("")
      : `<p class="empty">No products yet. Name one and show each side to the camera. Twenty to forty shots is plenty, and it should take under a minute.</p>`;
    panel.innerHTML = `
      <h2>Products</h2>
      <p class="sub">Training saves embeddings. The network is never retrained.</p>
      <div class="products">${cards}</div>`;
    return;
  }
  const pct = Math.min(100, Math.round((session.shots / session.recommended) * 100));
  const thumbs = shots.map((src) => `<img src="${esc(src)}" alt="" />`).join("");
  const last = shots.length ? `<img class="last-shot" src="${esc(shots[shots.length - 1])}" alt="Last stored crop" />` : "";
  const styleLine = session.style === "hold"
    ? "Hold it up. The hand is painted out of the saved crop."
    : "Place it down. This matches packing. Take your hand away before the photo is saved.";
  panel.innerHTML = `
    <h2>${esc(session.name)}</h2>
    <p class="sub">${esc(session.status || `Captured ${session.shots}/${session.recommended}`)}</p>
    <p class="sub">${styleLine}</p>
    ${last}
    <div class="prompt">
      <p class="side">${esc(session.side)}</p>
      <p>${esc(session.prompt)}</p>
    </div>
    <div class="bar" aria-hidden="true"><span style="width:${pct}%"></span></div>
    <div class="shots">${thumbs}</div>`;
}

function renderDock() {
  if (calibrating) {
    dock.innerHTML = `<button type="button" class="quiet" data-act="cal-cancel">Cancel region</button>`;
    return;
  }
  if (showingTraining() && state.training) {
    const session = state.training;
    const pose = state.demo ? `<button type="button" data-act="pose">Show next angle</button>` : "";
    const placeOn = session.style !== "hold" ? " is-on" : "";
    const holdOn = session.style === "hold" ? " is-on" : "";
    dock.innerHTML = `
      <button type="button" class="primary" data-act="capture" data-id="${session.id}">Capture</button>
      <button type="button" data-act="probe">Test recognition</button>
      <button type="button" class="${placeOn.trim()}" data-act="train-style" data-style="place">Place it down</button>
      <button type="button" class="${holdOn.trim()}" data-act="train-style" data-style="hold">Hold it up</button>
      <button type="button" data-act="auto" data-id="${session.id}">Auto capture ${session.auto ? "on" : "off"}</button>
      ${pose}
      <button type="button" data-act="finish" data-id="${session.id}">Finish product</button>
      <button type="button" class="quiet" data-act="train-cancel">Back to products</button>
      <button type="button" data-act="cal">Mark box region</button>`;
    return;
  }
  if (showingTraining()) {
    dock.innerHTML = `
      <button type="button" class="primary" data-act="new-product">New product</button>
      <button type="button" data-act="demo-samples">Load sample catalog</button>
      <button type="button" data-act="cal">Mark box region</button>
      <button type="button" class="quiet" data-act="to-pack">Back to packing</button>`;
    return;
  }
  const box = state.box;
  const start = box
    ? (state.watching
        ? `<button type="button" data-act="rebaseline">New box</button>`
        : `<button type="button" class="primary" data-act="resume">Resume watching</button>`)
    : `<button type="button" class="primary" data-act="start">Start new box</button>`;
  const close = box ? `<button type="button" data-act="close-ask">Close box</button>` : "";
  const cam = state.camera === "synthetic"
    ? `<button type="button" data-act="webcam">Use webcam</button>`
    : `<button type="button" data-act="synthetic">Use demo feed</button>`;
  dock.innerHTML = `
    ${start}
    ${close}
    <button type="button" data-act="cal">Mark box region</button>
    <button type="button" data-act="quad">Four corners</button>
    <button type="button" data-act="cameras">Cameras</button>
    <button type="button" data-act="update-ask">Install update</button>
    <button type="button" data-act="diag">Diagnostics</button>
    <button type="button" data-act="accuracy">Check accuracy</button>
    ${cam}`;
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
    if (state.training) uiMode = "training";
    renderChrome();
    renderDemo();
    const panelSnap = JSON.stringify({
      view: showingTraining(),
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
      if (showingTraining()) renderTraining();
      else renderPacking();
      panel.scrollTop = top;
    }
    const dockSnap = JSON.stringify({
      cal: calibrating,
      view: showingTraining(),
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
    <p>Picture size. 4K is tried first (MJPG). The preview stays small. Embeddings use the full frame crop. If the picture stutters, pick 1440 or 1080.</p>
    <div class="row">
      <button type="button" data-act="res" data-resolution="auto">Auto 4K</button>
      <button type="button" data-act="res" data-resolution="4k">4K</button>
      <button type="button" data-act="res" data-resolution="1440">1440p</button>
      <button type="button" data-act="res" data-resolution="1080">1080p</button>
    </div>
    <div class="row">
      <button type="button" class="quiet" data-act="modal-close">Cancel</button>
      <button type="button" data-act="cameras">Refresh</button>
      <button type="button" data-act="use-demo">Use demo pictures</button>
    </div>`);
}

document.body.addEventListener("click", async (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  const action = button.dataset.act;
  if (!action) return;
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

$("mode-pack").addEventListener("click", async () => {
  uiMode = "packing";
  if (state && state.training) await act("/api/training/cancel", { method: "POST" });
  else if (state) {
    renderChrome();
    renderPacking();
    renderDock();
  }
});
$("mode-train").addEventListener("click", () => {
  uiMode = "training";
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
