# 安全边界事实表

> 适用版本：v2.0.0（T1–T6 合为一版）　|　更新：2026-12-19（T1/T2 回填：副本交易已删、货币字段已清、凭证要求能力、`trade` 全子命令 `--json` 与退出码契约；T5 回填授权撮合目录 `dsai-directory/1`；T6 回填跨设备联邦 `dsai-federation/1`（只传权重与样本数、披露阈值、握手鉴权）；交易期事实源见 `docs/trading-facts.md`）
>
> 这张表是产品安全口径的**事实源**。目标不是把承诺写得更大，而是让每条主张
> 都能落到代码行为、复现方法和失效条件上。`SECURITY.md` 中的审计、形式化验证、
> TEE 等规划项，不应被读成已经取得的能力。

## 一句话版本

**DSAI-OS 默认在本机处理明文；加密同步只会让密文和加密清单离开本机，导出、
交易包和模型下载则是显式的其他数据通路。** 它不是匿名网络、终端反入侵系统、
物理安全擦除工具，也没有第三方安全审计背书。

状态说明：

- **代码强制**：本仓库实现会直接允许、拒绝或加密，有测试或命令可复核。
- **有条件成立**：依赖密码强度、操作系统、远端实现、接收方行为或用户操作。
- **不成立**：常见但超出当前实现的推断，不应对外宣称。

## 1. 明文、密文与密钥

