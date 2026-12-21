# 14 席常驻指令（提示词正文）

逐席正文源自仓库 `bots/<席位>/INSTRUCTION.md`；2026-12-21 P0 修复为每席加「必调技能」锚点行（与 skills/INDEX.md 席位绑定一致），正文指纹已按 sync_registry.py 的 prompt_body_fp 口径对加锚点后的正文重算（剔除上岗状态/绑定通道/来源制度/通用骨架行与一级标题，sha256 前16位）；bots/<席位>/INSTRUCTION.md 已同步同一必调技能锚点行（同位置、逐字一致），其 promptBodyRepo 与下表一致（14/14 已核）。本机版独有句例外：bingbu-1 反重力主号专属纪律、gongbu-1 审美把关措辞，不入仓。

| 席位 | 文件 | 正文指纹 | 与本机版 |
|---|---|---|---|
| bingbu-1 | `bingbu-1.md` | 4c11baf87207cc26 | 例外（本机独有句） |
| bingbu-2 | `bingbu-2.md` | 1ed77f215da7e46f | 一致 |
| gongbu-1 | `gongbu-1.md` | 80daf7f5e5d7c373 | 例外（本机独有句） |
| gongbu-2 | `gongbu-2.md` | 9666e8859387c522 | 一致 |
| hubu | `hubu.md` | 8a5ad45f91d6fd4c | 一致 |
| libu-li | `libu-li.md` | 9e8162156324d56c | 一致 |
| libu-li2 | `libu-li2.md` | c6d820d754cd7d82 | 一致 |
| menxia | `menxia.md` | 0b50455fe2c33a61 | 一致 |
| muse | `muse.md` | 8dbc39a308d7b8b4 | 一致 |
| shangshu | `shangshu.md` | 70a4ae04df0588ab | 一致 |
| taizi | `taizi.md` | 5fd8a3af411f32b5 | 一致 |
| xingbu | `xingbu.md` | 17c3c4302439d96a | 一致 |
| zhongshu-1 | `zhongshu-1.md` | bb10ea010d7823a2 | 一致 |
| zhongshu-2 | `zhongshu-2.md` | 2aba2964a6126053 | 一致 |
