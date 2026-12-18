# DSAI-OS 授权撮合目录边界（T5）

> 版本：V1.0　|　状态：**边界定稿并已落地（T5，2026-12-19；合入 v2.0.0 发版）**　|　日期：2026-12-19
> 上游：`docs/trading-delivery-plan.md`（V2.7 §5 T5）、`docs/trade-model.md`（V1.0）、`docs/trading-phase-boundary.md`（V2.0 §6.1 / §9）、`docs/trade-protocol.md`（§14 `dsai-directory/1`）、`docs/trading-federation-boundary.md`（联邦边界 V1.0，T6）
> 实现：`dsai/trading/directory.py`、`dsai/trading/market.py:candidate_listings`、`dsai/cli.py:_trade_directory*`、`dsai/cli_contract.py`
> 测试：`tests/test_directory.py`（14 项）
> 规划要求「T5 必须单独立项出边界文档后再动手」，且立项前必须先回答**风险 1（第一批供需从哪来）**——本文 §8。

---

## 0. 一句话

**目录是「条件引荐的公告板」，不是「交易所」。** 它只收签名元数据与披露摘要、只按 R1–R7 返回全部相容项、只记条款与凭证 ID。它不存正文、不存密钥与映射、不定价、不托管资金、不自动撮合、不签发/延期/撤销凭证；被完全攻破，攻击者拿到的也只是元数据与摘要。

---

## 1. 形态决策（首个服务端组件）

| 项 | 定死 |
|---|---|
| 协议 | **`dsai-directory/1`**（HTTP；JSON 请求/响应）。路由全集只有 5 条：`GET /health`、`POST/GET /listings`、`POST/GET /demands`、`GET /refer`、`POST/GET /deals`。**其余一律 404** |
| 部署形态 | **用户自起的进程，不是官方托管服务**。`dsai trade directory serve` 默认 `127.0.0.1`（端口默认 0 随机，可 `--port`）；显式 `--lan` 才绑 `0.0.0.0`（仅信任的局域网） |
| 生命周期 | `--ttl <秒>` 到点自动关闭（默认 0 = 不自动关闭，Ctrl-C 停止）；`--once` 在**第一次成功处理业务请求后**自动关闭。`/health` 不计入 `--once` 的请求数 |
| 存储 | 单个 JSON 文件，`--store` 默认 `<数据目录>/.meta/directory.json`；原子写（`.tmp` + `replace`）；进程重启恢复。整库 dump = `DirectoryService.export()` / `dumps()` / 直接读该文件 |
| 身份 | **无账号、无注册、无登录、无中心身份**。唯一信任来源是交易信封（`dsai-trade-envelope/1`）的 Ed25519 签名 |
| 网络边界 | 与 T4 同一口径：**不做 NAT 穿透、不做中继、不做公网托管**；本版不内置 TLS（回环 / 信任局域网；跨网用隧道转到 `127.0.0.1`） |
| 不做 | 不装系统服务/守护进程，不设客户端推送，不做公共目录运营（见 §8、§9） |

**与「本机工具」定位的张力如何化解**：目录进程没有常年驻留形态（默认回环、`--ttl`/`--once`、单文件存储），它不是平台方拥有的基础设施，而是用户/团队自己临时或自托管的一台公告板。**谁起、谁看、谁关，都在用户手里。**

---

## 2. 存 / 不存（F70：目录存储约束）

