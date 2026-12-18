# DSAI-OS 交易期交付规划

> 版本：V2.7　|　状态：**规划定稿；T1–T6 全部完成，合为 v2.0.0 已发布（2026-12-19，tag `v2.0.0`）**　|　日期：2026-12-11（回填 2026-12-19）
> 上游文档：`docs/trading-phase-boundary.md`（边界 V2.2）、`docs/trade-model.md`（**交易模型 V1.0**）、`docs/trade-protocol.md`（协议，含 §15 `dsai-federation/1`）、`docs/capability-spec.md`（凭证规范）、`docs/trading-directory-boundary.md`（**目录边界 V1.0**）、`docs/trading-federation-boundary.md`（**联邦边界 V1.0**）
> 前置阶段：成熟期（v1）与自愈期（v2）已于 v1.1.0 收尾，对账见 `docs/maturity-phase-boundary.md` §10、`docs/self-healing-phase-boundary.md` §10
>
> **V2.7 相对 V2.6 的变化**：**v2.0.0 发版（2026-12-19）**——交易期六期（T1–T6）合为一版发布；原版本表里 v1.2.0（T1–T3）/ v1.3.0（T4）/ v2.0.0（T5）/ v2.x（T6）的细分**不再单独发版**，以 §6 的 v2.0.0 单行为准；新建 `docs/release-notes-v2.0.0.md`；§12 改为发版收尾。T1 语义矫正、T2 契约收口、T3 交易界面、T4 双主体、T5 撮合目录、T6 跨设备联邦全部进入 v2.0.0。
>
> **V2.6 相对 V2.5 的变化**：**T6 隐私计算产品化已完成（2026-12-19，工作区，未发版）**；新建 `docs/trading-federation-boundary.md`（V1.0）；§4 回填 F21/F54/F55 落点（`dsai/trading/federated.py` 跨设备协议 `dsai-federation/1`、披露阈值、DP 可复现）；§5 T6 补落地状态；§6 版本表与当前状态更新；§12 下一步改为「交易期各期已全部落地，待提交/版本化/发版」。T6 归 v2.x（待发版）。
>
>
> **V2.4 相对 V2.3 的变化**：**T4 双主体真实链路已完成（2026-12-19，工作区，未发版）**；F69 在 `trading-phase-boundary.md` V2.0 定死为「仅局域网/回环临时监听」；§4 回填 F48 / F66–F69 落点；§5 T4 补落地状态；§8 风险 2 落定；§11 #9 跨端入口已生效；§12 下一步改为 T5。T4 归 v1.3.0（待发版）。事实表刷新见 `docs/trading-facts.md`。
>
> **V2.3 相对 V2.2 的变化**：**T3 交易界面已完成（2026-12-19，工作区，未发版）**；§4 功能全集回填 F29/F42/F60–F63/F72–F74 的界面落点；§5 T3 补落地状态；§12 下一步改为 T4 双主体。T1+T2+T3 合成 v1.2.0（待发版）。事实表刷新见 `docs/trading-facts.md`。
>
> **V2.2 相对 V2.1 的变化**：**T1 语义矫正与 T2 契约收口已完成（工作区，未发版）**；§4 功能全集回填实际代码落点与完成标记；§5 T1/T2 补落地状态；风险 5 落定「整包按最高档」；§11 #10 已清；§12 下一步为 T3 交易界面。事实表见 `docs/trading-facts.md`。
>
> **V2.1 相对 V2.0 的变化**：`sensitive` 从严档**已确认执行**（§1.3，不再待定）；交易模型定稿，对象与判定规则移入 `docs/trade-model.md`；F06 补「分类由 vault 派生、不接受申报」（M2）；F13 细化为四项硬条件；风险 3 关闭、新增风险 5（敏感数据不出逐条视图的产品后果）。
>
> **V2.0 相对 V1.0 的变化**：§1 锁定三条产品边界（无货币 / 个人数据不可交易 / 只做授权），删去「副本买断」整条路线；分期由五期改为六期（语义矫正与契约收口拆开）；新增 §4 功能全集（74 项，逐项归期）与 §11 代码冲突清单。
> 这三条不是建议，是**已拍板**的边界，后续任何一期不得绕开。

---

## 0. 一句话结论

**交易期不缺语义，缺「第二个主体」——而在接上第二个主体之前，必须先把自己的语义改对。**

`dsai/trading/` 十个模块 2093 行、105 项测试全过、已随 v1.1.0 发布。但它是在一套**已被推翻的前提**下写的：假设可以卖「脱敏后的数据副本」、假设对价是货币「钻」。这两条都不成立。所以交易期的第一件事不是接网络，是**把代码里的旧前提拆掉**——否则后面每一期都在给一个不该存在的功能加外壳。

---

## 1. 三条锁定的边界

### 1.1 不设货币，不做预付资金

**没有「钻」，没有余额，没有充值，没有提现，没有对价金额。**

| 原设计 | 现状 | 处置 |
|---|---|---|
| `constants.CURRENCY = "credits"`，注释写「1 钻 = 1 元（决策已拍板）」 | 该决策已推翻 | 删除 `CURRENCY`；`_validate_consideration` 不再接受 `amount`/`currency` |
| `settle_lease` 写 `{"amount": match.price, "currency": CURRENCY}` | 同上 | 改为写「非货币条款」 |
| UI 文案 `--amount 钻`、`建议价: N 钻`、`成交价=N 钻` | 同上 | 改为「授权条件」，不再是价格 |

**对价改为条款（`terms`）**，只描述双方约定的非货币条件：

```json
{"basis": "reciprocal"}    // reciprocal 对等回授 / attribution 署名义务 / grant 无偿授予 / none 不设条件
```

为什么要保留一个 `terms` 字段而不是全删：授权仍需记录「以什么条件授出的」，否则事后无法回答「我当初为什么同意给他」。但它**不可兑换、不可累计、不构成债权**，是条款不是一个数量。

**直接后果：市场不能靠价格撮合。** 价格是唯一的全局可比标量，删掉它之后，撮合只能靠**条件匹配**（用途 / 期限 / 次数 / 分类 / 领域）。这不是缺陷，是「不设货币」的必然形状——详见 §1.5。

### 1.2 个人数据不可交易，只做授权

**没有「副本买断」。一次也不做。`copy` 这条交易类型整体作废。**

依据是《个人信息保护法》第 23 条（向第三方提供须单独同意）与第 4 条对「匿名化」的严格定义：匿名化要求「无法识别特定自然人且不能复原」。技术上的 k-匿名 + 差分隐私只能降低重标识概率，**不等于法律意义上的匿名化**——一旦被判定可复原，卖方交付的就是「个人信息的买卖」。

因此不设「脱敏后即可卖副本」这条中间路线。理由很实际：**这条路线把最难的判断（脱敏够不够）推给了用户**，而用户没有能力做出这个判断，平台也没有资格替他背书。

### 1.3 分类 × 类型矩阵（代码必须强制）

| 条目分类 | `lease` 授权使用 | `copy` 副本 | 说明 |
|---|---|---|---|
| `public` | ✅ 允许 | ❌ 不提供 | 公开数据本就可自由使用，授权只有署名与溯源意义 |
| `personal` | ✅ 允许（数据不出设备） | ❌ **禁止** | 法律风险低是因为**交付的不是数据**，见 §1.4 |
| `sensitive` | ⚠️ 允许，但条件更严 | ❌ **禁止** | 强制四项：`limit ≤ 10` + `ttl ≤ 720h` + **用途限 `analysis`（`modeling` 禁止、`training` 逐次确认）** + **不出逐条视图（只出 aggregate / model_update，DP 强制）** |
| `critical` | ❌ 禁止 | ❌ 禁止 | 连授权都不开放（现有代码已如此） |

`sensitive` 那一行已按「**更严标准**」确认执行（2026-12-11 拍板），不是待定项。完整判定（含字段级规则与披露分类计算）在 `docs/trade-model.md` §4.3–4.4；本表只列结论。

最严的一条是**逐条视图整体不开放**：`sensitive` 只能以聚合结果或模型参数的形式离开。理由很直接——需要逐条敏感数据的人，实际需要的是副本，而副本不做（I2）。留一个「特殊审批后可以」的口子，等于把最难的判断重新塞回给用户。

### 1.4 「授权」授权的是什么：交付结果，不交付数据

这是整份规划里最容易被实现错的一条。

`lease` 的原型是「签发一张凭证，凭证写着他可以读」——但**凭证本身不搬运数据**。数据留在卖方设备。所以「买方使用」只有两种物理形态：

| 形态 | 买方拿到什么 | 撤销是否有效 | 代价 |
|---|---|---|---|
| **在线（主路径）** | 计算结果 / 受限视图（当场生成、不落地原始字段） | **有效**：下一次请求即拒 | 卖方须可达（P2P 端点，非中心化平台） |
| **离线（降级）** | 一次性受限视图包（`bundle`） | **只能约束后续，无法召回已落地的包** | 必须限死：单次、不可累积、无原始字段、粒度受限 |

**已落地的东西收不回来，这一点必须写进协议，不能含糊。** 所以：

- 主路径是**在线点对点**（T4），撤销语义才真正成立；
- 离线包（`bundle`）**只装受限视图**，不装原始条目密文——否则它就是事实上的副本买断，只是换了个名字；
- `bundle` 里那个 `CAPABILITY.json` 从「副本许可」改为「本次交付对应的凭证引用 + 到期时间」，用于事后对账，不用于续期。

### 1.5 三条必然推论（都是被决策推出来的，不是新增主张）

**推论一：撮合从「价格发现」变成「条件匹配」。**
没有价格，就没有「谁出价高谁得到」。撮合输入是 `(purpose, ttl, limit, classification, domain)` 的兼容性，输出是「条件相容的双方」。平台的角色从「交易所」降为「**授权撮合目录**」——它引荐，不定价。

**推论二：`pricing.py` 从「定价器」变成「价值评估器」。**
`assess_value` 的四个因子（稀有度 / 完整度 / 时效 / 敏感度）本身是好的，但输出不能再是「建议卖 N 钻」。改为回答「**这条数据在哪些用途上有价值、稀缺度多高、授权出去的风险多大**」——用于决定「要不要授权、授给谁、设多长期限」，而不是算一个卖价。`suggest_price` 改名 `value_band`（价值档），`finalize` 取消（没有价格可拍板）。

