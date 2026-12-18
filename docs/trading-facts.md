# 交易期事实表

> 适用版本：v1.1.0 已发布代码 + T1/T2/T3/T4/T5/T6 工作区改动（拟 v1.2.0/v1.3.0/v2.0/v2.x，未发版）　|　更新：2026-12-19
> 上游：`docs/trade-model.md`（V1.0 模型）、`docs/trading-delivery-plan.md`（V2.6 规划）、`docs/trade-protocol.md`（协议：`dsai-bundle/1` + `dsai-delivery/1` + `dsai-trade-envelope/1` + `dsai-directory/1` + `dsai-federation/1`）、`docs/trading-directory-boundary.md`（目录边界 V1.0）、`docs/trading-federation-boundary.md`（联邦边界 V1.0）、`docs/security-boundary-facts.md`（安全边界事实源）
>
> 这张表是交易期口径的**事实源**。目标不是把承诺写得更大，而是让每条主张都能落到
> 一个具体函数、一条可复现命令上；第三方可按「如何验证」逐行复查。
> 每行代码落点写作 `文件:函数`（相对仓库根，省略 `dsai/trading/` 前缀时在文中注明）。

状态说明：

- **代码强制**：本仓库实现会直接允许、拒绝或签名绑定，有测试或命令可复核。
- **有条件成立**：依赖调用方、密钥强度、操作系统、对方实现或用户操作。
- **不成立**：常见但超出当前实现的推断，不应对外宣称。

## 一句话版本

**交易的对象不是数据也不是价格，而是「一次可撤销、有上限、带披露规格的取用权」（Grant）。**
本机已能跑通「预检 → 合规审查 → 挂牌 Offer → 条件匹配 → 成交前复审 → 签发 Grant → 成交记录」
闭环，并支持 `--json` 与退出码契约；T4 起增加**双主体真实链路**：临时在线交付端点
（`dsai-delivery/1`，仅局域网/回环）、签名交易信封（`dsai-trade-envelope/1`）、跨端核销与
只装受限视图的离线 bundle（`dsai-bundle/1`）；T5 起增加**自托管授权撮合目录**（`dsai-directory/1`，
默认仅回环、`--lan` 仅信任局域网）：只收签名元数据与披露摘要、复用 R1–R7 做条件引荐、不存正文与密钥、
无价格/资金入口。**第一批供需来自既有双边协作关系，不建官方公共目录**（边界文档 §8）。T6 起增加**跨设备联邦**
（`dsai-federation/1`，默认仅回环、`--lan` 仅信任局域网）：数据方起临时端点，受权方持 Grant 请求一次本地更新，
只传 `{weights, bias, n}`（夹带原始数据字段即拒），聚合样本数低于披露阈值（`min_group ≥ 20`）拒绝输出。
**仍不成立的边界**：没有自动撮合、没有资金/托管/结算、没有官方公共目录与公网托管、不做 NAT 穿透/中继、
没有跨设备实时撤销推送、目录成交事件不是结算或凭证有效性证明；SMPC / FHE 仍后置；联邦权重本身可能记忆个体，
不等于匿名化；交易期各端点均不内置 TLS（回环/信任局域网明文 HTTP）。

---

## 1. 交易对象与交付物

| 主张 | 状态 | 事实与边界（代码落点） | 如何验证 |
|---|---|---|---|
| 交易的是可撤销取用权（Grant），不是数据或副本 | **代码强制** | 交易类型只剩 `lease`：`constants.py:TRADE_TYPES`、`constants.py:RETIRED_TRADE_TYPES`；成交记录只存凭证 ID / 条款 / 披露摘要，不存正文：`market.py:DealRecord`、`market.py:grant_record`。 | `grep -n "TRADE_TYPES" dsai/trading/constants.py`；`tests/test_market.py::TestOffer::test_listing_has_no_price_field`。 |
| 「可以买断一份数据副本（copy）」 | **不成立，且永不提供** | `compliance.py:review` 遇 `RETIRED_TRADE_TYPES` 直接拦；`market.py:MarketPlatform.list` / `bid` 拒 `copy`；CLI `trade review --type copy` 与 `trade broker demo --type copy` 返回 `E_TRADE_FORBIDDEN`（退出码 6）：`cli.py:_trade_review`、`cli.py:_trade_broker_demo`。 | `dsai --json trade review <ref> --type copy; echo $?` 应为 6；`grep -rn "TRADE_COPY\|settle_copy" dsai/` 应无命中。 |
| 「交易有价格 / 货币 / 余额 / 充值提现」 | **不成立，且永不提供** | 不设货币：对价只是条款（`reciprocal`/`attribution`/`grant`/`none`）。`lease.py:validate_terms` 遇到 `amount`/`currency` **直接报错**而非忽略；`market.py:Listing`/`Order`/`DealRecord` 无金额字段；CLI `--amount` 按参数错误退出 2：`cli.py:_trade_lease`。 | `dsai trade lease <ref> --to <did> --purpose analysis --amount 10; echo $?` 应为 2；`grep -n "currency\|amount" dsai/trading/market.py` 应无命中（仅 `lease.py` 的拒绝分支）。 |
| 凭证能力是「读条目」（`read`） | **不成立；签发即 `compute`** | `lease.py:TRADE_CAPABILITY = "compute"`，`lease.py:LeaseManager.issue` 默认 `cap=["compute"]`；`lease.py:LeaseManager.verify` 默认 `require_cap=compute`。`read` 的语法会诱导实现者开一条读条目字节的路。 | 签发一张 Grant 检查 `saved["cap"] == ["compute"]`；`tests/test_cli_noninteractive.py::test_trade_lease_issues_compute_capability`。 |
| 「拿到 Grant 就等于拿到了按规格生成的视图」 | **代码强制（限在线端点 / 离线 bundle 导出路径）** | T4 落地执行路径：`delivery.py:DeliveryService.handle_request` 验签/撤销/exp/次数/`compute`/view 一致性后，`disclosure.py:judge_view` 判定 → `delivery.py:execute_view` 本地执行视图（`record_view` 白名单 + transform；`aggregate` 按 `min_group` 抑制 + 可选 DP；`model_update` 特征均值 + 可选 DP）→ 返回端到端加密结果；`cli.py:_trade_export_bundle` 离线路径同样「先判再执行」。**边界**：端点须可达（仅回环/局域网，无 NAT 穿透/中继）；`channel=offline` 凭证不走在线端点；非 UTF-8/空内容/二进制无法生成视图。 | `tests/test_delivery.py::TestExecuteView`、`TestOnlineAcceptance`；`grep -n "execute_view\|judge_view" dsai/trading/delivery.py`。 |
| 「凭证验签通过 = 有权做这件事」 | **有条件成立** | `lease.py:LeaseManager.verify` 默认要求 `compute` 能力（`capability.py:CredentialVerifier._verify_single` 校验 `require_cap`），并依次验签、撤销、期限、次数；T4 跨端入口 `delivery.py:DeliveryService._handle_locked` 与离线 bundle 导出 `cli.py:_trade_export_bundle` 均要求 `compute`（`cap=["mutate"]` 被拒并写 refused 回执）。**边界**：裸 `CredentialVerifier(require_cap=None)` 仍只验结构，调用方不传要求能力就会放过 `cap=["mutate"]`。 | `tests/test_trading.py` 的 `require_cap` 用例；`tests/test_delivery.py::TestCrossEndpointRevocationAndLimits::test_missing_view_capability_and_channel_rejected`。 |
| 「撤销会把对方手里的东西收回来」 | **不成立；在线下一次请求立即被拒（离线包不可召回）** | 撤销写本机撤销表（`lease.py:LeaseManager.revoke` → `capability.py:RevocationRegistry.revoke`）与台账 `revoked` 事件；同一身份的另一实例/进程通过 mtime 重读立即生效（`lease.py:LeaseManager._reload_if_changed`、`capability.py:RevocationRegistry._reload_if_changed`）。**在线**：撤销后下一次请求在入口即拒并写 `refused` 回执（不消耗次数）；**离线副本**：已落地的包无法召回，撤销只约束后续（`trade-protocol.md` §11、`trading-phase-boundary.md` §6.7）。**边界**：不推送撤销通知（Q4）；不删除对方已收到的文件/导出明文/备份。 | `tests/test_delivery.py::TestCrossEndpointRevocationAndLimits::test_revoke_immediately_refuses_next_request_and_writes_receipt`；撤销后本机 `verify` 返回 False。 |
| 「撤销后连拒绝都不会留痕」 | **不成立（撤销后拒绝也写回执）** | 本机：`lease.py:LeaseManager.verify(record_refusal=True)` 失败时写 `refused` 事件；跨端：`delivery.py:DeliveryService._refuse` 一律调用 `LeaseManager.record_refusal` 写 `refused` 回执（`receipt_id`/`grant_id`/`seq`/`decision:refused`/`reason`）并写 `LEASE` 审计 `event:"refused"`，且不消耗次数。仅对本机台账在案的凭证写回执：`LeaseManager.has_credential` 为假时不写。 | `tests/test_broker.py::TestLedgerEvents::test_revoked_attempt_records_refused`、`tests/test_delivery.py::TestCrossEndpointRevocationAndLimits`。 |

