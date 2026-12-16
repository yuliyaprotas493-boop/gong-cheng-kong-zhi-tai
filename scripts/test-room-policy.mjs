import assert from "node:assert/strict";
import test from "node:test";
import { isLegacyDepartmentRoom, activeGroupRooms, historicalDepartmentRooms, mayWriteRoom } from "../src/roomPolicy.ts";

test("departments are not inferred as groups", () => {
  const rooms = [{id:"single:a",kind:"single"},{id:"cluster:中书规划",kind:"cluster"},
    {id:"custom:friends",kind:"custom"},{id:"task-group:42",kind:"cluster"}];
  assert.deepEqual(activeGroupRooms(rooms).map(r=>r.id),["custom:friends","task-group:42"]);
  assert.deepEqual(historicalDepartmentRooms(rooms).map(r=>r.id),["cluster:中书规划"]);
  assert.equal(rooms.length,4);
});
test("legacy groups are permanently read-only", () => {
  assert.equal(isLegacyDepartmentRoom("cluster:工部·前端界面"),true);
  assert.equal(mayWriteRoom("cluster:工部·前端界面","custom",true),false);
  assert.equal(mayWriteRoom("cluster:unknown","cluster",false),false);
});
test("only explicit groups can receive messages", () => {
  assert.equal(mayWriteRoom("task-group:42","cluster",true),true);
  assert.equal(mayWriteRoom("custom:one","custom",true),true);
  assert.equal(mayWriteRoom("task-group:42","cluster",false),false);
  assert.equal(mayWriteRoom("custom:one","custom",false),false);
  assert.equal(mayWriteRoom("single:a","single",false),true);
  assert.equal(mayWriteRoom("single:","single",false),false);
  assert.equal(mayWriteRoom(null,"single",false),false);
});
