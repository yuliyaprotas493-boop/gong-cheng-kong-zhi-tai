// 空间通道适配层 (2026-12-21, 可复用模块, 拉取者照 docs/空间通道部署.md 启用)。
// 私网入口走宿主空间 action 直拉, 不绑本机路径/私人数据: 传输与存储
// 全部注入。五件: 增量拉取(游标)/本地缓存只读/投递发件箱回执/分页/预取。
// 鉴权复用空间通道身份 (宿主 action 上下文), 本模块不造认证、不存令牌。
export type Transport = (action: string, args: unknown) => Promise<unknown>;
export type Storage = {
  get: (k: string) => string | null;
  set: (k: string, v: string) => void;
};
export type Receipt = { id: string; state: "draft" | "saved" | "accepted" | "delivered" | "verify" };
export type Page<T> = { items: T[]; nextCursor: string | null };

export class SpaceChannel {
  private cache = new Map<string, { at: number; data: unknown }>();
  private inflight = new Map<string, Promise<unknown>>();
  private transport: Transport;
  private storage: Storage;
  private ns: string;
  constructor(transport: Transport, storage: Storage, ns = "space-channel") {
    this.transport = transport; this.storage = storage; this.ns = ns;
  }

  /** 增量拉取: 带游标只拉变化; 失败回本地缓存只读明标 stale。 */
  async pull<T>(key: string, cursor: string | null): Promise<
      { data: T; cursor: string | null; stale: boolean; readAt: number }> {
    try {
      const r = (await this.transport("pull", { key, cursor })) as
        { data: T; cursor: string | null };
      const at = Date.now();
      this.cache.set(key, { at, data: r.data });
      this.storage.set(`${this.ns}:cache:${key}`,
        JSON.stringify({ at, data: r.data, cursor: r.cursor }));
      return { data: r.data, cursor: r.cursor, stale: false, readAt: at };
    } catch (e) {
      const hit = this.cache.get(key) ?? this.readStored(key);
      if (!hit) throw e;
      return { data: hit.data as T, cursor, stale: true, readAt: hit.at };
    }
  }
  private readStored(key: string) {
    try {
      const raw = this.storage.get(`${this.ns}:cache:${key}`);
      return raw ? JSON.parse(raw) as { at: number; data: unknown } : null;
    } catch { return null; }
  }
  /** 本地缓存只读视图: 永不回写, 带时间戳供 UI 明标旧数据。 */
  cached(key: string) { return this.cache.get(key) ?? this.readStored(key); }

  /** 投递发件箱: 先落本地发件箱(固定提交 ID), 再经空间通道送达;
   *  同 ID 重试查原回执不重复执行; 结果不明标 verify 不自动重做。 */
  async send(id: string, target: string, body: unknown): Promise<Receipt> {
    const boxKey = `${this.ns}:outbox:${id}`;
    const prev = this.storage.get(boxKey);
    if (prev) {
      const saved = JSON.parse(prev) as Receipt & { bodyHash: string };
      if (saved.bodyHash !== hash(body)) throw new Error("同ID不同内容, 拒绝");
      if (saved.state === "delivered" || saved.state === "accepted") {
        const r = (await this.transport("receipt", { id })) as Receipt;
        this.storage.set(boxKey, JSON.stringify({ ...r, bodyHash: saved.bodyHash }));
        return r;
      }
    }
    const draft: Receipt & { bodyHash: string } =
      { id, state: "saved", bodyHash: hash(body) };
    this.storage.set(boxKey, JSON.stringify(draft));
    try {
      const r = (await this.transport("deliver", { id, target, body })) as Receipt;
      this.storage.set(boxKey, JSON.stringify({ ...r, bodyHash: draft.bodyHash }));
      return r;
    } catch {
      const verify: Receipt = { id, state: "verify" };
      this.storage.set(boxKey,
        JSON.stringify({ ...verify, bodyHash: draft.bodyHash }));
      return verify;
    }
  }

  /** 分页拉取一页; 预取下一页进 inflight, 翻页直接命中。 */
  async page<T>(key: string, cursor: string | null, limit = 50): Promise<Page<T>> {
    const k = `${key}:${cursor}:${limit}`;
    const hit = this.inflight.get(k);
    if (hit) return hit as Promise<Page<T>>;
    const p = this.transport("page", { key, cursor, limit }) as Promise<Page<T>>;
    this.inflight.set(k, p);
    try {
      const r = await p;
      if (r.nextCursor) this.prefetch(key, r.nextCursor, limit);
      return r;
    } finally { this.inflight.delete(k); }
  }
  prefetch(key: string, cursor: string | null, limit = 50) {
    const k = `${key}:${cursor}:${limit}`;
    if (!this.inflight.has(k)) {
      const p = this.transport("page", { key, cursor, limit })
        .catch(() => ({ items: [], nextCursor: null }));
      this.inflight.set(k, p);
    }
  }
}
const hash = (v: unknown) => {
  const s = JSON.stringify(v) ?? "";
  let h = 5381;
  for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) >>> 0;
  return h.toString(36);
};