---

## 2. 披露规格与合规审查

| 主张 | 状态 | 事实与边界（代码落点） | 如何验证 |
|---|---|---|---|
| 披露规格只有三类 kind，没有第四类 | **代码强制** | `disclosure.py:VIEW_KINDS = (record_view, aggregate, model_update)`；未知 kind 在任何入口都被拒：`disclosure.py:judge_view` 先判 `unknown_kind`，`lease.py:validate_view_spec_shape` 在签发、`market.py:MarketPlatform.bid` 在需求登记时校验。 | `tests/test_disclosure.py::TestViewKinds`；`tests/test_trading.py::TestLease::test_view_spec_unknown_kind_rejected`。 |
| 直接标识符可以靠打码进入视图 | **不成立（永不进视图）** | `disclosure.py:DIRECT_IDENTIFIERS`（姓名/手机/身份证/邮箱/住址/生日/银行卡/经纬度/IP 等）命中即 `direct_identifier` 失败；判定在 `disclosure.py:judge_view`，`disclosure.py:set_disclosure_class` 同时把含直接标识符的视图标为 `illegal`。**不是打码问题，是不该进视图**。 | `tests/test_disclosure.py::TestDirectIdentifiers`、`TestRecordView`。 |
| 非 public 的逐条视图可以不脱敏直接给 | **不成立（须带 transform）** | `disclosure.py:judge_view` 对非 public 的 `record_view` 要求每个字段带 `transform`（Offer 声明为 `non_sensitive_fields` 的除外），否则 `transform_required`。 | `tests/test_disclosure.py::TestRecordView::test_transform_required`。 |
| 聚合结果可以任意细分 | **不成立（`min_group ≥ 20`）** | `disclosure.py:MIN_GROUP_FLOOR = 20`，`judge_view` 要求 `aggregate.min_group ≥ 20` 且不超过可用行数（`available_rows`）；`market.py:_normalize_offer` 默认写入 20，Offer 可调高不可调低。 | `tests/test_disclosure.py::TestAggregate::test_min_group_floor`；`tests/test_market.py::TestOffer::test_valid_list_normalizes_defaults`。 |
| sensitive 可以按普通 lease 授权 | **不成立（从严档，缺一即拒）** | `compliance.py:_review_sensitive`：`limit ≤ 10`（`SENSITIVE_MAX_USES`）、`ttl ≤ 720h`（`SENSITIVE_MAX_TTL_HOURS`）、禁止 `modeling`、`training` 必须 `limit=1`（逐次确认）、**必须给出披露规格**且只能 `aggregate`（analysis）或 `model_update`（training）；`disclosure.py:judge_view` 对 sensitive 强制 DP 且 `ε ≤ 1.0`（`SENSITIVE_EPSILON_MAX`）、直接标识符与 `record_view` 全拒（`disclosure.py:_MATRIX`）。`critical` 连授权都禁：`compliance.py:review`、`market.py:MarketPlatform.list`。 | `tests/test_trading.py::TestSensitiveStrict`、`tests/test_cli_noninteractive.py` 交易段。 |
| 分类可以申报（填 `public` 就绕过矩阵） | **不成立（由 vault 派生、不接受申报）** | `disclosure.py:derive_classification` 从条目元数据取最高档；`claimed_matches` 把申报值只当比对（未申报视为不冲突，申报不一致即拒）。三处落地：`compliance.py:ComplianceReviewer.preflight`（预检）、`compliance.py:ComplianceReviewer.review`（审查用派生值）、`market.py:MarketPlatform.list`（挂牌）。CLI `--claim` 申报不一致 → `E_TRADE_BLOCKED`（6）。 | `tests/test_market.py::TestOffer::test_classification_derived_from_vault`、`tests/test_cli_trading.py::TestCliMarket`（`--claim public` 被拒）、`tests/test_broker.py::TestPreflight`。 |
| 任何条目都能挂牌 | **不成立（可交易性预检 F06）** | `compliance.py:ComplianceReviewer.preflight` 拒绝：条目不存在或已销毁、同步墓碑在案（`vault.list_tombstones`）、出站策略 `never`、媒体条目缺 `media_meta`（`compliance.py:_is_media_without_meta`，audio/video schema 或 mime）、分类申报不一致。`broker.py:prepare_listing` 先预检再审查。 | `tests/test_broker.py::TestPreflight`；`dsai trade market offer <never条目>` 应 `E_TRADE_BLOCKED`、退出码 6。 |
| 同一条目可以重复挂牌 | **不成立（F43 提示）** | `market.py:MarketPlatform.list` 检测同一授权方、同 `data_ref`、同交易类型且处于 `open`/`matched` 的既有挂牌，抛出「重复挂牌：…」；撤回后或换授权方可再挂。 | `tests/test_market.py::TestOffer::test_duplicate_listing_rejected`、`test_duplicate_allowed_after_withdraw`。 |
| 成交前不必再审一次 | **不成立（两次审查 F11）** | 挂牌前 `broker.py:prepare_listing` 调 `ComplianceReviewer.review`；成交前 `broker.py:precheck_settlement` 再调一次；`broker.py:settle_lease` 默认（`pre_reviewed=False`）会自己复审，未过即抛 `合规审查未通过` 且不推进状态机。CLI `accept` 先 `precheck_settlement` 再把 `pre_reviewed=True` 传给 `settle_lease`：`cli.py:_trade_market_accept`。**有条件**：直接调 Python API 且显式传 `pre_reviewed=True` 可跳过这次复审，调用方需自担。 | `tests/test_broker.py::TestTwoReviewsAndAudit`、`TestSensitiveStrictFlow::test_settle_rechecks_sensitive_ceiling`。 |
| 审查结论有据可查 | **代码强制写入，可信度有条件** | `compliance.py:_audit` 在每次 `review` 后调 `vault.note_access(ref, "REVIEW", json)`，记 `trade_type/purpose/ttl/limit/passed/blocks/warnings/view_kind/view_digest`，不记明文。**边界**：审计写失败被静默吞掉（`except Exception: pass`，结论仍返回）；审计是本地 SQLite，可被本机管理员改写，不能当对外取证。`compliance.py:can_trade` 默认 `record_audit=False` 防双记。 | `tests/test_broker.py::TestTwoReviewsAndAudit::test_prepare_and_settle_each_write_review_audit`、`tests/test_trading.py::TestSensitiveStrict::test_review_writes_audit_event`。 |
| 「脱敏 / k-匿名 / DP 算过就等于匿名化」 | **不成立** | `anonymize.py:Anonymizer.k_anonymize` / `l_diversity` / `laplace_noise` / `reidentification_report` 只是技术构件的本机实现；是否达到法律意义上的匿名化须法务认定，产品不替用户背书（`trading-delivery-plan.md` P6）。且敏感数据的披露规格判定（`judge_view`）只是事前规则，不等于实际输出已被验证。 | 不对外宣称「已匿名化」；看 `anonymize.py` 与 `docs/trade-model.md` §4.5 边界声明。 |

