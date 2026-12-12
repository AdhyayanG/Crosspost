import { api } from "./api.js";
import { app, isConnected, subscribe } from "./store.js";
import {
  announce, append, chip, clear, copyButton, fmtBytes, fmtDuration, glyph, h, icon, ORDER, PLATFORMS, toast,
} from "./ui.js";

const HASHTAG = /(?<![\w&])#\w+/gu;
const MENTION = /(?<![\w.])@[\w.]+/gu;
const CATEGORIES = [
  ["1", "Film & Animation"], ["2", "Autos & Vehicles"], ["10", "Music"], ["15", "Pets & Animals"], ["17", "Sports"],
  ["19", "Travel & Events"], ["20", "Gaming"], ["22", "People & Blogs"], ["23", "Comedy"], ["24", "Entertainment"],
  ["25", "News & Politics"], ["26", "Howto & Style"], ["27", "Education"], ["28", "Science & Technology"],
];
const LIMITS = { title: 100, description: 5000, caption: 2200, hashtags: 30, mentions: 20 };
const STAGES = ["uploading", "processing", "publishing", "done"];
const STAGE_LABEL = { uploading: "Upload", processing: "Processing", publishing: "Publishing", done: "Done" };

function fresh() {
  return {
    media: null, file: null, objectUrl: null, upload: null, uploadError: "", convert: null,
    shared: "", enabled: { youtube: true, instagram: true, facebook: true }, active: "youtube",
    d: {
      youtube: { title: "", description: "", tags: "", privacy: "public", category: "20", made_for_kids: false, notify_subscribers: true },
      instagram: { caption: "", share_to_feed: true, cover_offset: 0 },
      facebook: { description: "" },
    },
    touched: { yt_title: false, yt_description: false, ig_caption: false, fb_description: false },
    requestId: crypto.randomUUID(), publishing: false, // one id per post: the server ignores repeats
    mode: "edit", job: null, polling: null, convertPolling: null,
  };
}
let S = fresh();
let ui = null; // handles to live DOM pieces for the mounted screen
let unsub = null;

const names = (list) => { const n = list.map((p) => PLATFORMS[p].name); return n.length > 1 ? `${n.slice(0, -1).join(", ")} and ${n[n.length - 1]}` : n[0]; };
const A = (el, ...c) => append(el, c);
const count = (re, text) => (text.match(re) || []).length;

// ---------------------------------------------------------------- validation
function problems() {
  const out = { youtube: [], instagram: [], facebook: [] };
  const yt = S.d.youtube, ig = S.d.instagram;
  if (!yt.title.trim()) out.youtube.push({ field: "yt-title", msg: "YouTube needs a title." });
  if (yt.title.length > LIMITS.title) out.youtube.push({ field: "yt-title", msg: `Title is ${yt.title.length} characters. The limit is 100.` });
  if (/[<>]/.test(yt.title)) out.youtube.push({ field: "yt-title", msg: "YouTube titles cannot contain < or >." });
  if (yt.description.length > LIMITS.description) out.youtube.push({ field: "yt-description", msg: "Description is over 5000 characters." });
  if (ig.caption.length > LIMITS.caption) out.instagram.push({ field: "ig-caption", msg: `Caption is ${ig.caption.length} characters. The limit is 2200.` });
  if (count(HASHTAG, ig.caption) > LIMITS.hashtags) out.instagram.push({ field: "ig-caption", msg: "Instagram allows at most 30 hashtags." });
  if (count(MENTION, ig.caption) > LIMITS.mentions) out.instagram.push({ field: "ig-caption", msg: "Instagram allows at most 20 @mentions." });
  const off = Number(ig.cover_offset);
  if (Number.isNaN(off) || off < 0) out.instagram.push({ field: "ig-cover", msg: "Cover offset must be 0 seconds or more." });
  return out;
}

function enabledList() {
  return ORDER.filter((p) => S.enabled[p]);
}

function publishState() {
  const on = enabledList();
  const probs = problems();
  const blocking = [];
  if (!S.media) blocking.push({ msg: "Add a video to publish." });
  else if (!on.length) blocking.push({ msg: "Turn on at least one platform." });
  const shown = [];
  for (const p of on) {
    if (!isConnected(p)) blocking.push({ msg: `${PLATFORMS[p].name} is not connected.`, link: true, platform: p });
    for (const e of probs[p]) { blocking.push({ msg: e.msg, platform: p, field: e.field }); shown.push(e); }
  }
  const worst = S.media && S.media.checks ? on.filter((p) => S.media.checks[p].status === "bad") : [];
  return { on, blocking, worst, ok: !blocking.length && !S.upload && !(S.convert && S.convert.status === "running") };
}