| 类别 | 可以存（协议上限） | 本期实际落点 | **绝不存** |
|---|---|---|---|
| 挂牌 | 元数据（分类、数据量、披露证明摘要、可授条件） | `listing_id, seller_did, schema, classification, tags, size, trade_type, purpose, terms, domain, constraints, disclosure, status, registered_at`（撤回另加 `withdrawn_at`）+ `ref8`（仅 `data_ref` 前 8 位）+ `disclosure_digest` + `proof_digest` | 任何条目正文与字段值；`data_ref` 全文；`description` 正文；`proof` 正文；|
| 需求 | 用途、期限、次数、领域、期望披露规格摘要 | `order_id, buyer_did, listing_id, schema, trade_type, purpose, ttl_hours, uses, wanted_view, wanted_view_digest, accepts, domain, status, registered_at`（撤回另加 `withdrawn_at`） | `necessity` 正文；任何条目正文 |
| 密文引用 | **只允许 `ref8`（前 8 位）与摘要** | 仅 `ref8` | 完整 `data_ref`、密文、bundle 原文 |
| 凭证 | 可公开传播、签名保证不可伪造的凭证（**上限**） | **只存 `credential_id` 引用，不存凭证本体**（比上限更严） | 凭证私钥/签发材料；目录不能签发、延期或撤销凭证（I7） |
| 成交事件 | 条款与凭证 ID，**无金额** | `deal_id, listing_id, order_id, seller_did, buyer_did, credential_id, terms, purpose, view_digest, recorded_at` | 金额、价格、余额、结算字段 |
| 密钥/身份 | — | 仅 `seller_did` / `buyer_did`（已签名的 DID 字符串） | 主密钥、密钥分片、种子、私钥、可逆脱敏映射、重标识映射、DID 之外的明文身份（姓名/电话/邮箱/住址等） |

**字段级防线（F70 / F71 的代码化，缺一不可）：**

1. **入口按键名拒收**（`directory.py:_check_payload`）：先查 `FORBIDDEN_MONEY_KEYS`（price/amount/currency/balance/deposit/credit/payment/fee/escrow/settle/cash/money/… 及中文 价格/金额/余额/货币/充值/提现/托管/支付/结算）→ `DirectoryRejected`「目录不定价、不托管资金…」；再查 `FORBIDDEN_CONTENT_KEYS`（content/body/text/plaintext/raw/data/records/rows/file/blob/master_key/key/secret/seed/shard/mapping/reversible_map/… 及中文 正文/原文/内容/密钥/分片/映射）→「目录不存条目正文、主密钥/分片或可逆映射」。
2. **顶层白名单**：`_LISTING_TOP_KEYS` / `_DEMAND_TOP_KEYS` / `_DEAL_TOP_KEYS`，不在白名单 →「目录只收元数据，不接受字段 …」；嵌套的 `constraints` / `disclosure` / `accepts` 各有自己的键白名单，未知键即拒；随后 `_scan_forbidden` 递归扫全部嵌套键。自由文本 `description` / `necessity` 只允许作为入站键存在（不入库、不扫描其中键名）。
3. **只按白名单构造存储记录**：**不是**把入站 dict 清洗后存库，而是逐字段显式取值组成新 dict；未知字段在结构上就不可能落盘。
4. **值域校验**：`trade_type` 默认 `lease`，`copy` 拒（`RETIRED_TRADE_TYPES`），未知类型拒；`purpose ∈ PURPOSES`；`classification ∈ CLASSIFICATIONS` 且 `critical` 拒（连授权都禁）；`terms` 走 `lease.validate_terms`；`wanted_view` 走 `lease.validate_view_spec_shape`；`disclosure.kinds ⊆ VIEW_KINDS`、`min_group ≥ MIN_GROUP_FLOOR(20)`；`ttl_hours` / `uses` 为正整数或 None；`size` 为非负 int（非 bool）。
5. **整库 dump 无豁免**：`export()` 返回 `{version: 1, protocol, listings, demands, deals}`，与磁盘文件同构；没有「单条明文视图」这种接口。
6. **请求体上限 2 MiB**（`_MAX_REQUEST_BYTES`）；服务端不写请求日志（`_DirectoryHandler.log_message` 为空）；所有 JSON 响应带 `Cache-Control: no-store`。
7. **无价格面**：无任何价格/余额/托管路由；`/health` 显式返回 `pricing: false, custody: false`；测试用 AST 检查 `directory.py` 无任何函数/类名含价格/余额/资金词。

**验收（F70）**：整库 dump 后全文搜索不到：原始正文标记、任何字段值/原文件名、完整 `data_ref`、任何主密钥/口令 hex；递归收集 dump 的全部键后与 `FORBIDDEN_CONTENT_KEYS | FORBIDDEN_MONEY_KEYS` 交集为空；每条记录键 ⊆ 白名单键集合。
覆盖用例：`test_dump_carries_only_metadata_digests_and_no_content`、`test_rejects_content_key_material_and_mapping_fields`、`test_store_persists_and_dump_contains_no_forbidden_key`、`test_http_full_flow_and_dump_has_no_content`。

