import assert from "node:assert/strict";
import test from "node:test";
import {normalizeOrganizationSnapshot,unavailableOrganization,resourceSummary,ledgerHasEvidence,sanshengStale} from "../src/sanshengPolicy.ts";

const snapshot = {schema:"console-sansheng/v1",roles:[],departments:[],stages:[{key:"done",count:1}],tasks:[{id:"one"}],rejections:[],patrol:[]};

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
test("unavailable does not fabricate records",()=>{
  const missing=unavailableOrganization("not connected");assert.equal(missing.wired,false);assert.equal(missing.ledgerStatus,"unknown");assert.deepEqual(missing.tasks,[]);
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

test("sansheng stale threshold marks old snapshot, keeps fresh",()=>{
  const now=Date.parse("2026-12-20T00:00:00Z");
  assert.equal(sanshengStale("2026-12-19T23:59:00Z",600,now).stale,false);
  const old=sanshengStale("2026-12-19T23:00:00Z",600,now);
  assert.equal(old.stale,true);assert.match(old.staleReason,/没更新/);
  assert.equal(sanshengStale("",600,now).stale,true);
  assert.equal(sanshengStale("2026-12-20T01:00:00Z",600,now).stale,true);
  assert.equal(sanshengStale("2026-12-19T23:00:00Z",undefined,now).stale,true);
  // P4 对齐：600=生产周期120s×5；恰600秒不 stale、601秒 stale
  assert.equal(sanshengStale("2026-12-19T23:50:00Z",600,now).stale,false);
  assert.equal(sanshengStale("2026-12-19T23:49:59Z",600,now).stale,true);
  // 刑部审条件3：阈值封顶 600，异常大值/旧快照1800不掩盖 stale
  assert.equal(sanshengStale("2020-01-01T00:00:00Z",999999999,now).stale,true);
  assert.equal(sanshengStale("2026-12-19T23:49:59Z",999999999,now).stale,true);
  assert.equal(sanshengStale("2026-12-19T23:50:00Z",999999999,now).stale,false);
  assert.equal(sanshengStale("2026-12-19T23:45:00Z",1800,now).stale,true);
  assert.equal(sanshengStale("2026-12-19T23:59:00Z",999999999,now).stale,false);
  assert.equal(sanshengStale("2026-12-19T23:45:00Z",60,now).stale,true);
});
