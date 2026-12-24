// 既有 /api/goal-control 的最小客户端。令牌只保存在内存，不写入构建产物或本地存储。
// 与现有 GoalControls 同一契约：POST JSON、Authorization Bearer、同源 Origin、15 秒超时。
export type ControlResult = { status: number | null; body: unknown };

export type ControlClient = {
  call(body: Record<string, unknown>): Promise<ControlResult>;
};

export function createControlClient(getToken: () => string, timeoutMs = 15000): ControlClient {
  return {
    async call(body) {
      const c = new AbortController();
      const timer = setTimeout(() => c.abort(), timeoutMs);
      try {
        const r = await fetch("/api/goal-control", {
          method: "POST", redirect: "error", cache: "no-store", signal: c.signal,
          headers: { "Content-Type": "application/json", Authorization: "Bearer " + getToken() },
          body: JSON.stringify(body),
        });
        let parsed: unknown = null;
        try { parsed = await r.json(); } catch { parsed = null; }
        return { status: r.status, body: parsed };
      } catch {
        return { status: null, body: null };
      } finally { clearTimeout(timer); }
    },
  };
}