---

## 3. 撮合、市场与「零知识托管」（§2.2 三处）

| 主张 | 状态 | 事实与边界（代码落点） | 如何验证 |
|---|---|---|---|
| **市场平台**「平台不见明文」 | **代码强制于目录本身；不是交付中继（残留元数据暴露见 §4.3）** | `market.py:MarketPlatform` 仍是**进程内对象**（落本地 `.meta/market.json`），不联网。T4 起唯一交付网络代码是 `delivery.py:DeliveryServer`（临时交付端点，默认绑 `127.0.0.1`，`--lan` 才 `0.0.0.0`）；T5 起目录 `directory.py:DirectoryServer` 是自托管 HTTP 服务（默认 `127.0.0.1`，`--lan` 才 `0.0.0.0`），入口禁词 + 顶层白名单 + 只按白名单构造记录，`ref8` 只存前 8 位，`description`/`necessity`/`proof` 正文不落盘，`DirectoryService.export()` 即整库 dump——**dump 内搜不到任何条目正文**；T6 起 `federated.py:FederationServer` 是联邦临时端点（默认 `127.0.0.1`，`--lan` 才 `0.0.0.0`，只回 `{weights, bias, n}`）。**边界**：目录不是官方托管平台，也不中继交付；元数据（分类、领域、用途、条件、DID、ref8）与摘要对目录可见。 | `grep -rn "socket\|http\|urllib\|requests" dsai/trading/` 只应命中 `delivery.py` / `directory.py` / `federated.py`（无 `requests`）；`tests/test_directory.py`（整库 dump 断言：无正文标记/原文件名/完整 ref/密钥 hex；键集与禁词集无交集；`/price` 等 8 路由全 404）；`tests/test_federated.py::TestFederationHttp`。 |
| 撮合是「价格优先 / 排序 / 竞价」 | **不成立（条件匹配，无排序、无价格）** | `market.py:compatible` 是纯函数，按 R1–R7 判定相容性并返回**全部** `unsatisfied`（不是第一条），不排序；`market.py:MarketPlatform.match` 只发现候选、不改状态；选定由 `select_pair` / `select_match` 推进到 `matched`（会重算 `compatible`）。 | `tests/test_market.py::TestCompatible`（R1–R7 逐条与 `test_returns_all_failures_not_first`）。 |
| 状态机可以随意跳转 | **不成立（转移表约束）** | `market.py:_TRANSITIONS` / `_transition`：`open → matched/withdrawn`、`matched → granted/withdrawn`、`granted → closed`，终态不可逆；`cancel_listing` 拒绝 `granted`；`grant_record` 要求双方均处 `matched` 且 lease 必须带凭证 ID（否则拒绝）。 | `tests/test_market.py::TestMatchAndRecord`（非法转移、重复记录、granted 不可撤回）。 |
| **清算** / 支付 / 结算存在 | **不成立（没有清算，已正名为成交记录）** | `market.py:DealRecord` 只记 `credential_id / terms / purpose / view_digest / recorded_at`；`market.py:MarketPlatform.grant_record` 不含支付、结算或对账文件。原 `clear` 已改名，不设货币，也不做资金托管。 | `grep -rn "def clear\|clear(" dsai/trading/` 应无命中；`tests/test_market.py::TestMatchAndRecord`、`TestPersistence`。 |
| **联邦学习**「数据不出本地即可联合计算」 | **代码强制于联邦协议（数据方端点只输出 `{weights, bias, n}`）；跨设备形态已落地（T6）** | `federated.py:FederationService` / `FederationServer` / `FederationClient`（`dsai-federation/1`）：`FederationService.handle_request` 只返回 `client.local_update()` 的结果经 `_update_to_json` 序列化的 `{weights, bias, n}`，`X`/`y` 只在本机 `FedClient` 内存；`FedServer.fedavg` / `aggregate` / `run_round` 与 `FederationClient.validate_update` 只接受封闭三字段，夹带 `X`/`y`/`data`/`features`/`labels`/`raw` 等未声明字段一律拒；`FedServer` 强制披露阈值 `min_group ≥ 20`（`DisclosureThresholdError`）；握手鉴权见 §4.4。**边界**：链路是明文 HTTP（仅回环/信任局域网）；权重本身可能记忆个体（`model_update` 在模型中仍为 `personal`，不因 DP 降到 `public`）；本实现无 SMPC/FHE；`FederationClient.aggregate` 由收集方在本机离线完成，不存在跨端聚合服务；服务端不自动应用对方权重。详见 `docs/trading-federation-boundary.md`。 | `tests/test_federated.py`（30 项：抓包 wire 只含 `weights/bias/n`、两端落盘无数据标记、低于阈值抛 `DisclosureThresholdError` / CLI `E_DISCLOSURE_THRESHOLD`、DP seed 可复现、并发次数守恒）；`grep -n "FEDERATION_PROTOCOL\|_UPDATE_KEYS\|DisclosureThresholdError" dsai/trading/federated.py`。 |
| 联邦建模的授权校验能隔离数据 | **有条件成立** | `broker.py:TradeBroker.authorize_federation` 校验凭证用途必须为 `modeling`/`training` 且 `LeaseManager.verify(require_cap="compute")` 通过，失败写 `refused` 回执并返回 `receipt`；T6 起扩展传输层：`federated.py:FederationService._handle_locked` 另校验签发方为本机、`channel=online`、`grant_id` 一致，成功后核销写 `delivered` 回执与 `LEASE` 审计 `event:"federated_update"`（拒绝同样写回执且不消耗次数）。它只回答「这张凭证是否允许本次建模取更新」，不控制对方拿到权重后怎么用（可记忆个体），也不构成数据隔离或匿名化保证。 | `tests/test_broker.py::TestFederationAuthorization`、`tests/test_federated.py::TestFederationService`（用途/撤销/过期/通道/能力/签发方/次数用尽/并发守恒）。 |
| 挂牌 / 需求 / 成交「重启就丢」 | **不成立（F41 已落盘）** | `market.py:MarketPlatform._save` 原子写（tmp + replace）到 `store_path`，`_load` 在构造时恢复 listings/orders/deals；CLI 走 `.meta/market.json`（`cli.py:_market_platform`）。**例外**：`trade market demo` / `trade broker demo` 的演示流程用内存 `MarketPlatform()`，不写盘。 | `tests/test_cli_noninteractive.py::test_trade_market_persists_across_processes`（多子进程）。 |
| 平台记录的导出会带明文 | **不成立（零知识记录）** | `market.py:Listing.to_dict` / `Order.to_dict` / `DealRecord.to_dict` 只有 ref、分类、条款、披露摘要与元数据；`market.py:MarketPlatform.export` 明确「不含明文正文、不含货币」。 | `tests/test_market.py::TestPersistence` 与 `TestZeroKnowledge`。 |

---

## 4. 台账、存储与脚本契约

