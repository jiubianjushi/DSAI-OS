# DSAI-OS 下一步规划：目录 · 文件操作 · 图形化 · 数据交互 · 同步 · 模型

> 版本：V5.6　|　状态：**成熟期（含自愈期）收尾完成；交易期 T1–T6 已合为 v2.0.0 一次发布（2026-12-19，已发布，tag `v2.0.0`）**。上一发布 v1.1.0；下一主线见 `docs/trading-delivery-plan.md`（V2.7，交易期六期全部进入 v2.0.0）　|　日期：2026-12-11（回填 2026-12-19）

---

## 更新明细

| 版本 | 日期 | 变更内容 | 章节定位 |
|---|---|---|---|
| V5.6 | 2026-12-19 | **交易期发版：v2.0.0（T1–T6 合为一版）**。版本号 1.1.0 → 2.0.0（`dsai/__init__.py` / README 三处 / README.en / SECURITY / 文档站），除 bump 外顺带把 README 的交易段落更新为 v2.0.0 实际行为（删除「v1.1.0 行为有两处冲突」的过渡提示；`trade` 命令参考补齐 lease/serve/fetch/envelope/directory/market/fed 全子命令；10.1 节改为「受限视图 bundle + 在线交付」；路线图与设计文档表同步）；新建 `docs/release-notes-v2.0.0.md`；`docs/trading-delivery-plan.md` 升 **V2.7**（§6 版本表改写为 v2.0.0 单行，v1.2.0/v1.3.0/v2.x 细分不再单独发版；§12 收尾）；`docs/delivery-roadmap.md` 升 V5.6。tag `v2.0.0` 触发三平台构建；wheel/sdist 本地构建上传；`SHA256SUMS` + `packaging/` 清单发布后用服务端 digest 回填；全量 `1177 passed + 1 skipped`、冒烟 83/83 | §4 / §13 |
| V5.5 | 2026-12-19 | **交易期 T6 跨设备联邦落地（工作区，未发版；与 T1–T5 一起待发版）**：新建 `docs/trading-federation-boundary.md`（V1.0：形态、只传权重与样本数、披露阈值、握手鉴权、威胁模型）；`dsai/trading/federated.py` 扩为跨设备协议 `dsai-federation/1`（`GET /health` + `POST /federation`，默认回环、`--lan` 仅信任局域网、`--ttl`/`--once`，只接受 `{weights, bias, n}`、夹带原始字段即拒；`FedServer` 强制 `min_group ≥ 20` 与 `DisclosureThresholdError`；DP seed 可复现；`FederationService` 锁内握手复用 `authorize_federation` 并核销写回执/审计；`FederationClient.fetch/aggregate`）；CLI `trade fed serve/fetch/aggregate` 与契约码 `E_FEDERATION_REFUSED`(6)/`E_FEDERATION_UNREACHABLE`(1)/`E_DISCLOSURE_THRESHOLD`(6)；`tests/test_federated.py` 30 项。规划升 V2.6，边界升 V2.2，协议增 §15，事实表 `docs/trading-facts.md` 加 §4.4 并刷新 §3/§5/§6。全量 `1177 passed + 1 skipped`、冒烟 83/83。T6 归 v2.x（待发版） | §4 / §13 |
| V5.4 | 2026-12-19 | **交易期 T5 自托管撮合目录落地（工作区，未发版；与 T1–T4 一起待发版）**：新建 `docs/trading-directory-boundary.md`（V1.0，**回答风险 1**：第一批供需来自既有双边/熟人协作关系，不建官方公共目录；目录是用户自托管的小范围公告板）；新增 `dsai/trading/directory.py`（`dsai-directory/1`：仅 5 条路由、默认回环/`--lan` 仅信任局域网、只收签名信封元数据与披露摘要、`ref8` + 摘要、禁词+白名单构造、无价格/资金/托管入口、复用 R1–R7 与 `candidate_listings` 做条件引荐并返回全部不排序、成交事件只记条款与 `credential_id` 引用）；CLI `trade directory serve/status/publish/browse/refer/deal/deals` 与契约码 `E_DIRECTORY_REJECTED`(6)/`E_DIRECTORY_UNREACHABLE`(1)；`tests/test_directory.py` 14 项。规划升 V2.5，边界升 V2.1，协议增 §14，事实表 `docs/trading-facts.md` 加 §4.3。全量 `1163 passed + 1 skipped`、冒烟 83/83。T5 归 v2.0（待发版） | §4 / §13 |
| V5.3 | 2026-12-19 | **交易期 T1–T4 全部落地（工作区，未发版）**：T1 语义矫正（去货币/去 copy/分类矩阵/sensitive 从严）+ T2 契约收口（`--json`、退出码 0/2/6、预检、撮合改造、持久化、事实表）+ T3 交易界面（只出证明、只撤销不签发）+ **T4 双主体真实链路**（在线交付 `dsai-delivery/1` 临时端点、签名交易信封 `dsai-trade-envelope/1`、跨端核销与 `refused` 回执、离线 bundle 只装受限视图且只认 `channel=offline`）。F69 在边界 V2.0 定死为「仅局域网/回环临时监听」（不做 NAT 穿透/中继）；交易规划升 V2.4，事实表 `docs/trading-facts.md` 刷新。全量 `1149 passed + 1 skipped`、冒烟 83/83。T1–T3 合为 v1.2.0、T4 归 v1.3.0，均待发版 | §4 / §13 |
| V5.2 | 2026-12-11 | **交易模型定稿（新文档 `docs/trade-model.md`）+ `sensitive` 从严档确认**。模型回答「交易的对象、状态与判定规则是什么」：五个对象 Offer / Demand / Compatibility / Grant / Delivery（+ Receipt），**成交的唯一产物是 Grant 而不是「一条数据」**；全部跨越边界的形状收敛为 `ViewSpec` 三类 kind（`record_view` / `aggregate` / `model_update`），**没有第四类**。四条关键矫正：① 分类**由 vault 派生、不接受申报**（否则一行参数就能把 sensitive 说成 public）；② 凭证能力 `read` → **`compute`**（`read` 的语法会诱导实现者开一条读字节的路）；③ 撤销后**拒绝也要写回执**（否则撤销只能事后靠猜）；④ 撤销/到期/用尽是终态，**没有 renew / extend / transfer**。`sensitive` 按「更严标准」拍板：`limit ≤ 10` + `ttl ≤ 720h` + 用途限 `analysis`（`modeling` 禁、`training` 逐次确认）+ **不出逐条视图**（只 aggregate / model_update，DP 强制）——需要逐条敏感数据的人实际需要的是副本，而副本不做。**顺带查出三处「安静的漏洞」**（测试全绿但放过不该放行的东西）：`CredentialVerifier` 只校验 `cap ⊆ CAPABILITIES`、**从不校验「本次操作要求哪项能力」**（`cap=["mutate"]` 照样 verify 通过）、`listing.classification` 由调用方自报。冲突清单由 7 处扩为 10 处。规划升 V2.1（F06 补分类派生、F13 细化为四项、风险 3 关闭并新增风险 5），边界升 V1.9，`capability-spec` / `trade-protocol` / 安全事实表 / CONTRIBUTING 同步。**本次 0 行代码改动** | §13 |
| V5.0 | 2026-12-11 | **成熟期收尾 + 交易期开章**。成熟期（v1）与自愈期（v2）八项 + 五项 DoD 全绿，但按「代码完成 / 用户可达」两把尺子量过之后，结论是**代码关得住、产品关不住**：`analyze` / `insights` / `review` / `dedup` / `sec` / `key` / `heal` 七项零界面。收尾对账与新发现的缺陷写进 `maturity-phase-boundary.md` §10、`self-healing-phase-boundary.md` §10（其中**自愈回收区 `.trash` 无过期清理**是新查出的真缺陷）。交易期开章：`dsai/trading/` 10 模块 2093 行、105 项测试全过、已随 v1.1.0 发布，但 `market.py` 无一行网络代码、联邦 `client` 是内存数组、`trade` 全套命令**不进契约**（无 `--json`，合规拦截退出码 0）。据此定 T1–T6 分期与 v1.2 / v1.3 / v2.0 版本策略，详见 `docs/trading-delivery-plan.md`。§1 五环状态表同步刷新到 v1.1.0 实际 | §1 / §4 / §13 |
| V5.1 | 2026-12-11 | **交易期三条产品边界锁定，规划升 V2.0**。① **不设货币**：无钻、无余额、无充值提现、无对价金额，对价改为非货币条款；② **个人数据不可交易**：`copy`（副本买断）整体作废，只保留 `lease` 授权使用，`sensitive` 的授权另加限次+限期+仅 analysis；③ **授权交付的是结果/受限视图，不是条目字节**（交原始字节就是换名字的副本买断）。三条必然推论：撮合从「价格发现」变「条件匹配」、`pricing` 从定价器变价值评估器、`anonymize` 从「生产可售副本」变「披露控制」——三个模块一个都不删，全部改投到授权路径。分期由五期扩为六期（语义矫正 T1 与契约 T2 拆开）。新增功能全集 63 项逐项归期、七处代码冲突清单（`CURRENCY`/`TRADE_COPY`/`settle_copy` 等） | §13 |
| V4.1 | 2026-12-09 | **bump v1.1.0 + 修掉设置项名不副实（P3 遗留）**。`security.default_egress_policy` 原先只影响归档条目与界面徽章，**不影响 `put` 对新条目的定档**——用户以为收紧了其实没有。定语义时先排除两条看着自然其实都有问题的路：当「默认档」并_覆盖_分类定档，一个 `open` 就能把带 PII 的条目一并变成可外传（比没有这个设置项更危险）；当只读展示，则名不副实。最终定为**下限**：只把自动定档的结果往上抬，绝不放宽。默认值因此从 `gated` 改为 **`open`**——下限的默认值必须是最松档，否则一个没人调过的默认值就会把公开内容静默抬严；`open` 的含义是「不额外加严」，行为与 v1.0 完全一致。**唯一定档入口**：新增 `egress.POLICY_RANK` / `tighten()` / `floor_policy()`，`cli._cmd_put` 与 `webarchive._policy_for()` 都调它——后者原先自带一份 rank 表与抬高逻辑，两处算出的下限不一致比下限失效更难查。**显式 `--policy` 优先于下限**：下限说的是「没说的时候怎么算」，`--policy` 说的是「这一条我要这样」；显式值更松时只打一行提示，不静默覆盖人的选择。设置读不出来时按 `open` 兜底（不能因为读设置失败就把人抬严）。界面同步：设置项改名「新条目出站下限」并带说明文字（「下限」不解释就是歧义），顶栏徽章由「策略 x」改「下限 x」，语音/归档表单的空选项改「按分类定档（含设置下限）」。新增回归：`test_tighten_only_raises`、`test_floor_policy_falls_back_to_open`、`test_put_honours_floor`、`test_put_explicit_policy_beats_floor`、`test_upload_honours_policy_floor`（界面侧）。**版本与发布**：`__init__.py` 1.0.0 → 1.1.0，README / README.en / SECURITY / 文档站标识同步；tag `v1.1.0` 触发全绿构建 `48111328486`（三平台全 success，macOS 未再排队取消）；Release 6 个资产（三平台二进制 + wheel + sdist + `SHA256SUMS`），哈希取自服务端 digest 且 wheel/sdist 与本地核对一致；winget/Homebrew 清单同步指向 v1.1.0。**发版前顺带修掉一处文档缺陷**：README 两处写「同一 Release 附带模型离线包」，实际自 v0.7.0 起不重发（资产在 v0.6.0），已改为指向 v0.6.0 并说明理由。 | 3.3 / 6 / 11 |
| V4.0 | 2026-12-08 | **v3 P5a 语音采集与归档（待发版）**。不引入任何新依赖：录音靠浏览器 AudioWorklet，存储与播放复用既有 vault / 命令层。**容器探测 `dsai/core/audio.py`（新）**：纯字节解析 WAV / FLAC / M4A 时长，**不解码**（不解码就没有解码器攻击面，也不引入 ffmpeg / mutagen）；MP3 / OGG 明确拒绝并给转换命令——它们的时长要靠帧扫描或文件尾 granule 推，边角情况多，写错的一个方向是**错误接受超长音频**，那上限形同虚设。**10 分钟上限在服务端执行**（`check_limit()`，600s，599 通过 / 600 通过 / 600.4 拒绝），页面倒计时只是体验。**存储**：`items` 新增 `media_meta` 列（JSON：duration / sample_rate / channels / bits / codec），走既有 `ALTER TABLE` 迁移，旧库自动补列；`duplicate()` 一并继承（否则副本显示「时长未知」而字节一样）。**入库**：`put` 音频走独立分支——不喂文本分类器（实测二进制恒为 `personal: 0.5`，是噪声不是判断）、强制 `schema=audio`、`--mask` 直接报错（声纹不是可以打码的字段）；分类 `sensitive`、标签 `audio` + `voiceprint`、默认策略 `gated`——**不自动给 `never`**（「never 只能人显式给」是不变式，语音不例外）。**本机播放**：新增 `GET /api/media/<ref>`（二进制流 + 单段 Range，便于拖进度），走 `cli.read_media` 本地读取、留 `PLAY` 审计，**不过出站闸门**——与 `preview` 同语义。由此确立一条不对称：**`never` 档语音能播、不能导出**（`export` 仍 403）。若把「不能出站」理解成「不能听」，用户只能把语音存成 `gated` 才敢用，等于把最严的一档逼成摆设。**采集**：AudioWorklet 必须从 `/audio-worklet.js` **同源**加载（CSP 是 `script-src 'self'`，`blob:` 会被拦；放宽 CSP 等于拆掉 XSS 防线）；采 Float32 PCM 后主线程拼 44 字节 WAV 头，绕开 MediaRecorder 的 webm/opus（服务端要算时长就得先解码 opus，那是另一个工程）；请求 16kHz，浏览器忽略时按实际采样率写头。**界面**：资料组新增「语音」视图（录音 / 倒计时与自动停止 / 试听 / 目录 / 策略 / 已存列表可播放可销毁）；切走视图立即关麦克风。**顺带审计联网数据规则**：模型下载请求头只有 `User-Agent: dsai-os`（去掉过时版本号，版本是可追踪指纹），不带 ref / 统计 / DID / Cookie；新增显式代理 `proxy_for()`（`DSAI_PROXY` > 协议变量 > `ALL_PROXY`，**空串 = 显式直连**，「不想走代理」与「没配代理」是两件事）；`webarchive` 明确**不走代理**（代理自己解析域名会拆掉「TCP 连已校验 IP」的防护）。**如实记录缺口**：本版不做转写（P5b），没有 ASR 引擎也不写只会返回「不可用」的壳；不支持 MP3/OGG 与视频音轨。新增 `tests/test_audio.py` 37 项、UI 端点 8 项、`tests/test_model_egress.py` 9 项（请求头逐项断言 + 真代理链路）；全量 **962 passed + 1 skipped**，冒烟 83/83。**未 bump 版本、未发版** | 3.3 / 6 / 11 |
| V3.9 | 2026-12-08 | **v3 P4 互联 UI 化（待发版）**。复用 M8 的三端口 / bundle / 凭证，只做可视化，不新增协议。**导入分两步**：上传 → 校验清单 → 显示来源 / 条数 / 用途 / 是否禁止再分发 → 确认才落库（`import_bundle` 一跑完明文就在内存里，不能让人在没看清是谁给的就已经收下）。**上传按形状白名单落盘**：`_bundle_relpath()` 只认顶层四个清单文件与 `items/`、`proofs/` 下一层，`../`、绝对路径、盘符、多级目录一律忽略（不改写成「清洗后落盘」——清洗规则总有想不到的边界）；暂存放系统临时目录、30 分钟 TTL、`stop()` 时清空。**导出前点名拒绝 `no-reshare`**：命中即 403 + `details.blocked`（哪几条），页面只提供「把这几条移出选择」，不给「仍然继续」；闸门里那句才是权威判定，这里是提前把「具体哪几条」说清楚。导出产物打成 **zip + 一次性下载令牌**（浏览器下载不了目录；`GET /api/bundle/<token>` 走二进制回包，取走即失效）。**凭证只能撤销不能签发**：签发是放宽、撤销是收紧，这个不对称是故意的；撤销要再输一次 ID 前 8 位，且**只撤销本机台账里存在的凭证**，找不到返回 404——手打一个不存在的 ID 看到「已撤销」比报错危险得多。新增 `E_BUNDLE_INVALID` / `E_INGRESS_REJECTED`（退出码 6）。界面：系统组新增「互联」视图（导出 / 拖放导入 / 入站来源 / 三端口）、凭证页加撤销与已撤销列表、目录页工具栏加「打包导出」。**顺带修掉** `_cmd_trade` 里 `trade lease` 缺 `return`（`--json trade lease` 一直输出 `data: null`）。新增 `tests/test_interconnect.py` 44 项（路径收敛矩阵、清单被改、非本机收件人、预览不落库、二次导入、`no-reshare` 点名、`never` 被闸门拒、撤销未知 ID、停止清理、真 HTTP 一次性下载）；全量 **908 passed + 1 skipped**，冒烟 83/83。**未 bump 版本、未发版** | 3.3 / 6 / 11 |
| V3.8 | 2026-12-08 | **v3 P3 网页归档实现（待发版）**。新增 `dsai/core/webarchive.py`：这是系统里第一个用户可控的通用入站连接，因此重点放在**抓取器不能变成打内网的跳板**。SSRF 防护逐条落地——只允许 http/https；拒绝回环/私有/链路本地（含 `169.254.169.254`）/CGNAT/IPv6 私有段/IPv4 映射地址；域名解析结果**逐一**校验、任一命中即整体拒绝（防混合应答式 rebinding）；**TCP 连到已校验的 IP**、Host 与 TLS SNI/证书仍按域名（堵住「校验时公网、连接时 127.0.0.1」的窗口）；每次重定向重新校验、上限 3 次；只发固定几个头（**无 Cookie/Referer/Authorization**）；5MB + 15s；不执行 JS，只取正文，非文本类型拒。入库走命令层 `put`（自带 `CREATE` 审计）后再补一条 `ARCHIVE` 审计，**只记 host 不记完整 URL**（路径与查询串常带 token）；`put` 新增 `--policy`，`UDIPacket` 增 `egress_policy` 透传；设置在 `never` 时归档条目一并收严。新增错误码 `E_TARGET_BLOCKED` / `E_ARCHIVE_DISABLED`（退出码 6，「不做」而非「做不了」）。界面在系统组新增「网页归档」视图（URL + 目录 + 策略 + 已归档列表，未启用时引导去设置），端点 `POST /api/write/archive` 403 映射 SSRF/未启用。**顺带修掉**：`/api/ping` 仍自称 `read-only`、`ui_server` 头注释仍写「没有任何写端点」（v2 起已不成立）；补 `settings`/`session`/`chat`/`archive` 四组帮助文本。**如实记录**：图片一律不抓（原设计留了「勾选才抓」的口子，先不做比做一半安全）；SPA 页面只能拿到骨架文本；`security.default_egress_policy` 对 `put` 仍不生效，修法需先定语义。新增 `tests/test_web_archive.py` 46 项（含对**真实本地 HTTP 服务**的拒绝用例，并断言一次请求都没发出）；全量 **864 passed + 1 skipped**，冒烟 83/83。**未 bump 版本、未发版** | 3.3 / 6 / 11 |
| V3.7 | 2026-12-08 | **v3 P1 + P2 实现（待发版）**。**P1 本机多档案**：新增 `dsai/core/profile.py`——默认档案沿用 `~/.dsai` 不迁移，命名档案在 `profiles/<slug>/`，登记表只存 slug/创建时间/DID 后 8 位（解锁前要能列出，所以只能是明文，那就更不能放密钥材料）；零共享 = 主密钥边界；删档案严格「先逐条 `rm` 销毁写墓碑，再覆写删目录」，反序会留孤儿密文；`--profile` 指向不存在的档案**报错而不自动新建**（防拼错名字静默建空库）。**设置**：`dsai/core/settings.py` 三档白名单（常规/安全/互联），安全与互联档需主密码，**默认出站策略只允许往严改**（`open→gated→never`；一键放宽等于给历史数据开后门），未知键直接拒。**P2 AI 会话**：`dsai/core/session.py`「会话即条目」——正文与附件先经命令层 `put` 落库再推理，回复同样落库，因此可 `rm` 销毁、可同步、有 `CREATE` 审计；`LocalLLM.generate()` 不可用时返回 `None`（不返回替身文本），会话层降级为规则模式并**明确告知无法生成**而非编答案；选只本地模型使 `never` 档可安全参与推理。**界面**：导航按资料/治理/系统三组重排，新增 AI 会话、档案、设置三视图；顶栏常驻档案徽章；`_lock` 改 RLock（档案切换与会话写入需持锁再调命令层）。`_handle_write` 新增 4 个受控 POST（profile/switch 需密码、settings 需密码、sessions、chat）。**如实记录缺口**：全仓无 ASR、无视觉模型，语音/图片/视频仅附件存储。新增 18 项核心不变式测试 + 9 项 UI 端点测试；全量 **818 passed + 1 skipped**，冒烟 83/83。**未 bump 版本、未发版** | 3.3 / 6 / 11 |
| V3.6 | 2026-12-08 | **Web UI v3 重新设计（仅规划，见 `docs/ui-v3-plan.md`）**：按六项需求（文件操作 / 系统设置 / 账号登录 / 外部数据互联 / 浏览器上网 / AI 聊天）重塑信息架构。三项边界决策已定：**网页 → 只读归档**、**账号 → 本机多档案**、**AI → 只本地模型**。由此确立**双域模型**（主权域 / 互联域，中间原样复用 M8 闸门），并得到本轮核心结论：**v3 不新增任何出站路径**，系统与外部接触面仍只有模型下载与网页归档入站两处。**AI 会话改为「会话即条目」**——正文与附件先加密入库再推理，因此可 `rm` 销毁、可同步、有审计；选只本地模型后 `never` 档可安全参与推理。**网页归档**引入首个用户可控出站连接，SSRF 防护列为硬要求：拒 loopback / 私有网段 / 169.254 元数据端点、DNS 解析后二次校验、重定向逐次重校验、5MB + 15s 上限、不执行 JS 不发 Cookie。新增三条不变式：I1 多档案零共享、I2 归档入站不触达本机、I3 会话不绕过删除语义。如实记录能力缺口：**全仓无 ASR、无视觉模型**，语音/图片/视频当前只能做附件存储，语音需引入本地 ASR 单独立项。分期 P1 设置+档案、P2 AI 文字会话、P3 网页归档、P4 互联 UI 化、P5 语音。**仅规划：未实现、未 bump 版本、未发版** | 3.3 / 6 / 11 |
| V3.5 | 2026-12-08 | **Web UI v2「本机驾驶舱」实现（待发版，建议 v1.1.0）**：把只读看板升级为分组导航 + 概览落地页，新增凭证 / 出站日志 / 审计 / 知识实体 / 同步 / 诊断视图，把 v1.0 已有但界面看不到的只读信号收拢到一屏。后端在 `ui_server.py` 加 9 个只读 API（`/api/overview` 等），全部经 `_dispatch` 复用命令层；**唯一例外**是诊断视图直接调只读内核 `Doctor.run()`（命令层在 warn/fail 会抛错、拿不到报告，而驾驶舱必须显示问题项），理由与边界写进 `docs/ui-v2-plan.md` §2.1。**v2.1 追加受控写操作**：用户要求完整文件操作（put/import/get/export/mkdir/mv/rm）并选「二次确认 + 审计」，推翻 D3/P18 只读决策但升级为受控写入——新增 `/api/write/*` POST 端点（上传/下载/mkdir/mv/rm），与读端点共用 token + Host 校验，`rm` 需后端 `confirm` 标志，PUT/PATCH/DELETE 仍 405；上传只收字节写服务端临时文件、`--name` 清洗防穿越；下载统一走 `export` 过闸门（不走 `get`，避免 never 泄露）。不变式保留：只绑 loopback、一次性 token、Host 校验、UI 不碰 vault 明文、资源内嵌无 CDN、`rm` 即时销毁不降级、闸门零绕过。新增写操作测试（鉴权/Host/confirm/往返/清洗/销毁审计），UI 测试 57/57、冒烟 83/83。**未改命令契约、无 schema 迁移、未 bump 版本、未发版** | 3.3 / 6 / 11 |
| V3.4 | 2026-12-08 | **M9 分发落地并发布（v1.0.0）**：新增 `dsai doctor`（登录前诊断、JSON、退出码 0/5/1）；`setup.py` 元数据从唯一版本源读取、补 `MANIFEST.in`，`python -m build` + `twine check` + 干净 venv 装 wheel 实测；新增 `packaging/winget/` 三清单与 `packaging/homebrew/dsai-os.rb`（发布后用服务端 digest 回填）；新增 `docs/distribution.md`、`docs/security-boundary-facts.md`、`README.en.md` 与纯静态 `docs/site/`；`SECURITY.md` 把规划性措辞改为当前事实。tag `v1.0.0`，Release 5 资产 + `SHA256SUMS`；`macos-latest` 排队超时、`macos-14` 配置不支持，固定 `macos-15` 后三平台构建通过。**明确边界**：未实际上传 PyPI、包管理器清单未经官方收录，哈希与审计没有被写成发布者身份或第三方背书 | 9.1 / 11 / 12 |
| V3.3 | 2026-12-07 | **M8 发布收尾（v0.9.0）**：版本号 bump 到 `0.9.0`（`__init__.py` / `setup.py` / README 三处 / `SECURITY.md`，6 行）；tag `v0.9.0` 触发三平台构建；模型离线包第四次沿用 v0.6.0；`SHA256SUMS` 只覆盖本版 3 个二进制。**发布验证阶段抓出并修掉一个漏洞**：闸门只查凭证的 `inherit.no_reshare`、没查条目的 `no-reshare` 标签，于是入站数据可被「自己给自己签一张允许再分发的 lease」转出去 → `judge()` 第 6 步插入数据侧标签判定（外部目标、凭证之前，无条件拒），补 6 个测试 + 1 条冒烟。另修：`--help` 退出码说明只到 5（补 6）、`egress cap list` 次数显示上限而非剩余 | 8.2 / 11 |
| V3.2 | 2026-12-07 | **M8 闸门与协议落地（v0.9.0）**：`EgressGate` 凭证层（验签→撤销→生效/过期→次数→aud/res/cap→再分发，七类拒绝码全部映射退出码 6）；设备凭证（同身份同步，**只能用户签发**，闸门不代劳）；`dsai sync push` 加整体闸门 + 放行审计；`dsai/core/ports.py` 三端口（内部/出站/入站）——出站端口没有 `read()`，入站端口隔离落 `/ingress/<did8>` 且强制 `shared`+`gated`；`dsai/trading/bundle.py` 脱敏副本 bundle（Ed25519→X25519 换算 + HKDF + AES-256-GCM + AAD 绑 bundle_id/ref8）；`trade export-bundle` / `inspect-bundle` / `import-bundle` + `egress cap issue|list|revoke` + `trade lease --save`；`docs/egress-gate-spec.md` 与 `docs/trade-protocol.md`（含字节级测试向量）。**修既有缺陷**：撤销表跨实例不可见（同进程刚 revoke 仍放行）、`E_NO_CAP` 等新码漏映射退出码（落到 1 而非 6） | 8.1 / 11 / 12 |
| V3.1 | 2026-12-07 | **M7 发布收尾（v0.8.0）**：版本号 bump 到 `0.8.0`（`__init__.py` / `setup.py` / README / SECURITY，5 处）；tag `v0.8.0` 触发三平台构建；模型离线包沿用 v0.6.0（权重未变）；`SHA256SUMS` 只覆盖本版 3 个二进制且值取自 Release asset `digest`；修正 §7.1 「5 表」笔误（实为 6 表） | 7.2 / 11 |
| V3.0 | 2026-12-07 | **M7 提炼层落地（v0.8.0）**：`entities` / `item_entities` / `item_refs` / `entity_corrections` / `entity_extracted` / `entity_exclusions` 六表；`dsai/ai/kg.py` 规则抽取（组织/金额/日期/人名强模式，确定性、可解释）+ 共现与显式引用关系（派生不物化）；`dsai/ai/qa.py` 三通道召回（实体/关键词/语义）+ RRF 融合 + 生成后回源审计（假 ref 剔除、无据句单列）；**无神经模型时只检索不生成**；`dsai/ai/review.py` 滚动窗口增量 + Markdown 导出；命令层新增 `ask` / `entity`（7 个子命令）/ `review`，`put` 与 `import` 后内联抽取；UI 增「问答」视图与 `/api/ask`。**顺带修掉 v0.7.0 缺陷**：前端 `api()` 未解包 `{ok,data}`，数据区曾全空 |7.1 / 11 / 12 |
| V2.9 | 2026-12-07 | **M6 发布收尾（v0.7.0）**：版本号 bump 到 `0.7.0`（`__init__.py` / `setup.py` / README / SECURITY，5 处）；tag `v0.7.0` 触发三平台构建；本版**不重复发布模型离线包**（模型权重未变，`dsai-models-zh-lite.zip` / `dsai-models-qwen05.zip` 沿用 v0.6.0 Release，避免为同字节资产再传 1.04 GB）；`SHA256SUMS` 只覆盖本版 3 个二进制，值取自 Release asset `digest` | 5.11 / 11 |
| V2.8 | 2026-12-07 | **v0.7.0 门面落地**：`dsai ui` 本地只读 Web UI——仅 `127.0.0.1`（传 `0.0.0.0` 直接抛错）、一次性 token 换 `HttpOnly` + `SameSite=Strict` cookie 并 302 去 token、Host 头必须 loopback（防 DNS rebinding）、只注册 `GET`/`HEAD`、空闲超时自动关进程、CSP `default-src 'self'`。视图：目录 / 详情 / 搜索 / 时间线 / 状态。**取数只走命令层**——为此新增三条只读命令 `inspect` / `preview` / `timeline`（shell 同样可用），UI 不直接读库。明文预览限文本类、默认 64KB、上限 256KB、>8MB 不预览，并在 `access_log` 留 `PREVIEW` 足迹 | 3.3 / 5.1 / 6.1 / 11 |
| V2.7 | 2026-12-07 | **M5 发布收尾**：版本号 bump 到 `0.6.0`（`__init__.py` / `setup.py` / README / SECURITY）；三平台二进制由 tag 触发 CI 构建；Release 附 `dsai-models-zh-lite.zip`（bge-small-zh）与 `dsai-models-qwen05.zip`（qwen2.5-0.5b）两个官方离线包 + `SHA256SUMS`；发布说明写明三处契约变更（`--offline model update` 退出 1→6、`rm` 写墓碑、`export` 恢复原名）与两处诚实边界（M3 无凭证层、模型 sha256 未逐文件固定） | 5.10 / 11 |
| V2.6 | 2026-12-07 | **M4/F6–F7 落地**。F6：`model export` / `model import`（zip 或目录，`MANIFEST.json` + `MANIFEST.sha256`，先校验后落盘、拒绝 `../` 穿越、`sha256sum -c` 可独立复核，全程不出站）；注册表支持 `sha256` 字段（声明即强制，尚未逐文件填写）。F7：`items` 补 `rev`/`updated_at`/`origin_device`，新增 `sync_tombstones` / `sync_conflicts`；新增 `dsai/core/sync_merge.py`（纯函数合并规则，push/pull 共用）；`rm` 销毁时写同步墓碑，删除随清单跨设备传播；**修掉 M2 遗留缺陷**——`_insert_item` 未写 `name`/`mime`/`path`，pull 后文件名与目录丢失。三处与规划不同的实现已据实记录（§3.5/§3.6 注记） | 3.5 / 3.6 / 5.1 / 5.9 / 10 / 11 |
| V2.5 | 2026-12-06 | **M3/F5 落地**：`items` 补 `egress_policy`（open/gated/never，按分类回填，`never` 不由迁移自动给）；新增 `dsai/core/egress.py`（策略判定 + `egress_log`，日志只存 `HMAC(master_key, ref)` 摘要、不含明文 ref）；三动作收编——`export` 单条/批量（批量跳过 never 并报出，全跳过才整体拒绝）、`sync push`（never 档不上传、不进清单、撤回历史密文）、`model update`（域名白名单在发请求前回调校验，拒绝不触发镜像回退）；退出码新增 **6 = 策略拒绝**。**诚实边界**：M3 无凭证层，`gated` 放行但日志 `enforced=0` / `E_OK_UNENFORCED`，不宣称「无凭证不放行」已成立 | 3.4 / 5.1 / 5.3 / 5.8 / 10 |
| V2.4 | 2026-12-06 | **M2/F2–F4 落地**：`items` 补 `name`/`mime`/`path` 三列（幂等迁移，旧条目回填 `/`）；新增 `vpath.py`（路径规范化，拒绝 `..` 穿越与超深）与 `dirs` 表（容纳空目录）；`import` 递归 + 内容指纹去重 + dry-run 报告，1000 文件 24.5s、二次新增 0；`ls` 改目录视图（裸词仍按 schema 兼容）、新增 `mkdir`/`mv`/`paths`；`export --tree`/`--flat`、`get --out` 恢复原名。实测修正 `mv` 语义：目标不存在时是「改名 + 移动」，不是「搬进同名子目录」 | 3.1 / 3.2 / 5.1 / 5.7 |
| V2.3 | 2026-12-06 | D1–D5 按推荐值拍板（P16–P20），§10 清空；**M1/F1 非交互入口落地**：`cli_contract.py` 退出码契约 + `_dispatch` 单一解析器 + `--json`/`--password-stdin`/`--no-prompt`/`--offline`；12 条只读命令产出结构化数据；`--offline` 真实挡住 `model update`；全量 496 通过、冒烟 48/48 | 5.1 / 5.2 / 5.3 / 10 / 11 |
| V2.2 | 2026-12-06 | v0.5.2 落地并**推翻 V2.1 的三处误判**：实测证明 `ResilientSync` 早有版本向量且会拦 `stale`，「静默数据毁灭」不成立。改为修四处真漏洞——默认不删远端、并集写清单、push 前 merge 版本向量、报出条数与设备；消亡期销毁改 `prune_refs` 精确删；D6–D8 拍板；全量 467 通过 | 3.5 / 4 / 10 / 11 |
| V2.1 | 2026-12-06 | 拍板「同一身份双设备」——发现 `sync.push()` 是镜像式删除（`to_delete = remote_refs - local_refs`），同身份双写会静默删远端密文，新增 §3.5 同步语义重构与 v0.5.2 止血层；拍板模型走独立离线包，新增 §3.6；`model update` 收编 `EgressGate`，F5 扩为三个动作；新增 P10–P12 | 3.4 / 3.5 / 3.6 / 4 / 5 / 11 |
| V2.0 | 2026-12-06 | 重构为四大议题并列（目录 / 文件操作 / 图形化 / 数据交互）；新增「元数据补全」发现——`items` 表无 `name`/`mime`/`path`，入库即丢失文件名与类型；新增 UDI 三端口与 EgressGate 统一出站闸门规范；`export` 与 `sync push` 收编为出站动作；v0.9.0 从「写协议」改为「闸门 + 双身份闭环 + 协议」 | 全文 |
| V1.0 | 2026-12-06 | 首版：确立 v0.6.0→v1.0 交付序列，拍板虚拟目录与本地 Web UI 两项架构决策 | 全文 |