// -------------------------------------------------------------- shared caption
function applyShared() {
  const text = S.shared;
  const firstLine = text.split("\n")[0].trim().slice(0, LIMITS.title);
  if (!S.touched.yt_title) S.d.youtube.title = firstLine;
  if (!S.touched.yt_description) S.d.youtube.description = text;
  if (!S.touched.ig_caption) S.d.instagram.caption = text;
  if (!S.touched.fb_description) S.d.facebook.description = text;
  if (ui) {
    setIfIdle(ui.inputs["yt-title"], S.d.youtube.title);
    setIfIdle(ui.inputs["yt-description"], S.d.youtube.description);
    setIfIdle(ui.inputs["ig-caption"], S.d.instagram.caption);
    setIfIdle(ui.inputs["fb-description"], S.d.facebook.description);
  }
}
function setIfIdle(el, v) { if (el && el.value !== v) el.value = v; }

// ------------------------------------------------------------------ upload
async function takeFile(file) {
  if (S.mode !== "edit") return;
  if (!file) return;
  if (!file.type.startsWith("video/") && !/\.(mp4|mov|m4v|mkv|webm|avi)$/i.test(file.name)) {
    S.uploadError = `${file.name} does not look like a video file.`;
    renderMedia();
    return;
  }
  if (S.objectUrl) URL.revokeObjectURL(S.objectUrl);
  if (S.media) api.del(`/api/media/${S.media.id}`).catch(() => {});
  S.uploadError = "";
  S.media = null;
  S.convert = null;
  S.file = file;
  S.objectUrl = URL.createObjectURL(file);
  S.upload = { pct: 0, loaded: 0, total: file.size, reading: false, name: file.name };
  renderMedia();
  refresh();
  try {
    const rec = await api.upload(file, (p) => {
      if (p.done) S.upload.reading = true;
      else { S.upload.loaded = p.loaded; S.upload.pct = (p.loaded / p.total) * 100; }
      updateUploadCard();
    });
    S.media = rec;
    S.upload = null;
    announce("Video added. Checks are ready.");
  } catch (e) {
    S.upload = null;
    S.file = null;
    URL.revokeObjectURL(S.objectUrl);
    S.objectUrl = null;
    S.uploadError = e.message;
  }
  renderMedia();
  refresh();
}

function removeMedia() {
  if (S.media) api.del(`/api/media/${S.media.id}`).catch(() => {});
  if (S.objectUrl) URL.revokeObjectURL(S.objectUrl);
  S.media = S.file = S.objectUrl = null;
  S.convert = null;
  S.uploadError = "";
  renderMedia();
  refresh();
}

// ----------------------------------------------------------------- convert
async function startConvert() {
  try {
    S.convert = await api.post(`/api/media/${S.media.id}/convert`);
  } catch (e) {
    toast(e.message);
    return;
  }
  renderMedia();
  refresh();
  clearInterval(S.convertPolling);
  S.convertPolling = setInterval(async () => {
    try {
      const st = await api.get(`/api/media/${S.media.id}/convert`);
      S.convert = st;
      if (st.status === "done") {
        S.media = st.media;
        clearInterval(S.convertPolling);
        announce("Converted. The video now fits all platforms.");
        renderMedia();
        refresh();
      } else if (st.status === "failed") {
        clearInterval(S.convertPolling);
        toast(st.error || "Conversion failed.");
        renderMedia();
        refresh();
      } else updateConvertBar();
    } catch { clearInterval(S.convertPolling); }
  }, 500);
}

// ---------------------------------------------------------------- publish
async function publish() {
  if (S.publishing || S.mode !== "edit") return;
  const st = publishState();
  if (!st.ok) { focusFirstProblem(st); return; }
  S.publishing = true;
  refresh();
  const platforms = {};
  for (const p of st.on) {
    const d = { ...S.d[p] };
    if (p === "instagram") d.cover_offset = Number(d.cover_offset) || 0;
    platforms[p] = d;
  }
  try {
    S.job = await api.post("/api/jobs", { media_id: S.media.id, platforms, request_id: S.requestId });
  } catch (e) {
    S.publishing = false;
    refresh();
    if (e.data && e.data.fields) toast("Some fields need fixing.", { hint: Object.values(e.data.fields).flat().join(" ") });
    else toast(e.message, { hint: e.hint });
    return;
  }
  S.publishing = false;
  S.mode = "run";
  if (ui) mountBody();
  announce(`Publishing to ${st.on.length} platform${st.on.length === 1 ? "" : "s"}`);
  startPolling();
}

function startPolling() {
  clearInterval(S.polling);
  S.polling = setInterval(async () => {
    try {
      S.job = await api.get(`/api/jobs/${S.job.id}`);
      updateRun();
      if (S.job.finished) {
        clearInterval(S.polling);
        const failed = Object.values(S.job.platforms).filter((x) => x.status === "failed").length;
        announce(failed ? `Finished with ${failed} failure${failed === 1 ? "" : "s"}.` : "All posts are live.");
      }
    } catch { /* transient; keep polling */ }
  }, 700);
}

async function retry(platform) {
  try {
    S.job = await api.post(`/api/jobs/${S.job.id}/retry/${platform}`);
    updateRun();
    startPolling();
  } catch (e) { toast(e.message); }
}

