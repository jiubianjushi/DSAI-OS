# DSAI-OS 交易模型

> 版本：V1.0　|　状态：**设计定稿；T1/T2/T3/T4/T5/T6 已落地并合为 v2.0.0 发版（2026-12-19）**　|　日期：2026-12-11（回填 2026-12-19）
> 上游：`docs/trading-delivery-plan.md`（V2.7 交付规划）、`docs/trading-phase-boundary.md`（V2.2 边界）、`docs/trade-protocol.md`（bundle 字节级协议 + `dsai-directory/1` §14 + `dsai-federation/1` §15）、`docs/trading-directory-boundary.md`（目录边界 V1.0）、`docs/trading-federation-boundary.md`（联邦边界 V1.0）
> 本文回答的是「**交易的对象、状态与判定规则是什么**」；规划回答「分几期做」，协议回答「包怎么封」。
> 落地事实表：`docs/trading-facts.md`（每行指到 `文件:函数`）。T3 已落地（交易界面，只出证明、只撤销不签发）；T4 已落地（在线交付端点 + 交易信封 + 跨端核销 + 只装受限视图的 bundle）；T5 已落地（自托管授权撮合目录，只存元数据与摘要、条件引荐、无价格入口）；T6 已落地（跨设备联邦 `dsai-federation/1`：只传权重与样本数、披露阈值 `min_group ≥ 20` 拒绝小样本聚合、握手复用 lease 授权校验并写回执）。

---

## 0. 一句话

**交易的对象既不是数据，也不是价格，而是「一次可撤销、有上限、带披露规格的取用权」。**

模型里因此有三个「不存在」：不存在条目字节的位置、不存在金额字段、不存在所有权转移。任何一处被补上，前面的产品边界就整体失效。

---

## 1. 为什么必须先有模型

不做模型直接改代码，会自然长歪成三种形状，而且每一种都「看起来能用」：

| 会自然长成的形状 | 为什么错 | 模型里对应的防线 |
|---|---|---|
| 把 `Listing` 的价格字段换成 `terms`，其余照旧 | 挂牌仍以「一条数据」为单位，买方拿到的仍是「那条数据」 | Offer 的 `refs` 只是密文引用；交付单元是 `Grant` + `ViewSpec`，不是条目 |
| 在 `delivery` 里加一个 `allow_raw=True` 后门给「内部调试」 | 一次例外就是事实上的副本买断，且不会再被删掉 | M1：交付入口只接受 `ViewSpec`，不接受 `ref` 直读 |
| 让卖方填 `classification` | 一行参数就能把 sensitive 申报成 public，合规矩阵形同虚设 | M2：分类由 vault 元数据派生，申报值只作比对 |

**模型的产出不是类图，是「哪些东西在类型上就不该存在」。**

---

## 2. 角色与术语

| 术语 | 含义 | 旧称（已废） |
|---|---|---|
| 授权方 grantor | 数据主权者，签发 Grant、执行交付 | 卖方 |
| 受权方 grantee | 持 Grant 请求取用的一方 | 买方 |
| 目录 directory | 只搬元数据、只做条件引荐 | 平台 / 交易所 |
| 条目 item | vault 里的一条数据，`ref8` 是它的密文引用 | — |
| 供给 Offer | 授权方声明的「可授什么、授到什么粒度、最多到什么程度」 | 挂牌 Listing |
| 需求 Demand | 受权方声明的「要什么、用来做什么、要多久几次」 | 出价 Order |
| 相容 compatible | 供给与需求在条件上是否相容（纯函数） | 撮合 match |
| 授权 Grant | **成交的唯一产物**，一张签名凭证 | lease / 成交 |
| 交付 Delivery | 一次凭 Grant 发生的取用 | — |
| 回执 Receipt | 交付的结果记录（成功与被拒都记） | — |

