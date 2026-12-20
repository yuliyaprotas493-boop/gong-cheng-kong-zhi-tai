---
name: space-channel
description: 空间通道私网入口：增量拉取、本地缓存只读、投递发件箱回执、分页预取的启用与验收。拉取者部署真实看板/投递时用。
---
# space-channel
权威文档：`docs/空间通道部署.md`，模块 `src/spaceChannel.ts`。
铁律：真实数据不进公开仓 public/dist；未送达不提示已送达；
同 ID 不重复执行；旧缓存明标只读不做拍板依据；鉴权复用空间
通道身份不新造；sse_server 只绑回环不撤令牌。
启用：宿主实现 pull/deliver/receipt/page 四 action，前端注入
transport+storage，真机五项验收（见部署文档）全过才报真通。