function newPost() {
  clearInterval(S.polling);
  if (S.objectUrl) URL.revokeObjectURL(S.objectUrl);
  S = fresh();
  mountBody();
}

function focusFirstProblem(st) {
  const first = st.blocking[0];
  if (!first) return;
  if (first.field && ui.inputs[first.field]) {
    setActive(first.platform);
    ui.inputs[first.field].focus();
  } else if (first.platform && first.link) location.hash = "#/accounts";
  toast(first.msg);
}

// ------------------------------------------------------------------ views
export function mountCompose(view, barSlot) {
  ui = { view, barSlot, inputs: {}, rows: {} };
  let sig = connSig();
  unsub = subscribe(() => {
    if (!ui) return;
    const now = connSig();
    if (now !== sig) { sig = now; renderTabs(); renderFit(); }
    refresh();
  });
  mountBody();
  if (S.mode === "run" && S.job && !S.job.finished) startPolling();
  window.addEventListener("keydown", onKey);
  window.addEventListener("dragenter", onDragEnter);
  window.addEventListener("dragleave", onDragLeave);
  window.addEventListener("drop", onDrop);
}

const connSig = () => ORDER.map((p) => (isConnected(p) ? 1 : 0)).join("") + (app.demo ? "d" : "");

export function unmountCompose() {
  window.removeEventListener("keydown", onKey);
  window.removeEventListener("dragenter", onDragEnter);
  window.removeEventListener("dragleave", onDragLeave);
  window.removeEventListener("drop", onDrop);
  if (unsub) unsub();
  clearInterval(S.polling);
  clearInterval(S.convertPolling);
  if (S.job && !S.job.finished && S.mode === "run") startPollingLater();
  ui = null;
}

// Keep a running job alive while the user visits another screen.
function startPollingLater() {
  const job = S.job;
  S.polling = setInterval(async () => {
    try {
      S.job = await api.get(`/api/jobs/${job.id}`);
      if (S.job.finished) clearInterval(S.polling);
    } catch { /* ignore */ }
  }, 1000);
}

function onKey(e) {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && S.mode === "edit") {
    e.preventDefault();
    publish();
  }
}
let dragDepth = 0;
function onDragEnter(e) { if (S.mode === "edit" && e.dataTransfer?.types?.includes("Files")) { dragDepth++; setDragOver(true); } }
function onDragLeave() { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) setDragOver(false); }
function onDrop(e) {
  dragDepth = 0;
  setDragOver(false);
  if (S.mode !== "edit" || !e.dataTransfer?.files?.length) return;
  takeFile(e.dataTransfer.files[0]);
}
function setDragOver(on) {
  document.querySelectorAll(".dropzone").forEach((z) => z.classList.toggle("over", on));
}

function mountBody() {
  const { view, barSlot } = ui;
  clear(view);
  clear(barSlot);
  ui.inputs = {};
  if (S.mode === "run") {
    A(view, h("div", { class: "compose-grid" }, h("div", { class: "stack", id: "left-col" }), h("div", { id: "right-col" })));
    renderMedia();
    buildRun(document.getElementById("right-col"));
    updateRun();
    return;
  }
  A(view, 
    h("div", { class: "compose-grid" },
      h("div", { class: "stack", id: "left-col" }),
      h("div", { id: "right-col" }, buildDetails())));
  renderMedia();
  renderTabs();
  A(barSlot, h("div", { class: "publish-bar", id: "publish-bar" }, h("div", { class: "publish-bar-inner", id: "bar-inner" })));
  refresh();
}

// ----- left column: dropzone / player + checks
function renderMedia() {
  const col = document.getElementById("left-col");
  if (!col) return;
  clear(col);
  if (S.upload) {
    A(col, h("section", { class: "panel dropzone", "aria-label": "Video" }, uploadCard()));
    return;
  }
  const panel = h("section", { class: S.media ? "panel" : "panel dropzone", "aria-label": "Video" });
  A(col, panel);
  if (!S.media) {
    const input = h("input", { type: "file", accept: "video/*,.mkv,.mov", class: "sr-only", id: "file-input", onchange: (e) => takeFile(e.target.files[0]) });
    A(panel,
      icon("film-strip", "big-icon"),
      h("h2", {}, "Drop a video here"),
      h("p", {}, "MP4 or MOV works best. CrossPost checks it against every platform before you publish."),
      h("div", { class: "row" },
        h("button", { class: "btn", type: "button", onclick: () => input.click() }, icon("upload-simple"), "Browse for a file"),
        input),
      S.uploadError && h("div", { class: "error-text", role: "alert" }, icon("warning"), S.uploadError));
    return;
  }
  const m = S.media;
  const player = h("div", { class: "player" }, h("video", { src: S.objectUrl, controls: true, preload: "metadata", "aria-label": `Preview of ${m.name}` }));
  ui.video = player.querySelector("video");
  A(panel, 
    player,
    h("div", { class: "file-head" },
      h("span", { class: "file-name", title: m.name }, m.name),
      h("div", { class: "row" },
        m.converted && chip("ok", "check", "Converted copy"),
        h("button", { class: "btn small ghost", type: "button", onclick: removeMedia, disabled: S.mode !== "edit" }, icon("x"), "Remove"))),
    h("div", { class: "section" }, fitSection(m)),
    h("div", { class: "section" }, h("div", { class: "section-title" }, h("h3", {}, "Video details")), facts(m)));
}