---

## 3. 登记：只认签名信封

登记只能以交易信封（`dsai-trade-envelope/1`）为凭：`POST /listings`、`POST /demands`、`POST /deals`，请求体 `{"envelope": <信封>}`。`_verified_payload` 先 `verify_envelope` 验签（失败 →「信封校验失败: …」），再核 `kind`（不符 →「信封类型不符: 期望 …」），**只信 `sender_did`，不采信载荷自报的身份**：

- 挂牌：`seller_did` 必须为空或等于 `sender_did`，否则拒「挂牌 seller_did 与信封签名来源不一致」；`listing_id` 非空；状态只接受 `open`（或空，视为 open）与 `withdrawn`；
- 需求：`buyer_did` 必须为空或等于 `sender_did`，否则拒「需求 buyer_did 与信封签名来源不一致」；`order_id` 非空；状态同上；
- 成交：`match` 信封，`sender_did` 必须是 `seller_did` 或 `buyer_did`，否则拒「成交事件只能由当事一方登记」。

**幂等、冲突与撤回**：

- 同 ID 同内容重复登记 → `{registered: false, duplicate: true, …}`（幂等，不生成第二条存储记录）；
- 同 ID 已被**另一个授权方**登记 → 拒「挂牌 ID 已被其他授权方登记」；
- **撤回** = 由本人发送同一 ID 且 `status: "withdrawn"` 的签名信封（CLI：先本机 `trade market withdraw` / 撤单，再 `publish` 重发；也可导出撤回信封）。目录只置 `withdrawn_at`，此后 `browse`（除非 `include_withdrawn=true`）与 `refer` 均不出现；撤回一个从未登记过的 ID → 404；他人撤回 → 拒；
- 目录不推进业务状态机（`matched` / `granted` 只属于本机 `MarketPlatform`）；目录侧状态只有 `open` 与 `withdrawn`；
- 目录登记**不替代**本机合规审查与两次审查（T2/T4）：信封是用户在本机走完流程后导出的产物；目录只校验合法性与来源，不派生分类（分类由本机 vault 派生，目录只校验枚举与 `critical` 拒绝）；
- 错误模型：`DirectoryRejected(message, code="E_DIRECTORY_REJECTED", status=400/404)`；`DirectoryUnreachable`（连接失败/超时/非目录响应）；CLI 映射 `E_DIRECTORY_REJECTED` → 退出码 6，`E_DIRECTORY_UNREACHABLE` → 退出码 1，404 → `E_NOT_FOUND`。

---

## 4. 条件引荐（F65）

**单一判定来源**，目录不另写一套撮合规则：

- `market.compatible(listing, order)`：R1–R7 纯函数，返回**全部**不相容原因（`unsatisfied`）与已满足项（`satisfied`）；不排序、不取第一条。
- `market.candidate_listings(order, listings)`：候选范围纯函数（从 `MarketPlatform._candidates` 抽出）：需求定向 `listing_id` 时只看该挂牌（域不匹配也照例由 `compatible` 判）；否则按 `schema` 过滤；无 `schema` 且无 `domain` 不猜测、返回空；双方 `domain` 均非空且不等时跳过。`MarketPlatform._candidates` 已改为委托同一函数。

**路由**：

- `GET /refer?order_id=<需求ID>`：需求存在且 `open` → 对全部 `open` 挂牌取候选并 `compatible` → 返回命中项公开投影 + `satisfied` 列表 + `count`；`for: "demand"`；
- `GET /refer?listing_id=<挂牌ID>`（挂牌须 `open`）：分别以每条 `open` 需求为需求方判定，返回命中的需求；`for: "listing"`；
- `order_id` 与 `listing_id` 必须且只能给一个，否则拒；对象不存在 → **404**（不返回空列表假装正常）；
- 只读：不改任何状态、不写成交、不扣次数、不入审计、不建匹配关系；无排序、无评分、无价格；
- 命中多条返回全部（按登记顺序），由人自己选——**没有「最优」**；
- 返回字段已裁剪：不含 `data_ref`（只给 `ref8`）、不含 `description` / `necessity` 正文、不含任何条目正文或密钥；包含元数据、披露规格/期望披露规格（`disclosure` / `wanted_view`——这本来就是可授条件与需求声明，被引荐与浏览时可见）、摘要（`disclosure_digest`、`proof_digest`、`wanted_view_digest`）与 `satisfied`。

