import { api } from "./api.js";
import { app, refreshAccounts, refreshState, setAccounts, setDemo, subscribe } from "./store.js";
import { chip, clear, copyButton, glyph, h, icon, toast } from "./ui.js";

let host = null;
let unsub = null;
let poll = null;
const form = { appId: "", appSecret: "", configId: "", token: "", showSecret: false };

export function mountAccounts(view) {
  view.append(h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Accounts"),
    h("p", {}, "Connect each account once. Keys and tokens are stored in Windows Credential Manager, never in a file."))));
  host = h("div", { class: "accounts" });
  view.append(host);
  render();
  refreshState().then(render).catch(() => {});
  unsub = subscribe(() => { if (!hasFocusInside()) render(); });
  poll = setInterval(() => {
    const a = app.accounts;
    if (a && ((a.youtube && a.youtube.connecting) || (a.meta && a.meta.connecting))) refreshAccounts().catch(() => {});
  }, 1500);
}

export function unmountAccounts() {
  if (unsub) unsub();
  clearInterval(poll);
  host = null;
}

const hasFocusInside = () => {
  const el = document.activeElement;
  return !!(host && host.contains(el) && (el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && !["checkbox", "radio", "file"].includes(el.type))));
};

async function act(fn, success) {
  try {
    const r = await fn();
    if (r && r.accounts) setAccounts(r.accounts);
    else if (r && r.youtube) setAccounts(r);
    if (success) toast(success, { kind: "ok", ms: 3500 });
    return r;
  } catch (e) {
    toast(e.message, { hint: e.hint });
  }
}

function render() {
  if (!host) return;
  clear(host);
  const a = app.accounts || {};
  host.append(demoPanel(), youtubePanel(a.youtube || {}), metaPanel(a), settingsPanel());
}

// ----------------------------------------------------------------- demo mode
function demoPanel() {
  return h("section", { class: "panel" }, h("div", { class: "section" },
    h("div", { class: "toggle-row" },
      h("div", {}, h("h2", {}, "Demo mode"),
        h("div", { class: "help" }, "Try the whole app with fake accounts and fake links. Nothing is posted. Works with no keys.")),
      h("label", { class: "switch" },
        h("input", { type: "checkbox", role: "switch", checked: app.demo, "aria-label": "Demo mode", onchange: (e) => act(() => setDemo(e.target.checked).then(() => null)) }),
        h("span", { class: "track" })))));
}

// ------------------------------------------------------------------- YouTube
function statusChip(s) {
  if (s.needs_reconnect) return chip("warn", "warning", "Reconnect needed");
  if (s.connected) return chip("ok", "check-circle", "Connected");
  if (s.connecting) return chip("accent", "circle-notch", "Waiting for Google");
  return chip("", "plug", "Not connected");
}