**「卖方/买方」这两个词在模型里必须消失**——它们自带「买卖标的物」的语法，一旦留在代码注释里，实现会不自觉地补一个「标的物」出来。协议文档已完成词表映射，代码注释已随 T1 清理。

---

## 3. 五个对象

```
                 ┌──────────┐   条件相容   ┌──────────┐
   授权方 ──────▶ │  Offer   │ ──────────▶ │  Demand  │ ◀────── 受权方
                 └────┬─────┘  compatible └────┬─────┘
                      │ 用户拍板                 │
                      ▼                          │
                 ┌───────────────────────────────▼─┐
                 │            Grant                │  签名凭证（唯一成交物）
                 │  purpose / terms / view /       │
                 │  channel / obligation / exp /   │
                 │  limit                          │
                 └───────────────┬─────────────────┘
                                 │ 每次取用
                                 ▼
                        ┌─────────────────┐
                        │    Delivery     │ ──▶ Receipt（delivered / refused）
                        │ 按 ViewSpec 生成 │
                        └─────────────────┘
```

### 3.1 Offer（供给声明）

```json
{
  "offer_id": "offer_…",
  "grantor_did": "did:dsai:…",
  "refs": ["a1b2c3d4", "e5f6a7b8"],
  "classification": "sensitive",
  "schema": "medical.visit.v2",
  "domain": "health",
  "disclosure": {
    "kinds": ["aggregate", "model_update"],
    "fields": ["age_band", "city_tier", "diagnosis_group"],
    "min_group": 20,
    "dp": {"required": true, "epsilon_max": 1.0}
  },
  "constraints": {
    "purposes": ["analysis", "training"],
    "max_ttl_hours": 720,
    "max_uses": 10,
    "audiences": [],
    "attribution_required": false,
    "reciprocal_required": false
  },
  "proof_summary": {"k": 20, "l": 3, "epsilon": 1.0, "pii": ["name", "phone"]},
  "status": "open",
  "created_at": "2026-12-11T08:00:00+00:00"
}
```

四条硬规则：

1. **`classification` 不由调用方填。** 它由 `refs` 的条目元数据取最高档派生；传入值与派生值不一致即拒（M2）。现有 `market.Listing.classification` 是入参且只校验「在枚举内」——卖方可以申报 public，这条必须改。
2. **`refs` 只是密文引用，不是内容。** Offer 里没有任何字段能还原字节。
3. **`disclosure` 是「上限」，不是「本次视图」。** 具体给什么粒度在 Grant 里，且只能更粗不能更细。
4. **没有价格字段。** 不是留空，是类型上不存在（M7）。

### 3.2 Demand（需求声明）

```json
{
  "demand_id": "dem_…",
  "grantee_did": "did:dsai:…",
  "schema": "medical.visit.v2",
  "domain": "health",
  "purpose": "analysis",
  "ttl_hours": 168,
  "uses": 3,
  "wanted_view": {
    "kind": "aggregate",
    "group_by": ["age_band", "city_tier"],
    "metrics": [{"name": "count"}, {"name": "avg", "field": "los_days"}],
    "min_group": 20,
    "dp": {"epsilon": 1.0}
  },
  "necessity": {
    "age_band": "分层统计 60 岁以上住院时长",
    "city_tier": "控制地区医疗资源差异"
  },
  "accepts": {"attribution": true, "reciprocal": false},
  "status": "open"
}
```

`necessity`（必要性声明）是「最小披露」的操作化：**逐字段说明为什么需要它**。它不是技术强制（协议无法验证理由真假），但它让事后审计能回答「他当时说要用这个字段做什么」，并把理由摘要绑进 Grant 签名（`necessity_digest`），事后改口就对不上号。

### 3.3 Compatibility（条件相容，纯函数）

```python
compatible(offer, demand, item_meta) -> {"ok": bool,
                                          "satisfied": [...],
                                          "unsatisfied": [{"rule": "...", "detail": "..."}]}
```