| 主张 | 状态 | 事实与边界 | 如何验证 |
|---|---|---|---|
| 「交易期已经能对外成交」 | **有条件成立（仅双主体临时在线交付 + 自托管目录 + 跨设备联邦；无官方平台）** | T4 已把「两个 DID」的在线交付接上：`delivery.py:DeliveryService`（临时 HTTP 端点，默认绑 `127.0.0.1`，`--lan` 才 `0.0.0.0`，`--ttl`/`--once` 自动关闭）与 `envelope.py` 签名交易信封（`dsai-trade-envelope/1`）；T5 增加自托管授权撮合目录 `directory.py:DirectoryServer`（`dsai-directory/1`，同样默认回环、`--lan` 仅信任局域网，只收元数据与摘要、只做条件引荐，不存正文/密钥/映射、无价格/资金入口）；T6 增加跨设备联邦 `federated.py:FederationServer`（`dsai-federation/1`，默认回环、`--lan` 仅信任局域网、`--ttl`/`--once`，只返回 `{weights, bias, n}`、夹带原始字段即拒、披露阈值 `min_group ≥ 20`）。`MarketPlatform` 仍是本机进程内对象（落本地 `.meta/market.json`）；`FedClient` 的 `X`/`y` 只留在数据方进程内存。能跑通的是「已认识的双方（各自 DID）经回环/信任局域网交付、在小范围自托管目录里对上条件、持 Grant 向数据方端点取一次权重更新」，**不是公网可交易的市场**；无官方目录/账号体系/中心平台。 | `tests/test_delivery.py`（两台 DID 全链路 + TCP 代理抓包 + 落盘断言）；`tests/test_directory.py`（目录整库 dump 断言 + 无价格路由）；`tests/test_federated.py`（联邦抓包只含 `weights/bias/n` + 阈值拒绝）；`grep -rn 'socket\|http\|urllib' dsai/trading/` 只命中 `delivery.py` / `directory.py` / `federated.py`；`dsai trade market demo` 的对手方是同一进程构造出来的。 |
| 「平台只见密文，不见明文」 | **代码强制于自托管目录本身；目录不是交付中继，残留元数据可见** | 目录只收元数据与披露摘要：`directory.py:FORBIDDEN_CONTENT_KEYS` + 顶层/嵌套白名单 + 只按白名单构造记录，`ref8` 只存前 8 位，`description`/`necessity`/`proof` 正文不落盘，凭证只存 `credential_id` 引用；`DirectoryService.export()` 即整库 dump——dump 内搜不到任何条目正文/密钥/完整 ref。**边界**：开放挂牌的存在性、分类、领域、用途、条款、披露规格、DID、`ref8` 与摘要对目录可见（否则无法匹配）；HTTP 明文（回环/信任局域网）；目录不是官方托管服务，也不中继交付（交付仍走点对点 `DeliveryServer`）；本地 `directory.json` 无签名保护，可被本机管理员改写或删除。 | `tests/test_directory.py`（`test_dump_carries_only_metadata_digests_and_no_content`、`test_store_persists_and_dump_contains_no_forbidden_key`、`test_rejects_content_key_material_and_mapping_fields`）；边界全文 `docs/trading-directory-boundary.md`。 |
| 「交易命令可被脚本自动化调用」 | **代码强制于 `trade` CLI（T2 已全子命令 `--json`）** | `cli.py:_cmd_trade` 全子命令返回结构化数据，走同一 `--json` emit；契约码 `E_TRADE_BLOCKED` / `E_TRADE_FORBIDDEN` / `E_NO_VALID_LEASE` / `E_NO_SUCH_LISTING` → 退出码 6（`cli_contract._CODE_TO_EXIT`），参数/输入错走 2，成功走 0。**边界**：退出码 0 只表示该命令成功，不等于已成交（`trade review` 通过是 0 但未签发；`trade market match` 无匹配也是 0）；是否成交看 `trade market accept` 返回的 `deal_id`。可交易性预检、两次审查、状态机与持久化详见 `docs/trading-facts.md`。 | `dsai --json trade review <含 PII 条目> --type lease --purpose analysis; echo $?` → 6 与 `E_TRADE_BLOCKED`（缺 limit/ttl/披露规格）；`dsai --json trade review <ref> --type copy; echo $?` → 6 与 `E_TRADE_FORBIDDEN`；`dsai --json trade lease <ref> --to <did> --purpose marketing; echo $?` → 2。`tests/test_cli_noninteractive.py` 有对应子进程用例。 |
| 「可以买断一份数据副本」 | **不成立，且永不提供** | 2026-12-11 决策：个人数据不可交易。`copy` 交易类型整体作废，不存在「脱敏后即可卖副本」的中间路线——因为「脱敏是否达到匿名化」须由法务认定，产品不替用户背书。`anonymize.py` 保留，但用途改为**授权交付时的最小披露与重标识证明**，不再生产可售副本。T1 已删 `TRADE_COPY` / `settle_copy` / `_prepared`，交易类型只留 `lease`；任何入口传 `copy` 均 `E_TRADE_FORBIDDEN`、退出码 6。 | `dsai --json trade review <ref> --type copy` 应退出 6；`grep -rn "TRADE_COPY\|settle_copy" dsai/` 应无命中。 |
| 「有代币 / 余额 / 充值 / 提现」 | **不成立，且永不提供** | 2026-12-11 决策：不设货币。对价只是条款（`reciprocal` 对等回授 / `attribution` 署名 / `grant` 无偿 / `none`），不可兑换、不可累计、不构成债权。因而不存在预付资金，也不触及预付卡或支付牌照口径。T1 已删 `constants.CURRENCY`，`lease` 条款改为 `terms = {basis, note?}`，带 `amount`/`currency` 直接报错；CLI `--amount` 已移除并按参数错误退出 2。 | `grep -c "钻\|credits\|currency"` 在交易命令**输出**中应为 0；`dsai trade lease <ref> --to <did> --purpose analysis --amount 10` 应 `E_USAGE`、退出码 2。 |
| 「已经授予 = 数据已交给对方」 | **不成立** | 授权的交付物是**结果或按凭证当场生成的受限视图**，不是原始条目字节。交付原始字节无论叫什么名字，实质上都是副本买断。T4 起在线路径（`delivery.py:DeliveryService`）只按 `ViewSpec` 当场执行视图并端到端加密结果，`channel=online` 撤销后下一次请求即被拒并写 `refused` 回执（不消耗次数）；离线路径（`bundle.py`）只装受限视图（`view_kind`/`view_digest`/非可逆 `proof`，导出与入站双端校验，且只认 `channel=offline` 凭证），但一旦落到对方磁盘，**撤销只约束后续、无法召回已落地的那一份**——协议（`trade-protocol.md` §11）与界面文案都写明这一点。 | 在线：`tests/test_delivery.py::TestOnlineAcceptance`、`TestCrossEndpointRevocationAndLimits`；离线：`TestOfflineBundleViewsOnly`（包内无原文标记/原字段）。 |
| 「数据不出设备」 | **不成立（无限定条件时）** | 本地推理与检索不发送内容；但 `sync push` 会写出密文，`get/export` 会写明文，`trade export-bundle` 会生成给接收方解密的包，`trade serve` 会临时监听端口向持证方返回结果，`trade fetch` 会主动 POST 到卖家端点，`trade directory publish` 会把挂牌/需求元数据与摘要发到目录，`trade fed serve/fetch` 会临时监听/主动 POST 并交换模型权重 `{weights, bias, n}`（原始 `X`/`y` 不出），`model update` 会联网。准确说法是「明文默认本地处理；不同出站动作分别受策略控制」。 | 分别测试 `--offline sync push`、`export`、`model update`、`trade fed`；不要只看默认启动状态。 |
| 在线交付端点 / 目录 / 联邦端点默认对公网开放 | **不成立** | `delivery.py:DeliveryServer` 默认绑 `127.0.0.1`；`cli.py:_trade_serve` 只有显式 `--lan` 才绑 `0.0.0.0`（仅限信任局域网），`--ttl`（默认 600 秒）/`--once` 自动关闭；只暴露 `GET /health` 与 `POST /delivery`，请求体上限 4MiB，日志静默。`directory.py:DirectoryServer` 同样默认 `127.0.0.1`，`trade directory serve --lan` 才绑 `0.0.0.0`（`--ttl` 默认 0 不自动关、可设秒数；`--once` 处理一次成功业务请求即关），只暴露 5 条元数据路由。`federated.py:FederationServer` 同样默认 `127.0.0.1`，`trade fed serve --lan` 才绑 `0.0.0.0`（`--ttl` 默认 600 秒、`--once` 处理一次成功业务请求即关、`/health` 不计），只暴露 `GET /health` 与 `POST /federation`。三者都不做 NAT 穿透、不做中继、不做公网托管、不内置 TLS。**边界**：`--lan` 期间同网段其他主机可访问端口（交付/联邦仍需有效凭证；目录只暴露元数据）；同机恶意进程仍可访问回环端口；链路为明文 HTTP，同网段可旁观元数据。 | `tests/test_delivery.py::TestOnlineAcceptance::test_cli_serve_once_then_fetch`、`tests/test_directory.py::TestDirectoryHttp::test_cli_serve_once_and_health_poll`、`tests/test_federated.py::TestFederationHttp::test_cli_serve_once_fetch_and_aggregate`；不带 `--lan` 启动后看监听地址应为 `127.0.0.1`。 |
| 「联邦学习只传权重与样本数，所以等于匿名 / 可以传明文链路」 | **前半句代码强制；后半句不成立** | `federated.py:FederationService` 只返回 `{weights, bias, n}`，封闭字段集（夹带 `X`/`y` 等未声明字段即拒），抓包与两端落盘断言无原始数据；披露阈值 `min_group ≥ 20` 拒绝小样本聚合。**但**权重/梯度本身可能记忆个体（`model_update` 在交易模型中仍判 `personal`，不因 DP 降到 `public`）；链路是明文 HTTP（仅回环/信任局域网），`weights/bias/n` 与元数据对同网段可见；SMPC / FHE 后置；已交出的权重不可召回（撤销只约束后续请求）；`--data <JSON>` 的 `X`/`y` 在数据方进程内存与本地磁盘上，本机物理/管理员安全不在协议边界内。 | `tests/test_federated.py::TestFederationHttp::test_http_wire_and_disk_carry_only_weights_and_samples`、`TestDisclosureThreshold`；边界全文 `docs/trading-federation-boundary.md` §7。 |
| 同步上传的是密文 | **代码强制** | `raw/` 中条目用 AES-256-GCM 加密；`manifest.enc` 用主密钥加密，文件名、标签、PII 标记等清单元数据也在密文里。`never` 条目不传密文、不进清单。 | `dsai sync push --remote <隔离测试目录>` 后检查远端仅有 `data/*` 与加密清单；不要对真实库做实验。 |
| 云端/远端看不到文件名和正文 | **代码强制于内置同步格式** | 内置远端只接收对象键和密文字节，不接收解密后的清单。若用户把目录交给第三方同步工具，该工具仍能看到对象数量、大小、时间、固定对象键和访问模式。 | 查看远端目录；对传输内容做字符串扫描只能作辅助，不能替代代码审查。 |
| 远端已经能直连商业对象存储 | **不成立** | v1.0.0 内置 `FilesystemRemoteStore`，即本地目录/挂载目录。对象存储、WebDAV 等是 `RemoteStore` 抽象的可扩展实现，不随本版内置。所谓「网络双活」要有挂载目录或另接实现才构成真实网络传输。 | `dsai sync push --remote <目录>`；检查 `dsai/core/sync.py` 的可用实现。 |
| 主密钥由开发方或远端保管 | **不成立** | 主密钥由本机身份体系生成和加密保存；没有开发方云账号、密码重置接口或远程解锁后门。代价是开发方也无法替你找回数据。 | 备份并检查 `.keys/identity.json`：其中是加密材料，不是可直接使用的明文主密钥。 |
| 密码错三次会永久锁库 | **不成立** | 交互登录单轮最多尝试三次，非交互只尝试一次；没有持久的账号锁定计数。密码猜测的主要防线是 PBKDF2-HMAC-SHA256 500,000 次迭代与密码强度。 | 在隔离测试身份上输错密码后重试；绝不要拿真实库做锁定测试。 |
| 单独偷到身份文件也无法暴力破解 | **不成立** | 500,000 次 PBKDF2 能抬高猜测成本，但不能让弱密码「不可破解」。当前不是 Argon2id，也没有硬件密钥强制。 | 使用高强度、唯一主密码；把身份文件和密钥分片分开离线保存。 |
| 密钥绝不会出现在内存 | **不成立** | 解锁、解密和签名时密钥/明文必然在进程内存中。Python 对象生命周期使「可靠即时零化」无法被本版保证。设备被提权、内存转储或冷启动攻击不在已解决范围内。 | 依赖 OS 全盘加密、锁屏、补丁与账户权限；不要把进程转储当普通日志分享。 |
| 备份只需复制密文 | **不成立** | 只有 `raw/` 没有密钥和元数据无法恢复。应离线备份完整数据目录，至少含 `.keys/`、`.meta/`、`raw/` 和数据库。 | 在隔离 HOME 中做恢复演练；`dsai doctor` 会检查备份对象是否齐全。 |