| 主张 | 状态 | 事实与边界（代码落点） | 如何验证 |
|---|---|---|---|
| 台账只有「签发」一条记录 | **不成立（四类事件 F27）** | `lease.py:EVENT_ISSUED / EVENT_DELIVERED / EVENT_REFUSED / EVENT_REVOKED`：`issue` 写 `issued`；`consume` 核销一次并写 `delivered`（含单调 `seq` 与 `remaining`）；`verify(record_refusal=True)` 失败写 `refused`；`revoke` 写 `revoked`。台账落盘为事件数组（`lease.py:_record_event` / `_save_ledger`）。 | `tests/test_broker.py::TestLedgerEvents`。 |
| 活跃列表以内存为准，重启后撤销失效 | **不成立（从事件派生）** | `lease.py:LeaseManager.list_active` 从 `issued` 事件去重派生，排除「撤销注册表在案」或「台账有 `revoked` 事件」的凭证、排除已过期，并附 `remaining`/`delivered`；台账重载后仍正确。 | `tests/test_broker.py::TestLedgerEvents::test_events_persist_and_reload`。 |
| 「校验凭证」会自动扣次数 | **不成立（校验只读，扣次需显式 `consume`）** | `lease.py:LeaseManager.verify` 只判是否还有余量，不写使用计数；`LeaseManager.consume` 才调用 `UsageTracker.consume` 并写 `delivered`。T4 起在线交付（`delivery.py:DeliveryService._handle_locked`）与离线 bundle 导出（`cli.py:_trade_export_bundle`）都在**返回前**核销；但直接调 Python API 的调用方仍可能只 verify 不 consume。 | `tests/test_broker.py::TestLedgerEvents::test_four_event_types`、`tests/test_delivery.py::TestCrossEndpointRevocationAndLimits::test_concurrent_requests_conserve_uses`。 |
| `trade` 子命令不支持 `--json` | **不成立（T2 全子命令接入同一 emit）** | `cli.py:_cmd_trade` 全分支 `return` 结构化字典（`review/lease/leases/revoke/price/anonymize/export-bundle/inspect-bundle/import-bundle/market/broker/fed`），由顶层 `_emit` 统一输出 `--json`；不另写一套输出。 | `dsai --json trade leases \| python -m json.tool`；`tests/test_cli_noninteractive.py` 交易段全程 `run_json`。 |
| 退出码不能区分「合规拒绝」和「参数错」 | **不成立（契约码已补齐 F57）** | `cli_contract.py:_CODE_TO_EXIT`：`E_TRADE_BLOCKED` / `E_TRADE_FORBIDDEN` / `E_NO_VALID_LEASE` / `E_NO_SUCH_LISTING` → `EXIT_POLICY`(6)；参数/输入问题走 `usage_error` → 2；成功 → 0。`cli.py:_opt_val` / `_opt_int` 统一处理缺值与类型错（2）。`trade lease --purpose` 非法是输入问题走 2，不是策略拒绝 6。 | 见下方「验收断言」：一条 shell 只看退出码。 |
| 「退出码 0 就等于已经成交」 | **不成立（0 只表示该命令成功）** | 0 表示命令本身成功：`trade review` 通过是 0（没有签发）；`trade market match` 无匹配也是 0（返回空列表，不是错误）；只有 `trade market accept` 成功返回 0 时才完成复审+签发+成交（失败为 6）。判断是否成交看 `accept` 返回的 `data.deal_id` 或 `data.settled`。 | 对比 `trade review`（0）与 `trade market accept`（0 且含 `deal_id`）的输出。 |
| 界面能签发凭证 | **不成立（界面端点层无签发入口）** | T3 已上线交易视图，但写端点只有 `review / offer / withdraw / demand / accept / cap/revoke`：`ui_server.py:_api_write`、`ui_server.py:_trade_cap_revoke`；没有任何 `/api/write/trade/issue` 路由（请求 404 `E_NOT_FOUND`）。界面上的授权凭证来自终端签发（`trade lease` / `trade fed`）或成交签发（`accept`）；凭证面板只有「撤销」按钮：`ui_web.py:revokeTradeCap`。**边界**：终端 CLI 与本地 Python API 仍可签发，本行只约束 Web UI 暴露面。 | `tests/test_ui_trade.py::TestDemandAcceptAndRevoke::test_revoke_only_and_unknown_is_404`、`test_ui_trade_view_contract_in_static_assets`。 |
| 普通文件路径能直接绕过 vault 校验 | **代码强制于 CLI 入口** | CLI `_trade_*` 先 `vault.get_meta` 判存在（不存在 `E_NOT_FOUND`），再走 `ComplianceReviewer` / `MarketPlatform`；`MarketPlatform.list` 与 `ComplianceReviewer.preflight` 自己也会读 vault 元数据。直接绕过 CLI 用 Python API 时同样受这些校验（它们在库函数里，不在 CLI 层）。 | `tests/test_market.py::TestOffer::test_classification_ref_missing_rejected`；`tests/test_broker.py::TestPreflight`。 |

### 4.1 交易界面（T3）

| 主张 | 状态 | 事实与边界（代码落点） | 如何验证 |
|---|---|---|---|
| 界面会展示视图内容 / 条目明文 | **不成立（界面只出证明与摘要）** | `ui_server.py:_trade_snapshot` 对挂牌剥掉原始 `disclosure`（换成 `disclosure_report{kinds,min_group,dp}`）、对需求剥掉 `wanted_view`（换成 `wanted_view_kind`/`wanted_view_digest`），`_clean_event` 对台账事件剥掉 `view`（换成 `view_kind`/`view_digest`）；`ui_web.py` 只渲染 kind/digest/阈值/DP 档，不渲染任何原始 ViewSpec 或条目正文。 | `tests/test_ui_trade.py::TestTradeSnapshot::test_snapshot_never_exposes_plaintext_or_raw_views`（断言明文、`group_by`、原始键不在快照里）、`test_sensitive_settlement_recheck_blocks_and_keeps_state`。 |
| 合规拦下时界面只显示「失败」三个字 | **不成立（显示具体 blocks / findings）** | `ui_server.py:_trade_offer` 复用 CLI `trade market offer`，拦截时 CLI 抛 `E_TRADE_BLOCKED` 并带 `details={passed:false, blocks, warnings, findings}`，`_error_payload` 原样回传 `error.details`（HTTP 403）；`_cmd` 把 `CliError.details` 透传成 `ApiError.details`；`ui_web.py:tradeResultBox/tradeErrBox` 逐条列出 blocks / findings / warnings。 | `tests/test_ui_trade.py::TestReviewAndOffer::test_offer_blocked_has_details_and_creates_no_listing`、`TestTradeHttpFlow`（真 HTTP 403 带 `details.blocks`）。 |
| 界面被合规拦下后仍然可以挂牌（有逃生按钮） | **不成立（无绕过按钮，服务端也拒）** | 静态资产断言 `仍然挂牌` 字样不存在于 `ui_web.py`；合规拦截只渲染 `tradeErrBox`，不注入任何覆盖按钮；服务端 `_trade_offer` 只有通过 `prepare_listing`（`passed=true`）才会写入挂牌，测试断言拦截后 `counts.listings == 0`。 | `tests/test_ui_trade.py::test_ui_trade_view_contract_in_static_assets`、`TestReviewAndOffer::test_offer_blocked_has_details_and_creates_no_listing`。 |
| 界面可挂牌列表会混入 `never` 条目 / 给不出原因 | **不成立** | `ui_server.py:_trade_snapshot` 对每个条目调用 `ComplianceReviewer.preflight(ref)`（`compliance.py:ComplianceReviewer.preflight`），`tradable` 为真进 `tradable_items`，否则进 `blocked_items` 并附 `blocks`（`never` → 「出站策略为 never，不能挂牌…」）。 | `tests/test_ui_trade.py::TestTradeSnapshot::test_tradable_and_blocked_with_reasons`、`TestTradeHttpFlow`。 |
| 受理需求不需要显式确认 / 复审失败也会推进状态机 | **代码强制** | `ui_server.py:_trade_accept` 要求 `confirm is True`，否则 400 `E_CONFIRM_REQUIRED`；随后走 CLI `trade market accept`：先 `broker.precheck_settlement`，失败抛 `E_TRADE_BLOCKED`（403 + `details`）且**不调用** `select_pair`/`settle_lease`，状态保持 `open`；成功后 `settle_lease` 写 `LEASE` 审计并记录成交。 | `tests/test_ui_trade.py::TestDemandAcceptAndRevoke::test_accept_requires_confirm_and_writes_lease_audit`、`test_sensitive_settlement_recheck_blocks_and_keeps_state`。 |
| 界面撤销未知凭证会假装成功 | **不成立** | `ui_server.py:_trade_cap_revoke` 只认本机台账 `issued` 事件里的凭证 ID：找不到或前缀多义 → 404 `E_NOT_FOUND`「本机台账里没有这张授权凭证」；缺确认串或与凭证 ID 不匹配 → 400 `E_CONFIRM_REQUIRED`；成功后走 `trade revoke` 写 `revoked` 台账事件并返回 `{revoked: cap_id}`。 | `tests/test_ui_trade.py::TestDemandAcceptAndRevoke::test_revoke_only_and_unknown_is_404`、`TestTradeHttpFlow`。 |
| 界面上的每步操作无审计可查 | **代码强制写入（审计库可信度有条件）** | `dsai/trading/audit.py:record_event` 统一写摘要到 `access_log`（不含明文；写失败静默返回 `False`，不中断业务）；`compliance.py:_audit` 写 `REVIEW`；`market.py:MarketPlatform.list/cancel_listing` 写 `LIST`（`event:list/withdraw`）；`broker.py:TradeBroker.settle_lease` 写 `LEASE`（`event:settle`）；`cli.py:_trade_lease` / `_trade_fed` 写 `LEASE`（`event:issue`）。**边界**：审计是本地 SQLite，可被本机管理员改写/删除，不能当对外取证（与 §2 审查行同一口径）。 | `tests/test_ui_trade.py::TestTradeHttpFlow`（真 HTTP 每步查 `audit_log` 有 `REVIEW`/`LIST`/`LEASE`）、`tests/test_cli_trading.py::TestCliMarket::test_cli_trade_audit_review_list_lease`。 |
| 界面凭证的剩余次数 / 撤销状态可能算错 | **有条件成立（按本机台账派生）** | `ui_server.py:_trade_snapshot` 从 `LeaseManager.list_events()` 的 `issued` 事件去重派生凭证，`delivered=lm.usage.used(cid)`、`remaining=max(0,limit-delivered)`（`limit=None` → `None`），`revoked` 取撤销注册表 ∪ 台账 `revoked` 事件，`expired` 按 UTC 比较 `exp`，`active = not revoked and not expired`。T4 起 `LeaseManager` 按台账 mtime 重读，在线交付与离线 bundle 导出的核销都写本机台账，界面可反映本机签发凭证的消耗。**边界**：只反映**本机**台账与计数；不反映对方端拿到离线包之后的使用；不同数据目录/不同设备看不到。 | `tests/test_ui_trade.py::TestDemandAcceptAndRevoke::test_accept_requires_confirm_and_writes_lease_audit`、`test_persistence_across_server_instances`。 |