判定顺序固定（确定性、可复现、失败返回**全部**原因而不是第一条）：

| # | 规则 | 不满足时 |
|---|---|---|
| R1 | 分类 × 用途矩阵允许（§4.3） | `unsatisfied: classification_purpose` |
| R2 | `demand.purpose ∈ offer.constraints.purposes` | `purpose_not_offered` |
| R3 | `demand.ttl_hours ≤ max_ttl_hours` | `ttl_exceeds` |
| R4 | `demand.uses ≤ max_uses` | `uses_exceed` |
| R5 | `demand.wanted_view` ⊆ `offer.disclosure`（更粗可以、更细不行） | `view_too_fine` |
| R6 | `attribution_required → demand.accepts.attribution` | `obligation_not_accepted` |
| R7 | `demand.domain ∈ offer.domain`（或 offer 不限领域） | `domain_miss` |

**没有排序、没有优先级、没有竞价。** 一个需求可能同时相容多个 Offer，返回全部，由受权方自己选——目录不定价，也就没有「最优」。

### 3.4 Grant（授权）——唯一成交物

Grant 直接复用成长期 `Capability`，交易语义全部以**签名 cav** 嵌入（不可被剥离）：

```json
{
  "iss": "did:dsai:grantor", "aud": "did:dsai:grantee",
  "res": "offer_…/view",
  "cap": ["compute"],
  "cav": [
    {"op": "purpose",   "value": "analysis"},
    {"op": "terms",     "value": {"basis": "reciprocal", "note": "回授同等聚合结果"}},
    {"op": "view",      "value": {"kind": "aggregate", "group_by": ["age_band"], "metrics": [{"name": "count"}], "min_group": 20, "dp": {"epsilon": 1.0}}},
    {"op": "channel",   "value": ["online"]},
    {"op": "obligation","value": {"attribution": "标注来源 DID", "no_reshare": true}},
    {"op": "necessity", "value": "sha256:…"}
  ],
  "exp": "2026-12-18T08:00:00+00:00",
  "limit": 3,
  "sig": "…"
}
```

三个必须矫正的地方：

| 项 | 现状 | 应为 | 理由 |
|---|---|---|---|
| `cap` | `["read"]` | `["compute"]` | `read` 的语法暗示「可读条目」，实现会顺手给一条读字节的路。`compute` 才对应「按规格算一个结果」；且 `compute` 已在核心 `CAPABILITIES` 里，不新增词汇 |
| 能力校验 | `verify()` 只校验 `cap ⊆ CAPABILITIES`，**从不校验「这次操作要求哪项能力」** | 交付入口必须要求 `compute` | 现状下 `cap=["mutate"]` 的凭证照样 verify 通过。这是本次设计查出的真缺陷，T1 已补（`CredentialVerifier(require_cap=...)`）；T4 跨端入口 `DeliveryService` 与离线 bundle 导出均已要求 `compute`（`test_delivery` 断言 `cap=["mutate"]` 被拒） |
| 对价 | `{"amount": 30, "currency": "credits"}` | `{"basis": "reciprocal"}` | 无货币；条款不是数量 |

`terms.basis` 四个取值：`reciprocal`（对等回授）/ `attribution`（署名义务）/ `grant`（无偿授予）/ `none`（不设条件）。

**Grant 的三条语义约束：**

- **`limit` 是上限，不是承诺。** 授权方随时可撤销，撤销后剩余次数作废。界面文案不得写成「已购买 3 次」。
- **不可续期、不可转让、不可由目录或受权方修改。** 要放宽只能授权方重签一张新的（= 新 Grant、新审计）。
- **`channel` 决定撤销是否有效。** `online` 撤销立即生效；`offline` 的包落地后撤销只约束后续（协议 §11 已写）。`channel` 与 `necessity` 已由 T4 写入签发 cav（`lease.issue(..., channel=, necessity=)`）；`necessity` 正文只留本机台账，cav 里是 `sha256:…` 摘要。