**推论三：`anonymize.py` 从「生产可售副本」变成「披露控制」。**
k-匿名、l-多样性、差分隐私这套工具不删，但用途变了：

| 原用途 | 新用途 |
|---|---|
| 把条目脱敏成可售副本 | 在线授权时生成**最小披露视图**（只给必要字段，PII 不出） |
| 证明副本不可逆 | 证明**本次交付的视图**不可重标识（`reidentification_report` 照用） |
| 副本定价依据 | 聚合结果的**披露阈值**（联邦/统计结果防反推个体） |

**所以这三个模块一个都不删。** 删掉的是「copy 交易类型」，留下的能力全部改投到「授权 + 最小披露」这条路上。

### 1.6 交易模型（对象与判定规则）

三条边界只说了「不能做什么」，还需要一份说清「那到底交易什么」的模型，否则实现仍会照着旧的 `Listing/Order/clear` 形状长。模型单独成文：**`docs/trade-model.md`（V1.0）**，要点：

- 五个对象 **Offer / Demand / Compatibility / Grant / Delivery（+ Receipt）**，成交的唯一产物是 Grant，不是「一条数据」；
- 全部跨越边界的形状收敛为 **`ViewSpec` 三类 kind**（`record_view` / `aggregate` / `model_update`），没有第四类；
- 分类 **由 vault 派生、不接受申报**（否则一行参数就能把 sensitive 说成 public）；
- 凭证能力由 `cap=["read"]` 改 **`cap=["compute"]`**——`read` 的语法会诱导实现者开一条读字节的路；
- 撤销之后**拒绝也要写回执**，否则撤销只能事后靠猜。

本期规划与模型冲突时，**以模型为准**（模型更接近「产品的真实形状」），并把冲突记进 §11。

---

## 2. 起点盘点（先说实数）

### 2.1 已有代码

| 模块 | 行数 | 职责 | 命令入口 | 与 §1 的关系 |
|---|---|---|---|---|
| `lease.py` | 238 | 授权凭证签发/校验/撤销/次数/台账 | `trade lease`·`revoke`·`leases` | 保留，改对价结构 |
| `anonymize.py` | 287 | 打码 / k-匿名 / l-多样性 / DP / 重标识报告 | `trade anonymize` | 保留，改用途为披露控制 |
| `pricing.py` | 194 | 价值因子评估 + 建议价 | `trade price` | 保留，去价格化 |
| `compliance.py` | 146 | 交易前合规审查 | `trade review` | **改**：copy 一律拒、sensitive 的 lease 加硬条件 |
| `market.py` | 360 | 挂牌/出价/撮合/清算/撤单 | `trade market demo` | **改**：撮合去价格、加成交前复审 |
| `federated.py` | 185 | FedAvg + 可选 DP | `trade fed demo` | 保留，T6 已跨设备化（`dsai-federation/1`） |
| `broker.py` | 205 | 合规→挂牌→撮合→清算→交付编排 | `trade broker demo` | **改**：删 `settle_copy` |
| `bundle.py` | 357 | 密封封装（Ed25519→X25519 + HKDF + AES-GCM） | `trade export/import/inspect-bundle` | 保留，改装载内容 |
| `constants.py` | 39 | 类型 / 分类 / 货币 / 风险档 | — | **改**：删 `CURRENCY`、删 `TRADE_COPY` |

测试合计 **105 项**（`test_trading` 30 · `test_market` 26 · `test_federated` 16 · `test_capability` 27 · `test_cli_trading` 6），全过。已打进 `dsai_os-1.1.0` wheel。

**注意：这 105 项里有相当一部分测的是即将作废的语义**（copy 交付、价格撮合、对价金额）。T1 会有一批测试需要重写而不是修修补补——这不是测试坏了，是它们守护的东西被推翻了。

### 2.2 「看起来有，其实不是真的」三处

| 能力 | 文档说法 | 代码实际 |
|---|---|---|
| **市场平台** | 「平台负责挂牌/撮合/清算，零知识托管，全程不见明文」 | `MarketPlatform` 是**进程内对象**，无任何 socket/http。「平台不见明文」目前是**因为没有平台**而自动成立的，不是被架构保证的 |
| **联邦学习** | 「数据不出本地即可联合计算」 | `FedClient` 拿的是构造时传入的 `X`/`y` numpy 数组。跨设备时「只传权重与样本数」要靠传输层保证，现在靠调用方自觉 |
| **清算** | 「撮合→清算→交付闭环」 | `clear()` 只记对价字段与凭证 ID，**没有支付、没有结算、没有对账文件**。且既然不设货币，它连「清算」都不该叫——应正名为**成交记录** |

### 2.3 契约层是倒退的

M1 给只读命令立了规矩：`--json` + 退出码 0–6 唯一定义在 `dsai/cli_contract.py`。交易期是唯一没跟上的子系统：

- `trade` 全部子命令 `print` 文本，**不支持 `--json`**；
- `trade review` 不合规时打印 findings 后 `return`——**退出码 0**；
- 交易错误常量是 `constants.py` 的业务枚举，**不是**契约码。

后果很具体：交易要被界面、脚本、未来端点调用。退出码 0 表示成功、实际被合规拦下，等于把「是否成交」的判断推给读输出文本的人。

### 2.4 界面零覆盖（v1.1.0 现状；T3 已补交易视图，见 §5 T3 落地状态）

17 个视图里没有交易。UI 中 4 处 `trade` 全是 bundle 导入导出提示文案。

---

## 3. 交付原则

| # | 原则 | 理由 |
|---|---|---|
| P1 | **语义先于契约，契约先于界面** | 三者的依赖是单向的。语义错的时候，契约会把错的东西固定下来，界面会给它做漂亮外壳 |
| P2 | **明文永不出主权内核** | 交付物只有「凭证」与「按凭证当场生成的视图/结果」。任何要求明文出内核的功能归「永不」 |
| P3 | **不可撤回的事，要么不做，要么写明** | 离线包落地后无法召回——可以做，但协议与界面必须讲清「撤销只约束后续」 |
| P4 | **先接两个人，再谈一个目录** | 双主体（T4）先于平台（T5）。先建目录等于先建一个没人用的地方，还提前承担服务端攻击面 |
| P5 | **每期独立可验收** | 每期结束能跑全量回归并给出可复现脚本，不做大爆炸交付 |
| P6 | **不替用户承诺法律判断** | 脱敏够不够、这项授权合不合法，只出技术与事实，判断权在用户与法务 |

---

## 4. 功能全集与归期

交易期的全部功能在此一处列全，共 **74 项**。每项标注现有代码位置（`—` 表示尚无实现）与归属期次。**这张表是交易期的总账，任何一期不得遗漏或夹带表外功能。**

编号按**功能分组**排列，不是数值顺序（例如 F64/F65 属目录侧，排在撮合组末尾）；引用时以编号为准。

期次：T1 语义矫正 · T2 契约收口 · T3 交易界面 · T4 双主体 · T5 撮合目录 · T6 隐私计算

### 4.1 交易对象与可交易性（8 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F01 | 交易类型：仅 `lease` | `constants.TRADE_LEASE` | T1 ✅ |
| F02 | 删除 `copy` 类型，任何入口传 `copy` → `E_TRADE_FORBIDDEN` | `constants.RETIRED_TRADE_TYPES`；`compliance.review`；`market.list`/`bid` | T1 ✅ |
| F03 | 明文交易永禁（`plaintext` 保留为拒绝哨兵，不可作为可选项暴露） | `compliance.review` 步 0 | T1 ✅ |
| F04 | 分类 × 类型矩阵强制（§1.3），`sensitive` 的 lease 加硬条件 | `compliance.review` / `_review_sensitive` | T1 ✅ |
| F05 | 用途限定校验（`analysis`/`modeling`/`training`） | `lease.PURPOSES`；`market.list`/`bid` | T1 ✅ |
| F06 | 挂牌前可交易性预检：已销毁 / `never` 出站 / 无 `media_meta` 的条目不得挂牌；**分类由 vault 元数据派生，调用方申报值只作比对，不一致即拒**（M2） | `compliance.preflight`；`disclosure.derive_classification`/`claimed_matches`；`market.list`；`broker.prepare_listing` | T2 ✅ |
| F07 | 对价条款化：删 `amount`/`currency`，改 `terms.basis` | `lease.validate_terms` | T1 ✅ |
| F08 | 署名与溯源义务可写入条款（`attribution`） | `lease.validate_terms`；`broker.prepare_listing`（`constraints.attribution_required`） | T1 ✅ |

### 4.2 合规审查（6 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F09 | 审查结果三级（blocks / warnings / findings），每条指到具体原因 | `compliance.review` | 有 |
| F10 | 脱敏/披露证明校验（`reversible=false` + 风险档在 `low/medium`） | `compliance.review`（T2 起披露规格由 `disclosure.judge_view` 事前判定；`reversible` 字段随 copy 路线作废） | 已调整 |
| F11 | **两次审查**：挂牌前 + 成交前各一次，成交前那次不可被界面跳过 | `broker.prepare_listing` + `broker.precheck_settlement` / `settle_lease`；`cli._trade_market_accept` | T2 ✅ |
| F12 | 审查结论进审计（`access_log` 记 `REVIEW` 事件，含结论摘要） | `compliance._audit`（`vault.note_access(ref, "REVIEW", json)`） | T2 ✅ |
| F13 | `sensitive` 的 lease 四项硬条件缺一即拒：`limit ≤ 10`、`ttl ≤ 720h`、用途 `analysis`（`modeling` 禁、`training` 逐次确认）、披露规格不出逐条视图 | `compliance._review_sensitive`（第四项） + `disclosure.judge_view`（三类 kind / DP ε≤1.0 / min_group≥20） | T1 ✅ + T2 ✅（第四项） |
| F14 | 审查器不依赖 AI：规则判定，AI 只能在 `findings` 里补充解释 | `compliance` 纯规则 | 有 |

