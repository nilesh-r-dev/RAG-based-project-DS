import test from "node:test";
import assert from "node:assert/strict";
import {profileIdentity, preferredChat, sidebarWidth, profileDetails, profileUpdate, cleanAnswer} from "../workspace.js";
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

test("profile age and occupation can be restored, saved, or cleared",()=>{
  assert.deepEqual(profileDetails({user_metadata:{age:21,occupation:"Student"}}), {age:"21",occupation:"Student"});
  assert.deepEqual(profileDetails({user_metadata:{age:-5,occupation:"Invalid"}}), {age:"",occupation:""});
  assert.deepEqual(profileUpdate(" Nilesh ", "21", "Student"), {full_name:"Nilesh",age:21,occupation:"Student"});
  assert.deepEqual(profileUpdate("Nilesh", "", ""), {full_name:"Nilesh",age:null,occupation:null});
  assert.throws(()=>profileUpdate("Nilesh","21.5","Student"));
  assert.throws(()=>profileUpdate("Nilesh","121","Teacher"));
  assert.throws(()=>profileUpdate("Nilesh","21","invalid"));
});
test("legacy repeated banner is hidden without removing real answer text",()=>{
  const old="**General explanation — not verified against attached materials**";
  assert.equal(cleanAnswer(old+"\n\n"+old+"\n\n## Strings"),"## Strings");
  assert.equal(cleanAnswer("Useful text [1]"),"Useful text [1]");
});
