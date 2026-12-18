# DSAI-OS v2.0.0 发布说明

**主题：交易期六期一次发布——授权使用，而不是买卖个人数据。** v1.1.0 把能力搬进了本机驾驶舱；
v2.0.0 把「交易」从 v1.1.0 的雏形（有价格、有副本、单进程撮合）整个换成一套**只发授权、不发数据**
的模型：交出去的是按凭证披露规格当场算出的受限视图或结果，不是条目字节；没有货币，没有余额，没有
副本买断，没有定价。

四个规划版本（v1.2.0 语义矫正+契约+界面、v1.3.0 双主体、v2.0.0 撮合目录、v2.x 跨设备联邦）**合为
v2.0.0 一次发布**：六期改动同在一个代码状态里，对外只认一个版本号。

发布日期：2026-12-19　|　版本口径：v1.1.0 之后的第一次 major 发布，含交易期 T1–T6；有破坏性语义变更（见 §3）

---

## 1. 安装入口

| 渠道 | 状态 | 说明 |
|---|---|---|
| GitHub Release 三平台二进制 | 已发布 | `dsai-linux-x64` / `dsai-macos-arm64` / `dsai-windows-x64.exe`，tag 触发的三平台 CI 构建，附 `SHA256SUMS` |
| GitHub Release wheel / sdist | 已发布 | `dsai_os-2.0.0-py3-none-any.whl` / `dsai_os-2.0.0.tar.gz`，本地从 tag 代码构建后上传，不依赖 PyPI 可达性 |
| PyPI | **未上传** | 本仓库仍无 PyPI 凭据；`pip install dsai-os` 是流程目标，不是当前既成事实 |
| winget / Homebrew | 仓库清单已提供 | `packaging/winget/` 与 `packaging/homebrew/dsai-os.rb` 指向 v2.0.0 资产并用服务端 digest 回填；**尚待提交官方仓库并通过其审核** |
| 源码 | 可用 | `git clone` + `pip install -r requirements-lock.txt` + `python dsai.py` |

完整安装、升级、备份与维护者发布步骤见 [`docs/distribution.md`](distribution.md)。

校验：

```bash
sha256sum -c --ignore-missing SHA256SUMS
```

`SHA256SUMS` 五行取自 GitHub 服务端 asset digest，并与本地构建产物哈希逐一核对一致（具体值见本页末尾）。

`SHA256SUMS` 只证明所下载字节与 Release 上的摘要一致；它不是代码签名、公证或发布者身份证明。二进制未宣称 bit-for-bit 可复现。

**升级注意**：新版本直接替换二进制或升级包，**不删数据目录**。v2.0.0 打开 v1.1.0 的旧库不需要 schema 迁移；但 `trade` 的旧用法（`copy` 类型、`--amount` 金额字段、`--type copy` 审查）**已移除**——升级前请先读 §3 的破坏性变更。降级不在自动兼容承诺内。

---

## 2. 交易模型：交易对象是取用权，不是数据

定稿见 `docs/trade-model.md`（V1.0）。五个对象：**Offer**（可授条件）/ **Demand**（用途、期限、次数、必要性声明）/
**Compatibility**（纯函数 R1–R7，返回全部不相容原因、不排序）/ **Grant**（唯一成交物，签名凭证）/
**Delivery + Receipt**。成交单位是 Grant，不是「一条数据」。

**ViewSpec 只有三类**：`record_view` / `aggregate` / `model_update`，没有第四类；直接标识符永不进入视图。
`aggregate` 必须声明 `min_group ≥ 20`。

四条硬矫正：

- **分类由 vault 派生，不接受申报**（挂牌/需求自报的分类不作数）。
- **`cap` 从 `read` 改为 `compute`**：授权交付的是按规格算出的视图/结果，要 `read` 会诱导实现者开一条读条目字节的路。
- **撤销后拒绝也写回执**（`refused` 回执 + `LEASE` 审计），不是静默失败。
- **状态 5 个、4 个终态，没有 `renew`/`extend`/`transfer`**；`limit` 是上限，不是承诺。

**不设货币**：无钻、无余额、无充值提现、无对价金额。对价只能是条款（`reciprocal` / `attribution` / `grant` / `none`），
不可兑换、不构成债权。`pricing.py` 只做价值评估（`value_band`），`market.py` 只做条件匹配（没有价格发现）。

**个人数据不可交易**：`copy`（副本买断）整体作废，只保留 `lease` 授权使用；不设「脱敏后即可卖副本」的中间路线。

**`sensitive` 从严档**：`limit ≤ 10`、`ttl ≤ 720h`、用途限 `analysis`（`modeling` 禁止、`training` 逐次人工确认）、
不出逐条视图（只 `aggregate` / `model_update`，DP 强制 ε ≤ 1.0、`min_group ≥ 20`）；`critical` 连授权都禁。

---

## 3. 六期交付（T1–T6）

### T1 语义矫正（破坏性）