### 3.5 Delivery 与 Receipt（交付与回执）

```json
// 请求
{"grant_id": "…", "view_spec": {…}, "at": "…", "nonce": "…"}

// 回执（成功与拒绝都写）
{
  "receipt_id": "rcpt_…",
  "grant_id": "…",
  "seq": 2,
  "at": "2026-12-12T02:11:04+00:00",
  "channel": "online",
  "view_digest": "sha256:…",
  "result_digest": "sha256:…",
  "rows": 1840, "bytes": 9216,
  "decision": "delivered",
  "reason": null
}
```

- `seq` 单调递增，**核销顺序即审计顺序**，用于验证次数守恒（M5）与发现并发超发。
- `result_digest` 只存结果哈希：双方可对账「你收到的是不是这个」，但回执本身不含内容，回执泄露等于零。
- **拒绝也写回执。** 撤销后的每一次尝试都是安全事件，不记录等于撤销只能事后靠猜。
- 现有 `lease` 台账只记「签发」，缺 `delivered` / `refused` / `revoked` 三类事件（`revoked` 现在只在撤销注册表里）。三段审计是不完整的——T2 已补齐四类事件（`lease.py:EVENT_*` / `list_events`）；T4 补齐回执字段（`lease.LeaseManager.consume` / `record_refusal`）与在线交付执行（`delivery.DeliveryService.handle_request`，拒绝亦写回执且不消耗次数）。

---

## 4. 披露规格（ViewSpec）：唯一允许跨越边界的形状

### 4.1 三类 kind

| kind | 买方拿到 | 用途 | 风险 |
|---|---|---|---|
| `record_view` | 若干条记录的若干字段（可带泛化/打码） | 逐条分析 | 最高，可能重标识 |
| `aggregate` | 分组统计值（count/avg/…），带 `min_group` | 统计洞察 | 中，可从结果反推个体 |
| `model_update` | 模型参数 / 梯度（可带 DP） | 联邦建模 | 中，模型可能记忆个体 |

**没有第四类。** 「原始条目」「整表导出」「数据库快照」都不在枚举里，解析到未知 kind 一律拒绝（默认拒绝，显式授权）。

### 4.2 字段级规则

- **直接标识符永不出现**：`name` / `phone` / `id_card` / `email` / 精确地址 / 精确出生日期 / 精确经纬度。它们不是「需要打码」，而是**不该进视图**——打码后的标识符仍是标识符，只是多了一步。
- **准标识符必须带 transform**：`age_band`（10 岁分段）、`city_tier`（1–4 线）等。没有 transform 的字段视为原值输出，仅当分类为 `public` 或该字段不在 PII 清单时才允许。
- **`aggregate` 必须 `min_group ≥ 20`**（可调高不可调低）且 `min_group ≤ 可用行数`，否则小分组会直接暴露个体。
- **`sensitive` 的 aggregate 强制 DP**（`epsilon ≤ 1.0`）；不开 DP 的聚合在小样本上等价于逐条。

### 4.3 分类 × 用途矩阵（代码必须强制）

| 分类 | `analysis` | `modeling` | `training` | 强制条件 |
|---|---|---|---|---|
| `public` | record_view / aggregate | 同左 | 同左 | 无 |
| `personal` | record_view（仅非 PII 字段）/ aggregate | aggregate / model_update | model_update | 限次 + 限期；直接标识符永不出现 |
| `sensitive` | **仅 aggregate** | **禁止** | **仅 model_update**，且逐次人工确认 | DP 强制 ε≤1.0；`min_group≥20`；`limit ≤ 10`；`ttl ≤ 720h`；字段必要性声明 |
| `critical` | 禁止 | 禁止 | 禁止 | 连授权都不开放 |

**sensitive 这一档按「更严标准」拍板（2026-12-11 确认），三点说明：**