---

## 1. 目标与判据

> 使用者把数据放进系统，系统替他整理、提炼价值，既能用于交易，也是他私人的知识库。

拆成五环闭环，缺一环整体不成立：

| 环节 | 含义 | 当前（v1.1.0 实测） | 主要缺口 |
|---|---|---|---|
| 收集 | 把已有数据搬进来 | **强** | 批量 `import` + 虚拟目录 + 界面上传 + 语音采集；**批量 import 仍跳过音频**（跨路径不一致） |
| 整理 | 分类 / 结构 / 去重 | **强** | 分类、实体、关系、三档去重齐全；`dedup` 零界面 |
| 提炼 | 摘要 / 洞察 / 问答 | **强（CLI）/ 弱（界面）** | `analyze` / `insights` / `review` 都能跑且可解释，但**都没有视图**；只有 `ask` 上了界面 |
| 变现 | 估值 / 合规 / 脱敏 / 交付 | **语义完整，多方缺失** | 定价/合规/脱敏/凭证/撮合/清算/联邦全部实现，但全在单进程内；无界面；命令不进契约 |
| 沉淀 | 可检索可回看的私有知识库 | **强** | 17 个视图，覆盖资料 / 治理 / 系统三组 |

**本规划只做一件事**：把上面五环里「收集 / 整理 / 沉淀 / 变现通路」四处的断点接上。六阶段生命周期不再新增，本文件是交付里程碑，与数据生命周期正交。

