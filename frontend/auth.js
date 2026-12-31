import { createClient } from "@supabase/supabase-js";
export function trustedOrigin(raw, allowLocal = false) {
  const url = new URL(raw);
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol !== "https:" && !(allowLocal && local && url.protocol === "http:"))
    throw new Error("Service endpoints must use HTTPS.");
  if (url.username || url.password || url.search || url.hash || (url.pathname !== "/" && url.pathname !== ""))
    throw new Error("Service endpoints must be origin URLs.");
  return url.origin;
}
export function readConfig(env) {
  let authURL = "", apiURL = "", issue = "";
  try { authURL = trustedOrigin(env.VITE_SUPABASE_URL || ""); } catch (_) { issue = "The authentication endpoint is not configured."; }
  const key = (env.VITE_SUPABASE_PUBLISHABLE_KEY || "").trim();
  if (!key.startsWith("sb_publishable_")) issue = "The authentication service is not configured.";
  try { apiURL = trustedOrigin(env.VITE_API_URL || "", Boolean(env.DEV)); } catch (_) {}
  return { authURL, apiURL, key, issue, google: env.VITE_ENABLE_GOOGLE_AUTH === "true" };
}
// Each tab has its own SDK storage key AND storage area. Changing storage
// alone would still allow the SDK's BroadcastChannel to share sign-in events.
const TAB_MARKER = "teach-buddy-auth-tab-v2";
const tabKey = id => "teach-buddy-auth-v2-" + id;
function memoryStorage() {
  const map = new Map();
  return { getItem: k => map.get(k) ?? null, setItem: (k,v) => map.set(k,v), removeItem: k => map.delete(k) };
}
function clearLegacyAuth(storage, url) {
  // Only remove this project's previous default authentication keys.
  try {
    const prefix = "sb-" + new URL(url).hostname.split(".")[0] + "-auth-token";
    const keys = Array.from({length: storage.length}, (_, i) => storage.key(i));
    for (const key of keys) {
      if (key === prefix || key?.startsWith(prefix + "-")) storage.removeItem(key);
    }
  } catch (_) {}
}
async function claimTab(locks, id) {
  if (!locks?.request) return true;
  // A duplicated tab can inherit sessionStorage. When Web Locks is supported,
  // the original document owns this lock, so the copy must use a fresh key.
  return new Promise(resolve => {
    try {
      locks.request("teach-buddy-tab:" + id, {ifAvailable:true}, lock => {
        resolve(Boolean(lock));
        if (lock) return new Promise(() => {}); // Held until this document unloads.
      }).catch(() => resolve(true));
    } catch (_) { resolve(true); }
  });
}
export async function tabAuthOptions(authURL, {session, legacy, locks, newId = () => crypto.randomUUID()} = {}) {
  clearLegacyAuth(legacy, authURL);
  let storage = session || memoryStorage(), id;
  try {
    id = storage.getItem(TAB_MARKER);
    if (!id || !/^[a-zA-Z0-9-]{16,80}$/.test(id)) id = newId();
    if (!await claimTab(locks, id)) {
      const copied = tabKey(id);
      // These are copies in the new tab, not the original tab's credentials.
      for (const key of Array.from({length: storage.length}, (_, i) => storage.key(i))) {
        if (key === copied || key?.startsWith(copied + "-")) storage.removeItem(key);
      }
      id = newId();
      await claimTab(locks, id);
    }
    storage.setItem(TAB_MARKER, id);
  } catch (_) { storage = memoryStorage(); id = newId(); }
  return {storage, storageKey: tabKey(id), persistSession: true, autoRefreshToken: true, detectSessionInUrl: true, flowType: "pkce"};
}
export async function makeAuth(config) {
  if (config.issue) return null;
  let session, legacy, locks;
  try { session = globalThis.sessionStorage; } catch (_) {}
  try { legacy = globalThis.localStorage; } catch (_) {}
  try { locks = globalThis.navigator?.locks; } catch (_) {}
  return createClient(config.authURL, config.key, {
    auth: await tabAuthOptions(config.authURL, {session, legacy, locks})
  });
}

// Email links use a fragment so their single-use credential is not sent to the
// hosting server. Verification is deliberately deferred until an explicit click.
export function readAuthLink(raw) {
  const url = new URL(raw);
  const fragment = new URLSearchParams(url.hash.slice(1));
  const action = fragment.get("tb_action");
  if (action !== null) {
    const tokenHash = fragment.get("tb_token") || "";
    if (!["confirm", "recovery"].includes(action) || !/^[A-Za-z0-9_-]{20,256}$/.test(tokenHash))
      return { kind: "error", message: "This email link is invalid. Request a new confirmation or password reset email." };
    return { kind: action === "confirm" ? "confirm-link" : "recovery-link", tokenHash };
  }
  const error = fragment.get("error_code") || url.searchParams.get("error_code");
  if (error) return { kind: "error", message: authErrorMessage({ code: error }) };
  return null;
}

export function authErrorMessage(error) {
  const message = error?.message || "";
  if (error?.code === "email_not_confirmed" || /email not confirmed/i.test(message))
    return "Please confirm your email first. Use your latest email link or enter the email code.";
  if (error?.code === "otp_expired" || error?.code === "flow_state_expired" || error?.code === "flow_state_not_found" || /expired|invalid.*otp|invalid.*token/i.test(message))
    return "This link or code is expired or already used. Use your newest email, or request a new one when available.";
  if (error?.code === "over_email_send_rate_limit" || /email rate limit/i.test(message))
    return "The email service has reached its sending limit. Use the newest email you already received, or wait up to one hour before requesting another.";
  if (error?.code === "over_request_rate_limit" || error?.status === 429 || /rate limit/i.test(message))
    return "Too many requests. Wait a few minutes before trying again. Avoid repeated clicks.";
  if (error?.code === "email_address_not_authorized")
    return "Email delivery is not available for this address yet. Contact the application administrator.";
  if (/invalid login credentials/i.test(message)) return "Incorrect email or password.";
  if (/password/i.test(message) && /weak|short|least|different|same/i.test(message)) return "Choose a strong new password of at least 8 characters.";
  if (/already registered|already exists/i.test(message)) return "An account already exists. Sign in or reset your password.";
  return "Authentication failed. Please try again.";
}
export function emailVerification(mode, email, code, link) {
  const recovery = mode === "recovery-link" || mode === "recovery-code";
  if (mode === "confirm-link" || mode === "recovery-link") {
    if (link?.kind !== mode || !link.tokenHash) throw new Error("The email link is no longer available.");
    return { type: recovery ? "recovery" : "email", token_hash: link.tokenHash };
  }
  if (mode !== "confirm-code" && mode !== "recovery-code") throw new Error("Invalid verification mode.");
  if (!email || !/^[0-9]{6,10}$/.test(code)) throw new Error("Enter your email and the code from your newest email.");
  return { type: recovery ? "recovery" : "email", email, token: code };
}
