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
export function makeAuth(config) {
  if (config.issue) return null;
  return createClient(config.authURL, config.key, {
    auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true, flowType: "pkce" }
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
