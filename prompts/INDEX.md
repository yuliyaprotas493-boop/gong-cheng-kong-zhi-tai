# 14 席常驻指令（提示词正文）

逐席正文源自仓库 `bots/<席位>/INSTRUCTION.md`；2026-12-21 P0 修复为每席加「必调技能」锚点行（与 skills/INDEX.md 席位绑定一致），正文指纹已按 sync_registry.py 的 prompt_body_fp 口径对加锚点后的正文重算（剔除上岗状态/绑定通道/来源制度/通用骨架行与一级标题，sha256 前16位）；bots/<席位>/INSTRUCTION.md 已同步同一必调技能锚点行（同位置、逐字一致），其 promptBodyRepo 与下表一致（14/14 已核）。本机版独有句例外：bingbu-1 反重力主号专属纪律、gongbu-1 审美把关措辞，不入仓。

| 席位 | 文件 | 正文指纹 | 与本机版 |
|---|---|---|---|
| bingbu-1 | `bingbu-1.md` | 4f42e7be8465f25c | 例外（本机独有句） |
| bingbu-2 | `bingbu-2.md` | 2a1d720e9c786ed1 | 一致 |
| gongbu-1 | `gongbu-1.md` | d0786701ad2018c8 | 例外（本机独有句） |
| gongbu-2 | `gongbu-2.md` | cc37d45237dfaeb8 | 一致 |
| hubu | `hubu.md` | 675baa1247594dfe | 一致 |
| libu-li | `libu-li.md` | 5a5c0a17c960410e | 一致 |
| libu-li2 | `libu-li2.md` | 1d142b49a9c0656c | 一致 |
| menxia | `menxia.md` | 448a525f2a0a8383 | 一致 |
| muse | `muse.md` | 84eea14debf2febc | 一致 |
| shangshu | `shangshu.md` | 7cc62d0bdaf45ee2 | 一致 |
| taizi | `taizi.md` | 14be663d5edfbe1c | 一致 |
| xingbu | `xingbu.md` | dcc85eb4e380882e | 一致 |
| zhongshu-1 | `zhongshu-1.md` | c9796fed9d6b1038 | 一致 |
| zhongshu-2 | `zhongshu-2.md` | ff354615a9d8f801 | 一致 |
