# 出站闸门规范（Egress Gate Spec）

> 版本：EgressGate/1　|　适用：DSAI-OS v0.9.0 起　|　配套实现：`dsai/core/egress.py`、`dsai/core/ports.py`

这份文档的目标是**可互操作**：一个没看过本仓库代码的人，只按本规范就能写出
行为一致的第二个实现，并和本实现互验。凡是「实现里的选择」而非「规范的要求」，
下面都会明确标出。

---

## 1. 三层职责

| 层 | 承担者 | 做什么 | 绝不做什么 |
|---|---|---|---|
| 提案层 | AI 代理 | 价值判断、风险预估、拟交互条款 | 不得签发凭证、不得自动放行 |
| 开关层 | 用户 | 批准 / 改条款 / 拒绝 | 不得被批量默认勾选绕过 |
| 放行层 | EgressGate | 校验策略与凭证、签发/吊销、放行、留痕 | 不做价值判断 |

本文只规定**放行层**。三层之间的交互是产品设计，不属于互操作范围。

---

## 2. 三条硬规矩

1. **AI 只出提案**，最后一步等用户点头。
2. **无凭证不放行**——凭据只能是用户签发的 `Capability`。闸门**不得**自动签发、
   自动续期、或用「默认凭证」兜底。
3. **每次出站可撤销、可追溯**——租约有时限、凭证能吊销、日志留痕。

第 2 条有两个刻意例外，都属于「数据没有离开本机」的情形：

- **人向导出**（`target_type=human`）：落本地盘不构成出站，按 §4 只留痕 + 提示。
- **模型下载**（`target_type=model`）：这是入站（把权重拉进来），只做域名白名单硬校验。

---

## 3. 三个端口

| 端口 | 使用者 | 约束 |
|---|---|---|
| 内部端口 | 本机 AI、Web UI | 过 ACL，不过闸门 |
| 出站端口 | 导出、交易、外部查询 | **必须过闸门**，无凭证拒绝 |
| 入站端口 | 外部 bundle、他人数据 | 合规复核 + 来源标记 + 隔离落库 |

实现要求：**出站端口不得提供「不过判定就能读」的方法**。本实现只有
`EgressPort.fetch(ref, action, ...)` / `read_for(...)`，没有 `read()`——
少一个参数就调用失败，而不是悄悄绕过。

### 3.1 执行顺序（强制）

```
判定 → 记录拒绝（若拒）→ 解密 → 使用 → 记录放行
```

**先判定再解密**。反过来（先解密再判定）在拒绝时明文已经进了进程内存，
闸门的拒绝只剩一句日志。

---

## 4. 出站策略（三档）

策略存在条目上（`items.egress_policy`），闸门先看策略再谈凭证。

| 策略 | 适用 | 行为 |
|---|---|---|
| `open` | 公开笔记、非敏感资料 | 可直接出，仅留痕 |
| `gated` | 默认档，绝大多数个人数据 | 外部目标需凭证；人向导出留痕 + 提示 |
| `never` | 主密钥、私钥、原始 PII 明文、未脱敏健康数据 | 任何凭证都拒绝，密文也不出站 |

默认值规则：分类为 `public` / `shareable` → `open`；其余（含 `sensitive` 与
任何带 PII 的条目）→ `gated`。**`never` 只能由用户显式设定**——按分类自动设
`never` 会让用户发现「备份莫名其妙少了一半」。

`never` 的优先级高于一切凭证：`never` + 有效凭证 = 拒绝。

---

## 5. 出站对象（三分法）

| 目标类型 | 值 | 场景 | 凭证要求 |
|---|---|---|---|
| 人 | `human` | 导出文件、打印 | 不要求凭证；留痕 + 敏感项提示 |
| 外部系统 | `storage` / `trade` | 远端存储、bundle 交付 | **要求凭证** |
| 外部 AI | `model` | 模型仓库下载 | 不要求导出凭证；域名白名单硬校验 |

---

## 6. 判定算法

输入：