- 删货币/余额/金额字段与 `copy` 授权类型；`--amount`、`--type copy` 等旧用法报错（退出码 2）。
- `disclosure.py` 新增、`compliance._review_sensitive` 落地敏感从严档；授权/挂牌前**先判能不能给**，再算怎么给（`anonymize.py` 改为披露控制）。
- 凭证能力校验补全：`CredentialVerifier` 不再只查 `cap ⊆ CAPABILITIES`，要求的能力（如 `compute`）必须真具备。
- `lease.issue` 默认 `cap` 改为 `["compute"]`；`Listing.classification` 由 vault 派生。

### T2 契约收口

- `trade` 全子命令支持 `--json`，错误以统一 JSON 包络返回；合规拦截不再是退出码 0。
- 退出码维持 0–6 六档（`dsai/cli_contract.py` 唯一来源），新增交易期错误码：
  - `E_TRADE_FORBIDDEN` / `E_TRADE_BLOCKED` / `E_NO_VALID_LEASE` / `E_NO_SUCH_LISTING`（6）
  - `E_DELIVERY_REFUSED` / `E_ENVELOPE_INVALID` / `E_BUNDLE_INVALID`（6）
  - `E_DELIVERY_UNREACHABLE`（1）
  - `E_DIRECTORY_REJECTED` / `E_DIRECTORY_UNREACHABLE`（6 / 1）
  - `E_FEDERATION_REFUSED` / `E_DISCLOSURE_THRESHOLD`（6）、`E_FEDERATION_UNREACHABLE`（1）

### T3 交易界面

- Web UI 增加交易视图（挂牌/需求/凭证/撤销/受理需求等）；**只撤销凭证、不能签发**（签发只在终端，撤销=收紧、签发=放宽）。
- 撤销本机台账不存在的凭证 ID 返回 404，不假装成功。
- 新增 `REVIEW` / `LIST` / `LEASE` 三类审计事件（`dsai/trading/audit.py`）。

### T4 双主体真实链路

- 在线交付协议 **`dsai-delivery/1`**（`dsai/trading/delivery.py`）：`GET /health` + `POST /delivery`，默认绑 `127.0.0.1`，`--lan` 才绑 `0.0.0.0`（仅信任局域网），`--ttl`（默认 600s）/ `--once` 自动关闭；不做 NAT 穿透/中继。
- 视图执行 `execute_view`：`record_view` 只出白名单字段 + transform；`aggregate` 小分组抑制；`model_update` 只出均值；结果用买方 DID 派生的 X25519 公钥临时加密（HKDF-SHA256 + AES-256-GCM，AAD 绑 `grant_id/receipt_id`）。
- 锁内校验→核销→执行→回执（`LeaseManager.consume`）；并发请求次数守恒（并发 20 请求打 `limit=10` 恰好 10 条 `delivered`，另外 10 条 `refused`）。
- 交易信封 **`dsai-trade-envelope/1`**（`dsai/trading/envelope.py`）：listing/demand/match 签名信封，验签导入、收件人比对、重复导入幂等。
- 离线 bundle **只装受限视图**：每项须带 `view_kind` 与 `view_digest`，可逆即拒；导出与入站双端校验；须 `channel=offline` 凭证（在线凭证不能导出，离线凭证不能在线请求）。
- `--channel online|offline` 写进签名凭证；撤销后下一次请求在入口即拒并写 `refused` 回执（不推送通知，Q4 延续）。

### T5 自托管授权撮合目录

- 协议 **`dsai-directory/1`**（`dsai/trading/directory.py`）：用户/团队自托管的小范围公告板，不是官方托管平台。
- 默认回环、`--lan` 仅信任局域网、`--ttl`/`--once` 自动关闭；只暴露 5 条元数据路由，无价格/资金/托管入口（`/price` 等路由 404）。
- 只收签名信封元数据与披露摘要（`ref8` 只存前 8 位；禁词 + 白名单构造；描述正文不落盘）。
- 引荐复用 R1–R7 并返回全部相容项、不排序；成交事件只记条款与 `credential_id` 引用，不存凭证本体。
- **风险 1 的回答**：第一批供需来自既有双边/熟人协作关系，不建官方公共目录（`docs/trading-directory-boundary.md`）。

### T6 跨设备联邦与披露阈值

- 协议 **`dsai-federation/1`**（`dsai/trading/federated.py`）：`GET /health` + `POST /federation`，默认回环、`--lan` 仅信任局域网、`--ttl` 默认 600s / `--once`；请求体上限 2 MiB，响应 `Cache-Control: no-store`。
- **只传 `{weights, bias, n}`**：更新若夹带 `X`/`y`/`data`/`features`/`labels`/`raw` 等未声明字段，直接拒绝（不是忽略）。
- **披露阈值 F21**：`min_group` 必须为 ≥ 20 的整数；聚合样本数不足抛 `DisclosureThresholdError`、CLI 退出码 6 `E_DISCLOSURE_THRESHOLD`，拒绝输出。
- DP 同 seed 可复现（`np.random.default_rng(seed)`）；`dp_epsilon` 须 >0。
- 握手复用 `TradeBroker.authorize_federation`：用途须为 `modeling`/`training`、`channel=online`、签发方须本机、`grant_id` 一致、须过 `compute` 能力/验签/撤销/过期/次数校验；拒绝写 `refused` 回执且不消耗次数；成功核销写 `delivered` 回执与 `LEASE` 审计 `event:"federated_update"`；并发下次数守恒。
- CLI：`trade fed demo | serve | fetch | aggregate`。