### 4.3 脱敏与披露控制（7 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F15 | 文本打码（`mask_text`，按 PII 类型替换） | `anonymize.mask_text` | 有 |
| F16 | 生成受限视图 + 可逆性证明（`SanitizedCopy`） | `anonymize.sanitize_text` | 有，改用途 |
| F17 | k-匿名（准标识符分组 + 泛化） | `anonymize.k_anonymize` | 有 |
| F18 | l-多样性（敏感属性每组至少 l 种取值） | `anonymize.l_diversity` | 有 |
| F19 | 拉普拉斯噪声 / 数值 DP（`privatize`，ε 可配） | `anonymize.laplace_noise`·`privatize` | 有 |
| F20 | 重标识风险报告（k / l / ε 三项一并出结论） | `anonymize.reidentification_report` | 有 |
| F21 | 披露阈值：聚合结果样本数低于阈值时拒绝输出（防从结果反推个体） | `federated.FedServer._check_min_group` / `DisclosureThresholdError`；`FedServer.fedavg/aggregate/run_round`、`FederationClient.aggregate`（`min_group ≥ MIN_GROUP_FLOOR=20`）；CLI `trade fed aggregate` → `E_DISCLOSURE_THRESHOLD`(6) | T6 ✅ |

### 4.4 授权凭证（9 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F22 | 签发（`purpose` / `ttl` / `limit` / `terms`，签名 cav 绑定） | `lease.issue` | 有 |
| F23 | 验签（`CredentialVerifier`，复用成长期能力） | `lease.verify` | 有 |
| F24 | 撤销（注册表 + 立即生效） | `lease.revoke` | 有 |
| F25 | 次数核销（递减 / 用尽即失效） | `lease.consume`·`remaining_uses` | 有 |
| F26 | 过期自动失效（`exp`） | `Capability.exp` | 有 |
| F27 | 台账四类事件：签发 / 交付 / 拒绝 / 撤销（现状只落「签发」，`delivered`/`refused` 缺失，`revoked` 仅在撤销注册表） | `lease.EVENT_*` / `_record_event` / `consume` / `verify(record_refusal=True)` / `revoke` | T2 ✅ |
| F28 | 撤销跨实例可见 | `RevocationRegistry`（M7 已修） | 有 |
| F29 | 凭证列表（含剩余次数 / 到期 / 是否已撤销） | `lease.list_active`·`list_revoked`；`ui_server._trade_snapshot`（credentials：limit/delivered/remaining/exp/revoked/expired/active/view_kind/view_digest） | T3 ✅ |
| F30 | 凭证只能撤销、不能由平台或买方延期/续签 | 不对称设计 | 有 |

### 4.5 价值评估（4 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F31 | 价值因子评估（稀有度 / 完整度 / 时效 / 敏感度） | `pricing.assess_value` | 有，去价格 |
| F32 | 价值档（`value_band`，替代 `suggest_price`） | `pricing.value_band` | T1 ✅ |
| F33 | 评估解释（逐因子说明，可读文本） | `pricing.explain` | 有 |
| F34 | 取消 `finalize`（无价格可拍板；改为用户拍板「是否授权 + 条件」） | `pricing.finalize` 已删 | T1 ✅ |

### 4.6 撮合（9 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F35 | 挂牌（含披露证明摘要，不含内容） | `market.Listing` / `MarketPlatform.list`（`disclosure`/`constraints`） | 有 + T2 ✅ |
| F36 | 需求登记（买方声明 purpose / 领域 / 期限要求，替代「出价」） | `market.Order` / `MarketPlatform.bid`（`wanted_view`/`necessity`/`accepts`） | T2 ✅ |
| F37 | **条件匹配**（用途相容 / 期限相容 / 分类可授 / 领域命中），非价格优先 | `market.compatible`（R1–R7，返回全部原因）/ `MarketPlatform.match` / `select_pair` | T2 ✅ |
| F38 | 成交记录（原 `clear`，正名；只记条款与凭证 ID，不记金额） | `market.DealRecord` / `MarketPlatform.grant_record` / `list_deals` | T1 ✅ 正名 / T2 ✅ 落地 |
| F39 | 撤单（挂牌 / 需求两侧） | `cancel_listing` / `cancel_order`（`open`/`matched` → `withdrawn`） | 有 |
| F40 | 成交与挂牌导出（JSON，供对账） | `market.export` / `dumps` | 有 |
| F41 | **持久化**：挂牌 / 需求 / 成交落库（当前只在内存，进程退出即失） | `market._save` / `_load`（原子写 `.meta/market.json`；`cli._market_platform`） | T2 ✅ |
| F42 | 撮合历史可查（按条目 / 按对手方 / 按时间） | `ui_server._trade_snapshot`（deals）；`ui_web.py` 成交记录筛选（关键词 / 对手方 / 时间） | T3 ✅ |
| F43 | 重复挂牌检测（同一条目已有生效挂牌时提示而非静默重复） | `market.MarketPlatform.list` | T2 ✅ |
| F64 | 目录侧挂牌登记（服务端只收元数据与披露证明摘要，不收正文） | `directory.py:DirectoryService.register_listing` / `register_demand`（`directory.py:_verified_payload` 验签 + 只信 `sender_did`；字段禁词 `FORBIDDEN_CONTENT_KEYS` + 顶层白名单 + 记录只按白名单构造；`description` / `necessity` 不落盘）；CLI `trade directory publish` | T5 ✅ |
| F65 | 目录侧条件匹配与引荐（按用途相容 / 期限相容 / 领域命中，**不按价格**） | `directory.py:DirectoryService.refer`；复用 `market.compatible`（R1–R7，返回全部 `unsatisfied`）与 `market.candidate_listings`（`MarketPlatform._candidates` 同源）；HTTP `GET /refer`；CLI `trade directory refer` | T5 ✅ |

### 4.7 交付与封装（6 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F44 | bundle 导出（Ed25519→X25519 + HKDF + AES-GCM + 清单签名） | `bundle.export_bundle` | 有 |
| F45 | bundle 清单核验（`MANIFEST.sha256` + 清单签名） | `bundle.inspect_bundle` | 有 |
| F46 | bundle 导入（落 `/ingress/<did8>`、策略固定 `gated`、标签带 `no-reshare`） | `bundle.import_bundle` | 有 |
| F47 | 许可条款摘要（`license_digest`，条款不可篡改） | `bundle.license_digest` | 有 |
| F48 | **bundle 装载内容改造**：只装受限视图 + 凭证引用，不装原始条目密文 | `bundle.export_bundle`（item 须带 `view_kind`+`view_digest`+非可逆 proof）/ `bundle.import_bundle`（缺即拒）/ `cli._trade_export_bundle`（只认 `channel=offline`、按规格执行视图后打包） | T4 ✅ |
| F49 | 一次性下载令牌（导出产物不可重复下载） | UI 既有 | 有 |

### 4.8 联邦 / 隐私计算（6 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F50 | 本地更新（只产梯度，不传数据） | `federated.FedClient.local_update` | 有 |
| F51 | FedAvg 聚合（样本数加权） | `fedavg`·`aggregate` | 有 |
| F52 | 聚合可选 DP（噪声注入，种子可复现） | `aggregate` + `laplace_noise` | 有 |
| F53 | 轮次编排 | `run_round` | 有 |
| F54 | 参与须持有效 lease 且用途为 `modeling`/`training` | `broker.TradeBroker.authorize_federation`（失败写 `refused` 并返回 `receipt`）；T6 扩到传输层 `federated.FederationService._handle_locked`（签发方本机 / `online` 通道 / `grant_id` 一致 / 用途与 `compute` 能力 / 核销写回执） | 有（T6 ✅） |
| F55 | 跨设备握手（只传权重与样本数，抓包可证） | `federated.FederationService` / `FederationServer` / `FederationClient`（`dsai-federation/1`，`GET /health` + `POST /federation`，只接受 `{weights, bias, n}`，夹带原始字段即拒）；CLI `trade fed serve/fetch`；`tests/test_federated.py::TestFederationHttp` | T6 ✅ |

### 4.9 契约与界面（8 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F56 | `trade` 全子命令支持 `--json`（复用只读命令同一套 emit） | `cli._cmd_trade` 全分支返回结构化数据 | T2 ✅ |
| F57 | 契约码 `E_TRADE_BLOCKED` / `E_TRADE_FORBIDDEN` / `E_NO_VALID_LEASE` / `E_NO_SUCH_LISTING` → 退出码 6 | `cli_contract._CODE_TO_EXIT`（四个全部入表） | T2 ✅ |
| F58 | `trade review` 不合规退出码 6，JSON 带 `findings` | `cli._trade_review` | T1 ✅ |
| F59 | **交易事实表**（`docs/trading-facts.md`，体例同 `security-boundary-facts.md`） | `docs/trading-facts.md`（每行 `文件:函数`；含 §2.2 三处） | T2 ✅ |
| F60 | 交易视图：可授权条目（含预检结论、价值档、为什么不能挂牌） | `ui_server._trade_snapshot`（tradable_items/blocked_items：preflight blocks + value_band）；`ui_web.py` 交易视图 | T3 ✅ |
| F61 | 界面只出证明不出内容（披露报告可见、视图内容不可见） | `ui_server._trade_snapshot` / `_clean_event`（剥 `disclosure`/`wanted_view`/`view`，只出 `disclosure_report{kinds,min_group,dp}` 与 `view_kind`/`view_digest`） | T3 ✅ |
| F62 | 签发只在终端，界面只可撤销（延续 `caps` 的不对称） | `ui_server._api_write` 交易仅 review/offer/withdraw/demand/accept/cap-revoke；`_trade_cap_revoke` 只认台账 issued 事件，未知 404；无签发端点；`ui_web.py` 仅撤销按钮 | T3 ✅ |
| F63 | 界面无「仍然挂牌」：合规拦下即止，不给绕过按钮 | `ui_server._trade_offer` 复用 CLI（403 `E_TRADE_BLOCKED` + `details.blocks/findings/warnings`）；`ui_web.py:tradeErrBox` 只展示原因 | T3 ✅ |
| F72 | 交易视图：挂牌表单与「我的挂牌」（条件设置：用途 / 期限 / 次数 / 互惠或署名） | `ui_server._trade_offer` / `_trade_withdraw`；`ui_web.py` 挂牌表单 + 我的挂牌（约束 / 披露报告 / 撤回） | T3 ✅ |
| F73 | 交易视图：收到的需求与成交记录（按条目 / 对手方 / 时间可查） | `ui_server._trade_demand` / `_trade_accept` / `_trade_snapshot`（demands/matches/deals）；`cli._trade_market_demands` | T3 ✅ |
| F74 | 交易视图：凭证面板（剩余次数 / 到期 / 是否撤销；只可撤销不可签发） | `ui_server._trade_snapshot`（credentials）+ `_trade_cap_revoke`；`ui_web.py` 凭证面板只撤销 | T3 ✅ |

