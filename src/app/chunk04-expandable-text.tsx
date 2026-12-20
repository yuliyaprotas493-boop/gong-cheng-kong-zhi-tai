// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 1149–1365 行。
import { HomeSubpage, MarkdownText, summaryOf, useStreamedText } from "./index";
import { createContext, returnFocusFromCollapse, useState } from "./externals";

export function ExpandableText({
  text,
  limit = 120,
  dim,
  tone = "plain",
  streamOnMount = false,
}: {
  text: string;
  limit?: number;
  dim?: boolean;
  // Inside her blue bubble the fold controls turn white; in a gray
  // bubble they take the chat blue. Plain keeps the console accent.
  tone?: "plain" | "me" | "other";
  // Fresh reply just landed: stream it in without waiting for a tap,
  // but still collapse to summary once it has been read (next mount).
  streamOnMount?: boolean;
}) {
  const [open, setOpen] = useState(streamOnMount);
  const long = text.length > limit;
  const [reader, setReader] = useState(false);
  const [animate, setAnimate] = useState(streamOnMount);
  const streamed = useStreamedText(text, open && long && animate);
  const full = !animate || streamed.done;
  if (!long) {
    return (
      <div className="min-w-0">
        <MarkdownText text={text} dim={dim} />
      </div>
    );
  }
  if (!open) {
    return (
      <div className="min-w-0">
        <p className={`line-clamp-4 text-[16px] leading-[1.55] ${tone === "me" ? "text-white" : dim ? "text-[var(--dim)]" : "text-[var(--text)]"}`}>
          {summaryOf(text, 220)}
        </p>
        <button
          type="button"
          aria-expanded={false}
          aria-label={`点开看全文，共 ${text.length} 字`}
          onClick={() => {setAnimate(false);setOpen(true);}}
          className={`mt-0.5 flex min-h-[44px] items-center gap-1.5 py-1 text-left text-sm font-medium ${tone === "me" ? "text-white/90 underline underline-offset-2" : tone === "other" ? "text-[var(--bubble-me)]" : "text-[var(--accent)]"}`}
        >
          <span>展开全文</span>
          <span className={`shrink-0 tabular-nums text-[13px] font-normal ${tone === "me" ? "text-white/70" : "text-[var(--faint)]"}`}>
            共 {text.length} 字 ▾
          </span>
        </button>
        <button type="button" className="min-h-[44px] text-sm underline" onClick={()=>setReader(true)}>独立阅读 ›</button>
        {reader&&<HomeSubpage title="全文阅读" nested onClose={()=>setReader(false)}><section className="grp p-4"><MarkdownText text={text}/></section></HomeSubpage>}
      </div>
    );
  }
  return (
    <div className="min-w-0">
      <div onClick={full ? undefined : streamed.finish}>
        <MarkdownText text={full ? text : streamed.shown} dim={dim} />
        {!full && (
          <span aria-hidden="true" className="think-cursor text-[var(--faint)]">▍</span>
        )}
      </div>
      <button
        type="button"
        aria-expanded={true}
        aria-label="收起这条长消息"
        onClick={() => {setAnimate(false);setOpen(false);}}
        className="mt-0.5 flex min-h-[44px] items-center gap-1.5 py-1 text-left text-sm font-medium text-[var(--accent)]"
      >
        <span>收起</span>
        <span className="shrink-0 tabular-nums text-[13px] font-normal text-[var(--faint)]">
          共 {text.length} 字 ▴
        </span>
      </button>
      <button type="button" className="min-h-[44px] text-sm underline" onClick={()=>setReader(true)}>独立阅读 ›</button>
      {reader&&<HomeSubpage title="全文阅读" nested onClose={()=>setReader(false)}><section className="grp p-4"><MarkdownText text={text}/></section></HomeSubpage>}
    </div>
  );
}


