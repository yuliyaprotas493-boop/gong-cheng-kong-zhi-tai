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
- `selftest`: JSON 解析/密钥扫描/转译/快照自测。

## 怎么用

```bash
cd backend/core-rust
cargo build --release
./target/release/console-core selftest
./target/release/console-core snapshot ../data
./target/release/console-core translate cards.json
```

`backend/orca/refresh.py` 第 9 步自动调用 snapshot;
二进制没构建时明标跳过, 不冒充已用 Rust。

## 实测(2026-12-15)

1.4MB 六份数据快照: Rust 16ms, 同口径 Python 46ms;
自测 10 项全过。首版字符串解析曾是平方级(51 秒),
真测发现后已修为逐字解码——核心也要真测, 不靠语言名头。
