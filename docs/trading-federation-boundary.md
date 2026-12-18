# DSAI-OS 跨设备联邦边界（T6）

> 版本：V1.0　|　状态：**边界定稿并已落地（T6，2026-12-19；合入 v2.0.0 发版）**　|　日期：2026-12-19
> 上游：`docs/trading-delivery-plan.md`（V2.7 §5 T6）、`docs/trade-model.md`（V1.0）、`docs/trading-phase-boundary.md`（V2.2 §6.3 / §9）、`docs/trade-protocol.md`（§15 `dsai-federation/1`）
> 实现：`dsai/trading/federated.py`、`dsai/trading/broker.py:TradeBroker.authorize_federation`、`dsai/cli.py:_trade_fed*`、`dsai/cli_contract.py`
> 测试：`tests/test_federated.py`（30 项）
> 归期：**v2.0.0**（原规划 v2.x 可独立发版；2026-12-19 随 T1–T5 合为一版发布）

---

## 0. 一句话

**联邦从「进程内数组列表」变成「跨进程 / 跨设备的一步权重交换」：协议只接受 `{weights, bias, n}` 三个字段，夹带任何原始数据字段即拒；聚合样本数低于披露阈值（`min_group ≥ 20`）即拒；握手入口复用 lease 授权校验（用途 `modeling`/`training`、`online` 通道、本机签发）并每次核销写回执。**

---

## 1. 形态决策（T6 · F55）

| 项 | 定死 |
|---|---|
| 协议 | **`dsai-federation/1`**（HTTP；JSON 请求/响应）。路由只有两条：`GET /health`、`POST /federation`。**其余一律 404** |
| 部署形态 | **用户本机起的临时进程**。`dsai trade fed serve` 默认 `127.0.0.1`（端口默认 0 随机，可 `--port`）；显式 `--lan` 才绑 `0.0.0.0`（仅信任的局域网） |
| 生命周期 | `--ttl <秒>` 到点自动关闭（默认 600 秒，须 >0）；`--once` 在**第一次成功处理业务请求后**自动关闭。`/health` 不计入 `served` |
| 身份 | **无账号、无注册、无登录、无中心身份**。唯一信任来源是持有授权方本机签发的 Grant 凭证（`Capability` 验签 + 台账核销） |
| 网络边界 | 与 T4/T5 同一口径：**不做 NAT 穿透、不做中继、不做公网托管**；本版不内置 TLS（回环 / 信任局域网；跨网用隧道转到 `127.0.0.1`） |
| 不做 | 不装系统服务/守护进程，不设客户端推送，不收集样本参数以外的数据，不做跨端聚合服务（见 §8） |

**与交易期主路径的关系**：联邦是 `model_update` 用途的跨设备形态。本地数据只以 `{weights, bias, n}` 离开本机；聚合由收集方在**自己的**机器上调用 `FederationClient.aggregate` / `FedServer.fedavg` 完成，不在对端执行。

---

## 2. 只传权重与样本数（F55，抓包可证）

### 2.1 报文

请求（`POST /federation`）：

```json
{
  "protocol": "dsai-federation/1",
  "grant": { "iss": "did:dsai:…", "aud": "did:dsai:…", "cap": ["compute"], "cav": [...], "exp": "…", "limit": 3, "sig": "…" },
  "request": {
    "grant_id": "…",
    "steps": 1,
    "lr": 0.1,
    "round": 1,
    "at": "2026-12-19T10:00:00+00:00",
    "nonce": "…"
  }
}
```

成功响应：

```json
{
  "protocol": "dsai-federation/1",
  "decision": "updated",
  "receipt": {
    "receipt_id": "rcpt_…",
    "grant_id": "…",
    "seq": 1,
    "at": "…",
    "channel": "online",
    "view_digest": "sha256:…",
    "result_digest": "sha256:…",
    "rows": 50,
    "bytes": 512,
    "decision": "delivered",
    "reason": null,
    "remaining": 2
  },
  "update": { "weights": [0.123, …], "bias": 0.456, "n": 50 }
}
```

拒绝响应：

```json
{ "protocol": "dsai-federation/1", "decision": "refused", "receipt": { "decision": "refused", "reason": "…", … }, "reason": "…" }
```

### 2.2 封闭字段集（不是清洗，是拒绝）

