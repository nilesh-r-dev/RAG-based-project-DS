import test from "node:test";
import assert from "node:assert/strict";
import {profileIdentity, preferredChat, sidebarWidth} from "../workspace.js";
test("avatar uses actual name initials, not the first two letters",()=>{
  assert.equal(profileIdentity({user_metadata:{full_name:"nilesh"},email:"test@example.com"}).initials,"N");
  assert.equal(profileIdentity({user_metadata:{full_name:"Nilesh Rupnawar"}}).initials,"NR");
  assert.equal(profileIdentity({user_metadata:{name:"Nilesh Rupnawar"}}).initials,"NR");
  assert.equal(profileIdentity({email:"nilesh.rupnawar911@gmail.com"}).initials,"NR");
});
test("reopen last valid chat, never select a deleted chat",()=>{
  const chats=[{id:"first"},{id:"last"}];
  assert.equal(preferredChat(chats,"last"),"last");
  assert.equal(preferredChat(chats,"deleted"),"first");
  assert.equal(preferredChat([], "last"),null);
});
test("rail width accepts user preference but protects conversation width",()=>{
  assert.equal(sidebarWidth(320,1600),320);
  assert.equal(sidebarWidth(900,1600),440);
  assert.equal(sidebarWidth(20,1600),220);
  assert.equal(sidebarWidth(440,800),360);
});