1. **逐条视图整体不开放，没有例外。** 需要逐条敏感数据的，实际需要的是副本——而副本不做（边界 I2）。留一个「特殊审批后可以」的口子，等于把最难的判断重新塞回给用户。
2. **禁止 `modeling` 而非禁止 `training`**，因为探索性建模没有可预先声明的披露上限（问什么、看什么在过程中不断变化），无法判定「最小披露」；联邦训练有明确形态（只出参数）反而可控。
3. **`training` 逐次确认**：每一轮联邦都要授权方在线确认，不是签一次 Grant 就放开。

**这个档位是天花板，用户只能更严**（把 `limit` 调到 5、`ttl` 调到 7 天都行，调高不行）。要放宽必须改这一行文档，不能在界面上松。

### 4.4 「最小披露」的判定

`ViewSpec` 展开后要能算出一个**披露分类**，与受权方的声明、与 Grant 的上限三方比对：

```
disclosure_class(view) =
  record_view   → max(所含字段的敏感度)；含直接标识符 → 直接判非法
  aggregate     → min_group ≥ 20 且 (base=sensitive → DP 已开) ? public : personal
  model_update  → personal（模型可能记忆个体，不因 DP 而降到 public）
```

判定链（任一步失败即拒，默认拒绝）：

```
解析 ViewSpec → 拒未知 kind
  → 字段白名单（⊆ Offer.disclosure.fields）→ 拒越界
  → 直接标识符扫描 → 拒
  → transform / min_group / ε 检查 → 拒
  → 计算 disclosure_class → 若严于 Offer 上限 → 拒
  → 若严于分类 × 用途矩阵允许 → 拒
```

这套判定应落在**新模块 `dsai/trading/disclosure.py`**，纯函数、不依赖网络与 UI，与 `anonymize.py` 的分工是：

- `disclosure.py` = **事前**：给定 ViewSpec 与元数据，判定「这个颗粒度能不能给」；
- `anonymize.py` = **事后**：把已通过的 ViewSpec 真正执行成数据，并产出重标识风险报告。

现有 `anonymize.sanitize_text` 是「先脱敏再看能不能给」，顺序反了——**先判能不能给，再算怎么给**。

---

## 5. 状态机

### 5.1 Grant

```
                 ┌──────────┐
     签发 ──────▶ │ issued   │
                 └────┬─────┘
            首次成功交付 │
                 ┌────▼─────┐   uses 用尽   ┌───────────┐
                 │  active  │ ───────────▶ │ exhausted │
                 └────┬─────┘               └───────────┘
                      │ now ≥ exp            （终态）
                      ├──────────────▶ ┌─────────┐
                      │                │ expired │（终态）
        grantor 撤销   │                └─────────┘
                      ├──────────────▶ ┌─────────┐
                      │                │ revoked │（终态）
                      └────────────────┴─────────┘
```

- 五个状态，四个终态，**没有 `renewed`、没有 `extended`、没有 `transferred`**。
- 撤销可从 `issued` / `active` 进入（也能从 `exhausted` / `expired` 进入，只是没有实际作用，保留以留审计）。
- 终态不可逆：`revoked` 永远不能回到 `active`。

### 5.2 Offer / Demand

| 对象 | 状态 | 允许的转移 |
|---|---|---|
| Offer | `draft → open → matched → granted → closed` | `open/matched → withdrawn` |
| Demand | `open → matched → granted → closed` | `open/matched → withdrawn` |

`granted` 表示对应 Grant 已签发；`closed` 表示按条款完成或自然结束。**状态应由事件驱动，不由调用方直接赋值**——T2 已落成一张转移表（`market.py:_TRANSITIONS` / `_transition`），一处定义、一处测试；`match()` 只发现候选，选定由 `select_pair` / `select_match` 推进，`grant_record` 只接受 `matched` 的挂牌/需求。

### 5.3 必须拒绝的非法转移（逐条要测）