### 4.2 双主体在线交付、交易信封与离线视图 bundle（T4）

| 主张 | 状态 | 事实与边界（代码落点） | 如何验证 |
|---|---|---|---|
| 在线交付会把条目字节 / 原文给买方 | **不成立（代码强制视图执行 + 端到端加密）** | `delivery.py:execute_view` 只按 `ViewSpec` 算视图（`record_view` 只出白名单字段 + transform；`aggregate` 小分组抑制；`model_update` 只出均值）；`extract_records` 拒非 UTF-8/空；`DeliveryService._handle_locked` 核销后 `_encrypt_result` 用买方 DID 派生的 X25519 公钥临时加密（`esk/epk` + 16B salt + `HKDF-SHA256(info="dsai-delivery/result")` → AES-256-GCM，AAD=`grant_id/receipt_id`）。抓包与两端落盘断言无原文标记/原字段/原文件名。 | `tests/test_delivery.py::TestOnlineAcceptance::test_full_two_party_flow_with_wire_capture`（TCP 代理抓包 + 落盘断言）。 |
| 交付被拒就随便回个错、不写回执 | **不成立** | `delivery.py:DeliveryService._refuse` → `lease.py:LeaseManager.record_refusal` 写 `refused` 回执（`receipt_id`/`grant_id`/`seq`/`channel`/`view_digest`/`decision:refused`/`reason`）并写 `LEASE` 审计 `event:"refused"`，不消耗次数。拒绝原因覆盖：签发方非本机 / 验签失败 / 已撤销 / 已过期 / 次数用尽 / 缺 `compute` 能力 / `grant_id` 不一致 / `channel != online` / 缺披露规格（M3）/ 请求规格与凭证不一致 / 条目不存在或墓碑或 `never` / 视图执行被拒。 | `tests/test_delivery.py::TestCrossEndpointRevocationAndLimits`（4 类拒绝用例）、`TestOnlineAcceptance`。 |
| 并发请求可以让一个 Grant 超发 | **不成立（锁内校验→执行→核销）** | `delivery.py:DeliveryService._lock`（`RLock`）内串行；`lease.py:LeaseManager.consume` 写 `delivered` 并 `seq = 已交付数 + 1`。并发 20 请求打 `limit=10` 恰好 10 `delivered`、`seq 1..10` 无空洞无重复、`limit == delivered + remaining`，另外 10 条 `refused`（次数用尽）各写回执。 | `tests/test_delivery.py::TestCrossEndpointRevocationAndLimits::test_concurrent_requests_conserve_uses`。 |
| 离线 bundle 可以装原始条目密文 | **不成立（导出 + 入站双端校验）** | `bundle.py:export_bundle` 要求每项带 `view_kind ∈ VIEW_KINDS`、`view_digest`（`sha256:…`）、非空 `proof` 且 `proof.reversible is not True`，否则拒写；MANIFEST `items[]` 记 `view_kind`/`view_digest`；`bundle.py:import_bundle` 在收件人/解密前校验每项 `view_kind`/`view_digest`（缺即拒「拒绝把原始条目密文装进 items」的包）。`core/ports.py:IngressPort.review` 对 `reversible=true` 一律拒收（`pii_types` 非空 = 可逆脱敏；为空 = 视图等于原文）。 | `tests/test_delivery.py::TestOfflineBundleViewsOnly`；`tests/test_ports.py::test_rejects_no_pii_reversible_as_raw`。 |
| 在线凭证可以拿去导出离线 bundle（反之亦然） | **不成立（凭证 channel 写进签名 cav）** | `lease.py:lease_channel` 读 cav `channel`；`cli.py:_trade_export_bundle` 只接受 `channel=offline` 且签发方为本机的凭证（在线凭证导出报 `E_TRADE_BLOCKED`，提示重签或走在线端点）；`delivery.py:DeliveryService._handle_locked` 只接受 `channel=online`（离线凭证在线请求被拒「应走离线受限视图 bundle」）。 | `tests/test_delivery.py::TestOfflineBundleViewsOnly::test_offline_bundle_carries_views_only_and_needs_offline_channel`、`TestCrossEndpointRevocationAndLimits::test_missing_view_capability_and_channel_rejected`。 |
| 离线 bundle 导出可以先扣次数再执行视图 | **不成立（consume=False 先判 → 执行 → 核销）** | `core/egress.py:EgressGate.judge(..., consume=False)` / `core/ports.py:EgressPort.judge(..., consume=False)`；`cli.py:_trade_export_bundle` 先判，再 `delivery.py:execute_view_for_ref`，成功后才 `LeaseManager.consume`（视图执行失败不扣额度）。 | `tests/test_delivery.py::TestOfflineBundleViewsOnly`、`TestCrossEndpointRevocationAndLimits::test_tampered_request_view_and_grant_rejected`（`usage.used == 0`）。 |
| 交易信封可以冒名 / 被篡改 / 发给别人也收 | **不成立（签名 + 来源强制 + 收件人比对）** | `envelope.py:build_envelope`/`verify_envelope`（`dsai-trade-envelope/1`，`sig` 覆盖除 `sig` 外全部字段）；`market.py:MarketPlatform.import_envelope` 只信 `sender_did`（`seller_did`/`buyer_did` 不一致即拒；`match` 来源须为当事一方）、收件人不符拒、只收 `open`、拒 `copy`/`critical`/未知披露类型/非法条款；重复导入幂等返回 `duplicate:true`。CLI 只可导出本机挂牌/需求/当事匹配。 | `tests/test_delivery.py::TestEnvelopes`（篡改、冒名、收件人不符、重复、所有权）。 |
| 交付端点默认对公网开放 / 需要 NAT 穿透或中继 | **不成立（仅局域网/回环临时监听）** | `delivery.py:DeliveryServer` 默认绑 `127.0.0.1`；`cli.py:_trade_serve` 只有显式 `--lan` 才绑 `0.0.0.0`；`--ttl`（默认 600s）/`--once` 自动关闭；只有 `GET /health` 与 `POST /delivery`；不做 NAT 穿透、不做中继（`trading-phase-boundary.md` §6.7）。端点关闭后 `DeliveryClient.fetch` 抛 `DeliveryUnreachable` → `E_DELIVERY_UNREACHABLE`（退出码 1），不消耗次数。 | `tests/test_delivery.py::TestOnlineAcceptance::test_cli_serve_once_then_fetch`、`test_full_two_party_flow_with_wire_capture`（停端点后断言）。 |
| 撤销后主动通知受权方 / 跨设备实时同步 | **不成立（Q4：不推送；靠下一次请求被拒）** | 撤销方只改本机撤销表+台账；同机另一进程通过 `lease.py:LeaseManager._reload_if_changed` 与 `capability.py:RevocationRegistry._reload_if_changed` 的 mtime 重读立即生效；受权方下一次请求在 `DeliveryService` 入口即拒并写 `refused` 回执；不推送、不承诺跨设备实时同步、离线副本不可召回。 | `tests/test_delivery.py::TestCrossEndpointRevocationAndLimits::test_revoke_immediately_refuses_next_request_and_writes_receipt`。 |
| 在线交付结果在链路上是明文 | **不成立（端到端加密；元数据可见）** | `delivery.py:_encrypt_result` / `_decrypt_result`：X25519 临时密钥 + HKDF-SHA256 + AES-256-GCM，AAD 绑定 `grant_id/receipt_id`；请求里携带凭证与 `grant_id`、HTTP 头与请求时序/大小可见（`trade-protocol.md` §11）。 | `tests/test_delivery.py::TestOnlineAcceptance`（抓包断言无明文；篡改/错密钥解密失败 → `E_DELIVERY_UNREACHABLE`）。 |
| 界面的「受理需求」可以走在线交付 | **不成立（界面交付走离线 bundle；在线在终端）** | `ui_server.py:_trade_accept` 固定 `--channel offline`；在线交付端点在终端 `trade serve` / `trade fetch`；界面凭证面板只撤销。 | `tests/test_ui_trade.py`（既有交易界面用例全绿）；`grep -n "_trade_accept" -A 12 dsai/ui_server.py`。 |

