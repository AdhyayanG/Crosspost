// Tiny DOM helpers. Everything is built with textContent, never innerHTML, so user text cannot inject markup.
const SVG_NS = "http://www.w3.org/2000/svg";

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === "for") el.htmlFor = v;
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k in el && !k.includes("-")) el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return el;
}

export function clear(el) {
  el.replaceChildren();
  return el;
}

export function icon(name, cls = "") {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", `icon ${cls}`.trim());
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG_NS, "use");
  use.setAttribute("href", `/static/icons/sprite.svg#i-${name}`);
  svg.append(use);
  return svg;
}

export const PLATFORMS = {
  youtube: { name: "YouTube", glyph: "youtube-logo" },
  instagram: { name: "Instagram", glyph: "instagram-logo" },
  facebook: { name: "Facebook", glyph: "facebook-logo" },
};
export const ORDER = ["youtube", "instagram", "facebook"];

export function glyph(platform, cls = "") {
  return h("span", { class: `glyph ${cls}`.trim() }, icon(PLATFORMS[platform].glyph));
}

export function fmtDuration(s) {
  if (s == null) return "unknown";
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${String(sec).padStart(2, "0")}`;
}

export function fmtBytes(n) {
  if (n >= 1024 ** 3) return `${(n / 1024 ** 3).toFixed(2)} GB`;
  if (n >= 1024 ** 2) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(n / 1024))} KB`;
}

export function fmtDate(ts) {
  const d = new Date(ts * 1000);
  return d.toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
}

export function announce(text) {
  const live = document.getElementById("live");
  live.textContent = "";
  setTimeout(() => (live.textContent = text), 30);
}

export function toast(message, { kind = "bad", hint = "", ms = 7000 } = {}) {
  const box = document.getElementById("toasts");
  const el = h("div", { class: `toast ${kind}`, role: kind === "bad" ? "alert" : "status" },
    icon(kind === "bad" ? "warning" : "check-circle"),
    h("div", {}, h("div", {}, message), hint && h("div", { class: "hint" }, hint)),
    h("button", { class: "btn ghost small", "aria-label": "Dismiss", onclick: () => el.remove() }, icon("x")));
  box.append(el);
  if (ms) setTimeout(() => el.remove(), ms);
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = h("textarea", { value: text, class: "sr-only" });
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  }
}

// Copy button with visible "Copied" feedback.
export function copyButton(getText, label = "Copy", cls = "btn small") {
  const idle = () => [icon("copy"), label];
  const btn = h("button", { class: cls, type: "button" }, ...idle());
  let timer;
  btn.addEventListener("click", async () => {
    const ok = await copyText(getText());
    btn.replaceChildren(icon(ok ? "check" : "warning"), ok ? "Copied" : "Copy failed");
    announce(ok ? "Copied to clipboard" : "Copy failed");
    clearTimeout(timer);
    timer = setTimeout(() => btn.replaceChildren(...idle()), 1600);
  });
  return btn;
}

export function chip(kind, iconName, text) {
  return h("span", { class: `chip ${kind}` }, iconName && icon(iconName), text);
}