| 非法操作 | 拒绝理由 | 现有代码 |
|---|---|---|
| 已 `granted` 的 Offer 再次签 Grant | 双重授权 = 同一份数据授给两家且互不知情 | `clear` 有状态守卫 ✔ |
| `revoked` 的 Grant 再次交付 | 撤销失效 | ✔（注册表） |
| 非 `iss` 签发 / 修改 Grant | 伪造 | ✔（验签） |
| 受权方修改 `view` cav 后使用 | 放宽披露粒度 | ✔（签名覆盖 cav） |
| 目录签发或延期 Grant | 平台越权 | 模型层禁止，无代码 |
| `limit=0` 或 `ttl=0` 仍签发 | 语义上等于不授权，应直接拒而不是签一张废凭证 | ✔ T1 已拒（`lease.issue`） |
| 用 `cap=["read"]` 或 `cap=["mutate"]` 的 Grant 交付 | 能力语义错 | ✔ T1（签发默认 `compute`；`verify` 默认 `require_cap=compute`）/ T4 跨端入口已生效（`DeliveryService` 拒绝写入 refused 回执） |

---

## 6. 一次完整授权（在线主路径）

```
受权方                          目录（可选）                  授权方（主权内核）
  │                                │                              │
  │                                │        ① 选条目→派生分类→预检→Offer
  │                                │ ◀────────────────────────────┤
  │ ② 读 Offer 元数据（无正文）      │                              │
  ├───────────────────────────────▶│                              │
  │ ③ 写 Demand（purpose/ttl/uses/view/necessity）                 │
  ├───────────────────────────────▶│ ④ compatible() 全部满足→matched
  │                                ├─────────────────────────────▶│
  │                                │      ⑤ 二次合规审查（不可跳过）│
  │                                │      ⑥ 用户拍板 → 签发 Grant  │
  │ ⑦ 收到 Grant（可离线核验签名）   │ ◀────────────────────────────┤
  │                                │                              │
  │ ⑧ 持 Grant 请求 Delivery(view_spec) ──────────────────────────▶│
  │                                │   ⑨ 验签→撤销→exp→uses→view⊆grant
  │                                │      生成视图（不出条目字节）    │
  │ ◀──────────────────────────────────────────────── 结果 + 回执   │
  │                                │      ⑩ 核销 seq / 写回执       │
  │                                │                              │
  │ ⑪ 授权方撤销 → 下一次请求 refused（并写 refused 回执）           │
```

**离线降级路径**（`channel=["offline"]`）只有两处不同：

- ⑧ 变成「导出受限视图 bundle」，⑨ 的核销发生在导出时而非请求时；
- 落地后撤销只约束后续，协议 §11 已写明，界面必须同样写明。

**没有第三条路径。** 任何「把条目密文塞进包里让对方自己解」的实现都不属于这个模型。

---

## 7. 不变量（逐条可测）

| # | 不变量 | 怎么测 |
|---|---|---|
| M1 | **无内容出口**：交付只接受 `ViewSpec`，不存在「按 ref 读字节」的路径 | 对交付入口做参数模糊测试，任何入参都不能返回原条目 sha256 |
| M2 | **分类不可申报**：Offer/Demand/Grant 的分类均由 vault 派生，申报值仅作比对 | 手工把 sensitive 申报成 public，必被拒 |
| M3 | **无规格不交付**：没有 `view` cav 的 Grant 交付时拒绝（不是默认全给） | 构造无 view 的 Grant，交付返回 refused |
| M4 | **撤销可证**：撤销后所有 channel 的下一请求 refused，且留回执 | 撤销→请求→断言 refused + 回执存在 |
| M5 | **次数守恒**：`limit == delivered + remaining`，`seq` 无空洞无重复 | 并发 20 个请求打 limit=10 的 Grant，恰好 10 成功 |
| M6 | **不可自我放宽**：Grant 只能由 `iss` 重签，改动任何 cav 即签名失效 | 篡改 view/limit 后 verify 必 False |
| M7 | **无货币**：模型与代码里不存在 `amount`/`price`/`balance`/`currency` | `grep -c` 为 0（T1 验收已含） |
| M8 | **离线包只装视图**：bundle 的 `items` 必须是 ViewSpec 产物 | 解包后断言每项都有 `view_digest` 且无原条目摘要 |