### 4.10 多方链路与目录（6 项）

| ID | 功能 | 现有落点 | 期 |
|---|---|---|---|
| F66 | 在线授权端点：买方持凭证请求 → 卖方本地执行 → 返回结果（不返回条目字节） | `delivery.DeliveryService.handle_request` / `DeliveryServer`（临时监听）/ `DeliveryClient.fetch`；CLI `trade serve` / `trade fetch` | T4 ✅ |
| F67 | 交易信封：`listing` / `demand` / `match` 跨端交换（先文件，HTTP 为可选通道） | `envelope.build_envelope/verify_envelope/read_envelope/write_envelope`；`market.import_envelope`/`check_pair`/`list_imported_matches`；CLI `trade envelope export/import/peek` | T4 ✅ |
| F68 | 跨端凭证核销：`uses` 递减、`exp` 到点失效、撤销立即生效 | `lease.LeaseManager`（台账 mtime 重读 + `consume`/`record_refusal` 回执）；`DeliveryService` 锁内校验→执行→核销；`RevocationRegistry` 既有 mtime 重读 | T4 ✅ |
| F69 | 端点可达性方案：临时开端口 + NAT 穿透 / 中继 / 仅局域网，三选一并在边界文档定死 | `trading-phase-boundary.md` V2.0（仅局域网/回环临时监听；`trade serve` 默认 `127.0.0.1`、`--lan` 才绑 `0.0.0.0`、`--ttl`/`--once` 自动关闭） | T4 ✅ |
| F70 | 目录存储约束：不存正文、不存主密钥与分片、不存可逆映射；整库 dump 搜不到正文 | `directory.py:FORBIDDEN_CONTENT_KEYS` / `_check_payload` / `_scan_forbidden` / `_LISTING_TOP_KEYS`·`_DEMAND_TOP_KEYS`·`_DEAL_TOP_KEYS` / `_normalize_constraints`·`_normalize_disclosure`（未知字段拒收）；存储记录只由白名单显式构造；`DirectoryService.export` = 整库 dump 同构；`ref8` 只存前 8 位；`description`/`necessity`/`proof` 正文不落盘；`tests/test_directory.py` 整库 dump 全文/键集断言 | T5 ✅ |
| F71 | 「目录不定价、不托管资金」的代码化：任何价格/余额入口在目录侧一律不存在 | `directory.py:FORBIDDEN_MONEY_KEYS`（顶层与嵌套键拒收）；`DIRECTORY_ROUTES` 仅 5 条（其余含 `/price` `/balance` `/deposit` `/payment` `/settle` `/credits` 全 404）；`health()` 固定 `pricing:false, custody:false`；测试 AST 断言模块无价格/余额函数名 | T5 ✅ |

---

## 5. 分期

| 期 | 主题 | 交付 | 验收 | 版本 |
|---|---|---|---|---|
| **T1** | 语义矫正 | 去货币、去 copy、分类矩阵、条款化对价 | 传给 `copy` 必被拒；`sensitive` lease 无条件即拒；输出里不再出现任何货币字段 | 不发版（✅ 完成） |
| **T2** | 契约收口 | `--json`、退出码 6、可交易性预检、撮合改造、持久化、事实表 | 脚本能只靠退出码判断成败；事实表每行可指到代码 | v2.0.0（✅ 已合入） |
| **T3** | 交易界面 | 交易视图、两次审查、证明可见内容不可见 | 界面走完一次授权全流程，每步有审计 | v2.0.0（✅ 已合入） |
| **T4** | 双主体 | 在线点对点、交易信封、凭证核销跨端、bundle 装载改造 | 两台机器两个 DID 跑通一次授权；断网/撤销即失效 | v2.0.0（✅ 已合入） |
| **T5** | 撮合目录 | 条件匹配目录（首个服务端组件，须单独立项） | 目录整库 dump 搜不到正文；被攻破只得密文与凭证 | v2.0.0（✅ 已合入） |
| **T6** | 隐私计算 | 跨设备联邦、披露阈值 | 抓包无原始数据；样本数低于阈值拒绝输出 | v2.0.0（✅ 已合入） |

T1 与 T2 都**不发版**——它们是同一个 v1.2.0 的前置两刀。语义没校对完就发版，发出去的是错的契约。

### T1 语义矫正

**范围**
- `constants.py`：删 `CURRENCY`、删 `TRADE_COPY`；`TRADE_TYPES` 只留 `lease`。
- `lease._validate_consideration` → 改为 `_validate_terms`，只接受 `{basis, note?}`，拒绝任何 `amount`/`currency`。
- `broker.settle_lease` 写 `terms`；删 `settle_copy` 及 `_prepared` 缓存。
- `compliance.review`：`copy` 一律 block（不再是「脱敏后可」）；`sensitive` 的 lease 缺次数/期限/用途限制即 block；`critical` 维持禁授。
- `pricing.suggest_price` → `value_band`；删 `finalize`。
- `market` 的 `suggested_price`/`offer_price`/`price` → `terms` 条件对象。
- `lease.issue` 默认 `cap=["compute"]`（#8），`CredentialVerifier` 增 `require_cap` 参数（#9；本机校验入口即刻启用，跨端入口随 T4）。
- 清理全部「钻」文案（`cli.py` 6 处、`market.py` 2 处 docstring、`compliance.py` docstring）。

**#10（分类派生）不属 T1**：它要读 vault 元数据并做比对，落在 F06，归 T2。

**验收**
- `trade review <ref> --type copy --json` 退出非 0，原因写明「副本交易不提供」。
- `sensitive` 条目做 lease 且不设 `--limit`/`--ttl` → 被拒；`--purpose modeling` → 被拒。
- 全部输出中 `grep -c "钻\|credits\|currency"` 为 0。
- 新签发的 Grant 能力为 `compute`；以 `cap=["mutate"]` 构造的凭证在要求 `compute` 的入口被拒（#9 的回归断言）。
- 受影响的旧测试**重写**而非改断言；`test_trading`/`test_market`/`test_cli_trading` 三模块按新语义重跑全绿。

**不做**：不碰 `federated.py`、不碰 `bundle.py` 的加密实现、不加任何新功能。这期只做减法与矫正。

**落地状态（2026-12-18）：已完成，不发版。**
- 实际落点：`lease.validate_terms`（非 `_validate_terms`）；`market.DealRecord` / `record` / `list_deals` / `deals`；`pricing.value_band`；`lease.lease_terms` / `lease_purpose`。
- #8/#9：`lease.issue` 默认 `cap=["compute"]`（`TRADE_CAPABILITY`）；`CredentialVerifier(require_cap=...)`；`EgressGate._required_cap`（`bundle_export`→`compute`，其余→`read`）。
- 契约码 `E_TRADE_FORBIDDEN` / `E_TRADE_BLOCKED` 已进 `cli_contract`（退出码 6）；`trade review` / `trade lease` 返回结构化数据并走 `--json`。其余 `trade` 子命令的结构化输出与全子命令 `--json` 仍归 T2。
- `oblivion.purge_dependencies` 去掉 `broker` 形参与 `cleared_copies` 字段（副本交易作废，不存在待交付副本）。
- 验收：全量 `990 passed + 1 skipped`；`tests/smoke_cli.py` 83/83；`tests/test_cli_noninteractive.py` 新增 6 条子进程用例覆盖退出码 6 / 2 与 `cap=["compute"]`。
- 未做/留 T2：F13 第四项「不出逐条视图」`compliance.review` 无法判定，随 T2 `disclosure.py`；`Listing.classification` 仍是自报（#10）。→ **两项均已在 T2 清掉**（见下）。

### T2 契约收口

**范围**
- `trade` 全子命令 `--json`（与只读命令同一 `emit` 路径，不另写一套）。
- 契约码进 `cli_contract.py`：`E_TRADE_BLOCKED`、`E_TRADE_FORBIDDEN`、`E_NO_VALID_LEASE`、`E_NO_SUCH_LISTING` → `EXIT_BLOCKED`(6)。参数问题仍走 2。
- `trade review` 不合规 → 6；`trade lease` 用途非法 → 2（输入问题，不是策略拒绝）。
- 可交易性预检（F06）：已销毁 / `never` 出站 / 缺 `media_meta` 的条目在挂牌前被挡。
- 撮合改造（F36/F37）：需求登记 + 条件匹配，去价格。
- 持久化（F41）：挂牌 / 需求 / 成交落库，进程重启不丢。
- 成交前复审（F11）+ 审查进审计（F12）。
- `docs/trading-facts.md`：状态分「代码强制 / 有条件成立 / 不成立」，§2.2 三处必须写进去。

**验收**
- 一条 shell 断言不看输出文本、只看退出码即可判断：不合规 → 6、参数错 → 2、成功 → 0。
- 事实表每行标注 `文件:函数`，第三方可复查。
- 进程杀掉重启后，挂牌与成交记录仍在。

**不做**：不改撮合的匹配算法（只改输入维度）、不做界面。

**落地状态（2026-12-18）：已完成，不发版（与 T1 合成 v1.2.0）。**