---

## 4. 协议族

`docs/trade-protocol.md` 收录五个线协议（各自带字节级说明）：

- `dsai-bundle/1`（离线受限视图 bundle，T4 起 `items` 必带 `view_kind` + `view_digest`）
- `dsai-delivery/1`（在线交付，T4）
- `dsai-trade-envelope/1`（签名交易信封，T4）
- `dsai-directory/1`（授权撮合目录，T5）
- `dsai-federation/1`（跨设备联邦，T6）

---

## 5. 已知边界

- **不设货币、不设价格**；对价只是条款。没有自动撮合、没有排序「最优条件」、没有资金/托管/结算。
- 没有官方公共目录与公网托管；撮合目录是自托管的临时进程（T5），不做 NAT 穿透/中继；联邦端点同样只做回环/信任局域网，不做跨端聚合服务、不做模型托管。
- 交付/目录/联邦端点**不内置 TLS**：明文 HTTP 仅限回环或信任局域网；请求头、时序与大小对链路可见（在线交付的结果正文端到端加密，联邦只传权重与样本数）。
- 撤销不推送通知（Q4 延续）：靠受权方下一次请求被拒；离线 bundle 一旦落地即不可召回，撤销只约束后续。
- 联邦权重本身可能记忆个体信息，不是匿名保证；参与方退出后的模型遗忘（unlearning）属消亡期语义，本版不做。SMPC / FHE 后置。
- 加密不等于匿名化；PII 检测可能漏判，`no-reshare` 标签只在本实现强制。
- 界面只撤销凭证、不签发；在线交付与联邦端点在终端操作。
- 批量 `import` 仍跳过音频（沿用 v1.1.0 的边界）；模型权重未变，不重发离线包（沿用 v0.7.0 起的规则）。
- PyPI 未上传；winget / Homebrew 清单在仓库里，官方仓库未收录；二进制无代码签名与平台公证，`SHA256SUMS` 不是签名。

逐条事实与验证方式见 [`docs/trading-facts.md`](trading-facts.md) 与 [`docs/security-boundary-facts.md`](security-boundary-facts.md)。

---

## 6. 验证口径

- 全量回归：**1177 passed + 1 skipped**（210 秒）。v1.1.0 为 967 passed + 1 skipped。
- CLI 冒烟：**83 / 83 PASS**。
- 交易新增/扩展测试：`tests/test_disclosure.py`（34）、`tests/test_delivery.py`（16）、`tests/test_directory.py`（14）、`tests/test_federated.py`（30）、`tests/test_ui_trade.py`（13），以及 `tests/test_broker.py`、`tests/test_market.py`、`tests/test_trading.py`、`tests/test_cli_trading.py`、`tests/test_cli_noninteractive.py` 的契约断言。
- 验收断言：抓包 payload 无 `X`/`y` 与数据标记；参与方数据不落到对方磁盘；低于阈值的聚合请求被拒（`E_DISCLOSURE_THRESHOLD`，退出码 6）；撤销后下一请求写 `refused` 回执；并发请求次数守恒。

---

## 附：资产哈希

`SHA256SUMS` 五行取自 GitHub 服务端 asset digest，其中 wheel 与 sdist 另与本地产物哈希逐一核对一致：

```text
756fbe17aa5a2d6d71a99e99213bcc5f1dce5a1f479db8a8cc64cde1c03a983a  dsai-linux-x64
6d5c9deb7bd4e5a1b27f188974fec179d58277c04bdc04321e46c277d6d08b5b  dsai-macos-arm64
b9f9610ca251b4a439f24264ebfd528d4d32ac34fc29dff082d5271edaf2b2ea  dsai-windows-x64.exe
bd1c2f380bf74ad11e3140a40734374ecef0366f475baf74d8ea1dd28861958f  dsai_os-2.0.0-py3-none-any.whl
34e5474a542bc8ba662e58e402c3203e8d444c17d1af64c6c8820958146d9251  dsai_os-2.0.0.tar.gz
```

- 三平台二进制来自 **tag 触发的同一次全绿构建** `50362889097`（源码提交 `db5ba55`）。三个矩阵 job 全部 success：`ubuntu-latest` / `macos-15`（arm64）/ `windows-latest`。
- wheel / sdist 在本地从同一 tag 代码 `python -m build` 构建后上传，`twine check` 双产物 PASSED；干净 venv 安装 wheel 后 `dsai --version` 为 **v2.0.0**。
- 二进制体积：Linux 48.6 MB / macOS 20.1 MB / Windows 27.5 MB。