## 2. 出站闸门、导出与审计

| 主张 | 状态 | 事实与边界 | 如何验证 |
|---|---|---|---|
| `never` 是最高优先级拒绝 | **代码强制** | 对受闸门收编的动作，`never` 即使拿到有效凭证也拒绝；同步时不上传，并在下一次 push 撤回内置远端中的历史密文。 | `dsai egress policy <ref> never` 后测试导出/同步；用隔离数据验证远端撤回。 |
| `gated` 下所有导出都要凭证 | **不成立** | `gated` + 外部目标（storage/trade/model）要凭证；`gated` + 人向本机导出按对象三分法放行并留痕，因为文件仍在本机。本机导出文件之后是否再被其他软件上传，已超出 DSAI-OS 控制。 | `dsai get/export` 与 `trade export-bundle` 对照测试；查看 `egress log`。 |
| 凭证能约束所有可能的软件 | **不成立** | 闸门只约束走本实现对应端口的动作。操作系统、其他程序、截图、人工抄写、恶意修改后的客户端都不受它约束。 | 把 DSAI-OS 当作数据通路的策略执行点，而不是终端沙箱。 |
| 「凭证验签通过 = 有权做这件事」 | **不成立（要求能力的入口已收紧）** | 验签只证明「签发者签过这张凭证」，不等于本次操作被授权。T1 起 `CredentialVerifier(require_cap=...)` 在验签、撤销、期限、次数之后还要校验所需能力是否在 `cred.cap` 内；`LeaseManager.verify()` 默认要求 `compute`，`EgressGate._required_cap` 对 `bundle_export` 要求 `compute`、其余出站要求 `read`。`lease.issue` 默认能力已由 `read` 改为 `compute`。不传 `require_cap` 的裸校验器仍只验结构——调用方必须显式给出要求能力。 | 构造 `cap=["mutate"]` 的凭证：在要求 `compute` 的入口（`LeaseManager.verify` / `trade export-bundle`）应被拒（`E_CAP_SCOPE` / 验签 False）；`tests/test_egress_cap.py::test_cap_without_compute_is_scope_error` 与 `tests/test_trading.py` 的 `require_cap` 用例覆盖。 |
| 出站日志可证明内容没有泄露 | **不成立** | 日志记录判定和事件，不是对外行为的完备证明；本地 SQLite 日志也不是远程可信、抗管理员篡改的账本。日志中的 ref 用 HMAC 摘要降低直接暴露，但元数据仍有本地敏感性。 | `dsai --json egress log 20`；检查字段，不把日志当作外部取证证明。 |
| `no-reshare` 能阻止接收方再传播 | **有条件成立** | 本实现入站后会打标签，并在向外部目标导出时硬拒绝，即使另签 lease 也不能绕。标签是本地数据，其他实现可忽略；`sync push` 是同一身份密文备份，不触发按条目标签的转发拒绝。 | 双身份测试 A→B，再由 B 向 C 导出，应得 `E_RESHARE_FORBIDDEN`、退出码 6。 |
| 撤销 lease 会追回对方副本 | **不成立** | 撤销只改变本机此后是否认可该凭证；不会删除对方已收文件、导出的明文或其备份。撤销表也不自动跨设备同步。 | 撤销后本机重试得 `E_CAP_REVOKED`；不要把这理解为远程召回。 |