### 4.3 授权撮合目录 `dsai-directory/1`（T5）

边界与威胁模型全文见 `docs/trading-directory-boundary.md`；风险 1（第一批供需从哪来）的回答见该文 §8。

| 主张 | 状态 | 事实与边界（代码落点） | 如何验证 |
|---|---|---|---|
| 目录只存元数据，不存正文 / 密钥 / 可逆映射 | **代码强制** | `directory.py:FORBIDDEN_CONTENT_KEYS` + `_check_payload`（顶层白名单 `_LISTING_TOP_KEYS` / `_DEMAND_TOP_KEYS` / `_DEAL_TOP_KEYS`）+ `_scan_forbidden`（嵌套递归扫）+ `_normalize_constraints` / `_normalize_disclosure`（未知键拒）；存储记录只按白名单显式构造；挂牌只存 `ref8`（前 8 位）与 `disclosure_digest` / `proof_digest`，`description` / `proof` 正文不落盘；需求 `necessity` 不落盘；`DirectoryService.export()` 即整库 dump。**边界**：自由文本 `description` / `necessity` 在请求处理期间短暂存在于服务进程内存与链路上（不落盘）。 | `tests/test_directory.py::TestDirectoryStorage::test_dump_carries_only_metadata_digests_and_no_content`、`test_rejects_content_key_material_and_mapping_fields`、`test_store_persists_and_dump_contains_no_forbidden_key`、`TestDirectoryHttp::test_http_full_flow_and_dump_has_no_content`。 |
| 目录可以定价 / 有余额 / 充值 / 托管资金 | **不成立，且永不提供** | 无任何价格/余额/托管/结算/支付路由：`directory.py:DIRECTORY_ROUTES` 仅 `/health /listings /demands /refer /deals`，其余（含 `/price` `/balance` `/deposit` `/payment` `/settle` `/clear` `/payout` `/credits`）一律 404；入口 `FORBIDDEN_MONEY_KEYS` 逐键拒收（顶层与嵌套；`terms` 夹带 `amount`/`currency` 拒）；`health()` 固定 `pricing:false, custody:false`；测试 AST 断言 `directory.py` 无价格/余额/资金函数名。 | `tests/test_directory.py::TestDirectoryStorage::test_rejects_money_fields_and_has_no_price_surface`、`TestDirectoryHttp::test_http_rejections_and_no_price_routes`。 |
| 目录被完全攻破就会泄露条目正文 | **不成立（只得到元数据、摘要与凭证 ID 引用）** | 结构使然：正文/主密钥/分片/映射/凭证本体根本不入库（`FORBIDDEN_CONTENT_KEYS` + 白名单构造；凭证只存 `credential_id` 引用）；`ref8` 是密文引用前 8 位，无本机 vault 与密钥无法定位或解密；摘要为 `sha256:…` 单向。**残留暴露（如实）**：开放挂牌的存在性、分类、领域、数据量、用途、条款、披露规格本身可被浏览/引荐（否则无法匹配）；DID 可关联（伪匿名）；HTTP 明文，局域网链路上的元数据可被旁观；同机/同网进程可读取或篡改 `directory.json`；目录可被停掉或选择性展示。 | `docs/trading-directory-boundary.md` §7；`tests/test_directory.py` 上述 dump 用例。 |
| 目录登记可以自报身份 / 冒名 / 篡改信封 | **不成立（验签 + 来源绑定 + 类型核对）** | `directory.py:_verified_payload` 先 `envelope.verify_envelope` 验签再核 `kind`；`register_listing` 要求 `seller_did` 为空或等于 `sender_did`，`register_demand` 要求 `buyer_did` 一致，`record_deal` 要求 `sender_did` 为 seller 或 buyer；`copy` 拒（`RETIRED_TRADE_TYPES`）、`critical` 拒、非法用途/披露规格/条款/未知字段拒；重复登记幂等；撤回须本人同 ID `status:"withdrawn"` 信封，未登记撤回落 404。 | `tests/test_directory.py::TestDirectoryStorage::test_envelope_signature_impersonation_and_kind_rejected`、`test_registration_validation_rejects_bad_metadata`、`test_duplicate_registration_is_idempotent_and_withdraw_works`。 |
| 目录引荐按价格排序 / 只返回第一条 / 另写一套撮合规则 | **不成立（复用 R1–R7，返回全部、不排序）** | `directory.py:DirectoryService.refer` 复用 `market.compatible`（R1–R7，返回全部 `unsatisfied` / `satisfied`）与 `market.candidate_listings`（从 `MarketPlatform._candidates` 抽出的纯函数，同一候选规则）；只返回 `ok` 的项、附 `satisfied`、按登记顺序；只读，不改状态/不写成交/不扣次数；`order_id` 与 `listing_id` 须且只能给一个，不存在对象 404。 | `tests/test_directory.py::TestDirectoryStorage::test_referral_uses_r1_r7_returns_all_compatible_no_ranking`。 |
| 目录可以签发 / 延期 / 撤销凭证，或持有凭证本体 | **不成立（I7；目录不存凭证本体）** | 目录无主权者密钥、无签发/撤销路由；成交事件只存 `credential_id` 引用（`_DEAL_TOP_KEYS` 白名单），不存凭证本体；目录不验签/不查撤销——凭证有效性仍由 `LeaseManager` / `DeliveryService` 判定。**边界**：目录可把成交事件登记成任意 `credential_id` 字符串（公告性质），不构成凭证有效的证明。 | `tests/test_directory.py::TestDirectoryStorage::test_deal_event_requires_party_and_credential_and_no_money`；`grep -n "issue\|revoke" dsai/trading/directory.py` 应无签发/撤销函数。 |
| 目录默认对公网开放 / 可做交付中继 | **不成立（默认回环、`--lan` 仅信任局域网；不中继交付）** | `directory.py:DirectoryServer` 默认 `127.0.0.1`；CLI `trade directory serve` 仅显式 `--lan` 才绑 `0.0.0.0`；`--ttl` 秒到点关闭，`--once` 在第一次成功业务请求后关闭（`/health` 不计）；无账号/注册/登录/TLS；无条目密文与交付路由（交付仍走点对点 `DeliveryServer`）。 | `tests/test_directory.py::TestDirectoryHttp::test_cli_serve_once_and_health_poll`、`test_server_stop_then_unreachable`；`test_cli_directory_flow`。 |
| 目录成交事件就等于结算 / 成交完成 / 凭证有效 | **不成立（公告而非结算）** | `record_deal` 只记 `deal_id / listing_id / order_id / seller_did / buyer_did / credential_id / terms / purpose / view_digest / recorded_at`，无金额、无资金动作、不校验凭证；状态推进（`matched`/`granted`）与签发仍在本机 `MarketPlatform` / 终端。 | `tests/test_directory.py` 成交事件用例（键集 ⊆ `_DEAL_RECORD_KEYS`，dump 无 `amount`/`price`）。 |
| 目录的可用性与公正是被保证的 | **不成立（自托管公告板，非可信基础设施）** | 目录由用户/团队自起（`--ttl`/`--once`/回环），可随时关闭、可选择性展示；`DirectoryService` 无多副本/共识，存储是单机 JSON 文件（原子写但不防本机管理员改写）。**不做**官方公共目录运营（`trading-directory-boundary.md` §8）。 | `tests/test_directory.py::TestDirectoryHttp::test_server_stop_then_unreachable`（停止后即不可达）。 |