```
action       字符串，见 §7
ref          条目引用（model_update 等无条目动作可空）
policy       open|gated|never（空则取条目当前策略）
target_id    目标标识（对方 DID / 远端地址 / URL）
target_type  human|storage|trade|model
purpose      用途字符串（写进审计）
cap          Capability 对象或 null
needs_reshare 本次交付是否允许接收方再分发
offline      是否禁止联网
```

输出：

```
{ allowed: bool, decision: "allow"|"deny", reason_code, policy,
  enforced: bool, cap_required: bool, cap_id: str|null, note }
```

### 6.1 步骤（顺序不可调换）

```
1  policy 非法                                  → deny E_POLICY_INVALID
2  action ∈ NETWORK_ACTIONS 且 offline          → deny E_OFFLINE
3  policy = never                               → deny E_POLICY_NEVER
4  policy = open                                → allow E_OK (cap_required=false, enforced=true)
5  target_type ∉ {storage, trade, model}        → allow E_OK (cap_required=false, enforced=true)
6  条目带 no-reshare 标签（见 §6.4）              → deny E_RESHARE_FORBIDDEN (cap_required=true)
7  cap 为空且存在设备凭证文件                    → 装载设备凭证（见 §9）
8  cap 为空                                     → deny E_NO_CAP (cap_required=true)
9  校验凭证（见 §6.2）                           → 失败则 deny 对应码
10 允许                                         → allow E_OK (cap_required=true, cap_id=<id>, enforced=true)
```

第 5 步是关键分叉：`gated` + 人向导出是**放行**的（按 §5），而
`gated` + 外部目标是**拒绝**的。两个分支的 `cap_required` 不同，
消费方不应把 `enforced=true` 单独当作「有凭证」的证据。

第 6 步在凭证之前。这不是随便放的：**凭证说有权限，不等于数据属于你**。
一张允许再分发的 lease 也解不开 `no-reshare` 标签，所以先报标签、再报凭证——
顺序反了会把用户引去签一张根本用不上的凭证。

### 6.2 凭证校验

按顺序，**第一个失败的原因就是返回码**：

```
8.1  结构可解析、能算出 id                      → 否则 E_CAP_INVALID
8.2  验签（Ed25519，issuer 公钥由 iss 解析）    → 否则 E_CAP_INVALID
8.3  未在撤销表中                               → 否则 E_CAP_REVOKED
8.4  nbf ≤ now < exp                            → 否则 E_CAP_EXPIRED
8.5  limit 为空 或 used < limit                 → 否则 E_USES_EXCEEDED
8.6  aud == target_id（设备凭证除外）           → 否则 E_CAP_SCOPE
8.7  res_type = "all" 或 res == ref             → 否则 E_CAP_SCOPE
8.8  cap 含 "read"                              → 否则 E_CAP_SCOPE
8.9  needs_reshare 且 inherit.no_reshare        → 否则 E_RESHARE_FORBIDDEN
```

失败原因必须**区分**，不能一律 `E_NO_CAP`：用户拿到「次数用尽」会去换凭证，
拿到「已撤销」会去问谁撤的，拿到笼统的「无凭证」只会重试。

`limit` 的消耗时机：**判定通过即消耗一次**。理由是调用方拿到 `allowed` 之后
一定紧接着读取，不存在「判了不用」的合法路径。同一闸门实例对同一凭证的
重复判定只扣一次（防同一次操作在多处判定被重复计数）。

### 6.3 凭证字段（引用 `docs/capability-spec.md`）
闸门只用到其中这几个，其余字段不影响放行判定：

| 字段 | 用途 |
|---|---|
| `iss` | 签发者 DID，用于解析验签公钥 |
| `aud` | 收件方 DID，与 `target_id` 比对 |
| `res` / `res_type` | 资源绑定；`res_type="all"` 表示覆盖全部条目 |
| `cap` | 能力集合，必须含 `read` |
| `nbf` / `exp` | 生效/过期时间（ISO 8601） |
| `limit` | 使用次数上限 |
| `inherit.no_reshare` | 禁止再分发 |
| `sig` | Ed25519 签名（对规范化 JSON 签名，见 capability-spec） |

### 6.4 数据侧的再分发限制（`no-reshare` 标签）

