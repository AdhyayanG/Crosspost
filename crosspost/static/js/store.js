// Shared app state: what the server reports about demo mode, ffmpeg and connected accounts.
import { api } from "./api.js";

export const app = { demo: false, ffmpeg: true, accounts: null, loaded: false, version: "" };
const listeners = new Set();

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function emit() {
  listeners.forEach((fn) => fn(app));
}

export async function refreshState() {
  const s = await api.get("/api/state");
  Object.assign(app, { demo: s.demo, ffmpeg: s.ffmpeg, accounts: s.accounts, version: s.version, settings: s.settings, loaded: true });
  emit();
  return app;
}

export async function refreshAccounts() {
  app.accounts = await api.get("/api/accounts");
  emit();
  return app.accounts;
}

export function setAccounts(accounts) {
  app.accounts = accounts;
  emit();
}

export async function setDemo(enabled) {
  const r = await api.post("/api/demo", { enabled });
  app.demo = r.demo;
  app.accounts = r.accounts;
  emit();
}

export function isConnected(platform) {
  return !!(app.accounts && app.accounts[platform] && app.accounts[platform].connected);
}
