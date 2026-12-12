import { api } from "./api.js";
import { chip, clear, copyButton, fmtDate, glyph, h, icon, ORDER, PLATFORMS, toast } from "./ui.js";

export async function mountHistory(view) {
  view.append(h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "History"), h("p", {}, "Every post CrossPost has published, with its links."))));
  const host = h("div", {}, h("section", { class: "panel" }, h("div", { class: "history-list" },
    [0, 1, 2].map(() => h("div", { class: "history-item" }, h("div", { class: "skeleton thumb" }), h("div", { class: "skeleton" }), h("div", { class: "skeleton" }))))));
  view.append(host);
  let items;
  try {
    items = (await api.get("/api/history")).items;
  } catch (e) {
    clear(host);
    host.append(h("div", { class: "notice", role: "alert" }, icon("warning"), e.message));
    return;
  }
  render(host, items);
}

function render(host, items) {
  clear(host);
  if (!items.length) {
    host.append(h("section", { class: "panel" }, h("div", { class: "empty" },
      icon("clock-counter-clockwise", "big-icon"),
      h("h2", {}, "Nothing posted yet"),
      h("p", {}, "Posts you publish show up here with their dates and links, so you can find them again."),
      h("a", { class: "btn primary", href: "#/compose" }, icon("paper-plane-tilt"), "Compose a post"))));
    return;
  }
  const list = h("div", { class: "history-list" });
  for (const item of items) list.append(row(item, host, items));
  host.append(h("section", { class: "panel" }, list));
}

function row(item, host, items) {
  const thumb = h("div", { class: "thumb" }, icon("film-strip"));
  if (item.has_thumb) {
    api.blobUrl(`/api/history/${item.id}/thumb`).then((url) => thumb.replaceChildren(h("img", { src: url, alt: "" }))).catch(() => {});
  }
  const results = h("ul", { class: "h-results" });
  for (const p of ORDER.filter((x) => item.results[x])) {
    const r = item.results[p];
    let body;
    if (r.status === "done" && r.url) {
      body = h("div", { class: "link-line" },
        h("a", { href: r.url, target: "_blank", rel: "noopener noreferrer", title: r.url }, r.url),
        copyButton(() => r.url, "Copy", "btn small ghost"));
    } else if (r.status === "failed") {
      const e = r.error || {};
      body = h("div", { class: "h-err" }, chip("bad", "x-circle", "Failed"), " ", e.message || "Did not publish.", e.hint && h("div", { class: "dim" }, e.hint));
    } else if (item.active) {
      body = h("div", { class: "h-err" }, chip("accent", "hourglass", "Still publishing"), " Come back in a moment for the link.");
    } else {
      body = h("div", { class: "h-err" }, chip("", "hourglass", "Did not finish"), " The app was closed before this one finished.");
    }
    results.append(h("li", {}, glyph(p), h("div", { class: "stack" }, body, r.note && h("div", { class: "help" }, r.note))));
  }
  let armed = false;
  const del = h("button", { class: "btn small ghost", type: "button", "aria-label": `Remove ${item.file_name} from history` }, icon("trash"), "Remove");
  del.addEventListener("click", async () => {
    if (!armed) {
      armed = true;
      del.replaceChildren(icon("trash"), "Click again to remove");
      setTimeout(() => { armed = false; del.replaceChildren(icon("trash"), "Remove"); }, 3000);
      return;
    }
    try {
      await api.del(`/api/history/${item.id}`);
      render(host, items.filter((i) => i.id !== item.id));
    } catch (e) { toast(e.message); }
  });
  return h("article", { class: "history-item" },
    thumb,
    h("div", { class: "h-meta" },
      h("span", { class: "file-name", title: item.file_name }, item.file_name),
      h("span", { class: "dim" }, fmtDate(item.created_at)),
      item.demo && h("span", {}, chip("warn", "flask", "Demo"))),
    results,
    h("div", { class: "h-actions" }, del));
}