- 新增 `dsai/trading/disclosure.py`：三类 `VIEW_KINDS`、`judge_view` 判定链（未知 kind / 字段白名单 / 直接标识符 / transform / min_group≥20 / DP ε≤1.0 / 分类×用途矩阵 / Offer 上限）、`set_disclosure_class`、`derive_classification` / `claimed_matches` / `view_digest`；纯函数，不读密文、不连网络、不调 LLM。
- 合规：`compliance.preflight`（不存在 / 墓碑 / `never` / 媒体缺 `media_meta` / 申报不一致）；`compliance.review` 用派生分类，sensitive 第四项硬条件（必须给 `view_spec` 且 `judge_view` 通过）；`_audit` 写 `REVIEW` 到 `access_log`（不含明文）。
- 撮合：`market.Listing` 增 `disclosure`/`constraints`/`domain`；`Order` 增 `wanted_view`/`necessity`/`accepts`/`domain` 并移除价格语义；`compatible()` 实现 R1–R7（返回全部 `unsatisfied`）；`match()` 只发现不推进，`select_pair` / `select_match` 推进 `matched`，`grant_record` 推进 `granted` 并写 `DealRecord`（无金额、无明文）；`_TRANSITIONS` 状态转移表；重复挂牌检测；持久化 `_save`/`_load`（`.meta/market.json`）。
- 凭证：`lease` 默认 `cap=["compute"]`、cav 增 `view`；台账四类事件 `issued/delivered/refused/revoked`，`list_active` 从台账派生并排除撤销/过期；`revoke` 对未知 ID 返回 False（CLI `E_NO_VALID_LEASE`）；`lease.issue` 拒 `ttl≤0`/`limit≤0`。
- 契约：`cli_contract._CODE_TO_EXIT` 补 `E_NO_VALID_LEASE` / `E_NO_SUCH_LISTING` → 6；`cli._cmd_trade` 全子命令返回结构化数据走同一 `--json` emit；`_opt_val` / `_opt_int` 统一缺值/类型错 → 2；`trade market` 增 `offer/offers/withdraw/demand/match/accept/deals`。
- 决策：风险 5 选**整包按最高档**（`derive_classification` 取最高档；当前 `Listing.data_ref` 为单条，多条目混合挂牌尚未建模）；不设「脱敏后卖副本」。
- 验收：全量 `1116 passed + 1 skipped`（`test_disclosure` 新增、`test_market`/`test_broker`/`test_cli_trading`/`test_trading`/`test_cli_noninteractive`/`test_oblivion` 按 T2 语义重写或补充）；`tests/smoke_cli.py` 83/83；`test_cli_noninteractive.py::test_trade_market_persists_across_processes` 多子进程验证重启后挂牌/成交仍在；一条 shell 只看退出码（0/2/6）即可判断。
- 事实表：`docs/trading-facts.md`（代码强制 / 有条件成立 / 不成立，每行 `文件:函数`，含 §2.2 三处）。
- 未做（刻意）：不在线交付（T4）、不做交易界面（T3）、不改撮合算法本身、不做目录服务（T5）。

### T3 交易界面

**范围**
- 新视图「交易」：可授权条目（含预检结论与价值档）、挂牌、我的挂牌、收到的需求、成交记录、凭证（剩余次数 / 到期 / 撤销）。
- 披露报告可见，**视图内容不可见**——展示内容等于把「不交出数据」这条承诺在界面上自己拆掉。
- 签发只在终端；界面只可撤销。
- 合规拦下时显示**具体 findings**，不是「失败」三个字，且没有「仍然挂牌」按钮。

**验收**
- 界面走完一次「选条目 → 看合规 → 设条件 → 挂牌 → 收到需求 → 授权」，每步能在 `access_log` 找到 `REVIEW`/`LIST`/`LEASE` 记录。
- 用 `never` 出站的条目在界面里不出现在可挂牌列表（且给出原因）。

**不做**：不做行情、不做图表、不做「一键最优条件」（无价格，谈不上最优）。

**落地状态（2026-12-19）：已完成（原规划与 T1/T2 合成 v1.2.0；现合入 v2.0.0 发版）。**

- 审计事件：新增 `dsai/trading/audit.py:record_event`（只写摘要、失败静默，不抛异常）；`constants.AUDIT_ACTIONS = (REVIEW, LIST, LEASE)`。`compliance._audit` 写 `REVIEW`；`market.MarketPlatform.list/cancel_listing` 写 `LIST`（`event:list|withdraw`）；`broker.settle_lease` 写 `LEASE`（`event:settle`）；`cli._trade_lease` / `cli._trade_fed` 写 `LEASE`（`event:issue`）。`_trade_flow` 的 `MarketPlatform()` 改 `MarketPlatform(vault=self.vault)`。
- 服务端快照：`ui_server.py:_trade_snapshot`（`GET /api/trade`，持 `_lock`）聚合 tradable_items/blocked_items（`ComplianceReviewer.preflight` + `PricingAssistant.assess_value/value_band`）、listings（剥 `disclosure` → `disclosure_report{kinds,min_group,dp}`）、demands（剥 `wanted_view` → `wanted_view_kind`/`wanted_view_digest`）、matches、deals、credentials（limit/delivered/remaining/exp/revoked/expired/active/view_kind/view_digest/refusals）、ledger（`_clean_event` 剥 `view`）。
- 写端点：`/api/write/trade/review|offer|withdraw|demand|accept|cap/revoke`（`_cmd` 透传 `CliError.details`；`_STATUS` 增 `E_TRADE_BLOCKED`/`E_TRADE_FORBIDDEN` 403、`E_NO_VALID_LEASE`/`E_NO_SUCH_LISTING` 404）。`accept` 缺 `confirm is True` → 400 `E_CONFIRM_REQUIRED`；`cap/revoke` 只认本机台账 issued 事件，未知/多义 → 404 `E_NOT_FOUND`，确认串不匹配 → 400 `E_CONFIRM_REQUIRED`；**无签发端点**。
- 前端：`ui_web.py` 新增「交易」导航与 `view-trade`：可授权 / 暂不可挂牌（列出 blocks）、挂牌表单与「先看合规」（`tradeResultBox`）、我的挂牌（约束 / 披露报告 / 撤回）、登记需求、收到的需求、条件相容匹配（受理并授权）、成交记录筛选（关键词 / 对手方 / 时间）、凭证面板（只撤销）、台账时间线；`tradeErrBox` 展示 `details.blocks/findings/warnings` 且没有「仍然挂牌」按钮。
- CLI 契约：`trade market demands` 只读列表；`CliError` 增 `details`（`cli_contract.py`），`_trade_review` / `_trade_lease` / `_trade_market_offer` / `_trade_market_accept` 拦截时带 `details={passed,blocks,warnings,findings}`。
- 验收：全量 `1132 passed + 1 skipped`（新增 `tests/test_ui_trade.py` 14 项、`tests/test_cli_trading.py` 3 项）；`tests/smoke_cli.py` 83/83；`TestTradeHttpFlow` 真 HTTP 走完「选条目 → 看合规 → 设条件 → 挂牌 → 收到需求 → 授权 → 撤销」，每步在 `access_log` 找到 `REVIEW`/`LIST`/`LEASE`；`never` 条目只在 `blocked_items` 且带原因；快照与台账无明文、无原始 ViewSpec 内容。
- 未做（刻意）：不做行情、不做图表、不做「一键最优条件」（无价格，谈不上最优）；未做浏览器自动点击验收（服务端契约 + 真 HTTP + 静态资产断言覆盖）；T4–T6 当时尚未开工（其后已落地，见本表后续各期）。

### T4 双主体真实链路

**范围**（F66–F69 + F48）
- **在线点对点为主路径**（F66）：买方持凭证向卖方端点发起请求，卖方本地执行、返回结果；凭证校验在请求入口，次数递减在返回前。
- 交易信封（F67）：`listing` / `demand` / `match` 三对象可跨端交换（先文件交换，HTTP 为可选通道）。
- 跨端凭证核销（F68）：`uses` 递减、`exp` 到点失效、撤销立即生效（复用 M7 的跨实例撤销表）。
- 端点可达性（F69）：临时开端口 + NAT 穿透 / 中继 / 仅局域网，三选一在边界文档定死——这是本期唯一的形态决策，不定就做不下去。
- `bundle` 装载改造（F48）：只装受限视图 + 凭证引用，不装原始条目密文。
- 协议里写明：**离线包落地后不可召回，撤销只约束后续**（`trade-protocol.md` §11 已写）。

**验收**
- 两台机器实测：A 挂牌 → B 提需求 → 条件匹配 → A 签发 → B 在线取结果 → 次数用尽后失效。
- 断网后凭证不可用；A 撤销后 B 的下一次请求立即被拒。
- 全链路抓包 + 两端落盘双向断言：**没有任何一次传输包含原始条目字节**。

**不做**：不做中心服务器；不做自动撮合；不做资金。

**落地状态（2026-12-19）：已完成，合入 v2.0.0 发版（原规划 v1.2.0/v1.3.0 细分并入）。**