---

## 2. 四条不可越的边界

| 边界 | 含义 | 违反后果 |
|---|---|---|
| **不破坏威胁模型** | 明文不得以普通文件形式暴露给同机其他进程 | 「数据不被平台、不被其他软件访问」失效 |
| **不形成孤岛** | 任何新结构必须可完整导出为标准格式 | 违背「随时导出、迁移」原则 |
| **AI 只提案，用户才放行** | AI 不得签发凭证、不得自动出站 | 等于系统替用户卖数据 |
| **单文件分发不破** | 不引入内核驱动、外部运行时、重量级打包链 | 14 MB 单二进制分发崩溃 |

---

## 3. 六大议题

### 3.1 目录问题

**现象与根因**

| 现象 | 根因（代码事实） |
|---|---|
| `ls` 只能按类型列平表，`ls note` 之后没有路径概念 | `_cmd_list` 只支持 `schema` 过滤（`cli.py:428`） |
| 存入后认不出是哪个文件 | `items` 表**没有 `name` 列**，`put` 只存 schema/size/summary/tags |
| 无法预览图片、不知道用什么打开 | `items` 表**没有 `mime` 列** |
| 导出得到 `export_f3a9c81d.bin`，扩展名丢失 | `_cmd_export` 默认名取 `ref[:8]` + `.bin`（`cli.py:1323`） |
| 无 `mkdir` / `mv` / `paths` / `pwd` | 未实现 |

**结论**：这不是「缺目录功能」，是**入库时就没记住它是什么**。必须先补元数据，再谈目录。

**方案**：`items` 增加三列

| 列 | 类型 | 作用 | 缺失后果 |
|---|---|---|---|
| `name` | TEXT | 原文件名（含扩展名） | 列表认不出、导出还原不了 |
| `mime` | TEXT | 内容类型 | 无法预览、无法选对打开方式 |
| `path` | TEXT DEFAULT `/` | 虚拟目录路径 | 无法组织、无法树形浏览 |

**虚拟目录语义**

- 路径是**元数据投影**，`ref` 与内容寻址存储不变
- 支持 `ls <path>` / `mkdir` / `mv` / `paths`；层级不设上限，建议 ≤ 5 层
- **去重权威是内容指纹，不是路径**：同内容出现在不同路径仍判重复，后到者跳过并提示「已存在于 `<path>`」
- v0.6 阶段 `path` 为**单值**（一份数据一个主路径）；「同一条目出现在多个目录」作为别名机制后置，避免与去重语义纠缠
- `export --tree <dir>` 按 `path` 还原真实目录；`--flat` 保持旧行为

**三套组织方式正交，不许混用**

| 维度 | 回答什么 | 谁设定 |
|---|---|---|
| `schema` | 这是什么类型的数据 | 系统推断（可改） |
| `path` | 用户把它放在哪 | 用户（导入时保留源路径） |
| `tags` | 它和什么相关 | AI 建议 + 用户增删 |

### 3.2 文件操作问题

**现状与目标**

| 操作 | 现状 | 目标（v0.6.0） |
|---|---|---|
| 存入单个 | `put <file>`，丢文件名/路径/MIME | 保留 `name`/`mime`/`path` |
| 批量存入 | **无** | `import <路径>` 递归、幂等、出报告 |
| 列出 | `ls [schema]` 平表 | `ls [path]` 目录语义 + `--json` |
| 读取 | `get <ref>`，文本截断 2000 字符、二进制只打印字节数 | `get <ref> [--out <path>]` 落盘并恢复原名 |
| 导出 | 单条、随机名、**直接写盘绕过一切审查** | 收编：过策略检查 + 审计；支持按目录/标签批量 |
| 删除 | 单条 `rm`，走 Shredder 留 tombstone | 保留；批量删除需二次确认，不进 v0.6 |
| 改名/移动 | 无 | `mv <ref\|path> <newpath>` |
| 复制 | 无 | 后置（与去重语义冲突，需单独设计） |

**批量导入流水线**

```
PII 检测 → 内容指纹(HMAC-SHA256) → 精确重复则跳过 → 分类 + 摘要 → 写库(带 name/mime/path)
```

**推断规则**

| 扩展名 | schema | 处理 |
|---|---|---|
| `.md` `.txt` | `note` | 全文入库 |
| `.csv` `.tsv` | `table` | 入库 + 行数统计 |
| `.json` | `json` | 入库 |
| `.pdf` | `doc` | 抽文本，失败计入「跳过（无法解析）」 |
| 其他 | — | 计入「跳过（不支持）」，**不静默丢弃** |

**幂等性**：同一目录重复导入，新增数为 0。

**报告格式**：

```
新增 812 / 重复跳过 176 / 不支持跳过 12 / 解析失败 0
PII 命中：身份证 3、手机号 47、银行卡 2（已标记，未脱敏）
耗时 18.4s，平均 43 文件/秒
```

**默认策略**：不带 `--yes` 先出 dry-run 报告并二次确认。

**导出命名变更（行为变更，需在 README 说明）**：有 `name` 时恢复原名与扩展名；旧数据无 `name` 时退回 `export_<ref8>.bin`，不破坏既有脚本。

### 3.3 图形化

**结论**：做**本地 Web UI**，不做桌面 App；**只读优先**，且必须排在批量导入之后。

| 项 | 规格 |
|---|---|
| 入口 | `dsai ui [--port 0] [--token auto]`，输出一次性 URL 并尝试打开浏览器 |
| 绑定 | 仅 `127.0.0.1`；**不提供绑定 `0.0.0.0` 或远程访问的开关** |
| 认证 | 每次启动一次性 token 随 URL 下发，进程退出即失效 |
| 生命周期 | 空闲 30 分钟自动退出 |
| 技术栈 | 原生 JS 单页 + 内嵌静态资源，不引入 node 构建链；后端复用命令层，不新开业务逻辑 |

**v1 只读视图**

| 视图 | 内容 |
|---|---|
| 目录树 | 左侧虚拟目录，右侧条目列表（名称 / 类型 / 分类 / PII / 大小 / 时间） |
| 详情 | 全文或二进制提示、摘要、标签、审计足迹、来源路径 |
| 搜索 | 关键词 + 标签过滤；有模型时可选语义搜索 |
| 时间线 | 按入库时间分组的流式视图 |
| 状态 | 规模、访问统计、模型阶梯、同步状态、自检结果 |

**不做**：v1 无任何写操作（不 put / 不 import / 不 rm）。写操作随 v2 评估，且必须沿用逐次授权语义。

**风险明示**：浏览器内渲染即为明文，仅限本机可信环境；文档需明写「勿在共享屏幕、录屏时打开」。

**v0.7.0 落地实况（V2.8 据实标注）**

| 规格 | 落地 | 偏差 |
|---|---|---|
| 入口 `dsai ui [--port 0] [--token auto]` | ✅ 另有 `--idle`（分钟）与 `--no-browser` | — |
| 仅 `127.0.0.1` | ✅ `UiServer.__init__` 直接校验 host，传 `0.0.0.0` 抛 `ValueError` | 比「不提供开关」更硬：连内部构造也不允许 |
| 一次性 token 随 URL 下发 | ✅ 生成 `token_urlsafe(24)`；`--token` 自定义强制 ≥ 16 字符 | 增加「token 换 cookie + 302 去 token」：URL 里的 token 会进历史记录/截图，落地时补了这一步 |
| 空闲 30 分钟退出 | ✅ 默认 1800s，`--idle` 可调 | — |
| 原生 JS + 内嵌资源、复用命令层 | ✅ `ui_web.py`（HTML/CSS/JS 常量）+ `ui_server.py`；取数全部走 `_dispatch` | 为「不直接读 vault」新增三条只读命令 `inspect` / `preview` / `timeline`，先有命令再给 UI |
| 视图：目录 / 详情 / 搜索 / 时间线 / 状态 | ✅ 五个都在 | 搜索暂不做「标签过滤 + 语义开关」：`search` 命令暂只接关键词与 `--limit`，语义搜索由后端 embedding 是否就绪自动决定 |
| 状态里的「自检结果」 | ⚠️ 未做 | `heal check` 会扫全库、耗时不可控，放进状态页会让首屏变慢；留到 v0.7.x 做「手动触发」按钮 |
| 无写操作 | ✅ 只注册 `GET`/`HEAD`，其余 405 `E_READ_ONLY` | — |

新增的两道防线（原规格没写、落地时补的）：`Host` 头必须是 loopback（防 DNS rebinding），
以及 CSP `default-src 'self'`（外部 CDN 一律加载不了，页面不可能被第三方脚本注入）。

