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
  try { authURL = trustedOrigin(env.VITE_SUPABASE_URL || ""); } catch (_) { issue = "Supabase URL is not configured."; }
  const key = (env.VITE_SUPABASE_PUBLISHABLE_KEY || "").trim();
  if (!key.startsWith("sb_publishable_")) issue = "Supabase publishable key is not configured.";
  try { apiURL = trustedOrigin(env.VITE_API_URL || "", Boolean(env.DEV)); } catch (_) {}
  return { authURL, apiURL, key, issue, google: env.VITE_ENABLE_GOOGLE_AUTH === "true" };
}
export function makeAuth(config) {
  if (config.issue) return null;
  return createClient(config.authURL, config.key, {
    auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true, flowType: "pkce" }
  });
}

export function authErrorMessage(error) {
  const message = error?.message || "";
  if (error?.code === "email_not_confirmed" || /email not confirmed/i.test(message))
    return "Please confirm your email before signing in. Check your inbox and spam, or select Resend confirmation email.";
  if (error?.code === "over_email_send_rate_limit" || error?.status === 429 || /rate limit/i.test(message))
    return "Too many requests. Please wait a few minutes and try again.";
  return message || "Authentication failed. Please try again.";
}