- **在线交付（F66）**：新建 `dsai/trading/delivery.py`。`DELIVERY_PROTOCOL = "dsai-delivery/1"`；`DeliveryService.handle_request(payload)` 在 `threading.RLock` 内串行处理：签发方须为本机 DID → `LeaseManager` 验签/撤销表/`exp`/次数/`compute` 能力 → 请求 `grant_id` 与凭证一致 → `channel == online` → 凭证带 `view`（M3）→ 请求 `view_spec` 若给必须等于凭证 `view_digest` → `purpose` 合法 → 条目存在、无墓碑、非 `never` → `disclosure.judge_view` 事后执行（`record_view` 白名单 + `mask/redact/hash/generalize`；`aggregate` 按 `min_group` 抑制小分组、`dp.epsilon` 走 `Anonymizer.privatize`；`model_update` 只出特征均值/可选 DP）→ **返回前** `lease.consume` 核销并生成 `delivered` 回执 → 结果以买方 DID 派生的 X25519 公钥端到端加密（每次临时 `esk/epk` + 随机 salt，HKDF-SHA256 `dsai-delivery/result` → AES-256-GCM，AAD=`grant_id/receipt_id`）→ 写 `LEASE` 审计 `event:"deliver"`。**不返回条目字节。**
- **拒绝也写回执**：任何拒绝走 `_refuse` → `lease.record_refusal` 落 `refused` 回执（`decision/reason/seq`）+ `LEASE` 审计 `event:"refused"`，**不消耗次数**。新增契约码：`E_DELIVERY_REFUSED`（6）、`E_ENVELOPE_INVALID`（6）、`E_DELIVERY_UNREACHABLE`（1），见 `cli_contract._CODE_TO_EXIT`。
- **端点可达性（F69，形态定死）**：`trading-phase-boundary.md` V2.0。`DeliveryServer` 为 `ThreadingHTTPServer`，只有 `GET /health` 与 `POST /delivery`；默认绑 `127.0.0.1`，CLI `trade serve --lan` 才显式绑 `0.0.0.0`；`--ttl`（默认 600 秒）到点或 `--once` 处理一次后自动关闭。**不做 NAT 穿透、不做中继、不做中心服务器。** 断网/端点关闭后凭证不可用（`DeliveryClient.fetch` 连接失败/超时/解密失败 → `DeliveryUnreachable`，CLI 退出码 1）。
- **跨端核销（F68）**：`lease.LeaseManager` 增 `channel`/`necessity`（`necessity` 摘要 `sha256:…` 进凭证 cav，正文只留本机 `ISSUED` 事件）、`consume()` / `record_refusal()` 回执（`receipt_id("rcpt_"…)`、`grant_id`、`seq`、`remaining`、`channel`、`view_digest`、`result_digest`、`rows`、`bytes`、`decision`、`reason`）；台账增 `_reload_if_changed()`（按 `leases.json` mtime 重读），与 `trade revoke` / 另一 `LeaseManager` 实例共享 `.meta/{leases,usage,revocations}.json`；`revoke` 立即生效复用 `RevocationRegistry._reload_if_changed`。
- **交易信封（F67）**：新建 `dsai/trading/envelope.py`（`dsai-trade-envelope/1`，`{format, envelope_id, kind, sender_did, recipient_did, created, payload, sig}`，`sig = identity.sign(canonical({除 sig 外}))`）。`MarketPlatform.import_envelope` 验签 → 收件人比对 → 只信签名来源（`seller_did`/`buyer_did` 与 sender 不一致即拒；仅 `open`；拒 `copy`/`critical`/未知披露类型/非法条款）→ 重复返回 `duplicate:True`；`matches` 持久化于 `market.json` 与 `list_imported_matches()`；`check_pair()` 只读预览（`ok/satisfied/unsatisfied/match`）。CLI `trade envelope export listing|demand|match` / `import` / `peek`（只导出本机挂牌/需求/当事匹配，导入不认非当事 `match`）。
- **bundle 只装受限视图（F48）**：`bundle.export_bundle` 要求每个 item 带 `view_kind`（三类之一）、`view_digest`（`sha256:…`）、非空 `proof` 且 `reversible is not True`，否则抛 `ValueError`；MANIFEST `items[]` 新增 `view_kind`/`view_digest`；`bundle.import_bundle` 在收件人/解密前先校验每项视图元数据（缺即拒）。`cli._trade_export_bundle` 重写：只认 `channel=offline` 且签发方为本机的凭证（在线凭证语义是「撤销立即生效」，与包落地不可召回不可混），逐 ref `EgressGate.judge(..., consume=False)` → `disclosure.judge_view` 本地执行 → `consume` 核销写 `delivered` 回执 → `export_bundle`，ITEM 只放视图 JSON + proof，不含原始条目密文。
- **入站复核收紧（`trade-protocol.md` §7.2）**：`core/ports.IngressPort.review` 对 `reversible=true` 分两路拒收——`pii_types` 非空 = 可逆脱敏；`pii_types` 为空 = 视图等于原文（即交付原始条目字节），均 `IngressRejected`；`risk_level=critical` 仍拒。
- **判定不预扣次**：`EgressGate.judge(..., consume=False)` / `EgressPort.judge/fetch(..., consume=False)`，供「先判 → 执行视图 → 核销（返回前）」路径，避免视图执行失败仍扣额度。
- **UI 接线**：`ui_server._trade_accept` 的 `--channel` 默认 `offline`（界面交付走离线受限视图 bundle；在线点对点在终端 `trade serve/fetch`）；`_trade_snapshot` 的 credentials 行增 `channel`。
- **验收**：新建 `tests/test_delivery.py` 16 项：`TestOnlineAcceptance.test_full_two_party_flow_with_wire_capture`（A 挂牌 → listing 信封 → B 需求 → demand 信封 → 条件匹配 → A 签发 → `DeliveryServer` + 记录请求/响应字节的 TCP 代理 → B `trade fetch`；抓包与两端落盘双向断言无原文标记/`patient-`/`visits.json`；回执 seq=1 remaining=4、`result_digest` 等于落盘文件 sha256）、`test_cli_serve_once_then_fetch`（真实 `trade serve --once` 端点 + `/health` 校验）；`TestCrossEndpointRevocationAndLimits`（撤销后下一次立即 refused「已撤销」且不消耗次数；过期拒；缺规格 / `cap=["mutate"]` / `channel=offline` 拒；篡改请求 view 与凭证验签失败拒；并发 20 请求打 limit=10 恰 10 delivered、seq 1..10 无空洞、`limit == delivered + remaining`、10 条 refused 回执）；`TestEnvelopes`（往返/重复/篡改/收件人不符/冒名/所有权限定）；`TestOfflineBundleViewsOnly`（在线凭证不可导出；offline 凭证导出只含视图，导入落 `/ingress/<did8>`、`shared`、`gated`、`no-reshare`；导出/导入双端拒收无 `view_kind/view_digest` 或 `reversible=true` 的条目）；`TestLeaseChannelAndReceipts`（channel/necessity 入 cav 与签发事件、回执字段、非法 channel/ttl 拒绝）。
- 全量：`1149 passed + 1 skipped`（较 T3 基线 `1133 + 1 skipped` 增 16）；`tests/smoke_cli.py` 83/83（未改冒烟脚本——`trade serve` 为阻塞命令，不进冒烟）。
- 未做（刻意）：不做中心服务器；不做 NAT 穿透/中继；不做自动撮合；不做资金；不推实时撤销通知（Q4：拒绝写回执 + 下一次请求入口即拒；离线包落地不可召回，撤销只约束后续，见 `trade-protocol.md` §11）。

### T5 撮合目录（必须单独立项）

本项目第一个服务端组件，与「本机工具」定位有张力，因此要求单独出边界文档再动手。涉及 F58（目录）、F64（目录侧登记）、F65（目录侧条件匹配）、F70（存储约束）、F71（无价格入口）。

本节只定不可谈判的硬约束：

| 目录可以存 | 目录不可以存 |
|---|---|
| 挂牌元数据（分类、数据量、披露证明摘要、可授条件） | 任何条目正文 |
| 密文引用（ref8 / bundle 摘要） | 主密钥、密钥分片 |
| 凭证（可公开传播，签名保证不可伪造） | 可逆脱敏映射 |
| 成交事件（条款与凭证 ID，无金额） | 用户明文身份（DID 之外的） |

**它不定价、不托管、不结算**——只做条件匹配与引荐。这条要写进目录的产品说明，否则它会自然长成一个交易所。

**验收**：目录整库 dump 后全文搜索搜不到任何用户数据正文；模拟被完全攻破，攻击者只得到密文、凭证与元数据。

**落地状态（2026-12-19）：已完成，合入 v2.0.0 发版。**

- 边界文档：新建 `docs/trading-directory-boundary.md`（V1.0），定死形态（自托管、默认回环、`--lan` 仅信任局域网、`--ttl`/`--once`、单文件存储）；**回答风险 1**：第一批供需来自既有双边/熟人协作关系（家庭、课题组/科室/多中心、合同协作方），不建官方公共目录、不为目录新造数据、成功判据是「一对本来就认识的人完成一次授权」而非交易量（边界文档 §8）。
- 新增 `dsai/trading/directory.py`：协议 `dsai-directory/1`（HTTP）只有五条路由——`GET /health`、`POST/GET /listings`、`POST/GET /demands`、`GET /refer`、`POST/GET /deals`，其余（含任何价格/余额/托管入口）一律 404。
  - 存储（F70）：`ref8` 只存密文引用前 8 位；`disclosure_digest`/`proof_digest`/`wanted_view_digest` 只存 `sha256:…` 摘要；`description` / `necessity` / `proof` 正文不落盘；`FORBIDDEN_CONTENT_KEYS` + 顶层/嵌套键白名单 + 记录只按白名单显式构造；`export()` 即整库 dump；`DirectoryService(store_path)` 原子写 `.meta/directory.json`。
  - 无价格面（F71）：`FORBIDDEN_MONEY_KEYS` 逐键拒收；`health()` 固定 `pricing:false, custody:false`；测试 AST 断言模块无价格/余额函数名。
  - 登记（F64）：只认 `dsai-trade-envelope/1` 签名信封（listing/demand/match），先验签再核 `kind`，只信 `sender_did`（冒名/篡改/类型不符拒）；`copy` 拒、`critical` 拒；重复登记幂等；撤回 = 本人重发同 ID 的 `status:"withdrawn"` 信封（未登记撤回 404），`browse`/`refer` 不见撤回项。
  - 引荐（F65）：抽 `market.candidate_listings(order, listings)` 为纯函数，`MarketPlatform._candidates` 与目录 `refer()` 共用同一候选规则；`compatible`（R1–R7）返回全部 `unsatisfied`；双向引荐（按需求找挂牌 / 按挂牌找需求）、只读不改状态、不排序、无价格；结果只含元数据、摘要与 `satisfied`。
  - 成交事件：`match` 信封 + 必带 `credential_id`，只记条款/用途/凭证 ID/视图摘要/时间，无金额；目录只存 `credential_id` 引用**不存凭证本体**，也不签发/延期/撤销凭证（I7）。
  - 客户端与 CLI：`DirectoryClient`（回环/私网/链路本地主机直连绕过系统代理，非目录响应视为不可达）；`trade directory serve/status/publish/browse/refer/deal/deals`；契约码 `E_DIRECTORY_REJECTED`（6）、`E_DIRECTORY_UNREACHABLE`（1），404 → `E_NOT_FOUND`。