**不自动撮合**：目录只说「谁与谁条件相容」，受理、签发与交付仍由当事人在本机终端/界面人工确认。

---

## 5. 成交事件

- `POST /deals` 以 `match` 信封登记；载荷必须带 `credential_id`（缺失 →「成交事件须带授权凭证 ID」）；`listing_id / order_id / seller_did / buyer_did` 必填；`sender_did` 须为 seller 或 buyer；
- `trade_type` 默认 `lease`（`copy` 拒）；`purpose ∈ PURPOSES`；`terms` 走 `validate_terms`；`view_digest` 可选 str；
- `deal_id` 可由信封提供，否则 `_deal_id(listing_id, order_id, credential_id) = "deal_" + sha256("lid|oid|cid")[:16]`；同 ID 重复 → `{registered:false, duplicate:true, …}`；
- 记录只存条款、用途、凭证 ID、视图摘要与时间——**无金额、无正文**；
- **目录不校验凭证本体与撤销状态**（它没有凭证台账与服务端密钥，也不签发凭证），成交事件是公告而非结算，也不是「凭证有效」的证明；凭证有效性仍由 `LeaseManager` / `DeliveryService` 在 T4 链路上判定；
- CLI `trade directory deal <挂牌ID> <需求ID> --credential <凭证ID> --url <URL>`：只在本机挂牌/需求存在、条件相容且本机为当事一方时构造 `match` 信封；否则拒（不会替别人的成交盖章）。

---

## 6. 「不定价、不托管资金」的代码化（F71）

- 路由全集只有 5 条（`DIRECTORY_ROUTES`），其余一律 404——包括 `/price`、`/balance`、`/deposit`、`/payment`、`/settle`、`/clear`、`/payout`、`/credits`（测试逐一请求并断言 404）；
- 字段入口按 `FORBIDDEN_MONEY_KEYS` 拒收（顶层与嵌套都扫；`terms` 夹带 `amount` / `currency` 同样拒）；
- `GET /health` 返回 `{ok, service, listings, demands, deals, pricing: false, custody: false}`；
- 存储记录无任何金额字段（键 ⊆ 白名单）；测试对 `directory.py` 做 AST 检查，函数/类名不含 price / amount / balance / currency / deposit / payment / settle / escrow / credit 等词；
- **明确不提供**：代收、代付、代扣、保证金、发票、结算、退款、支付通道接入、争议仲裁（无资金即无退款争议）。

---

## 7. 威胁模型：被完全攻破会得到什么

假设目录存储、进程、内存全部被攻击者掌控：

| 攻击者得到 | 攻击者得不到 |
|---|---|
| 挂牌/需求元数据（分类、领域、用途、期限、次数、条款、数据量、标签、时间）；DID（买卖双方伪匿名标识）；`ref8`（密文引用前 8 位）；`disclosure_digest` / `proof_digest` / `wanted_view_digest`（单向摘要）；`credential_id`（**引用**，不是可用凭证）；成交条款与时间；`satisfied` 条件判定结果 | 任何条目正文或字段值；密文、主密钥、密钥分片、种子、私钥；可逆脱敏/重标识映射；DID 之外的明文身份；凭证本体（本期不存）；签发凭证的能力；替他人签发/延期/撤销凭证的能力（I7：目录无主权者密钥，信封签名可验不可伪造） |

**如实标注的残留暴露：**

- **存在性与条件本身是公开的**（否则无法被引荐）：开放挂牌揭示了「有这样一个数据方，愿意按这些条件授权」；分类、领域、数据量、用途限制与条款也可见；
- **DID 可关联**：伪匿名不是匿名，同一 DID 的挂牌/需求/成交可被串起来；
- **`description` / `necessity` 虽不落盘**，但请求体在处理时会短暂存在于服务进程内存与（若走网络）链路上；HTTP 明文——回环之外的局域网内可被旁观/篡改（篡改会被信封验签拒收，但元数据可读）；
- **同机/同网恶意进程**可访问目录端口或直接改 `directory.json`（本地文件无签名保护；目录本身不是可信时间戳/存证）；
- **拒绝服务与选择性展示**：目录可由运营者停掉或投放偏置，但不具备替人成交或签发的能力；
- **不中继交付**：目录即使被完全掌控，买方仍只能从卖方 `DeliveryServer` 按凭证取得视图，目录上没有任何条目密文或交付路由。

