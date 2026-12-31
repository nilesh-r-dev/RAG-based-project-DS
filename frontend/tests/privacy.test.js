import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { tabAuthOptions } from "../auth.js";
import { studyActions, studyPrompt } from "../workspace.js";
function storage(initial = []) {
  const map = new Map(initial);
  return {get length(){return map.size}, key:i=>[...map.keys()][i]??null,
    getItem:k=>map.get(k)??null, setItem:(k,v)=>map.set(k,v), removeItem:k=>map.delete(k)};
}
const url="https://test.supabase.co";
const a="tab-aaaaaaaaaaaaaaaa", b="tab-bbbbbbbbbbbbbbbb";
test("new tabs do not receive legacy browser credentials or share SDK broadcast keys; reload retains its own key",async()=>{
  const legacy=storage([["sb-test-auth-token","old-token"],["sb-test-auth-token-code-verifier","old-verifier"],["other-app-auth","keep"],["teach-buddy-theme","glass"]]);
  const first=storage(), second=storage();
  const one=await tabAuthOptions(url,{session:first,legacy,newId:()=>a});
  one.storage.setItem(one.storageKey,"tab-one-token");
  const two=await tabAuthOptions(url,{session:second,legacy,newId:()=>b});
  assert.notEqual(one.storageKey,two.storageKey);
  assert.equal(two.storage.getItem(two.storageKey),null);
  assert.equal(two.storage.getItem(one.storageKey),null);
  assert.equal(legacy.getItem("sb-test-auth-token"),null);
  assert.equal(legacy.getItem("sb-test-auth-token-code-verifier"),null);
  assert.equal(legacy.getItem("other-app-auth"),"keep");
  assert.equal(legacy.getItem("teach-buddy-theme"),"glass");
  const reload=await tabAuthOptions(url,{session:first,legacy,newId:()=>b});
  assert.equal(reload.storageKey,one.storageKey);
  assert.equal(reload.storage.getItem(one.storageKey),"tab-one-token");
});
test("duplicating a live tab does not retain its copied session when Web Locks is available",async()=>{
  const held=new Set();
  const locks={request:async(name,opts,callback)=>{
    if(held.has(name)) return callback(null);
    held.add(name);return callback({name});
  }};
  const first=storage();
  const one=await tabAuthOptions(url,{session:first,locks,newId:()=>a});
  one.storage.setItem(one.storageKey,"private-session");
  const duplicate=storage(Array.from({length:first.length},(_,i)=>[first.key(i),first.getItem(first.key(i))]));
  const two=await tabAuthOptions(url,{session:duplicate,locks,newId:()=>b});
  assert.notEqual(one.storageKey,two.storageKey);
  assert.equal(duplicate.getItem(one.storageKey),null);
  assert.equal(first.getItem(one.storageKey),"private-session");
});
test("unavailable session storage falls back to independent memory instead of localStorage",async()=>{
  const blocked={getItem(){throw Error("blocked")}};
  const options=await tabAuthOptions(url,{session:blocked,newId:()=>a});
  options.storage.setItem(options.storageKey,"private-session");
  const next=await tabAuthOptions(url,{session:blocked,newId:()=>b});
  assert.equal(next.storage.getItem(options.storageKey),null);
});
test("the private workspace starts hidden and inert, before the SDK initializes",async()=>{
  const html=await readFile(new URL("../index.html",import.meta.url),"utf8");
  assert.match(html,/<aside[^>]*id="sidebar" hidden inert/);
  assert.match(html,/<main[^>]*id="private-workspace" hidden inert/);
  assert.match(html,/<body class="auth-gated">/);
  assert.doesNotMatch(html,/data-prompt=/);
  for(const key of Object.keys(studyActions)) assert.ok(html.includes('data-study-action="'+key+'"'));
});
test("each study action requires a topic and creates a specific question",()=>{
  for(const key of Object.keys(studyActions)) {
    assert.equal(studyPrompt(key,"  "),null);
    assert.match(studyPrompt(key,"Python loops"),/Python loops/);
    assert.match(studyPrompt(key,"Python loops"),/English/);
  }
  assert.match(studyPrompt("compare","for loops vs while loops"),/table/);
  assert.match(studyPrompt("quiz","Python"),/answer key/);
  assert.equal(studyPrompt("unknown","test"),null);
  assert.equal(studyPrompt("explain","a".repeat(301)),null);
});
