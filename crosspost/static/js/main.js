import { api } from "./api.js";
import { app, refreshAccounts, refreshState, setDemo, subscribe } from "./store.js";
import { clear, glyph, h, icon, ORDER, PLATFORMS, toast } from "./ui.js";
import { mountCompose, unmountCompose } from "./compose.js";
import { mountHistory } from "./history.js";
import { mountAccounts, unmountAccounts } from "./accounts.js";

const ROUTES = {
  compose: { label: "Compose", icon: "paper-plane-tilt", mount: mountCompose, unmount: unmountCompose },
  history: { label: "History", icon: "clock-counter-clockwise", mount: mountHistory },
  accounts: { label: "Accounts", icon: "plugs-connected", mount: mountAccounts, unmount: unmountAccounts },
};

const view = document.getElementById("view");
const barSlot = document.getElementById("bar-slot");
let current = null;

function route() {
  const name = (location.hash.match(/^#\/(\w+)/) || [])[1];
  return ROUTES[name] ? name : "compose";
}

function renderNav() {
  const nav = document.getElementById("nav");
  clear(nav);
  for (const [name, r] of Object.entries(ROUTES)) {
    nav.append(h("a", { href: `#/${name}`, "aria-current": name === current ? "page" : null },
      icon(r.icon), h("span", { class: "lbl" }, r.label)));
  }
}

function renderConnections() {
  const box = document.getElementById("conn");
  clear(box);
  for (const p of ORDER) {
    const a = app.accounts && app.accounts[p];
    const state = !a ? "off" : a.needs_reconnect ? "warn" : a.connected ? "ok" : "off";
    const label = state === "ok" ? `${PLATFORMS[p].name}: connected` : state === "warn" ? `${PLATFORMS[p].name}: reconnect needed` : `${PLATFORMS[p].name}: not connected`;
    box.append(h("a", { href: "#/accounts", title: label, "aria-label": label },
      glyph(p, state === "ok" ? "on-glyph" : ""), h("span", { class: `dot ${state}` }),
      h("span", { class: "lbl" }, PLATFORMS[p].name)));
  }
}

function renderBanner() {
  const box = document.getElementById("banner");
  clear(box);
  if (!app.demo) return;
  box.append(h("div", { class: "banner", role: "status" },
    h("span", { class: "banner-tag" }, icon("flask"), h("strong", {}, "Demo mode: nothing is posted")),
    h("span", { class: "dim" }, "Fake accounts, fake links."),
    h("button", { class: "btn small", onclick: () => setDemo(false).catch((e) => toast(e.message)) }, "Turn off demo mode")));
}

async function show() {
  const name = route();
  if (current && ROUTES[current].unmount) ROUTES[current].unmount();
  current = name;
  barSlot.replaceChildren();
  clear(view);
  view.classList.remove("no-bar");
  renderNav();
  ROUTES[name].mount(view, barSlot);
  document.title = `${ROUTES[name].label} · CrossPost`;
}

window.addEventListener("hashchange", () => { show(); view.focus({ preventScroll: true }); });

// Stop the browser from navigating to a dropped file when it lands outside a drop zone.
for (const type of ["dragover", "drop"]) window.addEventListener(type, (e) => e.preventDefault());

subscribe(() => { renderConnections(); renderBanner(); });
window.addEventListener("focus", () => refreshAccounts().catch(() => {}));
setInterval(() => api.post("/api/heartbeat").catch(() => {}), 15000);

(async () => {
  try {
    await refreshState();
  } catch (e) {
    toast(e.message, { hint: "Reload the window. If this keeps happening, restart CrossPost." });
  }
  api.post("/api/heartbeat").catch(() => {});
  show();
})();
