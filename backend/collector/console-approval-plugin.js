// OpenCode v2 plugin: permission.asked / form.created / session 状态 -> hook-inbox
// (与 Orca plugin 并存). 安装: 拷到 ~/.config/opencode/plugins/console-approval-plugin.js
// V2 形状 {id, setup(ctx)}: ctx.event.subscribe 收事件, ctx.permission.reply 回写,
// ctx.session.form.reply 答题. 决策文件 decisions/<id>.json 由控制台写;
// approver 须在授权名单内, 否则不回写 (卡保留, 跳回 TUI 答).
import { mkdirSync, writeFileSync, renameSync, readFileSync, existsSync, unlinkSync, appendFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { createHash } from "node:crypto";

const INBOX = process.env.CONSOLE_HOOK_INBOX ||
  process.env.CONSOLE_HOOK_INBOX || join(homedir(), ".local/share/console/hook-inbox");
const AUTHORIZED = new Set(["用户", "小总", "chief", "频道负责人"]);

function atomic(path, obj) {
  try {
    mkdirSync(join(path, ".."), { recursive: true });
    const tmp = path + "." + process.pid + ".tmp";
    writeFileSync(tmp, JSON.stringify(obj));
    renameSync(tmp, path);
  } catch { /* 观测永不打断客户端 */ }
}
function logEvent(sessionId, name, state) {
  try {
    mkdirSync(INBOX, { recursive: true });
    appendFileSync(join(INBOX, "events.jsonl"),
      JSON.stringify({ agent: "opencode", sessionId, event: name, state, atMs: Date.now() }) + "\n");
  } catch {}
}

async function setup(ctx) {
  if (!ctx || typeof ctx.event?.subscribe !== "function") return async () => {};
  const pending = new Map(); // rid -> {sessionId, requestId, kind}
  const timer = setInterval(async () => {
    for (const [rid, req] of [...pending]) {
      const decPath = join(INBOX, "decisions", rid + ".json");
      if (!existsSync(decPath)) continue;
      let dec; try { dec = JSON.parse(readFileSync(decPath, "utf8")); } catch { continue; }
      if (!AUTHORIZED.has(dec.approver || "")) continue; // 未授权不回写
      try {
        if (req.kind === "permission" && ctx.permission?.reply) {
          const reply = dec.kind === "deny" ? "reject" : dec.kind === "always" ? "always" : "once";
          try {
            await ctx.permission.reply({ requestID: req.requestId, reply });
          } catch {
            await ctx.permission.reply({ id: req.requestId, response: reply });
          }
        } else if (req.kind === "question" && ctx.session?.form?.reply) {
          await ctx.session.form.reply({ id: req.requestId,
            answers: Object.values(dec.answers || {}).map(a => {
              const sel = Array.isArray(a?.selected) ? [...a.selected] : [];
              const custom = typeof a?.custom === "string" ? a.custom.trim() : "";
              if (custom && !sel.includes(custom)) sel.push(custom); // 补充文字不丢（整改2路5）
              return sel;
            }) });
        } else {
          continue;
        }
        pending.delete(rid);
        try { unlinkSync(join(INBOX, "pending", rid + ".json")); } catch {}
        atomic(join(INBOX, "done", rid + ".json"),
          { id: rid, agent: "opencode", kind: req.kind, decision: dec,
            settledAtMs: Date.now(), evidence: "live opencode v2 plugin reply" });
      } catch { /* 下轮重试 */ }
    }
  }, 1000);
  timer.unref?.();

  const controller = new AbortController();
  const consume = async () => {
    for await (const input of ctx.event.subscribe({ signal: controller.signal })) {
      try {
        const type = input?.type || "";
        const p = input?.data || {};
        const sid = p.sessionID || p.sessionId || p.form?.sessionID || "";
        if (type === "permission.asked" || type === "permission.v2.asked") {
          const rid = createHash("sha256").update("opencode\0" + sid + "\0" + (p.id || Date.now())).digest("hex").slice(0, 16);
          pending.set(rid, { sessionId: sid, requestId: p.id, kind: "permission" });
          atomic(join(INBOX, "pending", rid + ".json"), {
            id: rid, kind: "permission", agent: "opencode", sessionId: sid,
            toolName: p.action || p.permission || "permission",
            summary: p.action || p.permission || "permission",
            detail: JSON.stringify(p).slice(0, 4000), questions: null, plan: null,
            cwd: p.directory || null, createdAtMs: Date.now(),
            expiresAtMs: Date.now() + 86400000, answerable: true,
            answerHow: `写 decisions/${rid}.json 即回写 (ctx.permission.reply)`,
            evidence: "live opencode plugin " + type,
          });
          logEvent(sid, type, "waiting");
        } else if (type === "form.created" && p.form) {
          const form = p.form;
          const rid = createHash("sha256").update("opencode\0" + sid + "\0" + form.id).digest("hex").slice(0, 16);
          pending.set(rid, { sessionId: sid, requestId: form.id, kind: "question" });
          atomic(join(INBOX, "pending", rid + ".json"), {
            id: rid, kind: "question", agent: "opencode", sessionId: sid,
            toolName: "question", summary: form.title || "question",
            detail: JSON.stringify(form).slice(0, 4000),
            questions: (form.fields || []).map(f => ({
              question: f.description || f.title || form.title,
              options: (f.options || []).map(o => ({ label: o.label || o.value })),
            })),
            plan: null, cwd: null, createdAtMs: Date.now(),
            expiresAtMs: Date.now() + 86400000, answerable: true,
            answerHow: `写 decisions/${rid}.json 即回写 (ctx.session.form.reply)`,
            evidence: "live opencode plugin form.created",
          });
          logEvent(sid, type, "waiting");
        } else if (type === "permission.replied" || type === "form.replied") {
          logEvent(sid, type, "running");
        } else if (type === "session.execution.succeeded" || type === "session.idle") {
          logEvent(sid, type, "idle");
        } else if (type === "session.execution.started") {
          logEvent(sid, type, "running");
        }
      } catch {}
    }
  };
  const consuming = consume().catch(() => {});
  return async () => {
    controller.abort();
    clearInterval(timer);
    try { await consuming; } catch {}
  };
}

export const ConsoleApprovalPlugin = async () => ({});
export default { id: "console-approval", server: ConsoleApprovalPlugin, setup };