## 3. 脱敏、交易包与接收方

| 主张 | 状态 | 事实与边界 | 如何验证 |
|---|---|---|---|
| bundle 全程都是密文 | **不成立** | `items/*.enc` 用接收方可解的 AES-256-GCM 密文；MANIFEST、LICENSE、CAPABILITY、证明等元数据是可读 JSON。包内会暴露双方 DID、用途、条目摘要信息、PII 类型等清单字段。 | `dsai trade inspect-bundle <目录>`；直接查看清单，不分享不愿公开的元数据。 |
| bundle 只有发送方能解密 | **不成立** | 设计目标就是指定接收方能解密。发送方与接收方都能构造/还原内容；任何拿到接收方私钥的人也可能解密。 | 用错身份导入应失败；用正确接收方导入成功。 |
| 加密 bundle 等于脱敏 | **不成立** | 加密保护传输与静态内容，不减少接收方看到的信息。二进制条目只做加密，不能做字段级脱敏；接收方解密后得到原文。 | 导出前后比较导入内容；检查 `mode=binary` 与 `pii_types`，不要混淆两个目标。 |
| 自动 PII 检测能找出全部敏感信息 | **不成立** | 规则与实体抽取是辅助，存在漏报、误报与语境盲区；未检出 PII 不等于无敏感信息。人工复核仍是高风险交付的必要步骤。 | 用手机号、证件号、地址、隐含身份等样例做对照；查看 `mask`/proof 结果。 |
| 入站复核证明来源可信 | **不成立** | 它检查收件人、来源可解析、用途、证明和部分风险条件，并隔离落库；不等于对发送者现实身份、内容真实性或法律合规作背书。 | 查看 `/ingress/<did8>` 的分类、策略、标签和复核结果。 |
| 许可条款可由密码学强制执行 | **不成立** | `LICENSE.json` 是声明；用途限制、禁止训练等依赖接收方履约。当前能硬强制的是本实现内的部分再导出条件，不是接收方的一切用途。 | 将法律/合同约束与技术闸门分别评估。 |