### 3.4 数据交互

**问题**：数据不能封闭（封闭则无变现），但也不能裸露（裸露则主权归零）。二者之间的唯一解是一个**有闸门、有开关**的对外通路。

**闸门三层，职责不可合并**

| 层 | 承担者 | 做什么 | 绝不做什么 |
|---|---|---|---|
| 提案层 | AI 代理 | 价值判断、风险预估、拟交互条款（次数 / 时限 / 粒度 / 是否可再分发） | **不得签发凭证、不得自动放行** |
| 开关层 | 用户 | 批准 / 改条款 / 拒绝 | 不得被批量默认勾选绕过 |
| 放行层 | `EgressGate` | 校验策略与凭证、签发/吊销、放行、留痕 | 不做价值判断（那是 AI 的事） |

**三条硬规矩**

1. AI 只出提案，最后一步等用户点头。
2. 无凭证不放行——凭据只能是用户签发的 `Capability`。
3. 每次出站可撤销、可追溯——租约有时限、凭证能吊销、日志留痕。

**UDI 升级为三端口**

| 端口 | 谁在用 | 约束 |
|---|---|---|
| 内部端口 | 本机 AI、Web UI | 过 ACL，不过闸门（明文不出机） |
| 出站端口 | 导出、交易、外部查询 | **必须过 `EgressGate`**，无凭证拒绝 |
| 入站端口 | 外部 bundle、他人数据 | 合规复核 + 来源标记 + 隔离落库 |

不分端口，UDI 只是一组内部函数，「统一接口」是空话。

**出站策略三档（存在 `items` 上，闸门先看策略再谈估值）**

| 策略 | 适用 | 行为 |
|---|---|---|
| `open` | 公开笔记、非敏感资料 | 可直接出，仅留痕 |
| `gated` | **默认**，绝大多数个人数据 | 逐次授权 + 凭证 |
| `never` | 主密钥、DID 私钥、原始 PII 明文、未脱敏健康数据 | 任何凭证都拒绝 |

**策略由谁设定**：按分类给默认值 → AI 可就个案建议调整 → 用户可改；**`never` 只能由用户解除，AI 无权提升**。

**出站对象三分法（规则不同，不可混用）**

| 对象 | 场景 | 闸门要求 |
|---|---|---|
| 人 | 导出文件、打印 | 留痕 + 敏感项提示，不拦 |
| 外部系统 | 对手方程序、市场 bundle、接口调用 | 凭证 + 协议 + 反再分发 + 结算 |
| 外部 AI | 外部模型查询、联邦训练 | 不出明文，只出梯度或结果，带隐私预算 |

**EgressGate 接口（规范级）**

```
请求：{ref, target_id, target_type, purpose, granularity, policy}
返回：{allowed, cap_id, decision, reason_code}
拒绝码：E_POLICY_NEVER / E_NO_CAP / E_CAP_EXPIRED / E_CAP_REVOKED
        E_USES_EXCEEDED / E_RISK_BLOCKED / E_RESHARE_FORBIDDEN
审计：egress_log(id, ref, target_id, target_type, purpose, policy,
                cap_id, decision, ts, bytes, result)
```

**必须收编的现有绕行**：`_cmd_export` 直接 `open(path, "wb")` 写盘（`cli.py:1316`），完全绕过审查；`sync push` 密文出站也未过闸门。二者必须纳入，否则「无凭证不放行」第一条即失效。

> **M3 落地实况（V2.5）→ M8 已补全（V3.2）**：M3 只落了策略与审计，`gated` 档当时放行并记 `enforced=0`。**v0.9.0 起凭证层已生效**：外部目标（`storage` / `trade`）无有效 `Capability` 即 `E_NO_CAP`，人向导出按对象三分法留痕不拦，`model update` 只做域名白名单硬校验（下载是入站）。规范见 `docs/egress-gate-spec.md`，实现说明见 §8.1。历史日志里的 `enforced=0` 记录保留原样——它们正是「当时确实没拦」的证据。

**「没有对手」怎么破——不需要等别人**

| 步骤 | 做法 | 证明了什么 |
|---|---|---|
| 1 | **双身份闭环**：本机两个 DID，A 出站 → B 入站，走完整「提案→授权→凭证→交付→结算」 | 协议自洽，不需第三方 |
| 2 | **双设备闭环**：两台机器、两个身份、真实跨网络传输 | 「可交易」的最硬证据 |
| 3 | 找真实对手方 | 业务问题，不是代码问题 |

v0.9.0 的验收标准由此具体化：**不是「写了份协议文档」，而是「用两个身份跑通，且第二个身份不是我写的代码」。**

**此处必须与同步划清界限（V2.1 补充）**

| 问题域 | 身份关系 | 要解决什么 | 归属 |
|---|---|---|---|
| **同步** | 同一身份（同一 keyfile / 同一 DID）在多台设备 | 数据在设备间保持一致、不丢、不互相覆盖 | v0.5.2 止血 → v0.6.0 合并（§3.5） |
| **交易** | 两个不同身份（各自独立 register） | 一个 DID 把数据有偿交付给另一个 DID | v0.9.0 双身份 / 双设备闭环 |

上表第 2 行的「两个身份」是**交易**口径，**不是**同步口径。把两者混为一谈，会得出「同身份双设备不该支持」的错误结论——这是两条完全独立的链路，各自成立。

### 3.5 同步语义：从镜像到多写者合并（P10）

**`NetworkSync` 是镜像写，`ResilientSync` 是镜像写 + 版本向量把关。**

`dsai/core/sync.py` 的 `push()` 原本用集合差删除远端：

```python
to_delete = sorted(remote_refs - local_refs)   # 远端有、本地没有 → 删掉
for ref in to_delete:
    self.remote.delete(self._data_key(ref))
```

`manifest.enc` 整体覆盖写，`grep conflict` 在 `sync.py` 里零命中——但**冲突检测不在这个文件**，而在 `sync_recovery.py` 的 `ResilientSync`（CLI 实际调用的正是它）。它以 `device_id → counter` 维护版本向量，判 `stale` / `conflict` 时返回 `blocked`、不覆盖。

所以 V2.1 初稿断言「无冲突检测、静默数据毁灭」是**误判**，实测已推翻（见下方第一层）。真正存在灾难路径的是绕开 `ResilientSync` 直接用 `NetworkSync` 的情形：

| 步骤（裸 `NetworkSync`，CLI 不走这条路） | 机器 A | 机器 B | 远端 |
|---|---|---|---|
| 初始 | 10 条 | 2 条（未 pull） | 10 条 |
| B push | 10 条 | 2 条 | 只剩 2 条，A 的 8 条密文被 delete |
| A pull | 无从恢复 | — | 8 条密文已不存在 |

v0.5.2 起 `NetworkSync.push()` 默认也不再删除，这条路一并封掉；而在 `ResilientSync` 里，B 在第一步就被 `stale` 拦下。**真正残留的是第一层列出的四处。**

**P10 拍板结果：支持同一身份双设备。** 因此要把镜像语义改造成多写者合并，分两层做，不许合并成一步。

#### 第一层：v0.5.2 止血（**已实现**，据实测修订）

**先纠正 V2.1 初稿**：初稿写「无版本向量、无冲突检测、静默数据毁灭」，实测不符。`ResilientSync` 早有版本向量（`device_id → counter`），`stale` / `conflict` 时返回 `blocked` 且不覆盖。探针复现：

```
A 5 条（vv={X:1}）  B 5 条（vv={X:1}）  vv 同值 -> 'ok'
B push -> blocked=False  uploaded=2 deleted=0
A push -> blocked=True   reason=stale        <- 拦住了
```

即在当前实现下，「静默删掉对端唯一备份」**构造不出来**——要 vv 相等还得条目集合不同，而 `pull` 同时下载条目与合并 vv，这两件事不会脱节。真正漏的是下面四处：

| 漏洞 | 代码事实 | 修法（已落地） |
|---|---|---|
| **删除无前提** | `to_delete = remote_refs - local_refs` 直接删密文；「本地已 pull 过」只是隐含假设 | 默认**永不删除**，只报 `pending_prune`。两条显式窄路：`prune_refs={ref}` 精确删（消亡期销毁用）、`allow_prune=True` / `--prune` 镜像覆盖 |
| **清单只写本地** | 本地删掉的条目，远端密文还在但清单里没了；`pull` 按清单遍历 → 备份实际已失效 | 清单改写为「本地 ∪ 远端独有」并集，`pull` 仍能把删掉的条目恢复回来 |
| **计数器会被抹** | `_push_impl` 用本地 `self._vv` 写清单，会把对端 counter 抹成旧值，对端据此误判 `ok` | push 前 `_vv_merge(local, remote)` 逐设备取 max，再推进本机计数 |
| **拦了没出路** | 只打印「先 pull」，不说有多少条、也不说哪台设备写的 | `status` 与 blocked 结果报 `ahead` / `behind` 条数、`device_id` / `remote_device_id` / `same_device` |

**实际交付**

| 项 | 内容 |
|---|---|
| `dsai/core/sync_recovery.py` | `push_resilient(allow_prune=False, prune_refs=None)`；`_push_impl` 并集写清单；`RULE_SYNC_PRUNE` 审计；`status()` 增设备可辨性字段；`_refs` / `_ahead_refs` / `_behind_refs` 辅助 |
| `dsai/core/sync.py` | 头部不变式据实改写；`NetworkSync.push(allow_prune=False, prune_refs=None)` 同样默认不删、并集写清单，两条类语义对齐 |
| `dsai/extinction/destroy.py` | 网络侧销毁改为 `push(prune_refs={ref})`——只销毁被遗忘的那一条，不再连带清掉其他设备的远端条目 |
| `dsai/cli.py` | `sync push [--prune]`；成功时提示保留条数与 `--prune`；blocked 时报条数；`sync status` 显示写入设备与远端独有数 |
| `tests/test_sync_multidevice.py` | 9 项：默认保留、显式清理、审计留痕、counter 不倒退、stale 报数、pull 后收敛、设备可辨、清单带 `device_id`、pull 恢复已删条目 |
| `tests/test_sync.py` | 原 `test_push_removes_deleted` 拆为三例：默认保留 / `prune_refs` 精确删 / `allow_prune` 镜像覆盖 |

**验收结果**：全量 `467 passed`（基线 456 + 11）；`smoke_cli.py` 40/40。

**未做（留给 v0.6.0 F7）**：`rev` / `updated_at` / 墓碑 / 冲突副本 / `sync conflicts`。v0.5.2 只保证「不删、不抹、说清楚」，不保证「双写自动合并」——同身份双设备今天的行为是**要么同步、要么明确拒绝**。

> **never 档与同步的交互（V2.5 补充）**：`never` 档不进清单、不上传，于是它在集合差里会表现得像「远端独有」。M3 把它从 `pending_prune` 与 `--prune` 的判定中**单独摘出**处理（撤回 + 报 `egress_retracted`），否则它要么被当成「本地已删」而误删别人的备份、要么被并回清单又悄悄出站一次。这是「策略」与「删除推断」必须分开的又一例证。M4 保持这条分界：墓碑不覆盖 never 档，`never` 条目的墓碑也不出站（墓碑等于承认「这条存在过」）。

#### 第二层：v0.6.0 合并（F7，正确性）— **已落地（V2.6）**

| 数据模型 | 变更 |
|---|---|
| `items` 增列 | `rev INTEGER DEFAULT 0`、`updated_at TEXT`、`origin_device TEXT`（迁移回填 `rev=1`、`updated_at=created`、设备留空） |
| 新表 `sync_tombstones` | `(ref, deleted_at, rev, origin_device, reason)` — 与消亡期的 `tombstone`（审计留痕）分开，避免两套语义混用 |
| 新表 `sync_conflicts` | `(id, ref, winner_device, loser_device, loser_meta, detected_at)` |
| 实现 | `dsai/core/sync_merge.py`：纯函数 `plan()`，**push 与 pull 共用同一份规则**（这是收敛的前提：若两个方向各用各的优先级，交替同步会来回覆盖，而每次覆盖都像成功） |

**push 改为合并，不再删除**：

```
合并规则（per ref，两个方向相同）：
1. 有墓碑且条目 rev > 墓碑 rev → 条目复生（删完又改，以编辑为准）
2. 有墓碑，其余情形           → 移除（墓碑 rev ≥ 条目 rev）
3. 两侧都有                   → rev 大者胜 → updated_at 新者胜 → origin_device 字典序小者胜
4. 只在本地有                 → 保留并上传
5. 只在远端有                 → 保留，等 pull 取内容（不推断成删除）
```

**内容不会冲突，元数据才会**：`ref` 是内容指纹，同一 ref 必然同一密文，故密文永不互斥。冲突只发生在 `path` / `tags` / `summary` / `egress_policy` 这类元数据上，落败版本存进 `sync_conflicts` 并在 `sync conflicts` 列出，**不静默丢弃**。

> **与规划不同的一处（据实记录）**：规划写「落败一方另存为 `ref.conflict.<device8>` 条目」，实际放在**独立的冲突表**里，没有往 `items` 塞伪条目。原因：`ref` 是密文哈希，`ref.conflict.xxx` 这种条目会让 `pull` 去找一份并不存在的密文，也破坏「ref 即内容」的不变式。冲突 ID 仍然是 `ref + 设备` 的组合，语义没变，只是不冒充条目。

**删除传播**：墓碑 rev ≥ 条目 rev 时移除条目；远端密文随墓碑同步删除。

> **与规划不同的两处（据实记录）**：
> 1. **`rm` 仍是不可逆销毁**，没有改成「写墓碑并保留密文」。`rm = 密码学销毁` 是 v0.5 起就成立并有测试守护的不变式（`test_lifecycle_integration`：成长期 `rm` 与消亡期 `Shredder` 同一语义），把它降级成软删除是隐私上的倒退。F7 的做法是**让销毁同时写墓碑**：销毁仍是即时的，而「跨设备删除」由墓碑证明。
> 2. **没有 7 天延迟物理删除窗口**。「延迟删除」原本是为了给离线设备留撤回余地，但离线设备的保护其实来自**墓碑传播**（它 pull 到墓碑就删，push 也会被墓碑挡住），不是来自那份没人会去撤回的密文。销毁后再留 7 天，与用户按下的「销毁」直接冲突。

**CLI 增补**：`sync status` 显示 `device_id` / 领先 / 落后 / 墓碑数 / 冲突数；`sync conflicts [--keep ID|--drop ID]`；`sync gc` 清理已被墓碑覆盖的本体密文文件。

**验收**：两台机器同一身份，A 写 10 条、B 离线写 5 条 → 双方 push/pull 后各 15 条，`rev` 与 `updated_at` 自洽；A 删除 1 条 → B pull 后同步消失且本地转墓碑；交替 pull→push 五轮，两端条目与墓碑**逐字段一致**。（`push` 单独连推五轮会被版本向量判 `stale` 挡住——这是「先追平再发布」的设计，不是缺陷。）

### 3.6 模型与离线可用性（P11 · P12）