function uploadCard() {
  ui.uploadBar = h("div", { class: "progress", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100 }, h("i"));
  ui.uploadText = h("div", { class: "row spread" }, h("span", {}), h("span", { class: "mono dim" }));
  const card = h("div", { class: "upload-card" },
    h("div", { class: "row" }, icon("circle-notch", "spin"), h("strong", {}, "Adding to CrossPost")),
    h("div", { class: "muted file-name", title: S.upload.name }, S.upload.name),
    ui.uploadBar, ui.uploadText);
  updateUploadCard();
  return card;
}

function updateUploadCard() {
  if (!S.upload || !ui || !ui.uploadBar) return;
  const u = S.upload;
  ui.uploadBar.classList.toggle("indeterminate", u.reading);
  ui.uploadBar.firstChild.style.transform = u.reading ? "" : `scaleX(${u.pct / 100})`;
  ui.uploadBar.setAttribute("aria-valuenow", Math.round(u.pct));
  const [l, r] = ui.uploadText.children;
  l.textContent = u.reading ? "Reading the video and running checks..." : "Copying the file into the app";
  r.textContent = u.reading ? "" : `${Math.round(u.pct)}%  ${fmtBytes(u.loaded)} of ${fmtBytes(u.total)}`;
}

function facts(m) {
  if (!m.info) {
    return h("div", { class: "stack" },
      h("div", { class: "notice", role: "status" }, icon("warning"), h("div", {}, "Video checks are skipped because FFmpeg is not installed.",
        h("div", {}, "Install it with ", h("code", {}, "winget install Gyan.FFmpeg"), " and restart CrossPost."))),
      h("dl", { class: "facts" }, fact("Size", S.file ? fmtBytes(S.file.size) : "unknown"), fact("File", m.name)));
  }
  const i = m.info;
  const codec = (c, profile) => (c ? c.replace("h264", "H.264").replace("hevc", "HEVC").replace("aac", "AAC") + (profile ? ` ${profile}` : "") : "none");
  return h("dl", { class: "facts" },
    fact("Duration", fmtDuration(i.duration)),
    fact("Aspect ratio", i.aspect),
    fact("Resolution", i.width ? `${i.width} x ${i.height}` : "unknown"),
    fact("Frame rate", i.fps ? `${Number(i.fps).toFixed(i.fps % 1 ? 2 : 0)} fps` : "unknown"),
    fact("Video", codec(i.vcodec, i.vprofile)),
    fact("Audio", i.has_audio ? `${codec(i.acodec)}${i.sample_rate ? `  ${i.sample_rate / 1000} kHz` : ""}` : "none"),
    fact("File size", fmtBytes(i.size)),
    fact("Format", `.${i.ext}`));
}
const fact = (k, v) => h("div", {}, h("dt", {}, k), h("dd", { title: v }, v));

const FIT_LABEL = {
  ok: ["ok", "check-circle", "Fits"],
  warn: ["warn", "warning", "Works, with a warning"],
  bad: ["bad", "x-circle", "Won't work"],
  unknown: ["", "info", "Not checked"],
};

function fitSection(m) {
  ui.fitHost = h("div", {});
  fillFit();
  return ui.fitHost;
}

function renderFit() { if (ui && ui.fitHost && S.media) fillFit(); }

function fillFit() {
  const m = S.media;
  const host = ui.fitHost;
  clear(host);
  const needsFix = m.info && ORDER.some((p) => m.checks[p].status !== "ok");
  A(host, h("div", { class: "section-title" }, h("h3", {}, "Fit for each platform"),
    app.ffmpeg && m.info && S.mode === "edit" && convertControl(needsFix)));
  ui.convertHost = host.querySelector(".convert-host");
  const list = h("ul", { class: "fit-list" });
  for (const p of ORDER) {
    const c = m.checks[p];
    const [kind, ic, label] = FIT_LABEL[c.status];
    const notes = c.notes.filter((n) => n.level !== "info" || c.status !== "unknown");
    A(list, h("li", { class: `fit-item ${S.enabled[p] ? "on" : ""}` },
      glyph(p), h("span", { class: "name" }, PLATFORMS[p].name),
      chip(kind, ic, label),
      notes.length > 0 && h("ul", { class: "fit-notes" }, notes.map((n) => h("li", { class: `n-${n.level}` }, n.text)))));
  }
  A(host, list);
  if (S.convert && S.convert.status === "failed") A(host, h("div", { class: "error-text", role: "alert" }, icon("warning"), S.convert.error));
}