function youtubePanel(s) {
  const fileInput = h("input", { type: "file", accept: ".json,application/json", class: "sr-only", id: "yt-file",
    onchange: async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      await act(async () => api.post("/api/accounts/youtube/client-secret", { text: await f.text() }), "Google client secret saved.");
    } });
  const lines = [];
  if (s.connected) {
    lines.push(h("div", { class: "acct-line is-on" }, h("div", { class: "who" }, glyph("youtube"), h("span", {}, "Channel"), h("strong", {}, s.name || "Connected")),
      h("button", { class: "btn small", type: "button", onclick: () => act(() => api.post("/api/accounts/youtube/disconnect", {})) }, "Disconnect")));
  } else {
    lines.push(h("div", { class: "acct-line" }, h("div", { class: "who" }, glyph("youtube"), h("span", { class: "muted" }, s.configured ? "Google client secret loaded" : "No client secret loaded yet")),
      h("div", { class: "row" },
        h("button", { class: "btn small", type: "button", onclick: () => fileInput.click() }, icon("upload-simple"), s.configured ? "Replace client_secret.json" : "Load client_secret.json"),
        fileInput,
        h("button", { class: "btn primary small", type: "button", disabled: !s.configured,
          onclick: () => act(() => api.post("/api/accounts/youtube/connect"), null) }, icon("plug"), s.connecting ? "Open sign-in again" : s.needs_reconnect ? "Reconnect" : "Connect YouTube"),
        s.connecting && h("button", { class: "btn small", type: "button", onclick: () => act(() => api.post("/api/accounts/youtube/cancel")) }, "Cancel"))));
  }
  const banner = s.needs_reconnect && h("div", { class: "notice", role: "alert" }, icon("warning"),
    h("div", {}, h("strong", {}, "YouTube needs you to sign in again. "), s.message));
  const err = s.error && h("div", { class: "error-text", role: "alert" }, icon("warning"), s.error);
  const connectingNote = s.connecting && h("div", { class: "notice", role: "status" }, icon("circle-notch", "spin"), "A Google sign-in page opened in your browser. Finish it there, then come back. Closed it? Press Open sign-in again.");
  return h("section", { class: "panel" },
    h("div", { class: "acct-head" }, h("h2", {}, glyph("youtube"), "YouTube"), statusChip(s)),
    h("div", { class: "section stack" }, banner, connectingNote, err, h("div", { class: "acct-lines" }, lines),
      setup("Set up YouTube (once)", !s.configured, [
        h("li", {}, h("div", {}, h("strong", {}, "Create a Google Cloud project. "), "Open ", h("code", {}, "console.cloud.google.com"), ", press the project picker, then New project. Name it CrossPost.")),
        h("li", {}, h("div", {}, h("strong", {}, "Enable YouTube Data API v3. "), "APIs & Services, then Library. Search for YouTube Data API v3 and press Enable.")),
        h("li", {}, h("div", {}, h("strong", {}, "Set up the OAuth consent screen. "),
          "APIs & Services, then OAuth consent screen (or Google Auth Platform). If Google offers a personal-use audience, pick it. Testing mode signs you out every 7 days.",
          h("ul", {}, h("li", {}, "If there is no personal-use option, choose External and add your own Google account as a test user."),
            h("li", {}, "You can publish the app to production later. For your own account, click through the unverified-app warning.")))),
        h("li", {}, h("div", {}, h("strong", {}, "Create an OAuth client. "), "Credentials, Create credentials, OAuth client ID. Application type: ", h("strong", {}, "Desktop app"), ".")),
        h("li", {}, h("div", {}, h("strong", {}, "Download the JSON. "), "Press Download JSON on the new client. Then press Load client_secret.json above.")),
        h("li", {}, h("div", {}, h("strong", {}, "Press Connect YouTube. "), "Sign in, pick your channel's Google account and allow upload and read access.")),
      ])));
}