**先纠正事实**：系统并非没有模型层。`dsai/ai/` 有 9 个模块、约 2500 行（纯 NumPy 解码器 + Qwen tokenizer + BGE/MiniLM 支持），**推理引擎已内置且零原生运行时**；缺的是**权重文件**，靠 `model update` 按需下载。

| 档位 | 体积 | 用途 |
|---|---|---|
| `bge-small-zh` | 96 MB | 中文语义向量，检索 / 去重 / 分类的默认档 |
| `qwen2.5-0.5b` | 988 MB | 生成式洞察，纯 NumPy 可跑 |
| `qwen2.5-1.5b` / `7b` | 1.1 GB / 4.7 GB | 进阶档，需 llama.cpp 运行时 |

当前 `dsai.exe` 仅 **14 MB**。

**P11 拍板：走独立离线包，不把权重打进可执行文件。** 理由：onefile 每次启动都要解包全部内容，96 MB 权重会把冷启动显著拖慢；且 git 单文件 100 MB 硬限，权重只能由 CI 注入、不能进版本库。

**离线包规格（已落地，V2.6）**

| 项 | 内容 |
|---|---|
| Release 资产 | `dsai-models-zh-lite.zip`（bge-small-zh，约 96 MB）、`dsai-models-qwen05.zip`（988 MB），由 `model export` 生成 |
| 内容 | 与 `MODEL_REGISTRY` 的 `files` 一一对应的目录树 + `MANIFEST.json`（机器读：逐文件 sha256 + 大小）+ `MANIFEST.sha256`（`sha256sum -c` 可独立复核） |
| 完整性 | 导入**先校验后落盘**：每个文件读进临时文件核对 sha256，全部通过才落到正式路径；失败只留 `.import` 临时文件，不产生半新半旧的模型目录。包内路径拒绝 `../` 与绝对路径 |
| 注册表 sha256 | `MODEL_REGISTRY` 的 file 项已支持 `sha256` 字段，**声明即强制**（`status` / 在线下载都核对）。当前**尚未逐文件填写**——需要一次可信下载后固定，不能凭空写 |
| 导入命令 | `model import <zip\|dir> [--force]`：校验 → 安装 → 就绪报告；**不出站，不过闸门**，也不写 `egress_log` |
| 导出命令 | `model export <名称...> --out <zip\|dir> [--force]`：未就绪直接拒绝（缺文件的包拷过去还是缺的） |
| 分发 | U 盘 / 内网共享 / Release 附件三选一；README 给出断网安装三步 |
| exe 体积 | **不变**（14 MB），仅新增子命令 |

> **诚实边界**：`MANIFEST.sha256` 证明的是**传输完整性**（拷来的字节 = 导出时的字节），不等于**来源可信性**（这些字节来自上游官方）。后者要等注册表把上游哈希固定下来；在此之前，包的可信度取决于「你从谁手里拷的」。README 与包内清单都没有暗示这一层已经闭合。

**P12 拍板：`model update` 收编 `EgressGate`。** 这是当前代码库**唯一真实存在的出站动作**（`model_store.py` 的 `urllib.request` 直连），而 `grep egress` 全库零命中——闸门叙事下「唯一放行口」目前恰好把唯一出站口留在门外，M1 建闸门等于没有起点。

| 项 | 规则 |
|---|---|
| 动作分类 | `model update` 归 `gated`：需策略放行 + 域名白名单 |
| 白名单 | `modelscope.cn`、`hf-mirror.com`、`huggingface.co`（与 `MIRROR_ORDER` 一致） |
| 全局开关 | `--offline` / `DSAI_OFFLINE=1`：任何出站动作直接失败，含 `model update` |
| 审计 | 下载落 `egress_log`：域名、字节数、结果 |
| 与用户数据的关系 | 上行的只有模型请求，**无任何用户数据**；但通道本身必须先纳管，否则「可关死」是空话 |

**验收**：`--offline` 下 `model update` 立刻失败并提示用离线包；离线包导入后 `model status` 全绿；`egress_log` 有下载记录且不含任何 `ref`。

---

## 4. 版本序列

| 版本 | 主题 | 核心交付 |
|---|---|---|
| **v0.5.2** | 止血 ✅ **已发布** | 同步拒绝跨设备覆盖：默认不删远端、并集写清单、版本向量不倒退、状态报设备与条数；消亡期改精确销毁 |
| **v0.6.0** | 地基 ✅ **已发布** | **M1 ✅** 非交互入口（F1）／**M2 ✅** 元数据三列 + 批量导入 + 虚拟目录（F2–F4）／**M3 ✅** 出站策略字段与最小收编（F5）／**M4 ✅** 同步合并语义 + 模型离线包（F6–F7）／**M5 ✅** 收尾（bump 三平台二进制、官方离线包、发布说明） |
| **v0.7.0** | 门面 ✅ **已发布** | **M6 ✅** 本地 Web UI v1（只读：目录树 / 搜索 / 时间线 / 详情 / 状态）+ 三条只读命令（`inspect` / `preview` / `timeline`）+ 收尾（bump 三平台二进制、发布说明） |
| **v0.8.0** | 提炼 ✅ **已发布** | **M7 ✅** 实体抽取与关系图谱（F8–F9）+ 知识库问答（F10，禁止编造）+ 周期回顾（F11）+ 问答视图 |
| **v0.9.0** | 闸门与协议 ✅ **已发布** | **M8 ✅** `EgressGate` 凭证层 + 三端口拆分 + bundle 规范与参考实现 + 双身份闭环 |
| **v1.0** | 分发 ✅ **已交付** | **M9 ✅** `dsai doctor` + PyPI 打包链路实测 + winget/Homebrew 清单 + 文档站 + 英文 README + 安全边界事实表 |
| **v1.1.0** | 图形化 ✅ **已发布** | Web UI v2（驾驶舱 / 受控写入 / 资源管理器）+ v3 P1–P5a（多档案 / 设置 / AI 会话 / 网页归档 / 互联 UI / 语音）+ 设置项语义修正（下限而非默认档）+ 模型联网数据规则审计 |
| **v2.0.0** | 交易期 ✅ **已发布**（2026-12-19，tag `v2.0.0`） | T1 语义矫正（去货币、去副本交易、sensitive 从严档）+ T2 契约收口（全子命令 `--json`、退出码 0/2/3/6）+ T3 交易界面（只撤销不签发）+ T4 双主体真实链路（在线交付 `dsai-delivery/1`、签名信封 `dsai-trade-envelope/1`、跨端核销、离线 bundle 只装受限视图）+ T5 自托管授权撮合目录（`dsai-directory/1`）+ T6 跨设备联邦（`dsai-federation/1`、披露阈值 `min_group ≥ 20`）；原 v1.2.0/v1.3.0/v2.0/v2.x 四版细分不再单独发版 |

**版本口径**：v0.5.x = 六阶段工程完成；v1.0 = 可被外部验证的产品形态。README 路线图同步修正。

**v0.5.2 为何插队**：它不是功能，是**删除语义的收紧与备份完整性的修补**。凡「可能替用户抹掉唯一备份」的隐含假设，都不该等功能迭代再处理。v0.5.2 只做不删、不抹、说清楚；真正的多写者合并留 v0.6.0，两层不可互相替代。

---

## 5. v0.6.0 详细边界

### 5.1 目标功能

| 编号 | 功能 | 验收标准 |
|---|---|---|
| F1 | 非交互入口 ✅ **已完成** | shell 直跑 ≥ 12 条命令；`--json` 可被脚本解析；退出码符合 §5.3 |
| F2 | 元数据补全 ✅ **已完成** | 新入库条目 `name`/`mime`/`path` 均非空；旧条目迁移后可按 ref 正常读取 |
| F3 | 虚拟目录 ✅ **已完成** | `ls`/`mkdir`/`mv`/`paths` 可用；`export --tree` 往返一致 |
| F4 | 批量导入 ✅ **已完成** | 1000 文件导入成功；二次导入新增 0；报告数字自洽 |
| F5 | 出站最小收编（三动作） ✅ **已完成** | `export` / `sync push` / `model update` 均过策略判定并写 `egress_log`；`never` 档与 `--offline` 被拒绝且原因明确 |
| F6 | 模型引导与离线包 ✅ **已完成** | 未就绪时给出名称/大小/降级说明，不阻塞；`model import <zip\|dir>` 校验 sha256 后可用，全程不断网 |
| F7 | 同步合并语义 ✅ **已完成** | `rev` + `updated_at` + 墓碑；同身份双设备交替写不丢条目、不删对端密文；`sync conflicts` 可查冲突副本 |

### 5.2 F1 非交互入口

```
dsai                      # 无参数 → 进 REPL（保持现状）
dsai <command> [args...]  # 一次性执行后退出
dsai --version / --help
```

| 参数 | 语义 |
|---|---|
| `--json` | 输出 `{"ok":bool,"data":...,"error":{"code","message"}}` |
| `--password-stdin` | 从 stdin 读主密码（自动化首选） |
| `DSAI_PASSWORD` | 环境变量（文档标注：易被同机进程读取，仅限本机自动化） |
| `--no-prompt` | 禁止交互提示，缺失信息直接失败 |
| `--yes` | 跳过二次确认（批量写操作用） |
| `--offline` | 禁止出站动作；当前实际挡住 `model update` |
| `--` | 其后参数原样交给命令（关键词里含 `--json` 时用） |

**实现约束**：REPL 与一次性执行**共用同一份命令解析器**；`trade`/`heal`/`oblivion` 的多步确认链**不拆**（拆了就是绕过逐次授权）。

**落地情况（M1）**

| 组件 | 文件 | 职责 |
|---|---|---|
| 退出码与错误码 | `dsai/cli_contract.py` | `EXIT_*` 与 `CliError` 唯一定义来源；错误码字符串（`E_USAGE` 等）进 JSON |
| 全局参数 | `dsai/cli_contract.py::parse_global` | 从 argv 剥出开关；`--yes` 同时保留在命令参数里，不破坏既有确认逻辑 |
| 单一解析器 | `DSAIOS._dispatch` / `._route` | REPL 与一次性执行同一入口；所有分支统一 `return` |
| 结构化数据 | 12 条只读命令 | `ls`/`stats`/`get`/`search`/`summarize`/`audit`/`monitor`/`sec`/`llm status`/`model list`/`sync status`/`debug` |
| 文本兜底 | `_dispatch(capture=True)` | 尚未返回结构体的命令，把 stdout 收进 `data.text`，保证 JSON 里非空 |

三条实测踩到的坑，已修：

1. **`--version` 只在首位生效** → `dsai --json --version` 会退化成要密码的命令。改为任意位置识别。
2. **管道下 `_read_password` 无限阻塞**：Windows 用 msvcrt 直读控制台，CI 里表现为卡到超时。改为：stdin 非终端且无密码来源 → 立即 `E_AUTH` 退出 4，绝不挂住。
3. **`rm` 在非交互下读空串当默认取消**：等于假装成功。改为无 `--yes` 直接 `E_USAGE` 退出 2。

**仍在的边界**：未返回结构体的命令（`put` 之外的大量写命令）在 `--json` 下只能拿到 `data.text`。
这是有意的渐进替换——先把只读面做稳，写命令随 F2–F7 逐个补结构，不为一次到位重写 2000 行。


### 5.3 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 通用错误 |
| 2 | 参数错误 |
| 3 | 数据不存在 / 引用无法解析 |
| 4 | 认证失败 |
| 5 | 部分成功（批量操作有失败项） |
| 6 | **策略拒绝**（`never` 档 / `--offline` / 域名不在白名单）；v0.6.0 M3 起 |

6 与 1 分开的理由：脚本对「策略不许做」和「做的时候出错了」的处置完全不同——前者重试无意义，后者值得重试。混在一个码里，自动化只能靠人再读一遍错误文本。

### 5.4 数据迁移

- `items` 增列 `name` / `mime` / `path` / `egress_policy` / `rev` / `updated_at` / `origin_device`
- 新增表 `tombstones(ref, deleted_at, rev, origin_device)`
- 旧条目：`name` 为空（显示回退到 ref 前缀）、`mime` 默认 `application/octet-stream`、`path` 回填 `/`、`egress_policy` 按分类默认（含 PII 或 `sensitive` 分类 → `gated`）、`rev` 回填 `1`、`updated_at` 回填 `items.created`、`origin_device` 回填 `"legacy"`
- manifest `version` 1 → 2；读到 v1 清单时按 `rev=0` 处理，**只合并不删除**（v1 无墓碑，任何单侧缺失都不构成删除理由）
- 迁移在 `DataVault.__init__` 内幂等执行，不阻塞启动，不需独立迁移命令

### 5.5 边界内可选

| 功能 | 说明 |
|---|---|
| `import --watch` | 监听目录增量导入（跨平台成本高） |
| 导入断点续跑 | 需导入状态表 |
| 同一条目多路径（别名） | 与去重语义纠缠，需单独设计 |
| `import` 支持图片/音视频 | 暂不支持，显式计入「跳过」 |

### 5.6 边界外（明确不做）

| 功能 | 归属 |
|---|---|
| 内核级文件系统挂载（WinFsp / macFUSE / FUSE） | **永不**（违反威胁模型） |
| 第三方账号密码接入（微信/网盘抓取） | **永不**（违反平台条款、把凭证引入攻击面） |
| 账号体系 / 由本项目运营的云端同步服务 | **永不**（违反数据主权原则）。同身份双设备同步走**自托管远端**（§3.5），不引入中心服务 |
| Web UI 远程访问 / 公网暴露 | **永不** |
| Web UI 写操作 | v0.7 只读，写操作 v2 再评估 |
| 把多步确认链压平成单次调用 | 不拆 |

### 5.7 完成定义（DoD）
| # | 验收项 | 状态 |
|---|---|---|
| 1 | shell 直跑 12 条只读命令，`--json` 可解析，退出码符合 §5.3 | ✅ M1 已达成 |
| 2 | 1000 个真实文件导入成功，二次导入新增数为 0 | ✅ M2 已达成（1000 文件 24.5s / 40.8 文件每秒，二次新增 0） |
| 3 | `ls`/`mkdir`/`mv`/`paths` 可用；`export --tree` 结构与导入时一致；`get --out` 恢复原文件名与扩展名 | ✅ M2 已达成（导出往返字节级一致） |
| 4 | `export` / `sync push` / `model update` 三动作在 `never` 或 `--offline` 下均被拒绝并留痕；`egress_log` 有记录且不含明文 `ref` | ✅ M3 已达成（退出码 6；日志存 `HMAC(master_key, ref)` 摘要；`tests/test_egress.py` 16 项） |
| 5 | 无模型时 `llm status` 建议准确，AI 命令不报异常不阻塞；断网环境下 `model import` 可完成安装 | ✅ M4 已达成（`tests/test_model_package.py` 19 项：zip/目录往返、篡改拒收、路径穿越拒收、未知模型前向兼容） |
| 6 | 全量测试不回归（基线 456），新增测试 ≥ 30 | ✅ 581 passed（+125）、冒烟 67/67 |
| 7 | README 补齐：非交互用法、导入指南、退出码表、虚拟目录、导出命名变更说明、断网安装三步、同身份双设备同步说明 | ✅ M4 已补齐（新增「模型离线包（断网也能装）」与合并规则表） |
| 8 | 同步：两台机器同一身份交替 push/pull 五轮，条目集合与 `rev` 收敛一致，无密文被误删 | ✅ M4 已达成（`tests/test_sync_merge.py` 21 项，五轮后逐字段一致） |
| 9 | `tests/smoke_cli.py` 增补非交互模式与同步拒绝路径冒烟 | ✅ M1/M3/M4 累计：非交互 7 项、出站层 4 项、合并层 1 项 |