function convertControl(needsFix) {
  const running = S.convert && S.convert.status === "running";
  ui.convertBar = h("div", { class: "progress", role: "progressbar", "aria-label": "Conversion progress", "aria-valuemin": 0, "aria-valuemax": 100 }, h("i"));
  const wrap = h("div", { class: "convert-host row" });
  if (running) {
    A(wrap, h("span", { class: "dim mono", id: "convert-pct" }, "0%"), ui.convertBar);
    ui.convertBar.style.width = "120px";
    updateConvertBar();
  } else {
    A(wrap, h("button", { class: `btn small ${needsFix ? "" : "ghost"}`, type: "button", onclick: startConvert,
      title: "Re-encodes to 1080x1920, H.264, AAC 48 kHz, 30 fps with padding instead of stretching" }, icon("magic-wand"), "Make it fit everywhere"));
  }
  return wrap;
}

function updateConvertBar() {
  if (!ui || !ui.convertBar || !S.convert) return;
  const pct = Math.round((S.convert.progress || 0) * 100);
  ui.convertBar.firstChild.style.transform = `scaleX(${pct / 100})`;
  ui.convertBar.setAttribute("aria-valuenow", pct);
  const t = document.getElementById("convert-pct");
  if (t) t.textContent = `${pct}%`;
}

// ----- right column: caption + tabs
function buildDetails() {
  const caption = h("textarea", {
    class: "input", id: "shared", rows: 4, value: S.shared, placeholder: "Write once. It fills each tab until you edit that tab yourself.",
    oninput: (e) => { S.shared = e.target.value; applyShared(); refresh(); },
  });
  ui.inputs.shared = caption;
  return h("section", { class: "panel", "aria-label": "Details" },
    h("div", { class: "section" },
      h("div", { class: "field" },
        h("label", { for: "shared" }, "Shared caption", h("span", { class: "dim" }, "Fills all three tabs")),
        caption)),
    h("div", { class: "tabs", role: "tablist", "aria-label": "Platforms", id: "tabs" }),
    h("div", { id: "panel-host" }));
}

function renderTabs() {
  const tabs = document.getElementById("tabs");
  if (!tabs) return;
  clear(tabs);
  for (const p of ORDER) {
    const sw = h("input", { type: "checkbox", role: "switch", checked: S.enabled[p], "aria-label": `Publish to ${PLATFORMS[p].name}`,
      onchange: (e) => { S.enabled[p] = e.target.checked; renderTabs(); refresh(); renderFit(); } });
    A(tabs, h("div", { class: `tab ${S.enabled[p] ? "on" : ""}`, "aria-selected-group": S.active === p ? "true" : "false" },
      h("button", { role: "tab", type: "button", id: `tab-${p}`, "aria-selected": S.active === p ? "true" : "false", "aria-controls": "panel",
        tabIndex: S.active === p ? 0 : -1, onclick: () => setActive(p), onkeydown: tabKeys },
        glyph(p), PLATFORMS[p].name),
      h("label", { class: "switch", title: `Publish to ${PLATFORMS[p].name}` }, sw, h("span", { class: "track" }))));
  }
  renderPanel();
}

function tabKeys(e) {
  const i = ORDER.indexOf(S.active);
  let n = null;
  if (e.key === "ArrowRight") n = ORDER[(i + 1) % 3];
  if (e.key === "ArrowLeft") n = ORDER[(i + 2) % 3];
  if (n) { e.preventDefault(); setActive(n); document.getElementById(`tab-${n}`).focus(); }
}

function setActive(p) {
  S.active = p;
  renderTabs();
}

function renderPanel() {
  const host = document.getElementById("panel-host");
  if (!host) return;
  clear(host);
  ui.inputs = { shared: ui.inputs.shared };
  const p = S.active;
  const on = S.enabled[p];
  const builders = { youtube: youtubeFields, instagram: instagramFields, facebook: facebookFields };
  const panel = h("div", { class: `tab-panel ${on ? "" : "off"}`, role: "tabpanel", id: "panel", "aria-labelledby": `tab-${p}` });
  if (!on) {
    A(panel, h("div", { class: "off-note" }, glyph(p), `Not publishing to ${PLATFORMS[p].name}.`,
      h("button", { class: "btn small", type: "button", onclick: () => { S.enabled[p] = true; renderTabs(); refresh(); renderFit(); } }, "Turn on")));
  } else if (!isConnected(p)) {
    A(panel, h("div", { class: "connect-hint" }, icon("plug"),
      `${PLATFORMS[p].name} is not connected yet.`, h("a", { href: "#/accounts" }, "Connect")));
  }
  A(panel, h("div", { class: "stack fields" }, builders[p]()));
  A(host, panel);
  refresh();
}

function counter(id, value, max, unit = "") {
  const c = h("span", { class: "counter", id, "aria-live": "off" });
  setCounter(c, value, max, unit);
  return c;
}
function setCounter(el, value, max, unit = "") {
  if (!el) return;
  el.textContent = `${value}/${max}${unit}`;
  el.classList.toggle("over", value > max);
}