---

## 8. 风险 1 回答：第一批供需从哪来

> 规划 §8 风险 1：**无价格 → 需求方凭什么来**。没有价格，撮合目录的冷启动比交易平台更难；现实驱动力只剩「我需要的这种数据，别处拿不到」。这是产品问题不是技术问题，T5 立项前必须先回答。

**回答：第一批供需来自「本来就要做这件事的熟人/协作体」，不来自公共陌生人市场。本产品不建官方公共目录。**

| 问题 | 回答 |
|---|---|
| 买方凭什么来？ | 凭「这种数据我别处拿不到，且买副本不被允许/对方也不愿给」。只有已经认识持有方、或身处同一协作体的人，才会为一次**授权**而不是一次**购买**而来。目录不承诺给陌生人发现新数据。 |
| 卖方凭什么来？ | 卖方本来就有明确的授权对象候选（同事、合作方、家人、上下游），缺的是把「按什么用途、期限、次数、披露粒度的条件」一次讲清并让对方看到条件相容。目录把原本口头/邮件反复确认的条款变成可浏览的元数据。 |
| 第一批场景 | ① 家庭/亲密关系内的健康、账目等授权分析；② 同一课题组/科室/项目/多中心研究的协作数据授权（受 `sensitive` 从严档约束，只走 aggregate/model_update）；③ 同一供应链/合同协作方的定期数据授权（只出受限视图/结果）。这三类共同点：当事人本就互认、需求本就存在、数据拿不到副本、条件比价格更重要。 |
| 启动动作（代码上） | 记录起点是用户**本机 `trade market` 里已有的 `open` 挂牌/需求**：`trade directory publish listing/demand` 用本机签名信封登记到**自己或团队起的目录**；或 `trade envelope export` 发给对方由对方带上目录。**不为目录新造数据，也不设「注册引流」**。 |
| 成功判据 | **不是交易量 / GMV / 用户数**，而是「一对本来就认识的协作方在目录里对上条件，并沿 T4 在线交付或离线 bundle 完成一次授权」。如果目录是空的，说明这组人还没有「别处拿不到」的需求——这是正常的，不补贴、不地推、不设价格激励。 |
| 如何避免空转 | ① 自托管小范围部署（默认回环、`--lan` 仅信任局域网），**没有需要长期运营的空公共目录**；② 不设官方目录入口，目录是用户带来的工具而非平台流量池；③ 条件引荐只对有本机既有挂牌/需求的人生效，先有「要授权的双边关系」后有目录。 |
| 边界外（不属 T5） | 若将来要**公网公共目录**或**自动撮合**，须另立边界修订并单独评估风险（流量运营、滥用、合规责任），不借 T5 悄悄扩张。 |

**结论**：冷启动问题不是靠价格解决，而是靠**把目标用户缩小到「已有双边授权需求的人」并在产品边界上放弃公共陌生市场**来消解。目录只在用户自己起的小范围里服务既有的下一步动作；它不是获客产品，也不以「热闹」为成功标准。

---

## 9. 明确不做（硬边界）

| 项 | 归属 / 原因 |
|---|---|
| 价格 / 余额 / 充值 / 提现 / 托管 / 结算 / 支付通道 | **永不**（I3；无货币）；目录侧无任何此类路由与字段 |
| 副本买断（`copy`） | **永不**（I2）；目录登记拒 `copy`，信封导入也拒 |
| 自动撮合（无人工确认） | 未立项；须先有公共目录与治理，不属 T5 |
| 目录签发、延期、撤销凭证 | 禁止（I7）；目录无主权者密钥，只有 `credential_id` 引用 |
| 存凭证本体 / 私钥 / 主密钥 / 分片 / 可逆映射 | **永不**；入口禁词 + 白名单构造 |
| 存条目正文 / 字段值 / 完整 `data_ref` | **永不**；只存 `ref8` 与摘要（F70） |
| 账号、注册、登录、中心身份 | 不提供；只靠 DID 签名信封 |
| 公网托管 / NAT 穿透 / 中继 | 不做（沿用 T4 F69 口径：仅回环/信任局域网） |
| 内置 TLS、远程撤销推送、实时同步 | 本版不做；靠局域网边界 + 信封签名 + 下一次请求校验（Q4 延续） |
| 数据质量评级 / 信誉分 / 争议仲裁 | 不属 T5（无资金即无退款争议） |
| 跨设备联邦、隐私计算产品化 | T6（不属目录；已另立 `docs/trading-federation-boundary.md`） |