M1/M3 的差别值得强调：**M3 防的是「忘规格默认放行」，M1 防的是「有规格但另有后门」**。两个都要，只做一个都会漏。

---

## 8. 与现有代码的映射

| 模型对象 | 现有落点 | 处置 | 期 |
|---|---|---|---|
| Offer | `market.Listing` | 去 `suggested_price`；加 `disclosure`/`constraints`；`classification` 改派生（M2） | T2 ✅ |
| Demand | `market.Order` | 去 `offer_price`；加 `wanted_view`/`necessity`/`accepts` | T2 ✅ |
| `compatible()` | `market.match`（价格优先） | 重写为 §3.3 的 R1–R7 | T2 ✅ |
| Grant | `lease.Capability` | `cap` → `["compute"]`；cav 增 `view`/`channel`/`necessity`；`terms` 替 `consideration` | T1 ✅ / T4 ✅（`channel`/`necessity` 入 cav 与签发事件） |
| 能力校验 | `CredentialVerifier._verify_single` | 加 `require_cap`，交付入口要求 `compute` | T1 ✅（记账与 `verify` 默认）/ T4 ✅（`DeliveryService` 与离线 bundle 导出均要求 `compute`） |
| Delivery | — | 新增 `dsai/trading/delivery.py`（视图执行 + 在线端点 `DeliveryServer` + `DeliveryClient`）；信封 `dsai/trading/envelope.py`；`bundle` 只装受限视图 | T4 ✅ |
| 目录（撮合目录） | — | 新增 `dsai/trading/directory.py`（`DirectoryService` / `DirectoryServer` / `DirectoryClient`）；`market.candidate_listings` 从 `MarketPlatform._candidates` 抽出共用；目录只存 Offer/Demand 元数据与摘要、复用 R1–R7 引荐、只记 `credential_id` 成交事件 | T5 ✅ |
| 联邦模型更新（跨设备） | `federated.py`（内存数组，单进程） | 扩展为 `dsai-federation/1`：`FederationService` / `FederationServer` / `FederationClient` 只传 `{weights, bias, n}`，夹带原始字段即拒；`FedServer` 强制披露阈值 `min_group ≥ 20`（`DisclosureThresholdError`）；DP seed 可复现；握手复用 `TradeBroker.authorize_federation` 并核销写回执 | T6 ✅ |
| Receipt | `lease._ledger`（仅签发） | 扩为 `issued/delivered/refused/revoked` 四类事件 + 回执（`receipt_id/seq/remaining/view_digest/result_digest/rows/bytes/channel`） | T2 ✅ / T4 ✅ |
| ViewSpec 判定 | `anonymize.py`（事后脱敏） | 新增 `disclosure.py`（事前判定），`anonymize` 退回执行层 | T2 ✅ |
| 成交记录 | `market.clear` / `Trade` | 正名 `grant_record`；删 `price`/`currency` | T1 ✅ 正名 / T2 ✅ 落地（`DealRecord`） |
| 价格字段 | `pricing.suggest_price` | `value_band`，`finalize` 删除 | T1 ✅ |

**新增模块的依赖方向**：`disclosure.py` 只依赖条目元数据与 PII 清单，**不依赖** 网络、UI、LLM。这样它可以被合规审查、界面预检、交付入口三处复用而不会拖进任何外部依赖。

---

## 9. 与分期 T1–T6 的对应