function bindText(key, platform, field, touchKey) {
  return (e) => {
    S.d[platform][field] = e.target.value;
    if (touchKey) S.touched[touchKey] = true;
    refresh();
  };
}

function youtubeFields() {
  const yt = S.d.youtube;
  const title = h("input", { class: "input", id: "yt-title", type: "text", value: yt.title, autocomplete: "off", "aria-describedby": "yt-title-err",
    oninput: bindText("title", "youtube", "title", "yt_title") });
  const desc = h("textarea", { class: "input", id: "yt-description", rows: 6, value: yt.description, oninput: bindText("d", "youtube", "description", "yt_description") });
  ui.inputs["yt-title"] = title;
  ui.inputs["yt-description"] = desc;
  const tags = h("input", { class: "input", id: "yt-tags", type: "text", value: yt.tags, placeholder: "minecraft, pvp, crimsyn", oninput: bindText("t", "youtube", "tags") });
  const priv = h("div", { class: "seg", role: "radiogroup", "aria-label": "Privacy" },
    ["public", "unlisted", "private"].map((v) => h("label", {},
      h("input", { type: "radio", name: "privacy", value: v, checked: yt.privacy === v, onchange: () => { yt.privacy = v; } }),
      h("span", {}, v[0].toUpperCase() + v.slice(1)))));
  const cat = h("select", { class: "input", id: "yt-category", onchange: (e) => { yt.category = e.target.value; } },
    CATEGORIES.map(([id, name]) => h("option", { value: id, selected: yt.category === id }, name)));
  return [
    h("div", { class: "field" },
      h("label", { for: "yt-title" }, "Title", counter("c-yt-title", yt.title.length, LIMITS.title)),
      title, h("div", { class: "error-text", id: "yt-title-err", hidden: true })),
    h("div", { class: "field" },
      h("label", { for: "yt-description" }, "Description", counter("c-yt-desc", yt.description.length, LIMITS.description)),
      desc, h("div", { class: "error-text", id: "yt-desc-err", hidden: true })),
    h("div", { class: "field" }, h("label", { for: "yt-tags" }, "Tags"), tags, h("div", { class: "help" }, "Separate with commas.")),
    h("div", { class: "grid-2" },
      h("div", { class: "field" }, h("span", { class: "label" }, "Privacy"), priv),
      h("div", { class: "field" }, h("label", { for: "yt-category" }, "Category"), cat)),
    h("div", {},
      toggle("Made for kids", "Required by YouTube. Leave off unless the video is directed at children.", yt.made_for_kids, (v) => { yt.made_for_kids = v; }),
      h("hr", { class: "hr" }),
      toggle("Notify subscribers", "Sends a notification when the video goes public.", yt.notify_subscribers, (v) => { yt.notify_subscribers = v; })),
  ];
}

function toggle(label, help, checked, onChange) {
  return h("div", { class: "toggle-row" },
    h("div", {}, h("div", { class: "t-label" }, label), help && h("div", { class: "help" }, help)),
    h("label", { class: "switch" }, h("input", { type: "checkbox", role: "switch", checked, "aria-label": label, onchange: (e) => onChange(e.target.checked) }), h("span", { class: "track" })));
}

function instagramFields() {
  const ig = S.d.instagram;
  const cap = h("textarea", { class: "input", id: "ig-caption", rows: 7, value: ig.caption, "aria-describedby": "ig-err",
    oninput: bindText("c", "instagram", "caption", "ig_caption") });
  ui.inputs["ig-caption"] = cap;
  const dur = S.media && S.media.info && S.media.info.duration ? Math.floor(S.media.info.duration * 10) / 10 : 0;
  const num = h("input", { class: "input mono", id: "ig-cover", type: "number", min: 0, step: 0.1, value: ig.cover_offset });
  const range = h("input", { type: "range", min: 0, max: dur || 1, step: 0.1, value: ig.cover_offset, "aria-label": "Cover frame position", disabled: !dur });
  const setOffset = (v, from) => {
    ig.cover_offset = v;
    if (from !== "num") num.value = v;
    if (from !== "range") range.value = v;
    if (ui.video && dur) ui.video.currentTime = Math.min(Number(v) || 0, dur);
    refresh();
  };
  num.addEventListener("input", (e) => setOffset(e.target.value, "num"));
  range.addEventListener("input", (e) => setOffset(e.target.value, "range"));
  ui.inputs["ig-cover"] = num;
  return [
    h("div", { class: "field" },
      h("label", { for: "ig-caption" }, "Caption",
        h("span", { class: "row" }, counter("c-ig-chars", ig.caption.length, LIMITS.caption),
          counter("c-ig-tags", count(HASHTAG, ig.caption), LIMITS.hashtags, " #"), counter("c-ig-ment", count(MENTION, ig.caption), LIMITS.mentions, " @"))),
      cap, h("div", { class: "error-text", id: "ig-err", hidden: true })),
    h("div", { class: "field" }, h("span", { class: "label" }, "Cover frame"),
      h("div", { class: "cover-row" }, range, h("div", { class: "row" }, num, h("span", { class: "dim" }, "s"))),
      h("div", { class: "help" }, "Pick the second of the video Instagram uses as the Reel cover. Drag to preview it in the player.")),
    toggle("Also share to feed", "Shows the Reel on your profile grid as well as the Reels tab.", ig.share_to_feed, (v) => { ig.share_to_feed = v; }),
  ];
}

