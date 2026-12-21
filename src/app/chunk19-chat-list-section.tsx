// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 5661–5992 行。
import { Avatar, type Bot, cleanRecordText, clusterGroups, clusterRoomRef, FIELDS, fnLabel, groupPreview, GroupRow, Icon, ICON, listTimeLabel, memberInput, newRoomMsgId, parseTime, type RoomListItem, type RoomMemberInput, type RoomRef, singleRoomRef, usePrefsCtx } from "./index";
import { api, createPortal, returnFocusFromCollapse, returnFocusIfInside, useEffect, useMemo, useMutation, useQueryClient, useRef, useState, type WorkFilter, WorkTabs } from "./externals";
import { countPendingVisibleRows } from "./chat-list-pending-count.mjs";
import { matchesWorkFilter } from "./work-filter.mjs";

export function ChatListSection({
  bots,
  chief,
  fnOrder,
  rooms,
  chiefUnreplied,
  chiefLast,
  onOpenRoom,
  onChiefChat,
}: {
  bots: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  rooms: RoomListItem[];
  chiefUnreplied: number;
  chiefLast: { text: string; at: string };
  onOpenRoom: (room: RoomRef) => void;
  onChiefChat: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);
  const [groupTitle, setGroupTitle] = useState("");
  const [pickerQuery, setPickerQuery] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [createError, setCreateError] = useState("");
  const [workFilter, setWorkFilter] = useState<WorkFilter>("all");
  const [searchOpen, setSearchOpen] = useState(false);
  // 拉群选择器是 portal 条件渲染，关闭卸载时焦点掉 body（真渲染13 390
  // 实测）：关闭前焦点在选择器内则还给「拉群」钮。
  const createBtnRef = useRef<HTMLButtonElement>(null);
  const pickerRef = useRef<HTMLDivElement>(null);
  const closeCreating = () => {
    returnFocusIfInside(createBtnRef.current, pickerRef.current);
    setCreating(false);
  };
  const clusters = useMemo(() => clusterGroups(bots, fnOrder), [bots, fnOrder]);
  const roomById = new Map(rooms.map((r) => [r.id, r]));
  const customRooms = rooms.filter((r) => r.kind === "custom");
  const matchesBotFilter = (b: Bot) => matchesWorkFilter(workFilter, {
    running: b.running,
    pending: (b.name === chief?.name ? chiefUnreplied : roomById.get(`single:${b.name}`)?.unreplied ?? 0) > 0,
  });
  const matchesClusterFilter = (c: (typeof clusters)[number]) => {
    const room = roomById.get(`cluster:${c.fn}`);
    return matchesWorkFilter(workFilter, { running: c.bots.some((b) => b.running), pending: (room?.unreplied ?? 0) > 0 });
  };
  const matchesCustomRoomFilter = (r: RoomListItem) => matchesWorkFilter(workFilter, {
    running: r.members.some((m) => bots.some((b) => b.name === m.key && b.running)),
    pending: r.unreplied > 0,
  });
  const q = query.trim().toLowerCase();
  const found = q
    ? bots.filter((b) =>
        `${displayName(b.name)} ${b.fn} ${roomById.get(`single:${b.name}`)?.lastText ?? ""}`.toLowerCase().includes(q) && matchesBotFilter(b),
      )
    : [];
  const foundClusters = q ? clusters.filter(c => `${fnLabel(c.fn)}群 ${c.bots.map(b=>displayName(b.name)).join(" ")} ${roomById.get(`cluster:${c.fn}`)?.lastText ?? ""}`.toLowerCase().includes(q) && matchesClusterFilter(c)) : [];
  const foundRooms = q ? customRooms.filter(r => `${r.title} ${r.lastText ?? ""} ${r.members.map(m=>displayName(m.key)).join(" ")}`.toLowerCase().includes(q) && matchesCustomRoomFilter(r)) : [];
  // 聚焦弹窗容器而非搜索框，避免手机端打开时意外弹出软键盘；Tab 保持在弹窗内。
  useEffect(() => {
    if (!creating) return;
    const focusFrame = requestAnimationFrame(() => {
      pickerRef.current?.focus({ preventScroll: true });
    });
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeCreating();
        return;
      }
      if (e.key !== "Tab") return;
      const picker = pickerRef.current;
      if (!picker) return;
      const focusable = [...picker.querySelectorAll<HTMLElement>(
        'a[href],button:not([disabled]),input:not([disabled]):not([type="hidden"]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])',
      )].filter((el) => {
        if (el.closest('[hidden],[inert],[aria-hidden="true"]') || el.getClientRects().length === 0) return false;
        const style = getComputedStyle(el);
        return style.display !== "none" && style.visibility !== "hidden";
      });
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (!first || !last) {
        e.preventDefault();
        picker.focus({ preventScroll: true });
      } else if (e.shiftKey && (active === first || active === picker || !picker.contains(active))) {
        e.preventDefault();
        last.focus({ preventScroll: true });
      } else if (!e.shiftKey && (active === last || active === picker || !picker.contains(active))) {
        e.preventDefault();
        first.focus({ preventScroll: true });
      }
    };
    document.addEventListener("keydown", key);
    return () => {
      cancelAnimationFrame(focusFrame);
      document.removeEventListener("keydown", key);
    };
  }, [creating]);
  const pickerMatch = (b: Bot) => `${displayName(b.name)} ${fnLabel(b.fn)}`.toLowerCase().includes(pickerQuery.trim().toLowerCase());
  const createGroup = useMutation({
    mutationFn: (args: { title: string; members: RoomMemberInput[] }) =>
      api.createRoom({
        id: `custom:${newRoomMsgId()}`,
        title: args.title,
        members: args.members,
      }),
    onSuccess: (r) => {
      queryClient.invalidateQueries({ queryKey: ["rooms"] });
      setCreating(false);
      setGroupTitle("");
      setPickerQuery("");
      setPicked(new Set());
      onOpenRoom({
        id: r.room.id,
        kind: "custom",
        title: r.room.title,
        members: r.room.members,
      });
    },
    onError: (e) =>
      setCreateError(e instanceof Error ? e.message : "群没建上，再试一次。"),
  });
  const submitCreate = () => {
    const members = bots
      .filter((b) => picked.has(b.name))
      .map((b) => memberInput(b, displayName));
    if (members.length === 0) {
      setCreateError("先选至少一个人进群。");
      return;
    }
    setCreateError("");
    const title =
      groupTitle.trim() ||
      members
        .slice(0, 3)
        .map((m) => m.cn)
        .join("、") + (members.length > 3 ? "等人的群" : "的群");
    createGroup.mutate({ title, members });
  };
  // List规范（照参考）：52 头像、17 名字、14 最后一句、右上短时间，
  // 大留白，一行只说名字和最后一句，平台/模型不进列表。
  const personRow = (b: Bot) => {
    const room = roomById.get(`single:${b.name}`);
    const lastText = room?.lastText
      ? cleanRecordText(room.lastText)
      : b.running
        ? b.task
          ? `正在干活：${cleanRecordText(b.task)}`
          : "正在干活"
        : b.latest || b.thinking
          ? cleanRecordText(b.latest || b.thinking)
          : `做${fnLabel(b.fn)}这块`;
    const lastAt = room?.lastAt || b.last;
    return (
      <button
        key={b.name}
        type="button"
        aria-label={`跟${displayName(b.name)}单聊`}
        onClick={() =>
          b.name === chief?.name ? onChiefChat() : onOpenRoom(singleRoomRef(b, displayName))
        }
        className="chat-row flex h-[68px] w-full items-center gap-3 rounded-[16px] px-2 text-left hover:bg-[var(--surface-alt)]"
      >
        <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={48} />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
              {displayName(b.name)}
            </span>
            {lastAt && (
              <span className="shrink-0 text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
                {listTimeLabel(lastAt)}
              </span>
            )}
          </span>
          <span className="mt-0.5 flex items-center gap-2">
            <span className="one-line min-w-0 flex-1 text-[14px] leading-5 text-[var(--dim)]">
              {lastText}
            </span>
            {room && room.unreplied > 0 && (
              <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                {room.unreplied}
              </span>
            )}
          </span>
        </span>
      </button>
    );
  };
  return (
    <section aria-label="工作会话" className="wx-conversations space-y-1.5">
      <div className="flex items-center gap-2 px-1">
        <h2 className="min-w-0 flex-1 text-[17px] font-bold text-[var(--text)]">工作会话</h2>
        <button type="button" aria-expanded={searchOpen} aria-label="搜索工作会话"
          onClick={(e) => { if (searchOpen) returnFocusFromCollapse(e.currentTarget); setSearchOpen((v) => !v); if (searchOpen) setQuery(""); }} className="icon-pill">
          <Icon d={ICON.search} size={20} />
        </button>
        <button ref={createBtnRef} type="button" aria-expanded={creating} onClick={() => { if (creating) closeCreating(); else setCreating(true); }} aria-label="拉群" className="icon-pill">
          <Icon d={ICON.plus} size={20} />
        </button>
      </div>
      <WorkTabs value={workFilter} onChange={setWorkFilter} counts={{
        all: clusters.length + customRooms.length + (chief ? 1 : 0),
        running: clusters.filter((c) => c.bots.some((b) => b.running)).length + (chief?.running ? 1 : 0),
        pending: countPendingVisibleRows({ chiefUnreplied, customRooms, clusters, roomById }),
      }} />
      {searchOpen && (
        <input data-collapse-panel type="search" autoFocus aria-label="搜索会话或联系人" placeholder="搜索群聊、联系人、最近消息"
          value={query} onChange={(e) => setQuery(e.target.value)}
          className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
      )}
      {creating && createPortal(
        <div ref={pickerRef} className="wx5-picker-overlay" role="dialog" aria-modal="true" aria-label="选择联系人" tabIndex={-1}>
        <div className="wx-picker wx5-picker-page space-y-3 bg-[var(--surface)] p-3">
          <div className="wx5-picker-head"><button type="button" disabled={createGroup.isPending} onClick={closeCreating}>取消</button><b>选择联系人</b><button type="button" disabled={createGroup.isPending || !picked.size} onClick={submitCreate}>{createGroup.isPending?"建群中…":`确定 (${picked.size})`}</button></div>
          <input type="search" aria-label="搜索待选成员" placeholder="搜索成员" value={pickerQuery} onChange={e=>setPickerQuery(e.target.value)} className="wx5-picker-search" />
          {picked.size>0 && <div className="wx5-picked" aria-label="已选成员">{bots.filter(b=>picked.has(b.name)).map(b=><button key={b.name} type="button" aria-label={`取消选择${displayName(b.name)}`} onClick={()=>setPicked(prev=>{const next=new Set(prev);next.delete(b.name);return next})}><Avatar name={b.name} size={30}/><span>{displayName(b.name)} ×</span></button>)}</div>}
          <input
            {...FIELDS.createRoom.title}
            type="text"
            aria-label="群名"
            placeholder="群名（不写就用成员名字）"
            value={groupTitle}
            onChange={(e) => setGroupTitle(e.target.value)}
            className="min-h-[48px] w-full rounded-xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
          <div className="wx5-picker-scroll thin-scroll space-y-2 overflow-y-auto overscroll-contain pr-1">
            {clusters.filter(c=>c.bots.some(pickerMatch)).map((c) => (
              <div key={c.fn}>
                <p className="px-1 py-1 text-sm font-semibold text-[var(--dim)]">
                  {fnLabel(c.fn)} · {c.bots.length} 人
                </p>
                <div className="wx-picker-list">
                  {c.bots.filter(pickerMatch).map((b) => {
                    const on = picked.has(b.name);
                    return (
                      <button
                        key={b.name}
                        type="button"
                        aria-pressed={on}
                        aria-label={`${on ? "移出" : "拉进群"}${displayName(b.name)}`}
                        onClick={() =>
                          setPicked((prev) => {
                            const next = new Set(prev);
                            if (next.has(b.name)) next.delete(b.name);
                            else next.add(b.name);
                            return next;
                          })
                        }
                        className="wx-picker-person"
                      >
                        <span className="wx-check" aria-hidden="true">{on ? "✓" : ""}</span>
                        <Avatar name={b.name} size={36} />
                        <span className="min-w-0 flex-1">{displayName(b.name)}</span>
                        <span className="compact-meta">{fnLabel(b.fn)}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
          {createError && (
            <p role="alert" className="text-sm text-[var(--red)]">
              {createError}
            </p>
          )}
        </div></div>, document.body
      )}
      {q ? (
        <div className="wx-conversation-list">
          {foundRooms.map(r => <GroupRow key={r.id} title={r.title} count={r.members.length} faces={r.members.map(m=>m.key)} running={r.members.some(m=>bots.some(b=>b.name===m.key&&b.running))} preview={r.lastText || "群聊"} at={r.lastAt} unreplied={r.unreplied} onOpen={()=>onOpenRoom({id:r.id,kind:"custom",title:r.title,members:r.members})}/>)}
          {foundClusters.map(c=>{const room=roomById.get(`cluster:${c.fn}`);const pv=groupPreview(c.bots,room,displayName);return <GroupRow key={c.fn} title={`${fnLabel(c.fn)}群`} count={c.bots.length} faces={c.bots.map(b=>b.name)} running={c.bots.some(b=>b.running)} preview={pv.text} at={pv.at} unreplied={room?.unreplied??0} onOpen={()=>onOpenRoom(clusterRoomRef(c.fn,c.bots,displayName))}/>})}
          {found.map(personRow)}
          {found.length + foundClusters.length + foundRooms.length === 0 && (
            <p className="py-8 text-center text-[15px] text-[var(--dim)]">
              没有找到相关会话或联系人。
            </p>
          )}
        </div>
      ) : (
        <div className="wx-conversation-list">
          {chief && matchesWorkFilter(workFilter, { running: chief.running, pending: chiefUnreplied > 0 }) && (
            <button
              type="button"
              aria-label={`跟${displayName(chief.name)}聊天`}
              onClick={onChiefChat}
              className="chat-row flex h-[68px] w-full items-center gap-3 rounded-[16px] px-2 text-left hover:bg-[var(--surface-alt)]"
            >
              <Avatar name={chief.name} running={chief.running} chief size={48} />
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline gap-2">
                  <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                    {displayName(chief.name)}
                    <span className="ml-1.5 text-[13px] font-normal text-[var(--faint)]">总指挥</span>
                  </span>
                  {chiefLast.at && (
                    <span className="shrink-0 text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
                      {listTimeLabel(chiefLast.at)}
                    </span>
                  )}
                </span>
                <span className="mt-0.5 flex items-center gap-2">
                  <span className="one-line min-w-0 flex-1 text-[14px] leading-5 text-[var(--dim)]">
                    {chiefLast.text ? cleanRecordText(chiefLast.text) : "管派活的，有事跟他说"}
                  </span>
                  {chiefUnreplied > 0 && (
                    <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                      {chiefUnreplied}
                    </span>
                  )}
                </span>
              </span>
            </button>
          )}
          {[
            ...customRooms.map((r) => {
              const memberBots = r.members
                .map((m) => bots.find((b) => b.name === m.key))
                .filter((b): b is Bot => !!b);
              const pv = groupPreview(memberBots, r, displayName);
              return {
                key: r.id,
                running: memberBots.some((b) => b.running),
                pending: r.unreplied > 0,
                preview: pv.text,
                at: parseTime(pv.at) ?? 0,
                node: (
                  <GroupRow
                    key={r.id}
                    title={r.title}
                    count={r.members.length}
                    faces={r.members.map((m) => m.key)}
                    running={memberBots.some((b) => b.running)}
                    preview={pv.text}
                    at={pv.at}
                    unreplied={r.unreplied}
                    onOpen={() =>
                      onOpenRoom({ id: r.id, kind: "custom", title: r.title, members: r.members })
                    }
                  />
                ),
              };
            }),
            ...clusters.map((c) => {
              const room = roomById.get(`cluster:${c.fn}`);
              const pv = groupPreview(c.bots, room, displayName);
              return {
                key: c.fn,
                running: c.bots.some((b) => b.running),
                pending: (room?.unreplied ?? 0) > 0,
                preview: pv.text,
                at: parseTime(pv.at) ?? 0,
                node: (
                  <div key={c.fn}>
                    <GroupRow
                      title={`${fnLabel(c.fn)}群`}
                      count={
                        c.bots.length -
                        (chief && c.bots.some((b) => b.name === chief.name) ? 1 : 0)
                      }
                      faces={c.bots.map((b) => b.name)}
                      running={c.bots.some((b) => b.running)}
                      preview={pv.text}
                      at={pv.at}
                      unreplied={room?.unreplied ?? 0}
                      onOpen={() => onOpenRoom(clusterRoomRef(c.fn, c.bots, displayName))}
                    />
                  </div>
                ),
              };
            }),
          ]
            .sort((a, b) => b.at - a.at)
            .filter((x) => matchesWorkFilter(workFilter, x))
            .map((x) => x.node)}
        </div>
      )}
    </section>
  );
}
