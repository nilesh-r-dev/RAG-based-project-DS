import test from "node:test";
import assert from "node:assert/strict";
import {trustedOrigin, readConfig, authErrorMessage, readAuthLink, emailVerification} from "../auth.js";
import {resolveTheme, themeChoice, themes, themeStorageKey, readThemePreference, saveThemePreference} from "../theme.js";
test("all seven themes resolve, with Glass the new default",()=>{
  assert.equal(themes.length,7); assert.equal(themeChoice("invalid"),"glass");
  assert.equal(themeChoice(null),"glass"); assert.equal(themeChoice("forest"),"forest");
  assert.equal(resolveTheme("glass",true),"glass");
  for(const theme of themes.filter(t=>t!=="system")) assert.equal(resolveTheme(theme),theme);
  assert.equal(resolveTheme("system",true),"midnight"); assert.equal(resolveTheme("system",false),"light");
});
test("Glass rollout replaces the old theme once and saves future selections",()=>{
  for (const previous of themes) {
    const values = new Map([["teach-buddy-theme-v3",previous],["unrelated-session","preserve"]]);
    const storage = {getItem:k=>values.get(k)??null,setItem:(k,v)=>values.set(k,v)};
    assert.equal(readThemePreference(storage),"glass");
    saveThemePreference(storage,"glass");
    assert.equal(values.get(themeStorageKey),"glass");
    saveThemePreference(storage,"midnight");
    assert.equal(readThemePreference(storage),"midnight");
    saveThemePreference(storage,"system");
    assert.equal(readThemePreference(storage),"system");
    assert.equal(values.get("teach-buddy-theme-v3"),previous);
    assert.equal(values.get("unrelated-session"),"preserve");
  }
  const blocked={getItem(){throw Error("blocked")},setItem(){throw Error("blocked")}};
  assert.equal(readThemePreference(blocked),"glass");
  assert.doesNotThrow(()=>saveThemePreference(blocked,"glass"));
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

test("Glass is offered on all appearance controls and is included in the page", async () => {
  const { readFile } = await import("node:fs/promises");
  const html = await readFile(new URL("../index.html", import.meta.url), "utf8");
  for (const id of ["auth-theme-select", "theme-select"]) {
    const select = html.match(new RegExp('<select id="' + id + '"[^>]*>(.*?)</select>', "s"))?.[1];
    assert.ok(select, "Missing theme selector: " + id);
    for (const theme of themes) assert.ok(select.includes('value="' + theme + '"'), theme + " missing from " + id);
  }
  for (const theme of themes) assert.ok(html.includes('data-theme-choice="' + theme + '"'));
  assert.match(html, /href="\/glass\.css"/);
  const css = await readFile(new URL("../glass.css", import.meta.url), "utf8");
  assert.ok(css.includes(':root[data-theme="glass"]'));
  assert.ok(css.includes(".auth-card"));
  assert.ok(css.includes(".composer"));
  assert.ok(css.includes(".settings-dialog"));
});