## 4. AI、网络与元数据

| 主张 | 状态 | 事实与边界 | 如何验证 |
|---|---|---|---|
| AI 会偷偷把内容发到云端 | **不成立于当前内置后端** | 内置 MiniLM/Qwen 推理在本地完成，没有云推理 API 路径。模型下载只请求权重/tokenizer 等文件，不应携带保险箱正文；它仍会暴露 IP、时间、请求模型等网络信息。 | `dsai --offline model update` 应拒绝；需要完全离网时使用模型离线包并校验。 |
| 本地模型输出一定正确 | **不成立** | 0.5B 等轻量模型可能幻觉、遗漏或误判。无模型时 `ask` 只检索不生成是刻意的降级，不是质量担保；检索命中也可能与问题不相关。 | 查看答案的检索来源；重要结论回到原始条目核验。 |
| HTTPS/密文同步能隐藏所有元数据 | **不成立** | 内置文件目录实现本身不提供网络匿名性；自接网络实现即使有 TLS，网络方仍可能看到流量时序、大小、IP 和端点。本版不防流量分析，也不提供 Tor/混网。 | 按实际部署抓包或查看服务端日志；不要以内容加密推断元数据不可见。 |
| 本地 Web UI 是公网服务 | **不成立** | 默认只绑 `127.0.0.1`，使用一次性 token/cookie，支持空闲退出；写操作只开放白名单内的受控 POST（上传/建目录/移动/复制/删除/导出/设置/档案/会话/归档），其余 POST 与 `PUT`/`PATCH`/`DELETE` 均被拒。但本机恶意进程、恶意浏览器扩展或已被控账户仍可能访问，回环 HTTP 也不是对本地攻击者的沙箱。 | 检查监听地址；无 token/cookie 请求应为 401；未列名的 POST 应 404、`PUT` 应 405。 |
| 网页归档会把内网数据读出来 | **代码强制拒绝** | `archive` 只允许 `http`/`https`；拒绝回环、私有网段、链路本地（含 `169.254.169.254`）、CGNAT、IPv6 私有段与 IPv4 映射地址；域名解析结果**逐一**校验，任一命中即整体拒绝；TCP 连到已校验的 IP（Host 与 TLS SNI 仍按域名）以堵住 rebinding 窗口；每次重定向重新校验；不发 Cookie/Referer。但归档内容只是外部文本，真实性不由本实现背书。 | `dsai archive http://169.254.169.254/`、`http://127.0.0.1:<port>/`、`http://localhost/` 均应 `E_TARGET_BLOCKED`、退出码 6；`tests/test_web_archive.py` 含对真实本地 HTTP 服务的拒绝用例（并验证一次请求都没发出）。 |
| 语音会经过模型或上传到某处 | **不成立** | P5a 的语音链路只有三步：浏览器采集 → 命令层 `put` 加密入库 → 本机读取播放。不进模型、不联网、不上传，也不调用任何外部服务。转写能力（P5b）本版不存在，因此也没有「转写时把语音送出去」的路径。 | `dsai put rec.wav` 后用 `--offline` 再跑一遍，结果应一致；抓包应看不到任何出站；`inspect` 应显示 `schema=audio`、`media_meta` 有时长。 |
| `never` 档语音既不能播也不能导出 | **一半不成立（故意如此）** | 播放走 `GET /api/media/<ref>`，是**本地读取**（与 `preview` 同语义），不过闸门；导出仍走 `export` → `EgressGate`，`never` 档 403。若把「不能出站」理解成「不能听」，用户只能把语音存成 `gated` 才敢用，等于把最严的一档逼成摆设。代价是：`never` 档语音不参与同步（这是 `never` 的定义）。 | 对同一 `never` 条目：`GET /api/media/<ref>` 应 200；`POST /api/write/export` 应 403 且 `E_POLICY_NEVER`。 |
| 10 分钟上限靠前端倒计时 | **不成立（服务端强制）** | 上限由 `dsai/core/audio.py::check_limit()` 在入库路径上执行；浏览器倒计时只是体验，删掉那段 JS 仍然拒收。只接受能**确定性**算出时长的容器（WAV / FLAC / M4A）；MP3 / OGG 直接拒绝——它们的时长依赖帧扫描或文件尾 granule，算错的方向之一是**错误接受超长音频**。 | `put` 一条 601 秒的 WAV 应 `E_AUDIO_TOO_LONG`、退出码 2；`tests/test_audio.py` 覆盖 599/600/600.4 边界与 UI 上传路径。 |
| 声纹可以像手机号一样脱敏 | **不成立** | 文本脱敏是把片段替换成 `***`，语音里没有等价操作：变声不是脱敏，是在保留内容的前提下改变可识别性，且不保证不可逆。所以 `put --mask` 对音频**直接报错**，语音按分类定档为 `gated`（下限为 `open` 时），建议需要更严时显式选 `never`。 | `put rec.wav --mask` 应 `E_USAGE`；`inspect` 任何语音条目都应看到 `voiceprint` 标签。 |
| 设置里的「新条目出站下限」能挡住入库外泄 | **成立，但只对新条目** | 它只作用于**没有显式指定策略**的新条目：把按分类算出的档位往上抬，绝不放宽。默认值 `open` 表示不额外加严（行为与 v1.0 一致）。已有条目一个都不动（那是 `egress policy <ref>` 的职责）；显式 `--policy` 优先于它——显式值更松时终端只打一行提示，不拦。读不到设置时按 `open` 兜底，不会静默把人抬严。 | 把下限设成 `never` 后 `put note.txt`：`inspect` 应显示 `never`；同一档案里先前存的条目仍是原档；`put note.txt --policy open` 应存成 `open` 并打印提示。`tests/test_profile_settings.py` 覆盖三条。 |
| 模型下载会带上用户数据 | **不成立** | 下载请求头只有 `User-Agent: dsai-os`（不含版本号），URL 来自内置注册表；不带 ref、不带条目统计、不带 DID、不读 Cookie。镜像站与代理能看到的只有「某个 IP 在某个时刻取了哪个模型文件」——这是入站动作的固有元数据。走代理时这一点同样成立，但代理方也会看到同样的信息。 | `tests/test_model_egress.py` 用本地假镜像抓请求头，断言只有 UA 且不含任何条目标识。 |
| 代理配置对本工具无效 | **不成立** | 优先级 `DSAI_PROXY` > `HTTPS_PROXY`/`HTTP_PROXY` > `ALL_PROXY`；`DSAI_PROXY` 设为**空串**表示显式直连（连环境变量也不读）——「我不想走代理」与「我没配代理」是两件事。**例外是 `archive`**：网页归档明确不走代理，因为让代理自己解析域名会把「TCP 连已校验 IP」这条防护拆掉，rebinding 窗口重新打开。 | `proxy_for(url, env)` 是纯函数，可直接断言四种组合；把 `DSAI_PROXY` 指向本地假代理后 `model update` 的请求应出现在代理日志里。 |
| 界面导入 bundle 会绕过入站复核 | **不成立** | 界面只是命令层 `trade import-bundle` 的调用方：落库前仍走 `IngressPort` 复核（来源可解析、收件人必须是本机、许可条款要有用途、每条要有脱敏证明），落库策略固定 `gated`、标签带 `no-reshare`，被隔离到 `/ingress/<来源 did8>`。页面做的额外一步只是「先给你看清单再决定收不收」。 | 导入后 `inspect` 任一条：`path` 应在 `/ingress/` 下、`egress_policy` 为 `gated`、标签含 `ingress` 与 `no-reshare`；篡改 `MANIFEST.json` 后重新上传应 `E_BUNDLE_INVALID`。 |
| 上传的 bundle 文件会按原路径落盘 | **代码强制拒绝** | `_bundle_relpath()` 只接受顶层四个清单文件（`MANIFEST.json` 等）与 `items/`、`proofs/` 下的单层文件名；`../`、绝对路径、盘符、多级目录、点开头文件一律**忽略且不落盘**（不在「清洗后落盘」的基础上做，因为清洗规则总有想不到的边界）。暂存落系统临时目录，30 分钟 TTL，服务停止时清空。 | `tests/test_interconnect.py` 含路径收敛矩阵与「暂存目录外没有文件」断言；抓包测试用 `../../evil.txt` 上传，返回值里应出现在 `ignored` 列表。 |
| `no-reshare` 条目可以靠一张允许再分发的 lease 转出去 | **不成立** | 数据侧标签先于凭证：`judge()` 在查凭证之前判 `forbids_reshare(ref)`，命中即 `E_RESHARE_FORBIDDEN`；界面导出前再预检一次并点名具体条目，但它只是提示，权威判定仍在闸门。 | 选一条入站条目导出：界面应列出该条并拒绝，端点返回 403 且 `details.blocked` 含它；用命令行 `trade export-bundle --no-reshare` 同样被拒。 |
| 页面里的「撤销」等于对方手里的凭证立刻作废 | **不成立** | 撤销只写本机的撤销表，`CredentialVerifier` 查询本机撤销表才生效。对方若用自己的副本、或在不查撤销表的其他实现里使用，本实现管不到。另外页面只允许撤销**本机台账里存在**的凭证（设备凭证 / 活跃 lease / 已撤销），撤销未知 ID 返回 404 而不是「成功」。 | `dsai egress cap list` 应看到该 lease 消失；撤销一个随手编的 ID 应 404。 |
| 导出的 bundle 下载链接可以重放 | **不成立** | 一次性令牌：`GET /api/bundle/<token>` 取走即删除文件并注销令牌，第二次请求 404；未取走的包与暂存目录在服务停止时清除。注意令牌本身仍在内存映射里，持有 token 的本机进程在首次下载前仍可抢先取走。 | 连续两次请求同一令牌，第二次应 404；停止服务后检查临时目录应无残留。 |
| `--offline` 是整个操作系统的断网开关 | **不成立** | 它是 DSAI-OS 已收编网络动作的策略开关，不能阻止其他进程联网，也不能替代防火墙。 | 真正高风险环境同时使用 OS 防火墙/物理离网。 |

