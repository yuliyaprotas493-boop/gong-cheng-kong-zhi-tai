import assert from "node:assert/strict";
import test from "node:test";
import {normalizeOrganizationSnapshot,unavailableOrganization,resourceSummary,ledgerHasEvidence} from "../src/sanshengPolicy.ts";

const snapshot = {schema:"console-sansheng/v1",demo:false,roles:[],departments:[],stages:[{key:"done",count:1}],tasks:[{id:"one"}],rejections:[],patrol:[]};

test("missing or invalid ledger has no inferred counts or tasks",()=>{
  for(const ledgerStatus of ["missing","invalid","unknown"]){
    const value=normalizeOrganizationSnapshot({...snapshot,ledgerStatus});
    assert.equal(value.stages[0].count,null);assert.deepEqual(value.tasks,[]);assert.equal(ledgerHasEvidence(value.ledgerStatus),false);
  }
});
test("loaded ledger preserves actual zero and existing records",()=>{
  const value=normalizeOrganizationSnapshot({...snapshot,ledgerStatus:"loaded",stages:[{key:"done",count:0}],tasks:[]});
  assert.equal(value.stages[0].count,0);assert.equal(ledgerHasEvidence(value.ledgerStatus),true);
  assert.equal(normalizeOrganizationSnapshot(snapshot).ledgerStatus,"legacy");
});
test("demonstrations stay marked and unavailable does not fabricate a demonstration",()=>{
  assert.equal(normalizeOrganizationSnapshot({...snapshot,demo:true}).ledgerStatus,"demo");
  const missing=unavailableOrganization("not connected");assert.equal(missing.demo,false);assert.equal(missing.wired,false);assert.equal(missing.ledgerStatus,"unknown");assert.deepEqual(missing.tasks,[]);
});
test("only aggregate resource fields are exposed and verification cannot be promoted",()=>{
  const value=resourceSummary({state:"configured",sourceCount:2,poolCount:1,coolingPoolCount:0,boundSeatCount:12,agentLimit:30,agentRouteCount:5,catalogFresh:true,promptVerified:true,billingVerified:true,sourceId:"secret"});
  assert.equal(value.boundSeatCount,12);assert.equal(value.promptVerified,false);assert.equal(value.billingVerified,false);assert.equal("sourceId" in value,false);
  assert.equal(resourceSummary({...value,agentLimit:51}).state,"unknown");
  assert.equal(resourceSummary({...value,coolingPoolCount:2}).state,"unknown");
});
test("invalid snapshot fails closed",()=>{
  for(const value of [null,{}, {...snapshot,patrol:null},{...snapshot,roles:[null]}])assert.throws(()=>normalizeOrganizationSnapshot(value));
});
