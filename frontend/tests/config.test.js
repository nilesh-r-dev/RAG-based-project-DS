import test from "node:test";
import assert from "node:assert/strict";
import {trustedOrigin, readConfig, authErrorMessage, readAuthLink, emailVerification} from "../auth.js";
import {resolveTheme, themeChoice, themes} from "../theme.js";
test("all six themes resolve and invalid value falls back",()=>{
  assert.equal(themes.length,6); assert.equal(themeChoice("invalid"),"forest");
  for(const theme of themes.filter(t=>t!=="system")) assert.equal(resolveTheme(theme),theme);
  assert.equal(resolveTheme("system",true),"midnight"); assert.equal(resolveTheme("system",false),"light");
});
test("reject insecure and non-origin endpoints",()=>{
  for(const url of ["http://example.com","https://user@api.example.com","https://api.example.com/path","https://api.example.com?token=abc"]) assert.throws(()=>trustedOrigin(url));
  assert.equal(trustedOrigin("https://api.example.com/"),"https://api.example.com");
  assert.equal(trustedOrigin("http://localhost:8000/",true),"http://localhost:8000");
});
test("require publishable key and explicit opt-in for Google",()=>{
  const cfg=readConfig({VITE_SUPABASE_URL:"https://example.supabase.co",VITE_SUPABASE_PUBLISHABLE_KEY:"sb_publishable_test",VITE_API_URL:"https://test.onrender.com",VITE_ENABLE_GOOGLE_AUTH:"true"});
  assert.equal(cfg.issue,""); assert.equal(cfg.google,true); assert.equal(cfg.apiURL,"https://test.onrender.com");
  assert.notEqual(readConfig({...cfg,VITE_SUPABASE_PUBLISHABLE_KEY:"sb_secret_bad"}).issue,"");
});

test("authentication guidance preserves confirmation and rate limits",()=>{
  assert.match(authErrorMessage({code:"email_not_confirmed"}), /confirm your email/i);
  assert.match(authErrorMessage({message:"Email not confirmed"}), /confirm your email/);
  assert.match(authErrorMessage({status:429}), /wait a few minutes/i);
  assert.equal(authErrorMessage({message:"Invalid login credentials"}), "Incorrect email or password.");
});

test("email links only select allowed explicit verification modes",()=>{
  const tokenHash = "a".repeat(64);
  const confirm = readAuthLink("https://example.com/#tb_action=confirm&tb_token="+tokenHash);
  assert.deepEqual(emailVerification(confirm.kind, "", "", confirm), {type:"email", token_hash:tokenHash});
  const recovery = readAuthLink("https://example.com/#tb_action=recovery&tb_token="+tokenHash);
  assert.deepEqual(emailVerification(recovery.kind, "", "", recovery), {type:"recovery", token_hash:tokenHash});
  assert.throws(()=>emailVerification("recovery-link", "", "", confirm));
  assert.equal(readAuthLink("https://example.com/#tb_action=invalid&tb_token="+tokenHash).kind, "error");
  assert.match(readAuthLink("https://example.com/#error_code=otp_expired").message, /expired/);
  assert.equal(readAuthLink("https://example.com/"),null);
});
test("manual verification codes preserve the signup vs password reset flow",()=>{
  assert.deepEqual(emailVerification("confirm-code","person@example.com","123456",null), {type:"email", email:"person@example.com", token:"123456"});
  assert.deepEqual(emailVerification("recovery-code","person@example.com","123456",null), {type:"recovery", email:"person@example.com", token:"123456"});
  assert.throws(()=>emailVerification("recovery-code","person@example.com","invalid",null));
  assert.match(authErrorMessage({code:"over_email_send_rate_limit"}), /one hour/);
});