### 5.8 M3 实现说明（F5，供 v0.9 衔接）

| 项 | M3 实际做了什么 | 留给 v0.9 的 |
|---|---|---|
| 策略来源 | `items.egress_policy`；入库按分类定档（`public`/`shareable`→`open`，其余→`gated`）；`never` 只能由用户显式设 | AI 个案建议（只能下调风险，不得自动升到 `never`） |
| 判定 | `EgressGate.judge()`：`never` → `E_POLICY_NEVER`；联网动作 + `--offline` → `E_OFFLINE`；`open` → `E_OK`；`gated` → `E_OK_UNENFORCED` | 凭证签发/校验/配额/吊销；`gated` 改判 `E_NO_CAP` |
| 强制程度 | **无凭证层**。日志 `enforced=0` 表示「放行但没有凭证」，`enforced=1` 只出现在 `open` 档 | 全档 `enforced=1`；届时历史 `enforced=0` 记录即为「当时确实没拦」的证据 |
| 审计 | `egress_log(action, ref_digest, policy, target_id, target_type, purpose, decision, reason_code, enforced, cap_id, ts, bytes, result)`；**不存明文 ref** | 增加 `cap_id` 实际取值与吊销联动 |
| `export` | 单条：先判定再解密（never 档连明文都不读）；批量：逐条跳过 never 并报出，全被跳过才整体拒绝（退出码 6） | 对象=外部系统时要求凭证与反再分发条款 |
| `sync push` | never 档不上传、不进清单（清单带文件名/摘要/PII），远端历史密文撤回并记 `retracted` | M4 已定分界：never 条目**及其墓碑**都不出站（墓碑等于承认「这条存在过」） |
| `model update` | 策略固定 `gated`；`guard(url)` 在**每次发请求前**校验域名白名单（白名单从 `MODEL_REGISTRY` 推导，不手写）；拒绝不触发镜像回退 | 下载配额、按次计费与凭证绑定 |

**仍未收编的绕行（据实列出，不假装已闭合）**

| 绕行 | 为什么 M3 没做 | 归属 |
|---|---|---|
| `get --out <路径>` 直接落盘 | 与 `export` 等价，但 `get` 同时是「本机读一眼」的入口，一并加锁会把内部端口和出站端口混为一谈 | v0.9，按 UDI 三端口拆分后再收编 |
| `trade lease` 签发使用权凭证 | 它本来就是「有凭证才放行」的那一层的上一个环节，提前套策略会与凭证体系打架 | v0.9，与 `EgressGate` 合流 |
| 打印到 stdout（`get` / `search` / `analyze`） | 属内部端口（人看自己的屏幕），不是出站 | 永久不加锁 |

### 5.9 M4 实现说明（F6–F7）

| 项 | 实际做了什么 | 留给后续的 |
|---|---|---|
| 合并引擎 | `dsai/core/sync_merge.py`：`plan(local_items, remote_items, local_tombs, remote_tombs, never, allow_prune, prune_refs)` 纯函数；`pick_item` / `pick_tomb` / `is_concurrent` / `canonical` 全部无副作用 | 无需扩展；新增元数据字段时只改 `META_FIELDS` |
| push / pull 同源 | 两者都调 `plan()`，同一个 `_apply_local()` 落地。**没有**「push 本地优先、pull 远端优先」这种看似省事、实则永不收敛的写法 | — |
| 冲突表 | `sync_conflicts(id, ref, winner_device, loser_device, loser_meta, detected_at)`，按 `(ref, loser_meta)` 去重。`--keep` 采用落败版本时 `rev+1`，否则下一次同步又判给对面 | 冲突合并 UI（v0.7 门面） |
| 墓碑 | `sync_tombstones` 只存 `ref/deleted_at/rev/origin_device/reason`，随清单加密上传。`rm`/`Shredder` 销毁时写入（`rev = 条目 rev + 1`，删除算一次修改）；复生（更高 rev 编辑）会撤销本地墓碑 | 墓碑永久保留（体积极小）；若要收缩，需先证明所有设备都已见过 |
| `sync gc` | 墓碑覆盖且无条目的本地密文文件在此清理。`rm` 本身是即时密码学销毁，不会留下孤儿；孤儿只出现在「别的设备删了、本机 pull 落地」的路径 | 可加定时化（automation） |
| 离线包 | `ModelStore.export_package` / `import_package`；`MANIFEST.json` + `MANIFEST.sha256`；先落临时文件、全量校验后 `replace`；拒绝 `../` 与绝对路径；未知模型前向兼容（导入但不宣称可用） | 权重上游哈希固定（填 `MODEL_REGISTRY[*].files[*].sha256`） |
| 修掉的旧缺陷 | `NetworkSync._insert_item` 自 M2 起漏写 `name`/`mime`/`path`，导致 pull 回来的条目「有内容、没名字、全在根目录」。M4 改为统一走 `vault.apply_meta`，并加回归测试 | — |
| 版本号 | **已 bump 到 `0.6.0`**（M5 收尾）。M1–M4 期间刻意停在 `0.5.2`，避免文档宣称的能力超前于实际代码 | — |

---

### 5.10 M5 发布收尾（v0.6.0）

| 项 | 内容 |
|---|---|
| 版本号 | `0.5.2 → 0.6.0`，改 5 处：`dsai/__init__.py`、`setup.py`、README（框 / 首次运行示例 / 结尾）、`SECURITY.md`。Banner、`--version`、`debug --system-info` 都读 `__version__`，无第二份版本源 |
| 三平台二进制 | tag `v0.6.0` 触发 `.github/workflows/build.yml`，PyInstaller 6.22.3 + Python 3.13 + `requirements-lock.txt`；产出 `dsai-windows-x64.exe` / `dsai-macos-arm64` / `dsai-linux-x64` |
| 官方离线包 | `model export` 生成：`dsai-models-zh-lite.zip`（bge-small-zh，96 MB，语义搜索基线）、`dsai-models-qwen05.zip`（qwen2.5-0.5b，1.0 GB，L1/L2 轻量神经档）。附 `SHA256SUMS` 供 `sha256sum -c` 校验 |
| 校验和 | `SHA256SUMS` 覆盖全部 5 个资产（3 二进制 + 2 离线包），值取自 GitHub Release 的 asset `digest`（服务端对已上传字节算的 sha256），离线包侧与本地计算逐字相等——上传完整性可自证 |
| 发布说明 | `docs/release-notes-v0.6.0.md`，同时作为 Release 正文 |
| 未附带 | `qwen2.5-1.5b` / `qwen2.5-7b` 权重（本地未就绪，不伪造资产）；需要者用 `model update` 或自行 `model export` |

**升级须知（契约变更，脚本要跟着改）**

| 变更 | 旧行为 | 新行为 |
|---|---|---|
| `--offline model update` | 退出 1（通用错误） | 退出 **6**（策略拒绝，`E_OFFLINE`），提示改用 `model import` |
| `rm` | 只删本地密文 | 仍即时销毁，但**额外写同步墓碑**，删除随 `sync push` 传播到其他设备 |
| `export` 产物名 | 一律 `export_<ref8>.bin` | 有 `name` 时恢复原名与扩展名；旧条目仍退回 `export_<ref8>.bin` |
| 数据库迁移 | — | `items` 增 `name/mime/path/egress_policy/rev/updated_at/origin_device`，自动幂等迁移，旧条目 `rev=1`、`updated_at=created`、`path=/`、`egress_policy` 按分类回填 |

---

### 5.11 M6 发布收尾（v0.7.0）

| 项 | 内容 |
|---|---|
| 版本号 | `0.6.0 → 0.7.0`，改 5 处：`dsai/__init__.py`、`setup.py`、README（框 / 首次运行示例 / 结尾）、`SECURITY.md`。无第二份版本源 |
| 三平台二进制 | tag `v0.7.0` 触发同一套 `.github/workflows/build.yml`（PyInstaller 6.22.3 + Python 3.13 + `requirements-lock.txt`）；产物名不变 |
| 模型离线包 | **本版不重发**。模型权重未改，`dsai-models-zh-lite.zip` / `dsai-models-qwen05.zip` 沿用 v0.6.0 Release——为同字节资产再传 1.04 GB 只让用户多下一次。发布说明给出 v0.6.0 链接 |
| 校验和 | `SHA256SUMS` 只覆盖本版 3 个二进制，值取自 GitHub Release 的 asset `digest`（服务端对已上传字节算的 sha256），与本地 `sha256sum` 可逐字比对 |
| 发布说明 | `docs/release-notes-v0.7.0.md`，同时作为 Release 正文 |
| 契约影响 | 新增 4 个命令（`ui` / `inspect` / `preview` / `timeline`）+ `search --limit`；**既有命令零变更**，退出码不变，无 schema 迁移 |
| 校验口径 | 604 passed（+23）、冒烟 68/68；PyInstaller 产物实测 `static=200 api=200 notoken=401`（验的是打包产物，不是源码运行） |

---

## 6. v0.7.0 门面

见 §3.3。补充约束：后端复用 v0.6 的命令层与 `EgressGate` 只读接口，**不允许 UI 直接访问 vault**，否则等于开第二条明文通道。

### 6.1 实现说明（v0.7.0 已交付）

| 项 | 实际做法 | 为什么这么做 |
|---|---|---|
| 模块划分 | `dsai/ui_server.py`（HTTP 服务与路由）+ `dsai/ui_web.py`（HTML/CSS/JS 字符串常量）+ `dsai/cli.py::_cmd_ui`（启动参数） | 界面资源写进模块而非独立文件：PyInstaller 单文件打包时，漏登记一个 `datas` 就是「源码能跑、发布版白屏」 |
| 取数路径 | 所有视图调 `app._dispatch(cmd, capture=True)`，并串行化（命令层不是线程安全的） | 命令层已有结构化返回（M1）；另开一套读库逻辑等于让权限/审计两处实现漂移 |
| 为此新增的命令 | `inspect <ref>`（元数据 + 可预览性 + 审计足迹）、`preview <ref> [--bytes]`（限文本/限长度）、`timeline [--limit] [--days]` | 「先有命令，UI 再调」。三条在 shell 与 `--json` 下同样可用，不是 UI 专用后门 |
| token 传递 | URL `?t=` → 校验通过 → `Set-Cookie: HttpOnly; SameSite=Strict` → 302 到 `/` | URL 里的 token 会留在浏览器历史、截图、录屏里；换 cookie 后地址栏干净，JS 也读不到它 |
| token 校验 | `X-DSAI-Token` 头 **或** cookie，`hmac.compare_digest` 比较 | 脚本用头、浏览器用 cookie，两条路都不泄漏给第三方页面（读不到 HttpOnly，也加不上自定义头） |
| DNS rebinding | `Host` 必须是 `127.0.0.1:<port>` / `localhost:<port>` | 光绑 loopback 不够：恶意域名可以把 A 记录指到 127.0.0.1 |
| 只读 | 只实现 `do_GET` / `do_HEAD`，其余方法统一 405 `E_READ_ONLY` | 「忘了加鉴权的写接口」这类事故在这里不可能发生——没有写接口 |
| 明文预览 | 文本 mime/扩展名白名单；默认 64KB、上限 256KB；条目 > 8MB 直接不预览（AES-GCM 必须整文件解密） | 把 200MB 二进制塞进 JSON 既无意义也会噎住浏览器 |
| 审计 | `preview` 记 `access_log`（`PREVIEW`），不记 `egress_log` | 这是本机读，不是出站；两层日志的含义不能混 |
| 生命周期 | watchdog 线程按 `idle_timeout/4` 巡检，超时 `shutdown()` | 没有守护进程、没有开机自启：进程没了，token 和明文入口一起消失 |

**已知未做**

| 项 | 原因 | 归属 |
|---|---|---|
| 状态页的自检结果 | `heal check` 全库扫描耗时不可控，放首屏会拖慢加载 | v0.7.x 改为手动触发 |
| 标签过滤 / 语义搜索开关 | `search` 命令暂只接关键词与 `--limit`；语义与否由 embedding 是否就绪自动决定 | v0.7.x |
| 写操作（put / import / rm） | v1 明确只读；写操作要沿用逐次授权语义，不是加个按钮的事 | v2 评估 |
| 多用户 / 远程访问 | 与「数据主权在本机」直接冲突 | 不做 |

---

## 7. v0.8.0 提炼

| 功能 | 说明 | 验收标准 |
|---|---|---|
| 问答（RAG） | `ask "<问题>"` → 语义 + 标签混合召回 → 本地 LLM 生成 → 每条结论带 `ref` | 每个事实可回源；无模型时降级为「检索 + 摘要」，**禁止生成式编造** |
| 实体抽取 | 人 / 组织 / 金额 / 日期 → `entities` 表，与条目多对多 | 可人工纠正，纠正留痕 |
| 关系图谱 | 共现与显式引用生成轻量边 | 可查询「与某人相关的全部条目」 |
| 周期回顾 | `review --week/--month` 摘要一段时间增量 | 可导出 Markdown |

### 7.1 实现说明（v0.8.0 已交付）