function facebookFields() {
  const fb = S.d.facebook;
  const desc = h("textarea", { class: "input", id: "fb-description", rows: 6, value: fb.description, oninput: bindText("d", "facebook", "description", "fb_description") });
  ui.inputs["fb-description"] = desc;
  const long = S.media && S.media.info && S.media.info.duration > 90;
  return [
    h("div", { class: "field" }, h("label", { for: "fb-description" }, "Description", counter("c-fb", fb.description.length, 63000)), desc),
    h("div", { class: "help" }, long
      ? "This video is over 90 seconds, so it will be posted as a normal Page video instead of a Reel."
      : "Posts as a Reel on your Facebook Page. Personal profiles cannot be posted to by API."),
  ];
}

// ----- sticky bar + counters
function refresh() {
  if (!ui) return;
  const yt = S.d.youtube, ig = S.d.instagram;
  setCounter(document.getElementById("c-yt-title"), yt.title.length, LIMITS.title);
  setCounter(document.getElementById("c-yt-desc"), yt.description.length, LIMITS.description);
  setCounter(document.getElementById("c-ig-chars"), ig.caption.length, LIMITS.caption);
  setCounter(document.getElementById("c-ig-tags"), count(HASHTAG, ig.caption), LIMITS.hashtags, " #");
  setCounter(document.getElementById("c-ig-ment"), count(MENTION, ig.caption), LIMITS.mentions, " @");
  setCounter(document.getElementById("c-fb"), S.d.facebook.description.length, 63000);

  const probs = problems();
  const mark = (id, errId, list) => {
    const input = ui.inputs[id], err = document.getElementById(errId);
    if (input) input.setAttribute("aria-invalid", list.length ? "true" : "false");
    if (err) { err.hidden = !list.length; err.replaceChildren(...(list.length ? [icon("warning"), list[0].msg] : [])); }
  };
  mark("yt-title", "yt-title-err", S.touched.yt_title || yt.title ? probs.youtube.filter((e) => e.field === "yt-title" && yt.title.length > 0) : []);
  mark("yt-description", "yt-desc-err", probs.youtube.filter((e) => e.field === "yt-description"));
  mark("ig-caption", "ig-err", probs.instagram.filter((e) => e.field === "ig-caption"));

  const inner = document.getElementById("bar-inner");
  if (!inner || S.mode !== "edit") return;
  const st = publishState();
  const n = st.on.length;
  clear(inner);
  const first = st.blocking[0];
  const status = h("div", { class: "bar-status", "aria-live": "polite" });
  if (first) {
    A(status, h("span", { class: "problem" }, icon("warning"), first.msg,
      first.link && h("a", { href: "#/accounts" }, "Connect")),
      st.blocking.length > 1 && h("span", { class: "detail dim" }, `and ${st.blocking.length - 1} more to fix`));
  } else {
    A(status, h("strong", {}, n === 1 ? `Ready for ${PLATFORMS[st.on[0]].name}` : `Ready for ${n} platforms`),
      h("span", { class: "detail" }, st.on.map((p) => PLATFORMS[p].name).join(", ") + (st.worst.length ? `. ${names(st.worst)} may reject this video.` : "")));
  }
  const btn = h("button", { class: "btn primary big", type: "button", id: "publish-btn", "aria-disabled": st.ok && !S.publishing ? null : "true", onclick: publish },
    icon("rocket-launch"), S.publishing ? "Starting..." : n ? `Publish to ${n} platform${n === 1 ? "" : "s"}` : "Publish", h("kbd", {}, "Ctrl Enter"));
  A(inner, status, h("div", { class: "bar-actions" }, btn));
}

// ----- run view
function buildRun(host) {
  clear(host);
  const rows = h("ol", { class: "run-rows" });
  ui.rows = {};
  for (const p of ORDER.filter((x) => S.job.platforms[x])) {
    const row = buildRow(p);
    ui.rows[p] = row;
    A(rows, row.el);
  }
  ui.runHead = h("div", { class: "run-head" });
  ui.results = h("div", { class: "results", hidden: true });
  A(host, h("section", { class: "panel", "aria-label": "Publishing" }, ui.runHead, rows, ui.results));
}