`no-reshare` 有两种载体，管的是两件事，**实现必须两个都查**：

| 载体 | 位置 | 语义 |
|---|---|---|
| 凭证字段 | `cap.inherit.no_reshare` | 这张凭证不能用来做「允许再分发」的交付 |
| 数据标签 | 条目 `tags` 含 `no-reshare` | **这条数据本身不许被转发**，任何凭证都不行 |

判定规则：目标是外部系统（`storage` / `trade` / `model`）且条目带该标签时，
**无条件** `deny E_RESHARE_FORBIDDEN`，与本包是否声明 `no_reshare` 无关
（把交付降级成「本包不许再分发」也是转发）。

它排在第 6 步、在凭证之前，所以一条没有凭证的请求也会先报这个码。

数据标签的来源是**入站**：`IngressPort` 在落库时给每条打上
`ingress` / `from:<did8>` / `<purpose>` / `no-reshare`（后者当且仅当交付的
许可证声明了 `no_reshare`）。于是「收到的东西默认不许再转发」不靠自觉。

标签的退出方式只有两条：向来源方要一份允许再分发的交付，或者
`get` 出来重新 `put`（重新入库＝明确认领）。**本实现不提供「改标签」命令**——
能一键摘掉的限制等于没有。

---

## 7. 动作与网络属性

| action | 是否联网 | 典型目标 |
|---|---|---|
| `export` | 否 | human |
| `bundle_export` | 否（但数据离开本机） | trade |
| `bundle_import` | 否 | 入站，不过闸门 |
| `sync_push` | 是 | storage |
| `model_update` | 是 | model |

`NETWORK_ACTIONS = (sync_push, model_update)`。`--offline` 只拦这两个；
本机导出不该被 `--offline` 挡住。

---

## 8. 拒绝码

| 码 | 含义 | 可恢复性 |
|---|---|---|
| `E_OK` | 放行 | — |
| `E_POLICY_NEVER` | 条目为 `never` 档 | 用户改成 `gated` 后可用 |
| `E_OFFLINE` | 联网动作 + `--offline` | 去掉 `--offline` |
| `E_POLICY_INVALID` | 策略值非法 | 修正策略 |
| `E_HOST_NOT_ALLOWED` | 域名不在白名单 | 换源或扩容白名单 |
| `E_NO_CAP` | 需要凭证但没有 | 签发凭证 |
| `E_CAP_INVALID` | 验签失败/结构非法 | 重新签发 |
| `E_CAP_SCOPE` | 收件方/资源/能力不匹配 | 换一张对的凭证 |
| `E_CAP_EXPIRED` | 过期或未生效 | 重新签发 |
| `E_CAP_REVOKED` | 已撤销 | 撤销不可逆，只能重签 |
| `E_USES_EXCEEDED` | 次数用尽 | 重新签发 |
| `E_RESHARE_FORBIDDEN` | 凭证禁再分发 / 条目带 `no-reshare` 标签 | 换凭证，或向来源方另行索取 |
| `E_OK_UNENFORCED` | （历史码）M3 时期放行但无凭证层 | 只应出现在旧日志 |

**进程退出码**：以上所有 `E_*`（除 `E_OK`）都映射到退出码 **6**。
它们属于「我不会做这件事」，不是「这次做不了」——脚本不该重试。

---

## 9. 设备凭证（同身份多设备同步）

同步是**同一身份**在多台设备间保持一致（对比：交易是两个不同身份）。
给每次 push 手签一张凭证不现实，所以引入**设备凭证**：

| 项 | 取值 |
|---|---|
| `iss` / `aud` | 本机 DID（自己给自己签） |
| `res` / `res_type` | `"*"` / `"all"`（覆盖全部条目） |
| `cap` | `["read"]` |
| `inherit.device` | `true` |
| 有效期 | 默认不限时（`--ttl` 可设） |
| 存放 | `data_dir/.meta/egress-device-cap.json` |

规则：

- **只能由用户签发**（`egress cap issue`）。闸门绝不自动生成。
- 设备凭证**不绑定具体远端地址**：换一个存储后端不该整批失效。
  因此 §6.2 的 8.6/8.7 两步对 `inherit.device=true` 的凭证跳过。