### 4.4 跨设备联邦 `dsai-federation/1`（T6）

边界与威胁模型全文见 `docs/trading-federation-boundary.md`；协议细节见 `docs/trade-protocol.md` §15。

| 主张 | 状态 | 事实与边界（代码落点） | 如何验证 |
|---|---|---|---|
| 联邦更新可以夹带原始数据（`X`/`y`/特征/标签） | **不成立（封闭三字段，夹带即拒）** | `federated.py:_UPDATE_KEYS = frozenset(("weights", "bias", "n"))`；`FedServer.fedavg` / `aggregate` / `run_round` 遇 `X`/`y`/`data`/`features`/`labels`/`raw` 等未声明字段抛 `ValueError`（「只接受 weights/bias/n，不得携带原始数据」）；`FederationClient.validate_update` 抛 `FederationRequestError`（「联邦更新含未声明字段」）；**不是忽略后继续**。`weights` 非空有限数值列表、`bias` 有限数值、`n` 为正整数（均非 bool）。 | `tests/test_federated.py::TestDisclosureThreshold::test_updates_with_raw_data_fields_rejected`、`test_validate_update_shape`。 |
| 抓包或对方磁盘能看到参与方的原始数据 | **不成立（抓包 + 两端落盘断言）** | `FederationService._handle_locked` 只返回 `client.local_update(lr, steps)` 经 `_update_to_json` 序列化的 `{weights, bias, n}`；`FederationService` 的请求/响应不含任何 `X`/`y`/数据字段；`FederationClient.fetch` 的 `--out` 落盘键恰为 `{weights, bias, n}`；对端目录不产生参与方数据文件（无 `local_data.json`）；本机台账与 `LEASE` 审计只记摘要（`result_digest`、`samples`、`weights` 长度、`view_digest`）。 | `tests/test_federated.py::TestFederationHttp::test_http_wire_and_disk_carry_only_weights_and_samples`（代理抓包 wire 含 `POST /federation` 与 `weights/bias/n`，不含 `"X"`/`"y"`/数据标记/`local_data`；B 目录全部文件字节无标记且无 `B/local_data.json`；A 台账/审计无标记）。 |
| 聚合样本数低于阈值也会输出 / 阈值可以调低 | **不成立（F21：`min_group ≥ 20`）** | `disclosure.py:MIN_GROUP_FLOOR = 20`；`federated.py:FedServer._check_min_group` 要求 `min_group` 为 ≥ 20 的整数（非 bool、非 float、非字符串），否则 `ValueError`；`FedServer.fedavg` / `aggregate` / `run_round` 与 `FederationClient.aggregate` 在 `total_n < min_group` 时抛 `DisclosureThresholdError`（消息含样本数与阈值），不输出聚合结果；阈值可调高（如 25）不可调低。CLI `trade fed aggregate --min-group < 20` → `E_USAGE`(2)；样本不足 → `E_DISCLOSURE_THRESHOLD`(6)、`details={min_group, samples}`。 | `tests/test_federated.py::TestDisclosureThreshold::test_below_threshold_rejected`、`test_boundary_and_configurable_threshold`；`TestFederationHttp::test_cli_serve_once_fetch_and_aggregate`（CLI 退出码 6）。 |
| 同一 DP 配置两次运行结果不同 / 不可复现 | **不成立（种子可复现）** | `federated.py:FederationClient.aggregate(updates, *, min_group=20, dp_epsilon=None, seed=None)`：`seed` 须为整数（非 bool），否则 `ValueError`「seed 须为整数」；内部 `np.random.default_rng(seed)` 后委托 `FedServer().aggregate(..., min_group=min_group)`；同 seed 同输入结果逐位一致，与直接调 `FedServer.aggregate(rng=default_rng(seed))` 一致；`FedServer.aggregate` 的 `dp_epsilon` 须 >0 且非 bool。`FedClient.local_update` 无随机性（同数据同参数两次一致）。 | `tests/test_federated.py::TestDPReproducible::test_same_config_twice_identical`、`test_seed_must_be_int`。 |
| 跨设备握手不需要 lease / 可用 offline 凭证 / 可用非本机签发的凭证 / 用途不限 | **不成立（握手入口复用 `authorize_federation`）** | `federated.py:FederationService._handle_locked`（`RLock` 内）：签发方须为本机 DID；`channel` 须为 `online`（offline 拒「联邦握手须 channel=online」）；`grant_id` 一致；`broker.py:TradeBroker.authorize_federation(cred, allowed=("modeling","training"))` 校验用途且 `LeaseManager.verify(require_cap="compute")` 通过（验签/未撤销/未过期/有余量/带 `compute`），失败写 `refused` 回执并返回 `receipt`；任何拒绝写 `refused` 回执与 `LEASE` 审计 `event:"refused"`，**不消耗次数**。参数/协议格式错误（坏 JSON、缺 grant、`steps`/`lr`/`round` 非法、`grant_id` 不一致另算）→ `FederationRequestError`，**不写回执、不消耗次数**。 | `tests/test_federated.py::TestFederationService::test_purpose_revoke_expire_channel_cap_issuer_refused`、`test_bad_request_and_grant_id_mismatch`。 |
| 并发握手可以超发次数 / 拒绝不留痕 | **不成立（锁内校验→执行→核销；拒绝也写回执）** | `FederationService._lock` 内串行；成功时**返回前** `LeaseManager.consume(cred, channel="online", view_digest_value=…, result_digest=…, rows=n, bytes_=len(payload))` 写 `delivered` 回执（单调 `seq`、`remaining`）并写审计 `event:"federated_update"`；拒绝 `_refuse` → `record_refusal` 写 `refused` 回执 + 审计 `event:"refused"`。`limit=3` 并发 10 个请求恰好 3 个 `updated`（`seq` 1/2/3）、7 个 `refused`，`remaining == 0`。 | `tests/test_federated.py::TestFederationService::test_concurrent_requests_conserve_uses`。 |
| 联邦端点默认对公网开放 / 可做 NAT 穿透或中继 | **不成立（仅回环/局域网临时监听）** | `federated.py:FederationServer` 默认绑 `127.0.0.1`；CLI `trade fed serve --lan` 才显式绑 `0.0.0.0`（仅信任局域网）；`--ttl`（默认 600 秒，须 >0）到点或 `--once` 处理一次成功业务请求后自动关闭；路由只有 `GET /health` 与 `POST /federation`（其余 404）；不写请求日志、`Cache-Control: no-store`、请求体上限 2 MiB；不做 NAT 穿透、中继、公网托管；本版不内置 TLS。停止/关闭后 `FederationClient.fetch` → `FederationUnreachable`，CLI `E_FEDERATION_UNREACHABLE`（退出码 1）。 | `tests/test_federated.py::TestFederationHttp::test_server_rejects_bad_http_requests`、`test_cli_serve_once_fetch_and_aggregate`（`--once` 后 served==1、`/health` 不计、关闭后不可达）；`test_http_wire_and_disk_carry_only_weights_and_samples`（`server.stop()` 后 `FederationUnreachable`）。 |
| 联邦权重等于匿名 / 不泄露个体 / 可加密链路 | **不成立（如实）** | 权重/梯度可能记忆个体：`model_update` 在 `docs/trade-model.md` §4.4 中判为 `personal`，不因开 DP 降到 `public`；交易模型与 FACT 均不宣称权重匿名化。链路是明文 HTTP（仅回环/信任局域网；篡改会被凭证验签与字段校验拒收，但 `weights/bias/n` 与元数据对同网段可见）。SMPC / FHE 后置；参与方退出后的模型遗忘（unlearning）属消亡期语义（`extinction-phase-boundary.md` §6A.5）；`FederationService` 不自动应用对方权重，跨设备聚合由收集方在本机用 `FederationClient.aggregate` 离线完成（无跨端聚合服务）。 | `docs/trading-federation-boundary.md` §7；`docs/trade-model.md` §4.4。 |
| 撤销会召回已交出的联邦权重 | **不成立（下一次请求即拒；已交出权重不可召回）** | 撤销写本机撤销表与台账 `revoked` 事件（mtime 重读立即生效）；撤销后下一次握手请求在 `FederationService` 入口即被 `LeaseManager.verify` 拒并写 `refused` 回执，不消耗次数；不推送通知（Q4 延续）；已返回给对方的权重无法召回。 | `tests/test_federated.py::TestFederationService::test_purpose_revoke_expire_channel_cap_issuer_refused`（撤销后 refused 且不写 delivered）。 |