function buildRow(p) {
  const who = h("div", { class: "who" }, glyph(p), PLATFORMS[p].name);
  const steps = h("ol", { class: "steps", "aria-label": "Progress" }, STAGES.map((s) => h("li", { dataset: { stage: s } }, STAGE_LABEL[s])));
  const bar = h("div", { class: "progress", role: "progressbar", "aria-label": `${PLATFORMS[p].name} upload`, "aria-valuemin": 0, "aria-valuemax": 100 }, h("i"));
  const state = h("div", { class: "run-state" });
  const body = h("div", { class: "run-main" });
  const actions = h("div", { class: "run-actions" });
  const el = h("li", { class: "run-row" }, who, body, actions);
  let lastKey = "";
  return {
    el,
    update(st) {
      const stageIdx = st.status === "failed" ? -1 : STAGES.indexOf(st.status === "queued" ? "uploading" : st.status);
      const key = JSON.stringify([st.status, st.url, st.error, st.note]);
      steps.querySelectorAll("li").forEach((li, i) => {
        li.className = st.status === "done" || i < stageIdx ? "done" : i === stageIdx ? "current" : "";
      });
      if (st.status === "done") steps.querySelectorAll("li").forEach((li) => (li.className = "done"));
      const uploading = st.status === "uploading" || st.status === "queued";
      bar.firstChild.style.transform = `scaleX(${(st.progress || 0) / 100})`;
      bar.setAttribute("aria-valuenow", Math.round(st.progress || 0));
      bar.classList.toggle("indeterminate", st.status === "processing" || st.status === "publishing");
      const pctEl = state.querySelector(".pct");
      if (pctEl) pctEl.textContent = uploading ? `${Math.round(st.progress || 0)}%` : "";
      if (key === lastKey) return;
      lastKey = key;
      clear(body); clear(actions); clear(state);
      if (st.status === "done") {
        const url = st.url;
        A(state, chip("ok", "check-circle", "Done"));
        A(body, state, h("div", { class: "link-line" }, h("a", { href: url, target: "_blank", rel: "noopener noreferrer", title: url }, url)),
          st.note && h("div", { class: "help" }, icon("info"), " ", st.note));
        A(actions, copyButton(() => url), h("a", { class: "btn small", href: url, target: "_blank", rel: "noopener noreferrer" }, icon("arrow-square-out"), "Open"));
      } else if (st.status === "failed") {
        const e = st.error || {};
        A(state, chip("bad", "x-circle", "Failed"));
        A(body, state, h("div", { class: "fail-box" },
          h("div", { class: "msg" }, e.message || "Something went wrong."),
          e.hint && h("div", { class: "next" }, h("strong", {}, "Next step: "), e.hint)));
        A(actions, 
          e.reconnect && h("a", { class: "btn small", href: "#/accounts" }, icon("plug"), "Reconnect"),
          h("button", { class: "btn small", type: "button", onclick: () => retry(p) }, icon("arrow-clockwise"), "Retry"));
      } else {
        const labels = { queued: "Waiting to start", uploading: "Uploading", processing: "Processing", publishing: "Publishing" };
        A(state, icon("circle-notch", "spin"), h("strong", {}, labels[st.status] || st.status), h("span", { class: "pct" }));
        A(body, state, bar, steps);
      }
      if (st.status === "done" || st.status === "failed") A(body, steps);
    },
  };
}

function updateRun() {
  if (!ui || !ui.rows || S.mode !== "run" || !S.job) return;
  for (const p of Object.keys(ui.rows)) ui.rows[p].update(S.job.platforms[p]);
  const sts = Object.entries(S.job.platforms);
  const done = sts.filter(([, s]) => s.status === "done");
  const failed = sts.filter(([, s]) => s.status === "failed");
  const finished = S.job.finished;
  clear(ui.runHead);
  let title, sub;
  if (!finished) {
    title = `Publishing ${S.media ? S.media.name : S.job.file_name}`;
    sub = `${done.length} of ${sts.length} finished. You can leave this screen open or check History later.`;
  } else if (!failed.length) {
    title = sts.length === 1 ? "Your post is live" : `All ${sts.length} posts are live`;
    sub = S.job.demo ? "Demo mode: these links are fake." : "Copy the links or open them to check each post.";
  } else {
    title = `${done.length} of ${sts.length} published`;
    sub = `${names(failed.map(([p]) => p))} did not go through. Retry only the ones that failed.`;
  }
  A(ui.runHead, h("div", {}, h("h1", {}, title), h("p", {}, sub)),
    finished && h("div", { class: "row wrap" },
      h("button", { class: "btn", type: "button", onclick: () => (location.hash = "#/history") }, icon("clock-counter-clockwise"), "View history"),
      h("button", { class: "btn primary", type: "button", onclick: newPost }, icon("plus"), "Post another video")));
  ui.results.hidden = !(finished && done.length);
  if (!ui.results.hidden) {
    const text = done.map(([p, s]) => `${PLATFORMS[p].name}: ${s.url}`).join("\n");
    if (ui.results.dataset.text !== text) {
      ui.results.dataset.text = text;
      clear(ui.results);
      A(ui.results, h("div", { class: "row spread" }, h("h3", {}, "All links"), copyButton(() => text, "Copy all", "btn")), h("pre", {}, text));
    }
  }
}