- 撤销后所有 `sync push` 立即失败（`E_CAP_REVOKED`）。
- 撤销表读取必须**感知外部变更**：同进程内另一个实例刚 revoke，闸门不能
  继续用旧快照放行。实现上按文件 mtime 重载。

---

## 10. 审计

每次判定都写一条 `egress_log`（放行与拒绝都写）。

| 字段 | 说明 |
|---|---|
| `action` | 见 §7 |
| `ref_digest` | `HMAC-SHA256(master_key, ref)[:32]`，**不存明文 ref** |
| `policy` | 判定时的策略档 |
| `target_id` / `target_type` | 目标 |
| `purpose` | 用途 |
| `decision` | `allow` / `deny` |
| `reason_code` | §8 |
| `enforced` | 判定是否完整执行（1/0） |
| `cap_id` | 放行时所用凭证 id；拒绝或无凭证时为空 |
| `ts` | UTC ISO 8601（秒精度） |
| `bytes` | 出站字节数（未知填 0，**不估**） |
| `result` | `ok` / `denied` / `retracted` |

关于 `ref_digest`：规范层面写 `ref` 也能互通，但本实现按更严的口径执行——
日志文件泄露时不该泄露「哪些条目被带出去了」这个列表本身。第三方实现若
保存明文 ref，本实现仍能读它的日志，反之不行。这是刻意的非对称。

**放行记录必须有**。只记拒绝的审计等于「只记录没出去的东西」，而真正需要
被追问的是出去的那些。

---

## 11. 互通检查清单

第二个实现要能通过这 14 条：

1. `never` + 有效凭证 → `E_POLICY_NEVER`
2. `gated` + 外部目标 + 无凭证 → `E_NO_CAP`
3. `gated` + 人向导出 + 无凭证 → 放行，`cap_required=false`
4. `open` + 外部目标 + 无凭证 → 放行
5. 过期凭证 → `E_CAP_EXPIRED`（不是 `E_CAP_INVALID`）
6. 已撤销凭证 → `E_CAP_REVOKED`
7. `aud` 不等于目标 → `E_CAP_SCOPE`
8. `res` 不匹配（且 `res_type≠all`）→ `E_CAP_SCOPE`
9. `limit=1` 的凭证用两次 → 第二次 `E_USES_EXCEEDED`
10. `inherit.no_reshare` + `needs_reshare` → `E_RESHARE_FORBIDDEN`
11. 条目带 `no-reshare` 标签 + 外部目标 → `E_RESHARE_FORBIDDEN`（**即便凭证允许再分发**）
12. 条目带 `no-reshare` 标签 + 人向导出 → 放行（数据未离开本机）
13. 拒绝时**不解密**（可通过审计时间戳与内存快照验证）
14. 撤销在另一进程生效后，原进程下一次判定即拒绝

---

## 12. 已知边界

- **回源审计拦不住「引用对但结论错」**：那是内容真伪问题，不是出站问题。
- **设备凭证不限远端**：若远端地址被换成一个攻击者的存储，设备凭证不会报警。
  防护点在下游（远端用密钥加密清单，密文本身也加密）。
- **`limit` 判定是「判定即消耗」**：一次操作若在多个环节重复判定（如 bundle
  逐条 + 整包），实现必须做去重，否则额度会掉得比实际使用快。
- **撤销表是本地文件**：跨设备撤销不同步。多设备场景下，撤销只对签发的
  那台设备生效——这是 v0.9 的已知缺口，归属 v0.10 的同步扩展。
- **`no-reshare` 标签对 `sync push` 无效**：同步是整体动作、不带 `ref`，
  所以标签检查不会触发。理由是这个动作推的是**你自己身份**的密文库
  （不是第三方），算备份不算转发。副作用是：想让数据彻底不出本机，
  得把策略改成 `never`，标签挡不住同步。
- **`no-reshare` 标签是纯本地的**：它写在条目标签里，不是签名声明。
  对方给的 bundle 里可以伪造/省略标签，本机无法验证——
  标签能约束「本实现不做转发」，不能约束「别的实现不做转发」。
