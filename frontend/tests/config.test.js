import test from "node:test";
import assert from "node:assert/strict";
import {trustedOrigin, readConfig, authErrorMessage} from "../auth.js";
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
  assert.match(authErrorMessage({code:"email_not_confirmed"}), /Resend confirmation email/);
  assert.match(authErrorMessage({message:"Email not confirmed"}), /confirm your email/);
  assert.match(authErrorMessage({status:429}), /wait a few minutes/);
  assert.equal(authErrorMessage({message:"Invalid login credentials"}), "Invalid login credentials");
});