// ---------- chat规范：气泡 / 文件卡 / 时间分隔 ----------
// One bubble language everywhere she chats (single, group, chief,
// records): the other side sits left in a light-gray bubble, her own
// words sit right in blue. 16px/1.55, padding 10x14, radius 20,
// at most 78% wide on the phone. A file mentioned as an attachment
// (standalone line, 下载…, or with a size) lifts out of the text into
// its own card, like the reference screenshot; a code filename inside
// a sentence stays inline text and never becomes a fake attachment.
export type FileMention = { name: string; ext: string; size: string; url: string };
export const FILE_EXTS =
  "md|markdown|zip|rar|7z|tar|gz|pdf|docx?|xlsx?|pptx?|txt|csv|json|jsonl|tsx?|jsx?|css|html?|png|jpe?g|gif|webp|svg|mp3|mp4|mov|wav";
export const FILE_TYPE_LABEL: Record<string, string> = {
  md: "Markdown 文件", markdown: "Markdown 文件", zip: "压缩包", rar: "压缩包",
  "7z": "压缩包", tar: "压缩包", gz: "压缩包", pdf: "PDF 文件",
  doc: "Word 文件", docx: "Word 文件", xls: "表格文件", xlsx: "表格文件",
  ppt: "幻灯片文件", pptx: "幻灯片文件", txt: "文本文件", csv: "表格文件",
  json: "数据文件", jsonl: "数据文件", ts: "代码文件", tsx: "代码文件",
  js: "代码文件", jsx: "代码文件", css: "样式文件", html: "网页文件",
  htm: "网页文件", png: "图片", jpg: "图片", jpeg: "图片", gif: "图片",
  webp: "图片", svg: "图片", mp3: "音频", wav: "音频", mp4: "视频", mov: "视频",
};
export const FILE_TILE_COLOR: Record<string, string> = {
  md: "#5b8def", markdown: "#5b8def", zip: "#7c5cd6", rar: "#7c5cd6",
  "7z": "#7c5cd6", tar: "#7c5cd6", gz: "#7c5cd6", pdf: "#d64545",
  doc: "#9a4b27", docx: "#9a4b27", xls: "#1f9d66", xlsx: "#1f9d66",
  ppt: "#e07b39", pptx: "#e07b39", png: "#0e9f6e", jpg: "#0e9f6e",
  jpeg: "#0e9f6e", gif: "#0e9f6e", webp: "#0e9f6e", svg: "#0e9f6e",
};
export function extractFiles(text: string): { rest: string; files: FileMention[] } {
  const files: FileMention[] = [];
  const seen = new Set<string>();
  const kept: string[] = [];
  const nameRe = new RegExp(
    `(https?:\\/\\/[^\\s)]+?\\.(${FILE_EXTS})\\b[^\\s)]*)|([^\\s，。；：、（）【】\\[\\]"'<>|/\\\\]{1,60}(?: [^\\s，。；：、（）【】\\[\\]"'<>|/\\\\]{1,40})?\\.(${FILE_EXTS}))\\b`,
    "gi",
  );
  // Screenshot shape: filename on one line, its size on the next.
  const joined = text.replace(
    new RegExp(`(\\.(?:${FILE_EXTS}))\\s*\\n\\s*(\\d+(?:\\.\\d+)?\\s*(?:KB|MB|GB|B|字节))`, "gi"),
    "$1 $2",
  );
  for (const line of joined.split("\n")) {
    let rest = line;
    for (const match of [...line.matchAll(nameRe)]) {
      const url = match[1] ?? "";
      let name = url
        ? decodeURIComponent(url.split("/").pop() ?? url)
        : (match[3] ?? "");
      const ext = (match[2] ?? match[4] ?? "").toLowerCase();
      name = name.replace(/^(下载|附件|文件)[:：]?\s*/, "").trim();
      if (!name || !ext) continue;
      const after = line.slice((match.index ?? 0) + match[0].length, (match.index ?? 0) + match[0].length + 24);
      const size = after.match(/^\s*[（(]?\s*(\d+(?:\.\d+)?\s*(?:KB|MB|GB|B|字节))/i)?.[1] ?? "";
      const bare = line.trim().replace(/[。.]$/, "");
      const standalone =
        bare === match[0].trim() ||
        bare === `${match[0].trim()} ${size}`.trim() ||
        new RegExp(`^下载\\s*${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`).test(bare);
      // A card means an attachment: it needs a size or a real link as
      // evidence. A bare filename mention stays in the text bubble.
      const attachmentLike =
        (Boolean(size) || Boolean(url)) &&
        (standalone || Boolean(size) || /下载|附件|发给你|发给我/.test(line));
      if (!attachmentLike) continue;
      if (!seen.has(name)) {
        seen.add(name);
        files.push({ name, ext, size: size.replace(/\s+/g, " ").toUpperCase(), url });
      }
      // Only a standalone file line leaves the text; a sentence that
      // mentions the file keeps its words whole, card underneath.
      if (standalone) rest = rest.replace(match[0], "").replace(size, "");
    }
    rest = rest.replace(/^\s*下载\s*$/, "").trim();
    if (rest && !/^[，。；：、·\-—（）()【】\s]+$/.test(rest)) kept.push(rest);
    else if (!files.length && line.trim()) kept.push(line);
  }
  return { rest: kept.join("\n").trim(), files };
}

export function FileCard({ file }: { file: FileMention }) {
  const [details,setDetails]=useState(false); const [feedback,setFeedback]=useState("");
  const inner = (
    <>
      <span
        aria-hidden="true"
        className="grid h-12 w-10 shrink-0 place-items-center rounded-[10px] text-[11px] font-bold uppercase tracking-wide text-white"
        style={{ background: FILE_TILE_COLOR[file.ext] ?? "#8a7a5c" }}
      >
        {file.ext}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block break-all text-[16px] font-medium leading-6 text-[var(--text)]">
          {file.name}
        </span>
        <span className="block text-[13px] leading-5 text-[var(--chat-meta)]">
          {file.size || FILE_TYPE_LABEL[file.ext] || "文件"}
          {file.url ? "" : " · 没有附件，点不开"}
        </span>
      </span>
    </>
  );
  const cls =
    "flex w-[min(320px,78vw)] items-center gap-3 rounded-[18px] border border-[var(--chat-line)] bg-[var(--chat-bg)] px-3.5 py-3 text-left";
  return <div className="max-w-full">{file.url ? (
    <a href={file.url} target="_blank" rel="noreferrer" className={cls} aria-label={`打开文件 ${file.name}`}>
      {inner}
    </a>
  ) : (
    <div className={cls} role="group" aria-label={`文件 ${file.name}${file.size ? `，${file.size}` : ""}，没有附件，点不开`}>
      {inner}
    </div>
  )}<button type="button" className="min-h-[44px] text-sm text-[var(--dim)]" onClick={(e)=>{if(details)returnFocusFromCollapse(e.currentTarget);setDetails(v=>!v)}} aria-expanded={details}>文件详情 {details?"▴":"›"}</button>{details&&<div data-collapse-panel className="grp p-3 break-all"><p className="text-sm">{file.name}</p><p className="wx3-meta">{file.url?"已登记附件地址，是否可访问以打开结果为准":"未登记附件地址，暂不能下载"}</p><button type="button" className="min-h-[44px] text-sm" onClick={async()=>{try{await navigator.clipboard.writeText(file.name);setFeedback("已复制文件名")}catch{setFeedback("复制失败，请手动选择文件名")}}}>复制文件名</button>{feedback&&<p role="status" className="wx3-meta">{feedback}</p>}</div>}</div>;
}

// Long-press message actions （照截图）: reaction bar + 回复/复制/选择文本.
// Reactions persist server-side (message_key -> emoji); the reply target
// depends on the surface — a room quotes into its own composer, every
// other surface quotes into the chief composer. RoomView overrides
// onReply through this same context.
export type MsgActions = {
  reactions: Record<string, string>;
  toggleReaction: (key: string, emoji: string) => void;
  onReply: ((who: string, text: string) => void) | null;
};
export const MsgActionsContext = createContext<MsgActions>({
  reactions: {},
  toggleReaction: () => {},
  onReply: null,
});
export const REACTION_BAR = ["❤️", "👍", "👎", "‼️", "😂", "✅"];
export const REACTION_MORE = ["🔥", "👏", "🙏", "😮", "😢", "🎉", "💯", "👀"];
export const msgHashKey = (who: string, text: string) => {
  let h = 5381;
  const src = `${who}\n${text}`;
  for (let i = 0; i < src.length; i++) h = ((h << 5) + h + src.charCodeAt(i)) | 0;
  return `h:${(h >>> 0).toString(36)}:${text.length}`;
};