- 验收：新建 `tests/test_directory.py` 14 项（存储 9 + HTTP/CLI 5）。整库 dump 断言：无正文标记、无原文件名、无字段值、无完整 `data_ref`、无密钥 hex；递归键集与禁词集合交集为空；`/price` `/balance` `/deposit` `/payment` `/settle` `/clear` `/payout` `/credits` 全 404；`--lan` 默认不启用、`serve --once` 处理一次成功业务请求即关（`/health` 不计入）。全量 `1163 passed + 1 skipped`；`tests/smoke_cli.py` 83/83。
- 未做（刻意）：不设官方公共目录与运营；不做自动撮合（无人工确认）；不做价格/资金/托管/结算/支付通道；不做凭证签发/延期/撤销；不做账号/注册/登录；不做 NAT 穿透/中继/公网托管；本版不内置 TLS；不推送撤销通知（Q4 延续）；不存条目正文；不做跨设备联邦（T6）。

### T6 隐私计算产品化

- 联邦从「进程内数组列表」变成「跨进程/跨设备」，只传权重与每方样本数（F55）。
- 披露阈值（F21）：聚合样本数低于阈值时拒绝输出，防从聚合结果反推个体。
- DP 种子可复现（已有），补「同一配置两次运行结果一致」的测试。
- lease 用途校验扩到跨设备握手（`authorize_federation` 已有，扩传输层）。

**验收**：抓包断言 payload 无 `X`/`y`；参与方数据不落地对方磁盘；低于阈值的聚合请求被拒。

**落地状态（2026-12-19）：已完成，合入 v2.0.0 发版（原规划 v2.x）。**

- 边界文档：新建 `docs/trading-federation-boundary.md`（V1.0），定死联邦形态（`dsai-federation/1` 仅 `GET /health` + `POST /federation`；默认回环、`--lan` 仅信任局域网、`--ttl`/`--once`；不做 NAT 穿透/中继，本版不内置 TLS）、只传权重与样本数、披露阈值、握手鉴权、威胁模型与验收口径。
- 新增 `dsai/trading/federated.py` 跨设备层：
  - 纯 NumPy 层：`FedClient.local_update` 只出 `{weights, bias, n}`；`FedServer.fedavg/aggregate/run_round` 只接受封闭三字段（夹带 `X`/`y`/`data`/… 即 `ValueError`）；`_check_min_group` 强制 `min_group` 为 ≥ 20 的整数（非 bool），`total_n < min_group` 抛 `DisclosureThresholdError`；`FedClient`/`FedServer` 原 API 保留。
  - 跨设备协议层：`FederationService.handle_request` 在 `RLock` 内校验（payload/protocol/grant/request 格式错误抛 `FederationRequestError`，**不写回执不消耗次数**；签发方本机 / `channel=online` / `grant_id` 一致 / `authorize_federation` 失败写 `refused` 回执）→ 本地 `local_update` → `LeaseManager.consume` 核销（`channel=online`、`view_digest`、`result_digest`=更新 JSON 的 sha256、`rows=n`）→ 写 `LEASE` 审计 `event:"federated_update"`；成功响应 `{decision:"updated", receipt, update}`，拒绝 `{decision:"refused", receipt, reason}`；`FederationServer`（`ThreadingHTTPServer`，默认 `127.0.0.1`，`--ttl`/`--once`，`/health` 不计 `served`）；`FederationClient`（URL 校验、回环直连、`validate_update`、`fetch`、`aggregate(seed=…)`，非联邦响应/不可达 → `FederationUnreachable`）。
  - `broker.TradeBroker.authorize_federation` 扩展：拒绝时写 `refused` 回执并返回 `receipt`（用途/验签/撤销/过期/次数/`compute` 能力），旧用例兼容。
  - `federated.py` 内 DP seed 可复现（`np.random.default_rng(seed)`，seed 须整数非 bool）。
- CLI：`trade fed demo | serve | fetch | aggregate`（`serve` 读 `--data` 本地 JSON 含 `X`/`y`、`--lan`/`--host`/`--port`/`--ttl`/`--once`；`fetch` 持 `--cap` 可 `--steps`/`--lr`/`--round`/`--out`/`--timeout`；`aggregate` 读多个更新文件可 `--min-group`/`--dp-epsilon`/`--seed`/`--out`）。
- 契约：`cli_contract._CODE_TO_EXIT` 补 `E_FEDERATION_REFUSED`(6)、`E_FEDERATION_UNREACHABLE`(1)、`E_DISCLOSURE_THRESHOLD`(6)；`E_NOT_FOUND`(3) / `E_USAGE`(2) 沿用。
- 验收：`tests/test_federated.py` **30 项全过**（原 16 + 新增 14：披露阈值 4、DP 可复现 2、`FederationService` 4、HTTP 与 CLI 4）；全量 **`1177 passed + 1 skipped`**（较 T5 基线 `1163 + 1 skipped` 增 14）；`tests/smoke_cli.py` **83/83**。抓包 wire 断言只含 `weights/bias/n`、无 `"X"`/`"y"`/数据标记；B 目录无数据标记且无 `local_data.json`；低于阈值聚合抛 `DisclosureThresholdError` / CLI 退出码 6 `E_DISCLOSURE_THRESHOLD`；并发次数守恒（`limit=3` 并发 10 请求恰 3 个 `updated`、`seq 1..3`，7 个 `refused`）。
- 未做（刻意）：不做 SMPC/FHE（后置）、不做跨端聚合服务/模型托管、不做 NAT 穿透/中继/公网托管、本版不内置 TLS、不推送撤销通知（Q4 延续）；参与方退出后的模型遗忘（unlearning）属消亡期语义（`extinction-phase-boundary.md` §6A.5）。

---

## 6. 版本

| 版本 | 内容 | 理由 |
|---|---|---|
| **v2.0.0**（2026-12-19） | T1 + T2 + T3 + T4 + T5 + T6 | 交易期六期合为一次 major 发布：T5 首个服务端组件（部署形态质变）给 major 理由；T4 首次出现两个主体、T6 首次跨设备联邦 |
| ~~v1.2.0~~ | ~~T1 + T2 + T3~~ | 原细分一：已并入 v2.0.0，不单独发版 |
| ~~v1.3.0~~ | ~~T4~~ | 原细分二：已并入 v2.0.0，不单独发版 |
| ~~v2.x~~ | ~~T6~~ | 原细分三：已并入 v2.0.0，不单独发版 |

**当前状态（2026-12-19）**：T1–T6 已在提交 `f5b1051` 完成，**六期合为 v2.0.0 一次发布**（原 v1.2.0/v1.3.0/v2.0.0/v2.x 四版细分不再单独发版——六期代码处于同一提交状态，同一份代码不能同时是四个版本号）。版本号已 bump 为 2.0.0，tag `v2.0.0` 触发全绿构建 `50362889097`，Release 六资产（三平台二进制 + wheel + sdist + `SHA256SUMS`）已发布；资产哈希、CI run 与体积已回填 `docs/release-notes-v2.0.0.md`；线上最新发布为 v2.0.0。

交易期不以「模型更新」为发版理由；权重未变不重发离线包（延续 v0.7.0 起的规则）。

---

## 7. 不变式

| # | 不变式 | 违反后果 |
|---|---|---|
| I1 | 明文永不出主权内核；交付物只有凭证与按凭证当场生成的视图/结果 | 失去「数据主权」这一产品前提 |
| I2 | **不提供副本交易**（`copy` 不可用，不是「默认关闭」）；分类矩阵强制 | 一旦开了口子，「个人数据不可交易」就只剩一句话 |
| I3 | **无货币**：无余额、无充值、无提现、无对价金额；对价只能是条款 | 接真实资金即触及预付卡/支付牌照，且把数据交易变成买卖 |
| I4 | 授权交付的必须是**结果或受限视图**，不得是原始条目字节 | 交原始字节 = 事实上的副本买断，只是换了名字 |
| I5 | 合规审查在挂牌前与成交前各执行一次，两次都不能被界面或 API 绕过 | 只在一处检查等于没有检查 |
| I6 | AI 只评估不决策：是否授权、给谁、什么条件由用户拍板 | AI 越权即失去「代理人不决策」定位 |
| I7 | 凭证只能撤销，不能由目录或买方签发/延期 | 签发是放宽，放宽必须回到主权者手里 |
| I8 | 撤销立即生效、跨实例可见；**但已落地的离线包不可召回，协议必须写明** | 声称「撤销即销毁对方手里的东西」是假话 |
| I9 | `sensitive` 条目即使授权也须：`limit ≤ 10` + `ttl ≤ 720h` + 用途限 `analysis`（`modeling` 禁、`training` 逐次确认）+ 披露只出 aggregate/model_update（不出逐条视图、DP 强制） | 「特别是敏感信息」若只在文档里严，等于不严 |

---

## 8. 风险（旧风险已消除，以下是剩下的真实风险）

**风险 1：无价格 → 需求方凭什么来**

没有价格，撮合目录的冷启动比交易平台更难：买方没有「低价捡漏」的动力，卖方也没有「卖个好价」的激励。现实可行的驱动力只剩「我需要的这种数据，别处拿不到」。**这是产品问题不是技术问题**，T5 立项时必须先回答「第一批供需从哪来」，否则目录会空转。

> **已回应（T5，2026-12-19，`docs/trading-directory-boundary.md` §8）**：第一批供需来自**本来就要做这件事的熟人/协作体**（家庭、课题组/科室/多中心、合同协作方），不来自公共陌生人市场。本产品**不建官方公共目录**、不设运营入口、不为目录新造数据——记录起点是用户本机 `trade market` 已有的 `open` 挂牌/需求，经签名信封发布到用户/团队自托管的小范围目录（默认回环）。成功判据不是交易量/GMV，而是「一对本来就认识的协作方在目录里对上条件并沿 T4 完成一次授权」。目录是空的说明这组人还没有「别处拿不到」的需求，不补贴、不地推。公网公共目录或自动撮合须另立边界修订，不属 T5。