- 更新对象**只接受 `weights` / `bias` / `n` 三个键**（`federated._UPDATE_KEYS`）。
- 若更新夹带 `X` / `y` / `data` / `features` / `labels` / `raw` 等任何未声明字段：
  - 服务端 `FedServer.fedavg` / `FedServer.aggregate` / `FedServer.run_round` 抛 `ValueError`（消息「第 {i} 个更新含未声明字段: …只接受 weights/bias/n，不得携带原始数据」）；
  - 客户端 `FederationClient.validate_update` 抛 `FederationRequestError`（「联邦更新含未声明字段: …」）；
  - **不能静默丢弃后继续**。
- `weights` 为非空有限数值列表；`bias` 为有限数值（非 bool）；`n` 为 >0 的整数（非 bool）。不合法即拒。
- `FederationService` 返回的 `update` 由 `client.local_update(lr, steps)` 计算后经 `_update_to_json` 序列化——`X`/`y` 只在服务进程自己的内存里，从不进入响应字节。
- `result_digest` = `sha256(json.dumps(update, sort_keys=True, separators=(",", ":")))`，只存摘要，不存正文。

### 2.3 本地数据与落盘

- `trade fed serve --data <JSON>` 读取的 `X`/`y` 是本机自己的训练数据（JSON 含 `X` 与 `y` 两个键）；文件不存在 → `E_NOT_FOUND`，解析失败 → `E_USAGE`。
- 参与方的数据**不落到对方磁盘**：服务端只输出 `{weights, bias, n}`；客户端 `--out` 写的是收到的 `update` JSON，键集恰为 `{weights, bias, n}`；对方目录不产生 `local_data.json` 之类的数据文件。
- `trade fed aggregate <更新文件...>` 逐个读更新文件（可直接读 `--out` 产物；若文件是 `fetch` 的完整结果对象，则取其 `update` 字段），写 `--out` 的聚合结果也只含 `{weights, bias, n}`。

---

## 3. 披露阈值（F21）

- 阈值下限 `MIN_GROUP_FLOOR = 20`（`federated.py` 从 `disclosure.py` 导入同一常量，不另写一份）。
- `FedServer.fedavg(updates, min_group=20)`、`FedServer.aggregate(updates, min_group=20)`、`FedServer.run_round(clients, min_group=20)`、`FederationClient.aggregate(updates, min_group=20)` 都强制：
  - `min_group` 须为 ≥ 20 的整数（非 bool、非 float、非字符串、非 ≤20），否则 `ValueError`（「披露阈值 min_group 须为 ≥ 20 的整数」）；
  - 所有更新的 `n` 之和 `total_n < min_group` → 抛 **`DisclosureThresholdError`**（`ValueError` 子类，消息含 `total_n` 与 `min_group`：「聚合样本数 {total_n} 低于披露阈值 {min_group}，拒绝输出（防从聚合结果反推个体）」），**不产出聚合结果**；
  - 阈值可调高不可调低（`min_group=25` 时 24 拒绝、26 通过）。
- DP 与阈值同时成立：`FedServer.aggregate(..., dp_epsilon=…)` 要求 `dp_epsilon > 0`（且非 bool），否则 `ValueError`「dp_epsilon 须 > 0」。
- CLI `trade fed aggregate`：
  - `--min-group` 默认 20；`< 20` 是**输入问题** → `E_USAGE`（退出码 2）；
  - 聚合样本数不足 → `CliError` 码 **`E_DISCLOSURE_THRESHOLD`**（退出码 6），`details = {min_group, samples}`，并先打印拒绝说明；
  - 更新文件非法（夹带未声明字段或形状不符）→ `E_USAGE`（退出码 2）。

---

## 4. 握手鉴权（F54 扩到传输层）

`FederationService.handle_request(payload)` 在 `RLock` 内串行处理一次请求，校验顺序固定：