## 5. 删除、恢复与多设备

| 主张 | 状态 | 事实与边界 | 如何验证 |
|---|---|---|---|
| `rm` 只是移到回收站 | **不成立** | `rm` 走 Shredder：先留墓碑，再删除索引并覆写密文文件；不是软删除。操作前必须确认，没有开发方恢复入口。 | 只在隔离测试库执行 `rm --yes`，再检查墓碑和密文路径。 |
| 覆写能保证 SSD 上物理不可恢复 | **不成立** | 三次覆写是应用层努力，无法覆盖 SSD 磨损均衡、闪存转换层、文件系统日志、快照、崩溃转储和其他副本。物理取证不可恢复不在保证范围。 | 高保证销毁依赖全盘加密与密钥销毁、受控介质和合规擦除流程。 |
| 删除会立刻清除世界上的所有副本 | **不成立** | 远端删除要靠后续同步和墓碑传播；离线设备、导出文件、bundle、接收方与第三方备份不受影响。 | 按 `pull → push` 交替验证受控双设备；单独清点所有导出副本。 |
| 多设备写入永不会冲突 | **不成立** | 版本向量会识别 stale/conflict 并阻止静默覆盖，但这意味着用户要处理冲突，而不是冲突不存在。 | 在两设备都修改后 `sync status/push`，应看到冲突或拒绝而非静默覆盖。 |