---

## 5. 验收断言（只看退出码）

```sh
# 成功 → 0（sensitive 样例须给披露规格）
VIEW='{"kind":"aggregate","group_by":["group"],"metrics":[{"name":"count"}],"min_group":20,"dp":{"epsilon":1.0}}'
dsai --json trade review "$REF" --type lease --purpose analysis --ttl 24 --limit 5 --view "$VIEW"; echo $?   # 0

# 不合规 → 6
dsai --json trade review "$REF" --type lease --purpose analysis; echo $?                          # 6 E_TRADE_BLOCKED（sensitive 缺 limit/ttl/披露规格）
dsai --json trade review "$REF" --type copy; echo $?                                              # 6 E_TRADE_FORBIDDEN
dsai --json trade revoke cred_does_not_exist; echo $?                                             # 6 E_NO_VALID_LEASE
dsai --json trade market withdraw offer_missing; echo $?                                          # 6 E_NO_SUCH_LISTING

# 参数错 → 2
dsai --json trade review "$REF" --type lease --purpose marketing; echo $?                     # 2 E_USAGE
dsai --json trade lease "$REF" --to did:dsai:bob --purpose analysis --amount 10; echo $?          # 2 E_USAGE
dsai --json trade review "$REF" --type lease --purpose analysis --view '[]'; echo $?              # 2 E_USAGE

# T4：在线交付 / 信封
dsai --json trade fetch http://127.0.0.1:1 --cap cap.json; echo $?                               # 1 E_DELIVERY_UNREACHABLE（断网/端点关闭）
dsai --json trade fetch <端点> --cap revoked-cap.json; echo $?                                    # 6 E_DELIVERY_REFUSED（已撤销，带 refused 回执）
dsai --json trade envelope import bad.envelope.json; echo $?                                      # 6 E_ENVELOPE_INVALID
dsai --json trade export-bundle "$REF" --to did:dsai:bob --purpose analysis --cap online-cap.json --out b; echo $?   # 6 E_TRADE_BLOCKED（须 channel=offline）

# T5：授权撮合目录
dsai --json trade directory status --url http://127.0.0.1:1; echo $?                            # 1 E_DIRECTORY_UNREACHABLE（未启动/端口关闭）
dsai --json trade directory refer --url <目录URL> --demand <不存在ID>; echo $?                   # 3 E_NOT_FOUND（对象不在目录）
dsai --json trade directory publish listing <他人挂牌ID> --url <目录URL>; echo $?                # 6 E_TRADE_BLOCKED（只能发布本机挂牌）

# T6：跨设备联邦（先 `dsai trade fed serve --data <本机JSON>` 起临时端点）
dsai --json trade fed fetch http://127.0.0.1:1/federation --cap cap.json; echo $?               # 1 E_FEDERATION_UNREACHABLE（端口关闭/不可达）
dsai --json trade fed fetch <联邦端点> --cap analysis-cap.json; echo $?                          # 6 E_FEDERATION_REFUSED（用途非 modeling/training，带 refused 回执）
dsai --json trade fed aggregate low_update.json --min-group 20; echo $?                         # 6 E_DISCLOSURE_THRESHOLD（样本数 < 20）
dsai --json trade fed aggregate update.json --min-group 10; echo $?                             # 2 E_USAGE（阈值不得低于 20）
dsai --json trade fed aggregate bad_update.json; echo $?                                        # 2 E_USAGE（更新夹带 X/y 等未声明字段）
```

对应自动化用例：`tests/test_cli_noninteractive.py`（真实子进程，验证退出码 + `--json` 结构 +
跨进程持久化）、`tests/test_cli_trading.py`（进程内契约与市场子命令）、
`tests/test_broker.py`、`tests/test_market.py`、`tests/test_disclosure.py`、`tests/test_trading.py`、
`tests/test_delivery.py`（T4 双主体链路、信封、bundle 只装视图、跨端核销与次数守恒）、
`tests/test_directory.py`（T5 目录：存储约束、无价格面、签名登记、条件引荐、成交事件、HTTP/CLI 与整库 dump 断言）、
`tests/test_federated.py`（T6 跨设备联邦：封闭字段与抓包无原始数据、两端落盘无对方数据、披露阈值、DP 可复现、握手鉴权与并发次数守恒、HTTP/CLI 与契约码；30 项）。

## 6. 不复核清单（不要对着这张表推断）

- 官方公共目录运营、公网托管、自动撮合、资金/清算/托管/结算、争议仲裁——未立项或永不（见 `trading-delivery-plan.md` §9、`trading-directory-boundary.md` §8/§9；T5 只落自托管小范围目录，不建公共目录）。
- 目录签发/延期/撤销凭证、目录存储凭证本体、目录中继交付、目录提供账号/登录/TLS——不提供（目录只存 `credential_id` 引用；交付仍走点对点）。
- SMPC / FHE、跨端聚合服务、同态/安全聚合、联邦模型托管——后置或不做（T6 只落跨设备一步更新 + 收集方离线聚合；见 `trading-delivery-plan.md` §9、`trading-federation-boundary.md` §8）。
- 联邦权重「等于匿名化 / 不泄露个体」「链路加密」——不成立（权重可能记忆个体，`model_update` 仍为 `personal`；链路为回环/信任局域网明文 HTTP，见 `trading-federation-boundary.md` §7）。
- 联邦协议的外部互通实现——目前只有本仓库实现与测试（自查清单见 `trade-protocol.md` §15.6）。
- 浏览器端自动点击（交易界面验收由服务端契约 + 真 HTTP 全流程 + 静态资产断言覆盖，未跑无头浏览器）。
- 任何「匿名化已获法律认可」「审计日志可作为对外取证」的说法——见 §2、§4 对应行。
- 撤销的远程召回 / 主动通知 / 跨设备实时同步——不成立（Q4；离线包不可召回，见 §4.2）。
- 目录「被攻破也不泄露任何信息」——不成立：元数据、DID、条件与存在性对目录可见（见 §4.3、边界 §7）。
