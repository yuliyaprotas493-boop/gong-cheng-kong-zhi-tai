# console-core(Rust 核心)

控制台核心用 Rust 重写: 不容易出错、要快的部分收进一个零依赖单二进制。

## 干什么

- `snapshot <data_dir> [out]`: 一次读全部 `*-live.json`, 逐份校验
  JSON 可解析、无密钥形状, 原子写一份紧凑总快照
  `console-snapshot.json`(计数/新鲜度/哈希/构建毫秒)。
  前端一次读取, 不再逐份串行等。校验不过退出码 1 并明标哪份坏。
- `translate <cards.json> [out]`: 审批原文转译成直观卡
  (一句话标题/这事干嘛/为什么要你定/选项+点了会怎样),
  原文只进 detail。无选项的卡不许产出。口径与
  `src/approvalPlain.ts` 同步, 改一处改两处。
- `quota-sync <src_json> <out_json> [--prev-fetched <iso>] [--max-age <sec>]`:
  校验 `quota.json` 结构/密钥形状/时间戳新鲜度, 注入 `generatedAt`+`stale=false`
  原子写 `quota-live.json`; 校验不过自动写失效态并退出码 1。
- `ledger <tasks_json> [score_json] [out_json]`:
  与 `backend/collector/ledger_unify.py` 同口径双账本对账
  (`ledgerKey`/`state_mismatch`/`task_not_in_ledger`/`unreconciledTasks` + 按状态/席位汇总)。
- `file-index <root_dir> [out_json] [--query <q>] [--limit <n>]
  [--cache <path>]`: 零依赖并行索引工作区文件(自动跳过
  `.git`/`node_modules`/`target`/`backend/data` 等), 输出扩展名分布、
  最近修改/最大文件 Top 20 与可选路径过滤。索引 hash 含 path+bytes+mtime(sec+nsec), 同秒等长编辑也变 hash。`--cache` 增量缓存(V2 格式,
  文件名转义): 目录 mtime 命中后仍逐文件校验 size+mtime(sec+nsec),
  原地编辑文件不 stale; 任一不一致只重扫该目录。
- `all <data_dir> --quota-src <p> --tasks <p> [--score <p>]
  --index-root <p> [--index-cache <p>] [--only a,b,...] ...`:
  quota-sync/ledger/file-index/snapshot 四段单进程内线程并行, 输出
  `console-all/v1` 合并文档。snapshot 段与三段并行扫 data 目录, join 后
  用本轮内存结果回填 firstScreen 的 ledgerLive/fileIndexLive 摘要与
  sections 条目并重算 hash, 摘要不旧一轮。缺任一段默认 `ok:false`
  退出码 1 不静默缺段; 跑子集须显式 `--only snapshot,quota,ledger,file-index`
  的子集。workspace-scan 不在 all 覆盖内。
- `workspace-scan <root_dir> [out_json] [--budget <sec>]`:
  与 `backend/collector/dashboard.py` 的 `scan_workspace` 同口径并行全量遍历
  (一级目录占用/node_modules 子计/隐私·重要·可清理三类权重/可清理 Top50,
  不跳过 node_modules); dept 归类与 server 采样由 refresh.py 组装。
- `selftest`: 37 项(JSON 解析/密钥扫描/转译/快照/额度同步含等长改动与
  生产形幂等/账本对账/文件索引含原地 append 与 tab 文件名缓存反例/
  all 合并与摘要新鲜与 --only 子集/工作空间扫描)。

## 怎么用

```bash
cd backend/core-rust
cargo build --release
./target/release/console-core selftest
./target/release/console-core snapshot ../data
./target/release/console-core translate cards.json
```

`backend/orca/refresh.py` 并行管线自动调用 quota-sync(前置单跑) /
workspace-scan / 终局 all 四段单进程: 各 lane 跑完后一次
`console-core all` 产 quota-live(复验)/ledger-live/file-index-live
(持久缓存 `backend/data/.file-index.cache`)/console-snapshot, 读取方是
console_wire 接线清单 + console-snapshot 的
`firstScreen.ledgerLive/fileIndexLive` 摘要; dashboard-live.json 由
workspace-scan + refresh.py 组装(同 dashboard.py 形状)。
quota-sync 前置单跑是依赖所迫: bot_quota/collector 必须在本轮
quota-live 落盘后才读; 终局 all 的 quota 段同源复验(逐字节相同跳写,
`--prev-fetched` 同口径, 时间戳未更新同判失败写失效态, 与早期结果
一致不双标)。snapshot_loop 持锁时终局 all 用
`--only quota,ledger,file-index` 跳过 snapshot 段不双写。
all 子文档与落盘对不上自动回退分段调用, `REFRESH_RUST_ALL=0` 退回
旧分段拓扑。quota 跳写判据是目标与应落盘文本逐字节相同(大小+mtime
不作数, 等长改动不 stale; 生产形源无 generatedAt/stale 注入后同样
可跳写)。二进制没构建时: quota-sync 与 dashboard(workspace-scan)有 Python fallback;
ledger/file-index/snapshot 无 Python fallback, 明标跳过(skipped)、产物保旧不覆盖,
refresh 汇总顶层 `skipped` 列出被跳步名、steps 里逐条带 skipped 原因, 不冒充已用 Rust。
部署须先 `cargo build --release`(PATH 含 ~/.cargo/bin), 二进制不入仓。

## 实测(2026-12-15)

1.4MB 六份数据快照: Rust 16ms, 同口径 Python 46ms;
自测 10 项全过。首版字符串解析曾是平方级(51 秒),
真测发现后已修为逐字解码——核心也要真测, 不靠语言名头。

## 实测(2026-12-18, 沙箱副本同口径)

refresh 全管线沙箱中位曾测 125.67s -> 7.15s, 但那是旧版先跑
(冷缓存)新版后跑(暖缓存)的冷对暖口径, 不是稳态倍数(刑部审续3封驳)。
如实口径: 暖机扫描本体约 5 倍(刑部复测 Python 31.71s 对 Rust
5.9~6.9s); 缓存未暖时扫描本体只有约 1.2~2 倍, workspace 约
24.8GB 大于本机内存, 页缓存装不下, 倍数随缓存状态大幅波动。
2026-12-18 交错复测(Rust/Python 交替)扫描本体原始轮次:
109.15/133.35s、27.92/56.13s、6.61/80.23s, 中位比约 2.9 倍;
同日沙箱全管线两轮 wall 20.98s/13.29s(dashboard 步占满)。
权重与 Python 版逐项一致。快照单步约 4.4~4.7ms, 本来就不是
瓶颈, 不宣称快照倍数。

## 实测(2026-12-18, all 接线)

ledger+file-index 两段: 旧两进程并行中位 7.7ms, 新单进程 all
(snapshot 段空目录丢弃)中位 8.3ms, 交错配对差中位 +1.0ms——省下
的一次进程启动(约 1.8ms)被解析 all 合并输出抵消, 墙钟基本持平,
且该 lane 藏在 dashboard 秒级耗时下, 对 refresh 总墙钟无可测影响。
合并的收益是进程数 5->4 与单次调用, 不是速度, 不宣称提速。
四段全串行对照(非 refresh 实际拓扑): 分段串行中位 19.5ms,
all 四段中位 8.9ms。