// ---------------------------------------------------------------------- Meta
function metaPanel(a) {
  const m = a.meta || {};
  const ig = a.instagram || {}, fb = a.facebook || {};
  const connected = fb.connected;
  const pickers = [];
  if (m.pending_pages && m.pending_pages.length) {
    let chosen = m.pending_pages[0].id;
    pickers.push(h("div", { class: "stack" }, h("strong", {}, "Choose the Facebook Page to post to"),
      h("div", { class: "page-choice", role: "radiogroup", "aria-label": "Facebook Page" },
        m.pending_pages.map((p, i) => h("label", {}, h("input", { type: "radio", name: "page", value: p.id, checked: i === 0, onchange: () => { chosen = p.id; } }),
          h("span", {}, p.name, h("span", { class: "dim" }, p.instagram ? `  with Instagram @${p.instagram}` : "  (no Instagram linked)"))))),
      h("div", {}, h("button", { class: "btn primary small", type: "button", onclick: () => act(() => api.post("/api/accounts/meta/select-page", { page_id: chosen }), "Page connected.") }, "Use this Page"))));
  }
  const lines = h("div", { class: "acct-lines" },
    h("div", { class: `acct-line ${ig.connected ? "is-on" : ""}` }, h("div", { class: "who" }, glyph("instagram"), h("span", {}, "Instagram"),
      ig.connected ? h("strong", {}, ig.name) : h("span", { class: "muted" }, connected ? "No Instagram account linked to this Page" : "Not connected"))),
    h("div", { class: `acct-line ${fb.connected ? "is-on" : ""}` }, h("div", { class: "who" }, glyph("facebook"), h("span", {}, "Facebook Page"),
      fb.connected ? h("strong", {}, fb.name) : h("span", { class: "muted" }, "Not connected"))));
  const notice = [];
  if (connected && !ig.linked) notice.push(h("div", { class: "notice", role: "status" }, icon("warning"),
    "This Page has no linked Instagram professional account. Switch Instagram to a Creator or Business account, link it to the Page in Page settings, then reconnect."));
  if (m.needs_reconnect) notice.push(h("div", { class: "notice", role: "alert" }, icon("warning"), "Meta no longer accepts your login. Press Connect to sign in again."));
  if (m.error) notice.push(h("div", { class: "error-text", role: "alert" }, icon("warning"), m.error));
  if (m.connecting && !m.error && !pickers.length) notice.push(h("div", { class: "notice", role: "status" }, icon("circle-notch", "spin"), "A Facebook login page opened in your browser. Finish it there, then come back. Closed it? Press Open login again."));

  const secret = h("input", { class: "input mono", id: "m-secret", type: form.showSecret ? "text" : "password", autocomplete: "off", spellcheck: false,
    value: form.appSecret, placeholder: m.configured ? "Saved. Leave blank to keep it." : "App Secret", oninput: (e) => { form.appSecret = e.target.value; } });
  const appForm = h("form", { class: "stack", onsubmit: (e) => { e.preventDefault(); saveMeta(); } },
    h("div", { class: "grid-2" },
      h("div", { class: "field" }, h("label", { for: "m-id" }, "App ID"),
        h("input", { class: "input mono", id: "m-id", type: "text", inputMode: "numeric", autocomplete: "off", value: form.appId || m.app_id || "", oninput: (e) => { form.appId = e.target.value; } })),
      h("div", { class: "field" }, h("label", { for: "m-secret" }, "App Secret"),
        h("div", { class: "pw" }, secret,
          h("button", { class: "btn ghost small", type: "button", "aria-label": form.showSecret ? "Hide secret" : "Show secret",
            onclick: () => { form.showSecret = !form.showSecret; secret.type = form.showSecret ? "text" : "password"; } }, icon(form.showSecret ? "eye-slash" : "eye"))))),
    h("div", { class: "field" }, h("label", { for: "m-config" }, "Facebook Login for Business configuration ID", h("span", { class: "dim" }, "Optional")),
      h("input", { class: "input mono", id: "m-config", type: "text", autocomplete: "off", value: form.configId || m.config_id || "", oninput: (e) => { form.configId = e.target.value; } }),
      h("div", { class: "help" }, "If set, Meta uses this configuration's permissions instead of the scopes CrossPost asks for.")),
    h("div", { class: "row wrap" },
      h("button", { class: "btn", type: "submit" }, "Save app keys"),
      h("button", { class: "btn primary", type: "button", disabled: !m.configured, onclick: connectMeta },
        icon("plug"), m.connecting ? "Open login again" : connected ? "Reconnect" : "Connect Facebook and Instagram"),
      m.connecting && h("button", { class: "btn", type: "button", onclick: () => act(() => api.post("/api/accounts/meta/cancel")) }, "Cancel"),
      connected && h("button", { class: "btn", type: "button", onclick: () => act(() => api.post("/api/accounts/meta/disconnect", {})) }, "Disconnect")));

  const tokenBox = h("details", { class: "setup" }, h("summary", {}, "No luck with the login window? Paste a user access token", icon("caret-down")),
    h("div", { class: "inner stack" },
      h("p", { class: "muted" }, "Open Graph API Explorer, pick your app, add the permissions listed below, press Generate Access Token, and paste it here. CrossPost trades it for a long-lived token and finds your Page."),
      h("textarea", { class: "input mono", rows: 3, "aria-label": "User access token", spellcheck: false, placeholder: "EAA...", oninput: (e) => { form.token = e.target.value; } }, form.token),
      h("div", {}, h("button", { class: "btn small", type: "button", disabled: !m.configured, onclick: async () => {
        const r = await act(() => api.post("/api/accounts/meta/token", { token: form.token }), "Token accepted.");
        if (r) form.token = "";
      } }, "Use this token"))));

  return h("section", { class: "panel" },
    h("div", { class: "acct-head" }, h("h2", {}, glyph("instagram"), glyph("facebook"), "Instagram and Facebook Page"), statusChip(m.needs_reconnect ? { needs_reconnect: true } : { connected, connecting: m.connecting })),
    h("div", { class: "section stack" }, notice, lines, pickers),
    h("div", { class: "section stack" }, h("h3", {}, "Meta app keys"), appForm, tokenBox),
    h("div", { class: "section stack" }, setup("Set up Instagram and Facebook (once)", !m.configured, [
      h("li", {}, h("div", {}, h("strong", {}, "Prepare Instagram. "), "In the Instagram app: Settings, Account type and tools, switch to a ", h("strong", {}, "Creator"), " (or Business) account. Then link it to a Facebook Page you admin (Page settings, Linked accounts).")),
      h("li", {}, h("div", {}, h("strong", {}, "Create a Meta app. "), "Go to ", h("code", {}, "developers.facebook.com"), ", My Apps, Create app. Choose the use case for managing Pages and Instagram content (Business type).")),
      h("li", {}, h("div", {}, h("strong", {}, "Add the products. "), "Add Facebook Login for Business and the Instagram API with Facebook Login.")),
      h("li", {}, h("div", {}, h("strong", {}, "Allow CrossPost's address. "), "In Facebook Login settings, add this under Valid OAuth Redirect URIs:",
        h("div", { class: "copy-row" }, h("code", {}, m.redirect_uri || "http://localhost:8765/api/meta/callback"), copyButton(() => m.redirect_uri || "http://localhost:8765/api/meta/callback")))),
      h("li", {}, h("div", {}, h("strong", {}, "Keep the app in Development mode. "), "Posting to your own accounts works with Standard Access, so no App Review is needed. Your Facebook user must be an admin of the app.")),
      h("li", {}, h("div", {}, h("strong", {}, "Copy the keys. "), "App settings, Basic: copy the App ID and App Secret into the boxes above and press Save app keys. If you use Facebook Login for Business, paste its configuration ID too.")),
      h("li", {}, h("div", {}, h("strong", {}, "Connect. "), "Press Connect Facebook and Instagram. Accept every permission and choose your Page when asked.",
        h("ul", {}, h("li", {}, "Permissions requested: pages_show_list, pages_read_engagement, pages_manage_posts, instagram_basic, instagram_content_publish, business_management."),
          h("li", {}, "Personal Facebook profiles cannot be posted to by API. Only Pages."),
          h("li", {}, "In Development mode, make one test post and check from another account that it is public.")))),
    ])));
}

