const token = document.querySelector('meta[name="crosspost-token"]').content;

export class ApiError extends Error {
  constructor(message, status, data) {
    super(message);
    this.status = status;
    this.data = data || {};
    this.hint = this.data.hint || "";
    this.reconnect = !!this.data.reconnect;
  }
}

async function request(method, path, body) {
  const opts = { method, headers: { "X-CrossPost-Token": token } };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch {
    throw new ApiError("CrossPost could not reach its local server. Is the app still running?", 0);
  }
  let data = null;
  try {
    data = await res.json();
  } catch { /* empty body */ }
  if (!res.ok) throw new ApiError((data && data.error) || res.statusText, res.status, data);
  return data;
}

const blobCache = new Map();

export const api = {
  get: (p) => request("GET", p),
  post: (p, b = {}) => request("POST", p, b),
  del: (p) => request("DELETE", p),

  // Images need the session header too, so they are fetched and turned into object URLs.
  async blobUrl(path) {
    if (blobCache.has(path)) return blobCache.get(path);
    const res = await fetch(path, { headers: { "X-CrossPost-Token": token } });
    if (!res.ok) throw new ApiError("No image", res.status);
    const url = URL.createObjectURL(await res.blob());
    blobCache.set(path, url);
    return url;
  },

  upload(file, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/media");
      xhr.setRequestHeader("X-CrossPost-Token", token);
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress({ loaded: e.loaded, total: e.total });
      xhr.upload.onload = () => onProgress({ done: true });
      xhr.onerror = () => reject(new ApiError("The upload into CrossPost failed.", 0));
      xhr.onload = () => {
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch { /* ignore */ }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new ApiError(data.error || "The upload into CrossPost failed.", xhr.status, data));
      };
      const form = new FormData();
      form.append("file", file, file.name);
      xhr.send(form);
    });
  },
};