## 6. 软件与模型供应链

| 主张 | 状态 | 事实与边界 | 如何验证 |
|---|---|---|---|
| `SHA256SUMS` 能证明发布者身份 | **不成立** | 它证明下载字节与 Release 所挂摘要一致；若下载源和摘要同时被替换，哈希不能识别发布者。当前没有平台代码签名/公证或独立透明日志承诺。 | `sha256sum -c --ignore-missing SHA256SUMS`，并从官方 Release 页面获取两者。 |
| 三平台二进制可逐位复现 | **尚未证明** | CI 使用固定锁文件和 PyInstaller 构建，但本版没有给出跨环境 bit-for-bit 重现性证明。CI 日志与源码可审查不等于可复现构建认证。 | 对照 Actions 构建步骤；需要高保证时从源码构建并做独立依赖审计。 |
| 已经通过第三方安全审计/形式化验证 | **不成立** | 当前只有仓库内测试、内部检查和发布实测。SECURITY 中相关措辞是规划，不是审计报告；没有可提供的第三方报告编号。 | 要求提供署名报告、范围、版本和发现项；没有就不能宣称。 |
| 离线模型包校验通过即证明模型安全可信 | **不成立** | `MANIFEST.sha256` 检测包内文件损坏/改动；它不是上游签名，不证明训练来源、模型行为或许可合规。在线下载若注册表没声明 sha256，主要只核对大小。 | 校验包、阅读随包 LICENSE 和模型来源；对高风险场景做独立供应链评估。 |
| 依赖锁文件消除了供应链风险 | **不成立** | 锁文件提高一致性，不排除恶意包、账户接管、构建环境入侵或原生依赖漏洞。 | 配合 `pip-audit`、来源审查、最小权限 CI 和发布凭据保护。 |

## 7. 适合与不适合的使用方式

**适合**：个人本地加密资料库；希望明确控制同步与交付的人；愿意备份密钥、
复核敏感信息并理解接收方风险的用户；需要可读协议和可测试闸门的第二实现开发者。

**不应单独依赖**：已失陷终端上的保密；强制接收方永久守约；匿名通信；高保证物理擦除；
弱密码下的离线暴力破解防护；需要已完成第三方审计/合规认证的场景。

## 8. 最小安全检查

```bash
# 1) 安装与健康状态
sha256sum -c --ignore-missing SHA256SUMS
dsai --version
dsai doctor

# 2) 明确当前策略与凭证，不把「有凭证」误读成「所有数据都能出」
dsai egress policy
dsai egress cap list
dsai egress log 20

# 3) 对交易包先看元数据，再决定是否交付
dsai trade inspect-bundle <bundle目录>

# 4) 高风险交付前，用隔离测试身份做 A→B→C 再分发与撤销演练
```

发现与表格不符的行为，应按 [SECURITY.md](../SECURITY.md) 的漏洞披露渠道报告，
附上版本、平台、最小复现和 `doctor --json` 输出；**不要附主密码、私钥、真实明文或完整身份文件**。