async function saveMeta() {
  await act(() => api.post("/api/accounts/meta/config", {
    app_id: form.appId || app.accounts.meta.app_id || "", app_secret: form.appSecret, config_id: form.configId || (app.accounts.meta.config_id || ""),
  }), "Meta app keys saved.");
  form.appSecret = "";
  render();
}

async function connectMeta() {
  const r = await act(() => api.post("/api/accounts/meta/start"), null);
  if (r) toast("Facebook login opened in your browser.", { kind: "ok", ms: 4000 });
}

// ------------------------------------------------------------------ settings
function settingsPanel() {
  const s = app.settings || {};
  return h("section", { class: "panel" }, h("div", { class: "section stack" },
    h("h2", {}, "Settings and storage"),
    h("div", { class: "grid-2" },
      h("div", { class: "field" }, h("label", { for: "s-graph" }, "Graph API version"),
        h("input", { class: "input mono", id: "s-graph", type: "text", value: s.graph_version || "v26.0", onchange: (e) => saveSetting({ graph_version: e.target.value }) })),
      h("div", { class: "field" }, h("label", { for: "s-days" }, "Delete uploaded videos after (days)"),
        h("input", { class: "input mono", id: "s-days", type: "number", min: 1, max: 365, value: s.retention_days || 7, onchange: (e) => saveSetting({ retention_days: e.target.value }) }))),
    h("ul", { class: "help" },
      h("li", {}, "Keys and tokens: Windows Credential Manager, entries named CrossPost."),
      h("li", {}, "Settings: %APPDATA%\\CrossPost\\settings.json. History: %APPDATA%\\CrossPost\\history.db."),
      h("li", {}, "Uploaded videos: %LOCALAPPDATA%\\CrossPost\\media, removed automatically."))));
}

async function saveSetting(body) {
  await act(() => api.post("/api/settings", body), "Saved.");
  refreshState().catch(() => {});
}

function setup(title, open, items) {
  return h("details", { class: "setup", open }, h("summary", {}, title, icon("caret-down")), h("div", { class: "inner" }, h("ol", { class: "how" }, items)));
}