| # | 校验 | 失败结果 |
|---|---|---|
| 1 | payload 须为 JSON 对象；`protocol == "dsai-federation/1"`；`grant` 为对象且 `Capability.from_dict` 成功；`request` 为对象 | `FederationRequestError` → HTTP 400「请求不是合法联邦请求」；**不写回执、不消耗次数** |
| 2 | 参数格式：`steps` 非负整数（非 bool）、`lr` 正有限数（非 bool）、`round` 为整数或字符串（非 bool） | 同上：`FederationRequestError`，**不写回执、不消耗次数** |
| 3 | 凭证签发方须为本机（`cred.iss == identity.did`） | 拒绝，写 `refused` 回执 |
| 4 | 凭证通道须为 `online`（`lease_channel(cred) == "online"`） | 拒绝（「凭证通道为 offline（联邦握手须 channel=online）」），写 `refused` 回执 |
| 5 | 请求 `grant_id` 与凭证 `grant_id` 一致 | 拒绝，写 `refused` 回执 |
| 6 | `TradeBroker.authorize_federation(cred, allowed=("modeling","training"))`：用途须为 `modeling`/`training`，且 `LeaseManager.verify(require_cap="compute")` 通过（验签、未撤销、未过期、有余量、带 `compute` 能力） | 拒绝；`authorize_federation` 已写 `refused` 回执，返回 `{authorized: False, reason, receipt}` |
| 7 | 本地计算 `client.local_update(lr, steps)` → 序列化取 `result_digest` → **返回前** `LeaseManager.consume(cred, channel="online", view_digest_value=…, result_digest=…, rows=n, bytes_=len(payload))` 写 `delivered` 回执（单调 `seq`、`remaining`） | — |
| 8 | 写 `LEASE` 审计（`audit.record_event(vault, cred.res, AUDIT_LEASE, {"event": "federated_update", credential_id, receipt_id, seq, aud, purpose, channel, round, samples: n, weights: len(weights), view_digest, result_digest})`） | 审计失败静默（不中断业务） |

- **拒绝也写回执**（`record_refusal` 写 `refused` 回执 + `LEASE` 审计 `event:"refused"`），且**不消耗次数**。
- **并发次数守恒（M5）**：锁内校验→执行→核销；`limit=3` 时并发 10 个请求恰好 3 个 `updated`、`seq` 为 1/2/3 无空洞，其余 `refused`；`limit == delivered + remaining`。
- 本机台账（`leases.json` / `usage.json` / `revocations.json`）按 mtime 重读，同机另一实例的撤销立即生效。
- `TradeBroker.authorize_federation` 的扩展：拒绝时不再只返回 `{authorized: False, purpose, reason}`，还返回 `receipt`（由 `record_refusal` 生成）；`authorized` 为真时 `receipt: None`。旧断言（`authorized` 判断、`"modeling/training" in reason`、撤销后台账含 `refused`、`cap=["mutate"]` 拒）保持兼容。

---

## 5. DP 可复现（F52 / 已有能力补测）

- `FederationClient.aggregate(updates, *, min_group=20, dp_epsilon=None, seed=None)`：`seed` 须为整数（非 bool），否则 `ValueError`「seed 须为整数」；内部 `np.random.default_rng(seed)` 后委托 `FedServer().aggregate(..., min_group=min_group)`。
- **同一配置（同 seed、同输入）两次调用结果逐位一致**；不同 seed 结果不同；与直接调用 `FedServer.aggregate(rng=np.random.default_rng(seed))` 一致。
- `FedClient.local_update` 不依赖随机数（线性模型一步梯度），两次调用在相同数据与参数下亦一致。

---

## 6. 错误模型与契约码

- HTTP：`GET /health` → 200 `{ok: true, service: "dsai-federation/1", did}`；`GET` 其他路径 → 404 `{"error": "not found"}`；`POST` 非 `/federation` → 404；请求体非法 JSON → 400 `"请求不是合法 JSON"`；请求体超 2 MiB → 413；`FederationRequestError` → 400 `{"error": "…"}`；内部异常 → 500（不回堆栈）。所有响应带 `Cache-Control: no-store`，不写请求日志。
- 客户端 `FederationClient`：
  - URL 须为 `http(s)`（否则 `FederationUnreachable`）；路径不是 `/federation` 时自动补齐；
  - 回环/私网/链路本地目标直连（`ProxyHandler({})` 绕过系统代理），其余走环境代理；
  - HTTP 非 2xx 且响应体是带 `decision` 的 JSON → 按 `_finish` 处理（`decision == "updated"` 走 `validate_update`，否则返回 `{decision:"refused", receipt, reason}`）；
  - 连接失败/超时/非 JSON/非联邦响应 → `FederationUnreachable`；2xx 响应缺 `decision` 或是非法更新形状 → `FederationUnreachable`。
- 客户端 `fetch` 返回 `{decision: "updated", receipt, update}` 或 `{decision: "refused", receipt, reason}`（**不含** result_bytes）。
- CLI（`dsai/cli_contract.py:_CODE_TO_EXIT`）：
  - `E_FEDERATION_REFUSED` → **6**（策略拒绝；由 `cli.py:_trade_fed_fetch` 抛出，`details={decision:"refused", reason, receipt}`）
  - `E_FEDERATION_UNREACHABLE` → **1**（端点不可达 / 超时 / 非联邦响应；hint 提示先启动 `dsai trade fed serve --data <本地数据JSON>`）
  - `E_DISCLOSURE_THRESHOLD` → **6**（聚合样本数低于披露阈值；`details={min_group, samples}`）
  - 参数/输入问题（缺 `--data` / `--cap`、文件不存在 → `E_NOT_FOUND`、非法更新文件、`--min-group < 20`）→ 2 / 3。