| 项 | 实际做法 | 为什么这么做 |
|---|---|---|
| 模块划分 | `dsai/ai/kg.py`（抽取 + 关系 + 纠正）、`dsai/ai/qa.py`（召回 + 生成 + 回源审计）、`dsai/ai/review.py`（增量 + Markdown） | 三层各自可单测；CLI 与 UI 都是薄壳，规则不许写在命令里 |
| 存储 | `vault` 增 6 表：`entities` / `item_entities` / `item_refs` / `entity_corrections` / `entity_extracted` / `entity_exclusions` | `entities` 不存 `mentions`：计数一旦物化就会与 `item_entities` 漂移，`COUNT` 聚合在几千条量级是毫秒级——派生数据不落库 |
| 抽取方式 | **规则**（确定性），不用模型 | 抽取结果是要给人纠正的：模型抽错时用户看不出「为什么这算人名」，换个模型版本整表还会漂移 |
| 抽取边界 | 组织要带机构后缀；金额要带币种/单位；日期要完整或月日；人名**只认「姓名 + 职务/称谓」强模式** | 中文人名无强模式时误报率极高（「要求」「问题」都会被当人名），宁可漏抽也不制造噪声 |
| 归一化 | 金额 → `CNY:15000`（不同写法合并）；日期 → `2026-12-07`；无年份的月日 → `--12-07` | 「1.5万」「¥15000」必须是同一个实体；而没有年份就**不猜**年份 |
| 组织名切分 | 先按连接词分段，段内贪婪匹配后缀 | 非贪婪会让「招商银行股份有限公司」止步于「招商银行」；贪婪不分段又会把整句吃成一个机构名。且「为」「和」不作分隔符——否则「华为」「和记黄埔」被切残 |
| 关系 | 共现 = `item_entities` 自连接聚合；显式 = 正文 `ref:<8+hex>` 解析进 `item_refs`。**都不物化边表** | 边是派生数据：物化后删条目、重抽、纠正都要同步维护，漏一处就是幽灵关系 |
| 纠正 | 加 → `source='manual'`（重抽只清 `rule`）；删 → 写 `entity_exclusions`（否则重抽原样加回）；两者都进 `entity_corrections` | 「改了也白改」比「不能改」更伤人。否定必须是持久事实 |
| 问答召回 | 三通道（实体 / 关键词 / 语义）+ **RRF 融合**（`1/(60+rank)`，实体通道 ×1.3） | 三路分数量纲不同（计数 / 余弦 / 命中），加权求和要靠调参凑，换数据集就崩；RRF 只比名次 |
| 回源审计 | 先取句子区间与标签区间，把每个 `[ref:…]` 归给「结束位置在它之前的最后一个句子」；不在证据集合的 ref 剔除；无 ref 的句子单列 | 模型的排版常把标注写在句号**后面**，按句子切会把标签划给下一句。剔除不是修好，是**诚实标记** |
| 无模型时 | `mode="retrieval"`：`answer=None`，只给检索结果 + 各条目自带摘要 | 让规则模板冒充「问答」比不答更糟 |
| 周期回顾 | 滚动窗口（week=7 / month=30 / quarter=90 / `--days N`），不是自然周月 | 自然月在月初跑几乎全空；「这周」在周一跑也一样 |
| 共现无时间戳 | 报告的「最强关系」标注为「当前值，不受窗口限制」 | 派生数据没有 `first_seen`，假装它有增量就是编数字 |
| UI 接入 | `/api/ask`（GET + token，返回结构同 `ask --json`）+ 新增「问答」视图 | 门面已有，提炼层要有地方显示；仍然是只读、仍然只绑 loopback |
| 顺带修掉的缺陷 | v0.7.0 前端 `api()` 没解包 `{ok,data}`，**页面能开、数据区全空** | HTTP 200 不等于渲染正确；v0.7.0 的验收只测了状态码，这次补上了 |
| 自动抽取时机 | `put` / `import` 成功后内联抽取（规则是毫秒级），`--no-extract` 可关 | 提炼层不该等用户想起手动补跑；不抽的话实体表永远是空壳 |

**已知边界（不假装做到）**

- 人名只覆盖「姓名 + 职务/称谓」；「张伟说他明天来」这类散落人名不抽。
- 机构名只覆盖带后缀的写法；「腾讯」「阿里」这类简称不合并到全称。
- 相对时间（「上周」「三个月前」）不抽——没有基准日就是不猜。
- 语义通道依赖写入时已存向量（`UDI` 在 embedder 启用时写）；没有向量的库该通道为空，不静默改用全库。
- 0.5B 模型的生成质量有限，回源审计能拦住「假引用」，拦不住「引用对但结论错」——后者仍需人核对。
- `review` 的「新出现的实体」按 `first_seen` 算，而 `first_seen` 是**抽取时间**不是数据时间；补抽历史条目会让老实体显得「新」。

---

### 7.2 M7 发布收尾（v0.8.0）

| 项 | 内容 |
|---|---|
| 版本号 | `0.7.0 → 0.8.0`，改 5 处：`dsai/__init__.py`、`setup.py`、README（框 / 首次运行示例 / 结尾）、`SECURITY.md`。版本源仍只有一份 |
| 三平台二进制 | tag `v0.8.0` 触发 `.github/workflows/build.yml`（PyInstaller + Python 3.13 + `requirements-lock.txt`）；产物名不变，无新增 `datas`（界面资源仍是模块内常量） |
| 模型离线包 | **本版不重发**。权重未改，`dsai-models-zh-lite.zip` / `dsai-models-qwen05.zip` 沿用 v0.6.0 Release。理由同 v0.7.0：为同字节资产再传 1 GB 只让用户多下一次 |
| 校验和 | `SHA256SUMS` 只覆盖本版 3 个二进制，值取自 Release asset `digest`；本机不能下载 Release 资产，服务端 digest 是唯一可用的完整性自证 |
| 发布说明 | `docs/release-notes-v0.8.0.md`，同时作为 Release 正文 |
| 契约影响 | 新增 3 个命令组（`ask` / `entity` / `review`，`entity` 含 7 个子命令）+ `put`/`import` 后内联抽取；**既有命令零变更**，退出码 0–6 不变 |
| 数据库迁移 | 增 6 表（§7.1），`CREATE TABLE IF NOT EXISTS` 幂等，旧库打开即建，不动既有列 |
| 校验口径 | 668 passed、冒烟 72/72；PyInstaller 产物实测 `--version` → `v0.8.0`、`put` 自动识别 3 实体、`ask` 返回 `mode=retrieval`（三通道命中）、UI `无 token=401 / 带 token=302→200 / 无 cookie=401 / POST=405` |

---

## 8. v0.9.0 闸门与协议

| 交付 | 内容 |
|---|---|
| `dsai/core/egress.py` | `EgressGate` 完整实现：策略判定、凭证签发/校验、配额、吊销、审计 |
| `docs/egress-gate-spec.md` | 三端口、三档策略、三种对象差异、凭证字段、拒绝码、审计字段 |
| `docs/trade-protocol.md` | 脱敏副本 bundle 结构（清单 / 密文 / 证明 / 许可条款）、授权凭证交换、清算握手 |
| `dsai trade export-bundle` / `import-bundle` | 参考实现，入站走 UDI 入站端口 |
| 双身份闭环 | 本机两个 DID 跑通完整链路，测试固化 |
| 一致性测试 | A 导出 → B 导入 → 许可与限制不失真 |

**验收**：不看本仓库代码的人，能只读规范写出可互通的第二个实现。

### 8.1 实现说明（v0.9.0 已交付）

| 项 | 实际做法 | 为什么这么做 |
|---|---|---|
| 凭证层位置 | 在 `EgressGate.judge()` 里补 `cap` 参数，不新写一套校验 | 交易期已有 `Capability` + `CredentialVerifier`（验签/撤销/过期/次数/委托链）。闸门再写一份权限语义，早晚与交易期漂移 |
| 凭证层生效范围 | 只对**外部目标**（`storage` / `trade` / `model`）要求凭证 | §3.4 对象三分法：人向导出是「留痕 + 提示，不拦」。落本地盘没有离开本机，卡它只会让人关掉闸门 |
| `enforced` 语义 | 新增 `cap_required` 与 `enforced` 并列 | 一个字段承担两种含义（「判定完整」与「有凭证」）必然被误读；M3 时期的 `enforced=0` 只保留在历史日志里 |
| 拒绝码细分 | 七个码：`E_NO_CAP` / `E_CAP_INVALID` / `E_CAP_SCOPE` / `E_CAP_EXPIRED` / `E_CAP_REVOKED` / `E_USES_EXCEEDED` / `E_RESHARE_FORBIDDEN` | 笼统的「无凭证」会让人一直重试；「已撤销」和「次数用尽」的下一步动作完全不同 |
| 设备凭证 | `res="*"` + `res_type="all"` + `inherit.device=true`，aud 是本机 DID | 同步是同一身份的多设备一致性（§3.4 末表），不是交易。绑远端地址会让换个存储后端就整批失效 |
| 谁能签发设备凭证 | **只有用户**（`egress cap issue`）；闸门读到就用，读不到就拒 | 闸门自己发证 = 第 2 条硬规矩当场作废 |
| 同步的整体判定 | `sync push` 前判一次，不是逐条 | 一次授权整次同步；逐条校验只是把限制变成噪音。逐条的 `never` 拦截仍由 `plan()` 负责 |
| 放行也留痕 | `_egress_done` 记 `allow` + `cap_id` + `bytes` | 只记拒绝的审计等于「只记录没出去的东西」，而该被追问的是出去的那些 |
| 三端口 | `InternalPort` / `EgressPort` / `IngressPort` 三个类，方法名不共享 | `EgressPort` 没有 `read()`，只有 `fetch/read_for`——少一个参数直接报错，而不是悄悄绕过 |
| 先判定再解密 | `EgressPort.fetch` 内判定通过才 `udi.read` | 先解密再判，拒绝时明文已经在进程内存里，闸门的拒绝就只剩一行日志 |
| 入站隔离 | 路径 `/ingress/<did8>`、分类 `shared`、策略 `gated`、标签带 `from:<did8>` | 「隔离」不能只是目录约定；进来的东西要再出去，必须自己重新签凭证 |
| 入站拒收口径 | `reversible=true` **且** `pii_types` 非空才拒 | 没检出 PII 时副本就是原文，`reversible=true` 是诚实的风险标注；「打码了却能还原」才是真问题 |
| bundle 密钥交换 | Ed25519 → X25519 标准双有理映射（公钥 `u=(1+y)/(1-y)`，私钥 `SHA512(seed)` + clamp） | 两个身份各只有一个 DID。让对方额外交付加密公钥多一步操作、多一份要保管的东西；换算纯数学，无新依赖 |
| bundle 加密 | 每个 bundle 一把内容密钥（临时 X25519 + HKDF-SHA256），条目 AES-256-GCM，AAD = `bundle_id/ref8` | `esk` 用后即弃 → 历史包泄露不影响将来的包；AAD 防「条目挪包」与「包内互换」 |
| 清单摘要 | 算的是**规范化 JSON**而非磁盘字节 | 第二个实现可以自己控制缩进风格而不破坏互通，改任何一个值则必然失败 |
| 清单不写原文指纹 | 只写 `sha256_cipher` | 原文 sha256 等于「可离线确认某份文件是否在这个包里」，脱敏副本不该付这个代价 |
| 参考实现范围 | `export_bundle` / `inspect_bundle` / `import_bundle` 纯函数，闸门判定在 CLI 层 | 「解得开」和「收得下」分开，才能单独测「坏包会不会被拒」 |

**顺带修掉的两个既有缺陷**

| 缺陷 | 现象 | 原因 |
|---|---|---|
| 撤销表跨实例不可见 | 同一进程里刚 `revoke`，闸门仍放行，还报了个误导性的「次数用尽」 | `RevocationRegistry` 构造时加载一次就不再重读；改为按文件 mtime 自动重载 |
| 新拒绝码漏映射退出码 | `E_NO_CAP` 落到退出码 1（`E_ERROR`），脚本会把它当临时失败重试 | `_CODE_TO_EXIT` 只有 M3 的四个策略码；补七个凭证码，全部映射到 6 |

**已知边界（不假装做到）**

- **许可条款靠双方自觉**：`uses` / `expires` 在签发时约束，接收方没有技术手段强制自己不用第二次。真正的强制力是凭证被撤销。
- **撤销不同步**：跨设备撤销只对签发的那台生效，归属 v0.10 的同步扩展。
- **二进制条目只是加密不是脱敏**：`proof.mode=binary` 明确标注，接收方应知道。
- **不防流量分析**：`bytes` 暴露副本近似体积；`created` 暴露时间，重放靠业务判断。
- **设备凭证不限远端**：远端地址被换成攻击者的存储时设备凭证不会报警，防护在下游（密文与加密清单）。
- **`limit` 是「判定即消耗」**：一次操作若在多个环节重复判定，实现必须去重（本实现按 `cap_id` 去重）。
- **0.5B 模型的生成质量仍是内容层问题**：闸门只管「能不能出去」，不管「说得对不对」。

### 8.2 M8 发布收尾（v0.9.0）

| 项 | 实际做法 |
|---|---|
| 版本号 | `0.8.0 → 0.9.0`，改 6 行：`dsai/__init__.py`、`setup.py`、README（版本框 / 首次运行示例 / 结尾）、`SECURITY.md`。版本源仍只有一份 |
| 后缀口径 | 沿用 `-maturity`（v0.6.0 起未变）。阶段名（地基/门面/提炼/闸门）写在路线图与发布说明里，不塞进版本号——换一次后缀就要改 README 三处宽度对齐的框线，收益为零 |
| 三平台二进制 | tag `v0.9.0` 触发 `.github/workflows/build.yml`（PyInstaller 6.22.3 + Python 3.13 + `requirements-lock.txt`）；产物名不变，无新增 `datas` |
| 模型离线包 | **第四次沿用 v0.6.0**（权重未改）。规则已稳定：模型不改就不重发 |
| 发布说明 | `docs/release-notes-v0.9.0.md`，同时作为 Release 正文 |
| 校验口径 | 726 passed、冒烟 79/79；产物实测 `--version` → `v0.9.0`、`egress cap issue/list/revoke` 三态、无凭证 `sync push` 退出码 6 |
| **发布验证抓出的漏洞** | 闸门只查凭证的 `inherit.no_reshare`，没查条目的 `no-reshare` 标签——入站数据可被「自己签一张允许再分发的 lease」转出去。修法：`judge()` 第 6 步插入数据侧判定（外部目标、**凭证之前**、无条件拒，降级成 `--no-reshare` 也拒）。补 6 测试 + 1 冒烟 + 规范 §6.4 + 协议 §8/§10 |
| 顺带修 | `--help` 的退出码说明只到 5（补 6 及其触发条件）；`egress cap list` 次数显示上限而非剩余（改「剩余 X/Y」）；README §10.1 有一行 v0.8.0 遗留的残句（删） |

**这一版的教训**：功能测过不等于边界测过。凭证层的每个码都有测试，但「数据侧限制」这一层
没有任何测试问过「标签在不在判定链里」——因为写实现时脑子里只有凭证。
**发布前的验证要按「用户会怎么绕」来设计，不是按「我实现了什么」来核对。**

---

## 9. v1.0 分发

PyPI（`pip install dsai-os`）、winget / Homebrew、文档站（快速开始 / 导入指南 / 协议规范 / 威胁模型）、英文 README、**安全边界事实表**（把「数据不出设备」与「加密托管 / 交易」并列讲清，避免被指夸大）。

### 9.1 实现说明（v1.0 已交付）

**决定与理由**

| 决定 | 做法 | 理由 |
|---|---|---|
| 先做 `doctor` 再做安装包 | `dsai/core/doctor.py`，9 组检查（运行时/数据目录/身份/保险箱/密文/出站/远端/模型/备份）；在登录前路由 | 安装后最常遇到的是「装上但打不开」；正常登录流程会先卡在密码错误，真正的诊断永远看不到 |
| 缺密码不算失败 | 退出码 5 + `skip`，错密码才是 1 | 「这次没查全」与「查到坏数据」是两种处置 |
| 版本唯一源不动 | `setup.py` 构建时读 `dsai/__init__.py::__version__` | 避免 PyPI 包版本与 CLI 报告版本漂移 |
| 必装依赖只留三项 | `cryptography` / `qrcode` / `numpy`；LLM 运行时与开发工具进 extras | 把 1GB 权重塞进必装依赖会直接劝退首次使用者 |
| sdist 保留测试 | `MANIFEST.in` 排除 `venv/`、`build/`、`dist*/`，但保留 `tests/` | sdist 是可复现验证单元；wheel 里不含测试 |
| 不冒充已上架 | 清单指向 v1.0.0 资产，哈希以 Release digest 回填；文档标注外部收录状态 | 仓库里放了清单、发布流程做过验证，都不等于 PyPI/winget/Homebrew 已可达 |
| 文档站不另起说法 | `docs/site/` 纯 HTML+CSS、无构建步骤；正文只做导航与摘要，权威细节链接回 `docs/*.md` | 双份规范必然漂移；验收线仍是规范原文 |
| 事实表取代口号 | 每条主张标「代码强制 / 有条件成立 / 不成立」并给验证方式；同步修正 `SECURITY.md` 的规划性措辞 | 「数据不出设备」「第三方审计」「不可恢复删除」等夸大说法会把设计边界说没 |

