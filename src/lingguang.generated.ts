// 内置示例快照：演示数据，不含任何真实登录态、会话、产物或回执（工部 2026-12-17 脱敏终审修复，比照 dashboard.generated.ts 做法）。
// 真实链路由 botbridge 生成此文件（bridge/src/core/console.js + node src/cli.js console --once）；
// 那种产物含个人机器与账号运行记录，属私人数据，严禁提交进公开仓——本文件被覆盖成示例即为脱敏态。
/* eslint-disable */
export const LINGGUANG: any = {
  "updated": "2026-01-01T09:00:00.000Z",
  "heartbeat": "2026-01-01T09:00:00.000Z",
  "agents": [
    {
      "legion": "灵光",
      "seat": 1,
      "fn": "聚合 Bot",
      "role": "无 API Bot 聚合：文件互传、派活、产物、登录态保活巡检",
      "model": "demo/demo-free-model",
      "effort": "中",
      "status": "RUNNING",
      "task": "示例数据：登录态在、会话在、最近运行正常",
      "thinking": "RUNNING：示例数据，非任何真实 Bot 的运行记录",
      "updatedAt": "2026-01-01T09:00:00.000Z"
    }
  ],
  "messages": [
    {
      "id": "art_demo00000000_demo0000_000001",
      "from": "灵光",
      "to": "小总",
      "text": "产物 demo-reply.txt（text, 42 bytes）——示例消息，非真实产物",
      "time": "2026-01-01T08:59:00.000Z",
      "kind": "产物",
      "taskId": "task-lg-demo-001",
      "causedBy": "",
      "evidence": "art_demo00000000_demo0000_000001",
      "source": "botbridge",
      "fn": "聚合 Bot",
      "model": "demo/demo-free-model",
      "effort": "中",
      "seat": 1,
      "toSeat": 0
    }
  ],
  "tasks": [
    {
      "id": "task-lg-demo-001",
      "title": "dispatch → lingguang：示例回执任务",
      "status": "DONE",
      "owner": "lingguang",
      "reviewer": "",
      "dependsOn": [],
      "writePaths": [],
      "acceptance": "botbridge 回执为准（谁干的/多久/成没成）",
      "evidence": "art_demo00000000_demo0000_000001",
      "testCommands": [],
      "statusNote": "示例回执，形状演示",
      "lastActivityAt": "2026-01-01T08:59:00.000Z",
      "branch": "",
      "worktree": "",
      "filesModified": [],
      "diffSummary": "",
      "previewUrl": "",
      "line": "botbridge"
    }
  ],
  "events": [
    {
      "time": "2026-01-01T09:00:00.000Z",
      "text": "灵光 巡检（示例）：RUNNING · 登录态在、会话在、最近运行正常"
    },
    {
      "time": "2026-01-01T08:59:00.000Z",
      "text": "dispatch task-lg-demo-001 完成（示例耗时 4200ms）"
    }
  ],
  "artifacts": [
    {
      "id": "art_demo00000000_demo0000_000001",
      "name": "demo-reply.txt",
      "kind": "text",
      "mime": "text/plain",
      "size": 42,
      "hash": "0000000000000000000000000000000000000000000000000000000000000000",
      "sourceBot": "lingguang",
      "taskId": "task-lg-demo-001",
      "origin": "bot-reply",
      "parents": [],
      "createdAt": "2026-01-01T08:59:00.000Z"
    }
  ],
  "keepalive": {
    "bot": "lingguang",
    "state": "RUNNING",
    "reason": "示例数据：登录态、会话、运行状态均为演示形状，非真实保活记录",
    "retryAt": null,
    "login": {
      "ok": true,
      "detail": "示例：登录态 stored"
    },
    "session": {
      "id": "ses_demo00000000000000000000",
      "present": true
    },
    "version": "opencode v2.4.5",
    "lastRun": {
      "at": "2026-01-01T08:59:00.000Z",
      "ok": true,
      "ms": 4200,
      "sessionId": "ses_demo00000000000000000000",
      "steps": 1,
      "cost": 0,
      "toolCalls": 0,
      "downloads": []
    },
    "checkedAt": "2026-01-01T09:00:00.000Z"
  },
  "bridge": {
    "bot": "lingguang",
    "displayName": "灵光",
    "source": "botbridge"
  }
};