---

## 7. 威胁模型与已知边界（如实）

**假设端点进程、内存与网络被攻击者掌控：**

| 攻击者得到 | 攻击者得不到 |
|---|---|
| 本机服务进程的一步本地更新 `{weights, bias, n}`（梯度/偏置）与样本数；回执（`grant_id`、`seq`、`remaining`、`rows`、`view_digest`、`result_digest`）；`/health` 上的 `did` 与服务名；请求参数（`steps`、`lr`、`round`）与时间 | 参与方的原始 `X`/`y`、条目正文、字段值；主密钥、私钥、可逆映射；凭证签发/撤销能力（端点只验签、只核销） |

**如实标注的残留暴露与边界：**

- **链路是明文 HTTP**：回环之外的同网段可旁观/篡改请求与响应（篡改会被凭证验签与字段校验拒收，但 `weights/bias/n` 与元数据可读）；本版不内置 TLS（与 T4/T5 同口径）。
- **权重本身可能记忆个体**：只传权重与样本数不等于匿名化；`model_update` 在交易模型里本就标为 `personal`（不因 DP 而降到 `public`，见 `docs/trade-model.md` §4.4）。参与方退出后重训属消亡期语义（`docs/extinction-phase-boundary.md` §6A.5）。
- **只支持「本地一步更新 + 收集方离线聚合」**：`FederationService` 不接收对方权重、不更新本地模型；跨设备聚合由收集方拿回各方的 `update` 后调用 `FederationClient.aggregate` / `FedServer.fedavg` 完成（单机离线计算，不联网）。
- **不做 SMPC / FHE**：两者仍按 `trading-phase-boundary.md` §6.3 后置，不宣称已具备。
- **本机数据文件**：`--data <JSON>` 是本机明文 JSON，服务进程在内存持有 `X`/`y`；它不离开本机（协议只输出 `{weights, bias, n}`），但本机磁盘/内存的物理安全不在协议边界内。
- **撤销不推送通知（Q4 延续）**：撤销后下一次握手请求在入口即被拒并写 `refused` 回执，不消耗次数；已交出的权重无法召回（与离线交付同一口径）。
- **不做验收时的「两台物理机」**：自动化验收用两个独立 DID + 两个数据目录在单机进程内跑通，经 TCP 代理抓包 + 两端落盘断言（与 T4 同一方法）；真实跨机只是同一协议的另一部署形态，且需显式 `--lan`（仅信任局域网）或隧道到 `127.0.0.1`。
- **协议无外部实现验证**：目前只有本仓库实现与测试；互通清单见 `docs/trade-protocol.md` §15.6。

---

## 8. 明确不做（硬边界）

| 项 | 归属 / 原因 |
|---|---|
| 货币 / 价格 / 余额 / 托管 / 结算 | **永不**（I3）；协议与更新字段中不存在任何金额/价格键 |
| 副本买断（`copy`） | **永不**（I2） |
| 原始条目字节、`X`/`y` 或任何原始数据字段出现在联邦报文 | **永不**（§2.2 封闭字段集；夹带即拒） |
| 中心联邦服务器 / 公网联邦端点 / NAT 穿透 / 中继 | 不做（沿用 T4 F69 口径：仅回环/信任局域网临时监听） |
| 内置 TLS / 远程撤销推送 | 本版不做；靠局域网边界 + 凭证签名 + 下一次请求校验（Q4 延续） |
| 跨端聚合服务 / 模型托管 / 梯度压缩 / 安全聚合 | 不做；聚合成品由收集方离线完成 |
| SMPC / FHE | 后置（`trading-delivery-plan.md` §9；不属 T6） |
| 参与方退出后的模型遗忘（unlearning） | 消亡期语义（`extinction-phase-boundary.md` §6A.5），T6 不做 |

---

## 9. 落地与验收记录（2026-12-19）