**风险 2：在线点对点意味着卖方要「在线」（T4 已定取舍）**

T4 的主路径要求卖方端点可达。这与「本机工具、只绑 loopback」的定位冲突：要么用户在需要授权时临时开一个端口（需 NAT 穿透/中继），要么退到离线包（撤销不彻底）。**T4 拍板（`trading-phase-boundary.md` V2.0）**：**仅局域网/回环临时监听**——`trade serve` 默认 `127.0.0.1`（同机回环或 SSH/隧道端口转发），要跨机显式 `--lan` 绑 `0.0.0.0`（仅限信任的局域网），`--ttl`/`--once` 自动关闭；**不做 NAT 穿透、不做中继**。两端不在同一可达网络时，退到 `channel=offline` 的受限视图 bundle，且协议写明「落地即不可召回，撤销只约束后续」——不再两样都想要。

**风险 3：`sensitive` 从严档的产品后果（已确认执行，风险不因此消失）**

已按「更严标准」拍板，不再是待决项。但后果要提前接受：**逐条视图整体不开放，等于告诉一部分受权方「你要的东西这里没有」**。健康、金融这类以逐条分析为主的场景，聚合结果常常不够用。三个可预期的结果：

1. 这类需求会留在「本机内部分析」，交易期覆盖不到——这是边界选择，不是实现缺陷；
2. 授权方要承担「聚合够不够」的沟通成本，产品不能替他承诺；
3. 若后期业务确实必须开放，改的是**这一行文档 + 一次明确的边界修订**，不是界面上的一个开关。

**风险 5：分类派生会挡住「混合档」Offer**

Offer 若同时含 `public` 与 `sensitive` 条目，按最高档派生 → 整包被严管（见 `trade-model.md` §11 Q3）。这会推着用户拆 Offer，拆完挂牌更碎、目录更难逛。T2 已落定一条：**整包按最高档**（`disclosure.derive_classification` 取最高档，**不**按最低档）；当前 `Listing.data_ref` 是单条，多条目混合挂牌尚未建模，T5 目录化时若仍需要混合 Offer，须先补「整包按最高档」的显式字段与测试。

**风险 4：`.trash` 无过期清理（自愈期遗留）**

交易期会产生更多「撤销/失效」的残留物，自愈回收区不清理的问题会被放大。已记在 `self-healing-phase-boundary.md` §10.3 缺陷 #1，建议并入 v1.2.0 一起修。

---

## 9. 明确不做

| 项 | 归属 |
|---|---|
| 副本交易（copy） | **永不**（I2） |
| 虚拟货币、余额、充值、提现 | **永不**（I3） |
| 明文数据交易 | **永不**（I1） |
| 云端明文推理 | 永不 |
| 平台定价 / 平台托管资金 | 永不（目录只撮合条件） |
| 同态加密（FHE） | 边界内可选，后置；T6 之后 |
| SMPC | 边界内可选，中置；需单独选型 |
| 自动撮合（无人工确认） | 边界内可选；须先解决风险 1 |
| 数据质量评级 | 边界内可选；缺指标体系 |
| 争议仲裁 | 边界内可选；依赖目录治理，且无资金则无退款争议 |
| 不可逆销毁 / 遗忘权 | 消亡期（`oblivion` 已有，产品化另立项） |

---

## 10. 与消亡期的衔接

| 交易期产生 | 消亡期处理 |
|---|---|
| 已交付的离线视图包 | 遗忘权不及于已交付物——只能靠协议约定用途与期限，且**协议里不得承诺可召回** |
| 成交记录 | 保留审计最小集（时间 / 凭证 ID / 条款摘要），不保留可识别信息 |
| 联邦模型权重 | 支持「参与方退出后重训」，避免个体信息通过权重残留 |
| 失效凭证与撤销记录 | 撤销记录须长期保留（否则撤销失效），但与条目正文解耦 |

---

## 11. 当前代码与决策的冲突清单

这十处里 #1–#10 已全部清掉（#1–#9 由 T1，#10 由 T2；见下表标注）。它们原本是交易模型定稿时查出的、比「旧前提」更危险的一类——**它们不是写着错话，而是安静地放过不该放过的东西**；保留本表是为了记住「测试全绿」当时从不代表「该不该放行」。

| # | 位置 | 当时现状 | 冲突 | 状态 |
|---|---|---|---|---|
| 1 | `constants.py:36` | `CURRENCY = "credits"  # 1 钻 = 1 元（虚拟货币，决策已拍板）` | 注释声称「已拍板」，实际已推翻 | 已清（T1） |
| 2 | `constants.py:16` | `TRADE_COPY = "copy"  # 脱敏后副本（一次性买断）` | 该类型整体作废 | 已清（T1） |
| 3 | `constants.py:10` | docstring「货币：credits（1 钻 = 1 元，决策已拍板）」 | 同上 | 已清（T1） |
| 4 | `compliance.py:9` | docstring「副本交易（一次性买断）→ 敏感/含 PII 数据必须已脱敏，否则拦截」 | 应为「副本交易一律拒绝」 | 已清（T1） |
| 5 | `lease.py:43` | `_validate_consideration` 强制 `amount` + `currency` | 改为 `terms.basis` | 已清（T1，`validate_terms`） |
| 6 | `broker.py:164` | `settle_copy` 与 `_prepared` 缓存 | 删除 | 已清（T1） |
| 7 | `cli.py` 6 处 | `--amount 钻`、`建议价: N 钻`、`成交价=N 钻`、`对价=… 钻` | 全部改写为条款措辞 | 已清（T1） |
| 8 | `lease.py:146` | `cap=cap or ["read"]`，docstring 写「使用权=只读」 | `read` 暗示可读条目，应为 `compute`（算一个视图） | 已清（T1） |
| 9 | `capability.py:_verify_single` | 只校验 `set(cap) ⊆ CAPABILITIES`，**从不校验「本次操作要求哪项能力」** | `cap=["mutate"]` 的凭证照样 verify 通过；交付入口须要求 `compute` | 已清（T1 `require_cap`；T4 跨端入口 `DeliveryService` 与离线 bundle 导出均要求 `compute`，`test_delivery` 断言 `cap=["mutate"]` 被拒） |
| 10 | `market.Listing.classification` | 调用方传入，仅校验「在枚举内」 | 申报 public 即可绕过分类矩阵（违反 M2），须改为 vault 派生 + 比对 | 已清（T2，`compliance.preflight` / `market.list` / `disclosure.derive_classification`） |

**在本表清理前，这十处就是关于本产品的一份错误说明书。** 读 `constants.py` 会以为「卖脱敏副本换钻」是本项目的既定设计；读 `capability.py` 会以为「凭证只要能验签就算通过」。#8–#10 尤其危险，因为它们在测试里是绿的——**测试守护的是「能跑」，不是「该不该放行」**。#1–#9 已由 T1 清理；#10 已由 T2 补上 vault 派生比对（2026-12-18）。这张表现在不再有未清项。

---

## 12. 下一步

产品边界与交易模型都已定稿，**T1（语义矫正）、T2（契约收口）、T3（交易界面）、T4（双主体真实链路）、T5（撮合目录）与 T6（隐私计算产品化）均已完成（2026-12-18/19），并合为 v2.0.0 一次发布（2026-12-19）**：六期代码处于同一提交，原 v1.2.0/v1.3.0/v2.0.0/v2.x 四版细分不再单独发版（§6）。tag `v2.0.0`、三平台构建与 Release 回填见 `docs/release-notes-v2.0.0.md`；T1/T2 清掉了 #10 与 F13 第四项（`disclosure.py` + `compliance._review_sensitive`），T3 补上了 `REVIEW`/`LIST`/`LEASE` 三类审计事件与交易界面（只出证明、只撤销不签发），T4 接了真实第二主体（在线交付端点 + 交易信封 + 跨端核销 + 只装受限视图的 bundle），T5 落了首个服务端组件——只存元数据与摘要、只做条件引荐、无价格入口的自托管目录（`docs/trading-directory-boundary.md`，已回答风险 1），T6 把联邦从进程内数组列表接成跨设备协议 `dsai-federation/1`——只传 `{weights, bias, n}`、夹带原始字段即拒、`min_group ≥ 20` 披露阈值拒绝小样本聚合、握手复用 lease 授权校验并写回执（`docs/trading-federation-boundary.md`）；事实表见 `docs/trading-facts.md`。

T1 开工前确认过的能力语义变化已落地：`cap` 由 `["read"]` 改 `["compute"]` 后，`lease.issue` 默认能力变化，受影响的 6 项 CLI 测试与 `test_trading`/`test_egress_cap`/`test_bundle`/`test_ports`/`test_interconnect`/`test_oblivion` 中依赖 `"read"` 的旧断言已按新语义重写（不是收窄修补）。T2 期间 `Order.trade_type` 默认改为 `lease`、`Order` 必须声明 `purpose`；`market.cancel_listing` 的旧 `cancelled` 状态由 `withdrawn` 取代。

T4 的验收用两个独立 DID + 两个数据目录在单机进程内跑通（经 TCP 代理抓包 + 两端落盘断言），真实双机只是同一协议的另一端部署形态；跨机需对端可达（同网段 `--lan` 或隧道到 `127.0.0.1`），否则走 `channel=offline` bundle。T5 的验收是目录侧整库 dump 无正文/无密钥/无映射 + 无价格入口（`tests/test_directory.py` 14 项，全量 `1163 passed + 1 skipped`、冒烟 83/83）；目录同样默认回环、`--lan` 仅信任局域网，**不做 NAT 穿透/中继/公网托管**。T6 的验收是抓包断言 payload 无 `X`/`y`、双方落盘无对方数据标记、低于阈值的聚合请求被拒（`tests/test_federated.py` 30 项，全量 `1177 passed + 1 skipped`、冒烟 83/83）；联邦端点同样默认回环、`--lan` 仅信任局域网、`--ttl`/`--once`，**不做 NAT 穿透/中继/公网托管、本版不内置 TLS**。仍待补的工程项见风险 4（`.trash` 无过期清理）；交易期发版流程已完成（v2.0.0，2026-12-19）。