| 期 | 本模型交付的部分 | 不做的部分 |
|---|---|---|
| T1 语义矫正 | Grant 定型（`compute` / `terms` / 无金额）、删 `copy`、sensitive 硬条件 | 不新增对象，只减字段 | ✅ 已落地（2026-12-18） |
| T2 契约收口 | Offer / Demand / `compatible()` / Receipt 四类事件落契约与持久化；`disclosure.py` 判定链 | 不做界面、不做交付 | ✅ 已落地（2026-12-18；事实表 `docs/trading-facts.md`） |
| T3 交易界面 | Offer 表单 = `constraints` + `disclosure` 上限；授权与回执时间线 | 界面不暴露 ViewSpec 内容，只出证明 | ✅ 已落地（2026-12-19；`ui_server._trade_snapshot` 只出 `disclosure_report` 与 `view_kind/view_digest`，界面只撤销不签发） |
| T4 双主体 | Delivery 真实发生、跨端核销、离线包只装视图 | 不做目录、不做自动撮合 | ✅ 已落地（2026-12-19；`delivery.py` / `envelope.py` / `bundle.py`；`tests/test_delivery.py` 16 项 + 全量 `1149 passed + 1 skipped`；已随 v2.0.0 发布） |
| T5 撮合目录 | Offer / Demand 上目录，只搬元数据与相容判定 | 目录无价格入口、无资金 | ✅ 已落地（2026-12-19；`directory.py` 协议 `dsai-directory/1`、`market.candidate_listings` 共用；`tests/test_directory.py` 14 项 + 全量 `1163 passed + 1 skipped`；边界与风险 1 回答见 `docs/trading-directory-boundary.md`；已随 v2.0.0 发布） |
| T6 隐私计算 | `aggregate` 的披露阈值、`model_update` 的跨设备形态 | FHE / SMPC 仍后置 | ✅ 已落地（2026-12-19；`federated.py` 协议 `dsai-federation/1`、`DisclosureThresholdError`、`FederationClient.aggregate(seed=…)`；`tests/test_federated.py` 30 项 + 全量 `1177 passed + 1 skipped`；边界见 `docs/trading-federation-boundary.md`；已随 v2.0.0 发布） |

**T1 之外的所有期都要读这一份模型**——它是判断「这个功能属不属于交易期」的唯一尺子：凡是需要「条目字节」或「金额」才能实现的功能，一律不属于。

---

## 10. 明确不建模的东西

| 不建模 | 理由 |
|---|---|
| 价格 / 余额 / 充值 / 提现 / 结算 | 无货币（I3）。没有的字段不需要「默认 0」兜底 |
| 所有权转移 | 授权不转移所有权，只转移一次取用权 |
| 争议仲裁 / 违约金 / SLA | 无对价即无债权，谈不上违约 |
| 数据质量评级 | 缺指标体系，且与「授权」正交 |
| 「匿名化是否成立」的法律认定 | 只出 k/l/ε 技术指标，判断权在用户与法务（P6） |
| 互惠条款的强制执行 | `reciprocal` 只是声明，协议不校验对方是否回授。写成强制等于假装有执行力 |

---

## 11. 未决问题

| # | 问题 | 影响 |
|---|---|---|
| Q1 | `personal` 的 `record_view` 是否也要 DP？（现在只要求打码 + 泛化） | 影响 T2 判定链的严格度 |
| Q2 | `aggregate` 的 `min_group` 默认 20 是否合适？（健康类数据可能需 50） | 可按 domain 设不同阈值，但要一处定义 |
| Q3 | 同一 Offer 的多个 `refs` 混合分类时，是否整体按最高档？（当前：是） | 混合档会让 public 条目也被严管，可能需拆 Offer |
| Q4 | 撤销后是否需要通知受权方（还是只靠下次请求被拒） | 影响 T4 的端点设计，不影响模型。**已定（2026-12-19，边界 V2.0 §6.7）**：不推送通知——下一次请求入口即拒并写 `refused` 回执（不消耗次数）；离线副本不可召回，只约束后续 |