- 新增/改动：
  - `dsai/trading/federated.py`：`LinearModel`、`FedClient`（本地更新只出 `{weights, bias, n}`）、`FedServer`（`fedavg` / `aggregate` / `run_round`，强制 `min_group ≥ 20` 与 `DisclosureThresholdError`，只接受封闭三字段）、`DisclosureThresholdError` / `FederationRequestError` / `FederationUnreachable`、`FederationService`、`FederationServer`、`FederationClient`（`build_request` / `validate_update` / `fetch` / `aggregate`）、常量 `FEDERATION_PROTOCOL` / `FEDERATION_PATH` / `FEDERATION_HEALTH_PATH` / `FEDERATION_PURPOSES`。
  - `dsai/trading/broker.py:TradeBroker.authorize_federation`：拒绝时写 `refused` 回执并返回 `receipt`（覆盖用途、验签/撤销/过期/次数、`compute` 能力）。
  - `dsai/trading/__init__.py`：导出联邦 API。
  - `dsai/cli.py`：`trade fed demo | serve | fetch | aggregate`（`serve` 读 `--data` 本地 JSON，`--lan`/`--host`/`--port`/`--ttl`/`--once`；`fetch` 持 `--cap` 调端点可 `--steps`/`--lr`/`--round`/`--out`/`--timeout`；`aggregate` 读多个更新文件可 `--min-group`/`--dp-epsilon`/`--seed`/`--out`）。
  - `dsai/cli_contract.py`：`E_FEDERATION_REFUSED → 6`、`E_FEDERATION_UNREACHABLE → 1`、`E_DISCLOSURE_THRESHOLD → 6`。
- 测试：`tests/test_federated.py` **30 项全过**（原 16 项保留 + 新增 14 项）：
  - 披露阈值（低于阈值拒绝、边界 20 与可调高、非法 `min_group` 拒、夹带原始数据字段拒、更新形状校验）；
  - DP 可复现（同配置两次一致、不同 seed 不同、seed 类型校验）；
  - `FederationService`（只回权重与样本数、用途/撤销/过期/通道/能力/签发方/次数用尽拒绝且写回执、格式错误不写回执不消耗、grant_id 不一致、并发次数守恒）；
  - HTTP 与 CLI（TCP 代理抓包 + 两端落盘断言无 `X`/`y`/标记、`/health`、非路由 404、坏请求 400、`serve --once` + `fetch` + `aggregate` 真流程、拒绝退出码 6、不可达退出码 1、低阈值退出码 6、参数/文件错误）。
- 回归：全量 **`1177 passed + 1 skipped`**（较 T5 基线 `1163 + 1 skipped` 增 14）；`tests/smoke_cli.py` **83/83**。
- 复现（本机回环）：
  ```sh
  dsai trade fed serve --data a_local.json --port 8777 --ttl 300 --once
  dsai --json trade fed fetch http://127.0.0.1:8777/federation --cap b_cap.json --out update_b.json
  dsai --json trade fed aggregate update_a.json update_b.json --min-group 20 --seed 7 --out agg.json
  ```
- 验收逐条对照：
  - ✅ **抓包断言 payload 无 `X`/`y`**（`TestFederationHttp::test_http_wire_and_disk_carry_only_weights_and_samples`：代理 wire 含 `POST /federation` 与 `weights/bias/n`，不含 `"X"`/`"y"`/数据标记/`local_data`）；
  - ✅ **参与方数据不落地对方磁盘**（B 目录下全部文件字节无标记且不存在 `B/local_data.json`；A 的 `leases.json` 与审计无标记）；
  - ✅ **低于阈值的聚合请求被拒**（`TestDisclosureThreshold::test_below_threshold_rejected` / `test_boundary_and_configurable_threshold`；CLI `aggregate` → `E_DISCLOSURE_THRESHOLD`、退出码 6、`details.samples` 正确）；
  - ✅ 握手 lease 校验扩到传输层（用途/撤销/过期/通道/能力/签发方/次数用尽，拒绝写回执、并发次数守恒）。

---

## 10. 变更记录

| 版本 | 日期 | 内容 |
|---|---|---|
| V1.0 | 2026-12-19 | 初版：T6 立项边界定稿并落地。定死联邦形态（`dsai-federation/1`，默认回环、`--lan` 仅信任局域网、`--ttl`/`--once`、不做 NAT 穿透/中继/TLS）；封闭更新字段 `{weights, bias, n}` 与夹带原始字段即拒（F55）；披露阈值 `min_group ≥ 20` 与 `DisclosureThresholdError`（F21）；DP seed 可复现；握手复用 `authorize_federation` 扩到传输层（用途/通道/签发方/能力/次数核销/回执/审计/并发守恒）；威胁模型与已知边界；落地与验收记录（30 项测试、全量 1177 passed + 1 skipped、冒烟 83/83）。 |