**关键边界（已写入事实表与 README）**

- 内置远端是 `FilesystemRemoteStore`（目录/挂载目录），不是内置对象存储或 WebDAV 客户端。
- 模型离线包校验传输完整性，不等于上游可信或行为安全；在线下载多数文件只声明大小。
- SHA256SUMS 证明字节一致，不是签名/公证；三平台二进制未宣称 bit-for-bit 可复现。
- `no-reshare` 只对遵循本规范的实现生效；撤销不同步到已交付副本或其他设备。
- `doctor` 只报告与给出建议，不自动修数据；退出码 5 表示警告或未查全，不代表健康。

**端到端验证口径**：全量 pytest + 独立 CLI 冒烟 + `twine check` + 干净 venv 安装 wheel
（真实 `put` 与 `doctor`）+ Release 资产 digest 校验 + 编译检查。具体数字见
`docs/release-notes-v1.0.0.md` 与 §11。

---

## 10. 决策清单（全部已拍板）

| 编号 | 决策点 | 结论 | 状态 |
|---|---|---|---|
| D1 | 同内容不同路径是否判重复 | 判重复，后到者跳过并提示已存在路径 | 已定为 P16 |
| D2 | 无参数是否仍进 REPL | 保留（`dsai` 无参数 = REPL） | 已定为 P17 |
| D3 | Web UI v1 是否开写操作 | 只读 | 已定为 P18 |
| D4 | 导入是否强制先 dry-run | 不带 `--yes` 时先报告后确认 | 已定为 P19 |
| D5 | 是否支持图片/音视频导入 | 暂不支持，显式计入「跳过」 | 已定为 P20 |
| D6 | `never` 档具体包含哪些 | 主密钥、DID 私钥、原始 PII 明文、未脱敏健康数据；AI 无权解除 | P13 |
| D7 | 出站策略默认值如何定 | 按分类默认 + AI 个案建议 + 用户可改；含 PII 或 `sensitive` 一律 `gated` 起 | P14 |
| D8 | v0.6 是否先落 `egress_policy` 字段 | 先落库（避免二次迁移），闸门完整实现留 v0.9 | P15 |

**D2 的实施注记**：保留 REPL 不等于两条路径各自解析——`_repl` 与一次性执行
共用 `_dispatch`，见 §5.2。

## 11. 已拍板决策

| 编号 | 决策 | 结论 |
|---|---|---|
| P1 | 是否建文件系统 | 不建内核挂载，建虚拟目录层 + `export --tree` 逃生门 |
| P2 | 是否图形化 | 要，本地 Web UI（`127.0.0.1`），不做桌面 App |
| P3 | 图形化与导入的先后 | 导入在前，界面在后 |
| P4 | 数据是否封闭 | **不封闭**：必须有对外通路，但通路上有闸门与开关 |
| P5 | 闸门构成 | AI 代理（提案）+ 用户授权（开关）+ `EgressGate`（放行）三层分离 |
| P6 | UDI 定位 | 从内部读写口升级为三端口统一接口（内部 / 出站 / 入站） |
| P7 | 交易下一步 | 不再加功能，转为闸门 + 双身份闭环 + 对外协议 |
| P8 | 版本口径 | v0.5.x = 六阶段工程完成；v1.0 = 可被外部验证的产品形态 |
| P9 | 项目定位 | 开源作品（可被他人使用） |
| P10 | 是否支持同一身份双设备 | **支持**。但当前 `push` 是镜像式删除，必须先 v0.5.2 止血、v0.6.0 改合并；两层都要，不许只做一层 |
| P11 | 模型是否内置 | **内置方式 = 独立离线包**，不动 exe（14 MB）；另发 `dsai-models-*.zip` + `model import/export`，sha256 校验 |
| P12 | `model update` 是否收编闸门 | **是**。它是全库唯一真实出站动作，归 `gated` + 域名白名单 + `--offline` 可全关 |
| P16 | 同内容不同路径 | 判重复：ref 是内容指纹，同内容必然同 ref；后到者跳过并提示已存在路径 |
| P17 | 无参数行为 | 保留 REPL。但与一次性执行共用同一命令解析器（`_dispatch`） |
| P18 | Web UI v1 读写范围 | 只读：目录树 / 搜索 / 时间线 / 详情。写操作 v2 再评估 |
| P19 | 导入确认 | 不带 `--yes` 时先 dry-run 报告再确认；`--no-prompt` 下无 `--yes` 直接失败 |
| P20 | 导入格式范围 | v0.6 只收文本类；图片/音视频显式计入「跳过」并在报告里单列数字 |
| P21 | 出站拒绝是否单独给退出码 | **给**，新增 6 = 策略拒绝。策略不许与执行出错是两类事，脚本处置不同 |
| P22 | `egress_log` 存 `ref` 还是摘要 | **摘要**（`HMAC(master_key, ref)` 前 32 位）。§5.1 验收线要求「不含明文 ref」，比 §3.4 的字段表更严，按严的来 |
| P23 | `never` 档是否撤回远端历史密文 | **撤回**。策略是用户自己下的判断，留着就是静默违背它；本地副本不受影响，不构成数据丢失 |
| P24 | `rm` 是否改为「写墓碑、保留密文」 | **不改**。`rm = 不可逆销毁` 是 v0.5 起有测试守护的不变式，降级成软删除是隐私倒退。改为「销毁时写墓碑」：销毁即时，删除传播靠墓碑 |
| P25 | 冲突副本存哪 | 存 `sync_conflicts` 表，**不**往 `items` 写 `ref.conflict.<dev>` 伪条目。伪 ref 会让 `pull` 去找不存在的密文，并破坏「ref 即内容」 |
| P26 | 墓碑是否需要 7 天延迟删远端 | **不需要**。离线设备的保护来自墓碑传播（pull 到就删、push 被墓碑挡住），不来自那份没人会去撤回的密文；销毁后再留 7 天与用户按下的「销毁」冲突 |
| P27 | 合并规则放哪 | 独立纯函数模块 `sync_merge.py`，push/pull/status 共用。两个方向各写一套优先级必然不收敛 |

| P13 | `never` 档具体包含哪些（原 D6） | 主密钥、DID 私钥、原始 PII 明文、未脱敏健康数据；**AI 无权解除** |
| P14 | 出站策略默认值如何定（原 D7） | 按分类默认 + AI 个案建议 + 用户可改；含 PII 或 `sensitive` 一律 `gated` 起 |
| P15 | v0.6 是否先落 `egress_policy` 字段（原 D8） | **先落库**，避免二次迁移；闸门完整实现留 v0.9 |

---

## 12. 风险与取舍

| 风险 | 影响 | 应对 |
|---|---|---|
| 批量导入把垃圾/重复塞进保险箱 | 首次体验即失败 | dry-run 默认、指纹去重、报告透明 |
| 虚拟目录变成第二套真相 | 路径与标签冲突、检索混乱 | 路径是投影、指纹是权威 |
| 闸门未收编 `export`/`sync` | 「无凭证不放行」形同虚设 | v0.6 最小收编，v0.9 完整实现 |
| AI 提案越权 | 用户主权被侵蚀 | 三层分离，AI 无签发权，`never` 档 AI 无权解除 |
| Web UI 打破加密承诺 | 核心卖点失效 | 硬绑 127.0.0.1、一次性 token、只读、风险明示 |
| 模型体积劝退新用户 | 认为「AI 是假的」 | 明确告知名称/大小/降级效果，不静默降级 |
| 同身份双设备写冲突 | 条目被静默删除，数据丢失 | v0.5.2 显式拒绝跨设备覆盖；v0.6 合并 + 墓碑 + 冲突副本，不静默丢 |
| 离线包被替换或篡改 | 装入恶意权重 | `MANIFEST.sha256` 强校验，与在线下载共用清单；校验失败拒装 |
| 权重许可被误读 | 分发违反模型条款 | 每个离线包内附原模型 LICENSE；文档标明来源与许可，不宣称「本项目授权」 |
| 协议无外部实现验证 | 交易仍自演自销 | 以「双身份闭环 + 外人可实现」为唯一验收 |

---

## 13. 交易期（下一主线）

成熟期与自愈期已收尾，交易期接棒并已发版。完整规划见 **`docs/trading-delivery-plan.md`**（V2.7），**交易模型**见 `docs/trade-model.md`（V1.0），边界见 `docs/trading-phase-boundary.md`（V2.2，含 F69 端点可达性、§6.8 目录形态、§6.9 联邦跨设备形态拍板），目录边界见 `docs/trading-directory-boundary.md`（V1.0），联邦边界见 `docs/trading-federation-boundary.md`（V1.0），发布说明见 `docs/release-notes-v2.0.0.md`。本节只记主线判断，避免两处各写一份。

> **落地状态（2026-12-19，v2.0.0 发版）**：T1–T6 已全部完成，并**合为 v2.0.0 一次发布**（原 v1.2.0/v1.3.0/v2.0.0/v2.x 四版细分不再单独发版；六期代码处于同一提交，释放同一个版本号）。T5 已落自托管撮合目录（只存元数据与摘要、条件引荐、无价格入口），风险 1 已由 `docs/trading-directory-boundary.md` §8 回答（第一批供需来自既有双边协作关系，不建公共目录）；T6 已落跨设备联邦 `dsai-federation/1`（只传 `{weights, bias, n}`、夹带原始字段即拒、披露阈值 `min_group ≥ 20`、握手复用 lease 授权校验、默认回环）。交易期各期至此全部落地并进入 v2.0.0。

### 13.1 一句话

**交易期不缺语义，缺「第二个主体」——而在接上第二个主体之前，必须先把自己的语义改对。**

已有代码是在两条**已被推翻**的前提上写的（可以卖脱敏副本、对价是货币）。所以第一件事不是接网络，是拆掉旧前提——否则后面每一期都在给一个不该存在的功能加外壳。

### 13.2 起点事实

| 项 | 事实 |
|---|---|
| 代码 | `dsai/trading/` 10 个模块 2093 行（lease / anonymize / pricing / compliance / market / federated / broker / bundle / constants） |
| 测试 | 105 项全过（`test_trading` 30 · `test_market` 26 · `test_federated` 16 · `test_capability` 27 · `test_cli_trading` 6） |
| 发布 | 已打进 `dsai_os-1.1.0-py3-none-any.whl`，随 v1.1.0 发布 |
| 界面 | **零**。17 个视图里没有交易；UI 中 4 处 `trade` 全是 bundle 导入导出的提示文案 |
| 网络 | **零**。`market.py` 与 `federated.py` 无任何 socket/http 代码，全部在单进程内自洽（**T1 开工前基线**；T4 起 `delivery.py`、T5 起 `directory.py`、T6 起 `federated.py` 各自新增临时监听端点，默认回环、`--lan` 仅信任局域网） |
| 契约 | **缺**。`trade` 全套子命令是 `print` 文本，无 `--json`；`trade review` 不合规仍退出 0；交易错误常量不在 `cli_contract.py` |

### 13.3 三处「看起来有，其实不是真的」

1. **中心化市场平台**：`MarketPlatform` 是进程内对象。「平台不见明文」现在是因为**没有平台**而自动成立，不是被架构保证。
2. **联邦学习**：`FedClient` 拿的是构造时传入的 numpy 数组。「数据不出本地」现在靠调用方自觉。
3. **清算**：只记对价字段与凭证 ID，没有支付 / 结算 / 对账。且既然**不设货币**，它连「清算」都不该叫——应正名为**成交记录**。

### 13.4 分期

| 期 | 主题 | 交付 | 建议版本 |
|---|---|---|---|
| T1 ✅ | 语义矫正 | 去货币、去 copy、分类矩阵、条款化对价（**不发版**，只做减法） | — |
| T2 ✅ | 契约收口 | `--json` + 退出码 6 + 可交易性预检 + 条件撮合 + 持久化 + 交易事实表 | v1.2.0 |
| T3 ✅ | 交易界面 | 交易视图、两次审查、证明可见而内容不可见、签发仍只在终端 | v1.2.0 |
| T4 ✅ | 双主体 | 在线点对点、交易信封、凭证核销跨端、bundle 只装受限视图 | v1.3.0 |
| T5 ✅ | 撮合目录 | 自托管授权撮合目录（**不定价、不托管资金**、只存元数据与摘要、无价格入口、条件引荐）；边界文档 `trading-directory-boundary.md` 与风险 1 回答已落 | v2.0 |
| T6 ✅ | 隐私计算 | 跨设备联邦 `dsai-federation/1`（只传 `{weights, bias, n}`、夹带原始字段即拒）+ 披露阈值 `min_group ≥ 20`（`DisclosureThresholdError`）+ DP seed 可复现 + 握手复用 lease 授权校验并写回执；边界文档 `trading-federation-boundary.md` | v2.x |

功能全集 74 项（F01–F74）见 `docs/trading-delivery-plan.md` §4，逐项标注代码落点、完成标记与归期。

### 13.5 已拍板（2026-12-11，原「待拍板」三条已决）

| 原问题 | 拍板结果 |
|---|---|
| 个人数据能不能交易 | **不能**。只做授权使用（`lease`）；副本买断（`copy`）整体作废，不设「脱敏后即可卖副本」的中间路线 |
| 「钻」与预付资金 | **不设货币**。无钻、无余额、无充值、无提现、无对价金额；对价只是条款（互惠 / 署名 / 无偿），不可兑换、不构成债权 |
| 敏感信息 | **从严档**（V1.9 确认，比「限次+限期+仅 analysis」更严）：`limit ≤ 10` + `ttl ≤ 720h` + 用途限 `analysis`（`modeling` 禁、`training` 逐次确认）+ **不出逐条视图**（只 aggregate / model_update，DP 强制）。需要逐条敏感数据 = 需要副本 = 不做 |

**两条原「仍待回答」（现均已回答，T5 边界文档 `docs/trading-directory-boundary.md`）：**

- **服务端运维责任**：定为**用户/团队自托管的小范围公告板**——默认绑回环、`--lan` 仅信任局域网、`--ttl`/`--once` 自动关闭、单文件存储、无账号/无中心身份；**不建官方公共目录、不做公网托管/P2P 中继/NAT 穿透**。运维责任随进程落在起它的用户/团队身上，不是平台方基础设施（边界文档 §1、§9）。
- **无价格时的冷启动**：第一批供需来自**本来就要做这件事的熟人/协作体**（家庭、课题组/科室/多中心、合同协作方），不来自公共陌生人市场；记录起点是用户本机 `trade market` 已有的 `open` 挂牌/需求，经签名信封发布到自托管目录；成功判据是「一对本来就认识的协作方完成一次授权」而非交易量/GMV；公网公共目录或自动撮合须另立边界修订（边界文档 §8）。
