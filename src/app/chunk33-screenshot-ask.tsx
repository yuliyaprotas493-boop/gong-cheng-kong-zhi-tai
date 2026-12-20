// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 10150–10389 行。
import { ApprovedTabs, type Bot, cleanRecordText, clockText, DetailLine, FIELDS, HomeSubpage, type Snapshot, usePrefsCtx } from "./index";
import { api, useQuery, useQueryClient, useRef, useState } from "./externals";

export function ScreenshotAsk({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const history=useRef<ImageData[]>([]); const [undoCount,setUndoCount]=useState(0); const [step,setStep]=useState(0); const [sending,setSending]=useState(false); const generation=useRef(0);
  const [hasImage, setHasImage] = useState(false);
  const [redacted, setRedacted] = useState(false);
  const [toCn, setToCn] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const dragRef = useRef<{ x: number; y: number } | null>(null);
  const onFile = (file: File | undefined) => {
    if (!file) return;
    const request=++generation.current; setHasImage(false);setRedacted(false);setStep(0);setError("");
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const canvas = canvasRef.current;
      if (!canvas||request!==generation.current) {URL.revokeObjectURL(url);return;}
      const scale = Math.min(1, 900 / img.width, 1600 / img.height);
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d")?.drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(url);
      history.current=[];setUndoCount(0);setHasImage(true); setRedacted(false);
    };
    img.onerror=()=>{URL.revokeObjectURL(url);if(request===generation.current)setError("图片无法读取，请重新选择。");};
    img.src = url;
  };
  const pos = (e: React.PointerEvent) => {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / rect.width) * canvas.width,
      y: ((e.clientY - rect.top) / rect.height) * canvas.height,
    };
  };
  const send = async () => {
    const canvas = canvasRef.current;
    if(sending)return;
    if (!canvas || !hasImage) { setError("先选一张图。"); return; }
    if (!redacted) { setError("发送前必须涂黑确认：敏感处涂黑，勾上确认再发。"); return; }
    if (!toCn || !note.trim()) { setError("选好队员，写一句话再发。"); return; }
    setError(""); setNotice("");setSending(true);
    try {
      const dataUrl = canvas.toDataURL("image/png");
      const out = await api.sendScreenshotAsk({
        id: `shot-${Date.now()}`,
        toCn, note: note.trim(),
        imageBase64: dataUrl.split(",")[1] ?? "",
        mimeType: "image/png", redacted,
      });
      setNotice(`已发送给 ${toCn}，在队列查看。`);
      setNote("");
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }finally{setSending(false);}
  };
  return (
    <section aria-label="截屏提问" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">截屏提问</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        上传图片后拖动涂黑敏感处，确认后发送。
      </p>
      <label className="mt-2 flex min-h-[48px] cursor-pointer items-center rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">
        选图片
        <input type="file" accept="image/png,image/jpeg" className="sr-only" aria-label="选要提问的图片"
          onChange={(e) => onFile(e.target.files?.[0])} />
      </label>
      <div className="wx3-meta">第 {step+1} 步 / 2 · {step===0?"编辑并确认图片":"选择接收人"}</div><canvas ref={canvasRef} aria-label="涂黑画布：在图上拖动涂黑敏感处"
        className={`mt-2 w-full touch-none rounded-[16px] border border-[var(--border)] ${hasImage && step===0 ? "" : "hidden"}`}
        onPointerDown={(e)=>{const c=canvasRef.current;const g=c?.getContext("2d");if(!c||!g)return;history.current=[...history.current.slice(-11),g.getImageData(0,0,c.width,c.height)];setUndoCount(history.current.length);dragRef.current=pos(e);e.currentTarget.setPointerCapture(e.pointerId);setRedacted(false);}}
        onPointerMove={(e)=>{const start=dragRef.current,c=canvasRef.current,g=c?.getContext("2d"),before=history.current.at(-1);if(!start||!g||!before)return;const end=pos(e);g.putImageData(before,0,0);g.fillStyle="#000";g.fillRect(Math.min(start.x,end.x),Math.min(start.y,end.y),Math.abs(end.x-start.x),Math.abs(end.y-start.y));}}
        onPointerUp={()=>{dragRef.current=null;}} onPointerCancel={()=>{dragRef.current=null;}}/>
      {hasImage&&step===0&&<button type="button" aria-label="撤销涂黑" disabled={!undoCount} className="min-h-[44px] text-sm text-[var(--accent)]" onClick={()=>{const before=history.current.pop();if(before)canvasRef.current?.getContext("2d")?.putImageData(before,0,0);setUndoCount(history.current.length);setRedacted(false);}}>撤销上一处涂黑（{undoCount}）</button>}
      {hasImage && step===0 && (
        <label className="mt-2 flex min-h-[48px] items-center gap-2 text-[14px] text-[var(--text)]">
          <input type="checkbox" checked={redacted} onChange={(e) => setRedacted(e.target.checked)} />
          涂黑确认：敏感处已涂黑，可以发
        </label>
      )}
      {step===0?<button type="button" disabled={!hasImage||!redacted} title={!hasImage ? "先选一张截屏" : !redacted ? "先涂黑敏感处并确认" : undefined} className="row-btn" onClick={()=>setStep(1)}>继续选择接收人 ›</button>:<><button type="button" disabled={sending} className="row-btn" onClick={()=>{setStep(0);setRedacted(false);}}>返回检查图片</button><div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="截屏提问发给谁" value={toCn} onChange={(e) => setToCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁…</option>
          {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
        </select>
        <input aria-label="截屏提问一句话" value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="一句话问什么" {...FIELDS.sendScreenshotAsk.note}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" disabled={sending||!redacted||!toCn||!note.trim()} onClick={() => void send()}
          className="min-h-[48px] rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">
          发送
        </button>
      </div></>}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
    </section>
  );
}

export function FileTransferSection({ bots, initialPath = "" }: { bots: Bot[]; initialPath?: string }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const listQ = useQuery({ queryKey: ["file-transfers"], queryFn: () => api.getFileTransfers({}) });
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [path, setPath] = useState(initialPath);
  const [note, setNote] = useState("");
  const [reviews, setReviews] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const names = bots.map((b) => displayName(b.name));
  const send = async () => {
    if (!fromCn || !toCn || !path.trim()) { setError("选好发送人、接收人，填文件定位。"); return; }
    setError(""); setNotice("");
    try {
      const out = await api.sendFileTransfer({
        id: `ft-${Date.now()}`, fromCn, toCn, path: path.trim(), note: note.trim(),
      });
      setNotice(`已登记并入队通知 ${toCn} 评审（${out.queueStatus}）。文件本体不搬家，跨工作区真传输未放开。`);
      setPath(""); setNote("");
      await queryClient.invalidateQueries({ queryKey: ["file-transfers"] });
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  const review = async (id: string, reviewer: string) => {
    const text = (reviews[id] ?? "").trim();
    if (!text) { setError("评审意见写一句再回写。"); return; }
    setError("");
    try {
      await api.reviewFileTransfer({ id, reviewer, review: text });
      await queryClient.invalidateQueries({ queryKey: ["file-transfers"] });
    } catch (e) {
      setError(`评审没存上：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  return (
    <section aria-label="文件互发评审" className="grp mt-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">文件互发评审</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        发送和评审都有记录。
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="文件发送人" value={fromCn} onChange={(e) => setFromCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">谁发…</option>{names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="文件接收人" value={toCn} onChange={(e) => setToCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁评审…</option>{names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      </div>
      <input aria-label="文件定位路径" value={path} onChange={(e) => setPath(e.target.value)}
        placeholder="文件定位，如 work/某文件.md" {...FIELDS.sendFileTransfer.path}
        className="mt-2 min-h-[48px] w-full rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
      <div className="mt-2 flex gap-2">
        <input aria-label="文件说明" value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="说明一句" {...FIELDS.sendFileTransfer.note}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" onClick={() => void send()}
          className="min-h-[48px] shrink-0 rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">发送评审</button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
      <div className="grp-divide mt-2">
        {(listQ.data?.transfers ?? []).map((t) => (
          <div key={t.id} className="py-3">
            <p className="text-[14px] leading-5 text-[var(--text)]">{t.fromCn} → {t.toCn}：{t.path}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">
              {clockText(t.createdAt)} · {t.status === "reviewed" ? `已评审（${t.reviewer}）` : "等评审"}
              {t.note ? ` · ${t.note}` : ""}
            </p>
            {t.review && <p className="mt-1 text-[14px] leading-5 text-[var(--dim)]">评审：{cleanRecordText(t.review)}</p>}
            {t.status !== "reviewed" && (
              <div className="mt-2 flex gap-2">
                <input aria-label={`评审意见：${t.path}`} value={reviews[t.id] ?? ""}
                  onChange={(e) => setReviews((cur) => ({ ...cur, [t.id]: e.target.value }))}
                  placeholder={`${t.toCn} 的评审意见`} {...FIELDS.reviewFileTransfer.review}
                  className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
                <button type="button" onClick={() => void review(t.id, t.toCn)}
                  className="min-h-[48px] shrink-0 rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">回写评审</button>
              </div>
            )}
          </div>
        ))}
        {(listQ.data?.transfers.length ?? 0) === 0 && (
          <p className="py-2 text-[14px] text-[var(--dim)]">还没有文件互发记录。</p>
        )}
      </div>
    </section>
  );
}

// 巡检卡：watchdog 每 30 秒的逐线判定原样上屏，SSE 推送线在巡检
// 里单独标——推送死了巡检拉起、假活也判。读不到明标，不编造。
export const PATROL_LINE_CN: Record<string, string> = {
  collector: "收集器", quota: "额度", orca: "Orca", infra: "基础设施",
  cost: "费用", context: "上下文压缩", queue: "消息队列", backup: "备份",
  sse: "实时更新",
};
export function PatrolCard({ snap, pushMode }: { snap: Snapshot; pushMode?: "live" | "fallback" | "off" }) {
  const [filter,setFilter]=useState("all"); const [selected,setSelected]=useState("");
  const patrol = snap.patrol;
  const sseLine = patrol.lines.find((l) => l.key === "sse");
  const bad = patrol.lines.filter((l) => !l.ok);
  return (
    <section aria-label="巡检状态" className="grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">巡检</p>
      {patrol.lines.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          暂无巡检记录。{pushMode === "live" ? "实时更新中" : "20 秒刷新一次"}。
        </p>
      ) : (
        <>
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            {patrol.at ? `${clockText(patrol.at)} 判定 · ` : ""}
            {bad.length === 0
              ? `${patrol.lines.length} 条线全正常`
              : `${bad.length} 条线有问题：${bad.map((l) => PATROL_LINE_CN[l.key] ?? l.key).join("、")}，巡检在自愈`}
            {patrol.healed.length > 0
              ? ` · 本轮已拉起 ${patrol.healed.map((k) => PATROL_LINE_CN[k] ?? k).join("、")}`
              : ""}
          </p>
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            实时更新：
            {sseLine
              ? sseLine.ok
                ? `正常${pushMode === "live" ? "，实时更新中" : pushMode === "off" ? "，自动更新已关" : "，20 秒刷新一次"}`
                : `异常${sseLine.lastError ? `（${sseLine.lastError}）` : ""}，20 秒刷新一次`
              : "暂无巡检记录，20 秒刷新一次"}
          </p>
          <ApprovedTabs label="巡检筛选" value={filter} onChange={setFilter} items={[{id:"all",label:`全部 ${patrol.lines.length}`},{id:"bad",label:`异常 ${bad.length}`}]}/><div style={{display:"grid",gridTemplateColumns:"repeat(2,minmax(0,1fr))",gap:8,marginTop:10}}>{patrol.lines.filter(l=>filter==="all"||!l.ok).map(l=><button key={l.key} type="button" aria-label={`巡检 ${PATROL_LINE_CN[l.key]??l.key}`} onClick={()=>setSelected(l.key)} style={{border:"1px solid var(--border)",borderRadius:10,minHeight:64,padding:10,textAlign:"left"}}><span style={{color:l.ok?"var(--green)":"var(--red)"}}>● {l.ok?"正常":"异常"}</span><b style={{display:"block",overflowWrap:"anywhere"}}>{PATROL_LINE_CN[l.key]??l.key}</b></button>)}</div>{filter==="bad"&&!bad.length&&<p className="wx3-meta">本轮未记录异常。</p>}{patrol.lines.filter(l=>l.key===selected).map(l=><HomeSubpage key={l.key} title={PATROL_LINE_CN[l.key]??l.key} onClose={()=>setSelected("")} nested><section className="grp px-4 py-3"><DetailLine label="巡检判定" value={l.ok?"正常":"异常"}/><DetailLine label="最后判定" value={patrol.at?clockText(patrol.at):"未知"}/><DetailLine label="错误" value={l.lastError||"未记录"}/><DetailLine label="本轮恢复" value={patrol.healed.includes(l.key)?"已拉起":"未记录"}/></section></HomeSubpage>)}
        </>
      )}
    </section>
  );
}