---

## 10. 落地与验收记录（2026-12-19）

- 新增/改动：
  - `dsai/trading/directory.py`（1183 行）：`DirectoryService`、`DirectoryServer`、`DirectoryClient`、`DirectoryRejected` / `DirectoryUnreachable`、字段禁词与白名单、HTTP 路由与持久化；
  - `dsai/trading/market.py`：新增纯函数 `candidate_listings(order, listings)`，`MarketPlatform._candidates` 委托同一实现；
  - `dsai/trading/__init__.py` 导出目录 API；
  - `dsai/cli.py`：`trade directory serve / status / publish / browse / refer / deal / deals`；
  - `dsai/cli_contract.py`：`E_DIRECTORY_REJECTED → 6`、`E_DIRECTORY_UNREACHABLE → 1`（404 走 `E_NOT_FOUND`）。
- 测试：`tests/test_directory.py` **14 项全过**：
  - 存储侧 9 项（dump 只含元数据与摘要；正文/密钥/映射键逐个拒收；货币键逐个拒收 + 无价格面无价格函数名；篡改/冒名/类型不符拒收；非法元数据拒收且不落库；幂等/撤回/未登记撤回 404；R1–R7 引荐返回全部且不排序、逐类不相容命中 0；成交事件仅当事方 + 必带 `credential_id` + 无金额；持久化恢复 + dump 键集无禁词）；
  - HTTP/CLI 侧 5 项（全流程 + dump 断言；拒收 + `/price` 等 8 路由全 404；停止后不可达；CLI 全命令流 + 契约码 + 冒名拒；`serve --once` 与 `/health` 轮询、`/health` 不计入 `served`、关闭后不可达）。
- 回归：全量 `1163 passed + 1 skipped`；`tests/smoke_cli.py` 83/83。
- 复现（本机回环）：
  ```sh
  dsai trade directory serve --port 8777 --store /tmp/directory.json --ttl 300
  dsai --json trade directory status --url http://127.0.0.1:8777
  dsai trade directory publish listing <挂牌ID> --url http://127.0.0.1:8777
  dsai --json trade directory browse --url http://127.0.0.1:8777 --purpose analysis
  dsai --json trade directory refer --url http://127.0.0.1:8777 --demand <需求ID>
  dsai trade directory deal <挂牌ID> <需求ID> --credential <凭证ID> --url http://127.0.0.1:8777
  dsai --json trade directory deals --url http://127.0.0.1:8777
  ```
- 验收逐条对照：
  - ✅ **目录整库 dump 后全文搜索搜不到任何用户数据正文**（`test_dump_carries_only_metadata_digests_and_no_content` / `test_store_persists_and_dump_contains_no_forbidden_key` / `test_http_full_flow_and_dump_has_no_content`）；
  - ✅ **模拟被完全攻破，攻击者只得到密文引用、凭证 ID 与元数据**（见 §7；凭证本体与密钥根本不入库）。

---

## 11. 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| V1.0 | 2026-12-19 | 初版：T5 立项边界定稿并落地。定死目录形态（`dsai-directory/1`，自托管、默认回环、`--lan` 仅信任局域网、`--ttl`/`--once`、单文件存储）；存/不存白名单与字段禁词（F70）；签名信封登记与撤回（F64）；复用 R1–R7 的条件引荐（F65）；成交事件只记条款与凭证 ID；无价格/无资金入口（F71）；威胁模型与全破结论；**回答风险 1：第一批供需来自既有双边协作关系，不建公共目录**。 |
