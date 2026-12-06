# DSAI-OS v0.9.0

> 数据主权 AI 操作系统 —— 「谁能把数据带出去」，第一次有了确定的答案。

v0.6.0 立下了出站三档（`open` / `gated` / `never`），但 `gated` 一直是空壳：
它会放行，只在审计里记一个 `enforced=0`。当时的说法是「诚实标记不假装已实现」，
兑现点写在 v0.9.0。这一版就是来兑现的。

同时补上了另一件一直含糊的事：**接口按数据的流向拆开**。以前的 `UDI` 只有一组方法，
读写混在一起，所谓「出站要过闸门」靠的是调用方自觉——自觉不算机制。

v0.9.0 之后有两条硬规矩：**没有凭证的信号出不去**，**端口之外也没有别的路**。

---

## 本版做了什么

### M8 凭证层：`enforced` 真正生效

```bash
dsai egress policy <引用> gated     # 这条数据出去要凭证
dsai egress cap issue              # 签发本机设备凭证（sync push 用）
dsai egress cap list               # 看设备凭证 + 活跃 lease
dsai egress cap revoke <凭证ID>     # 撤销，立即失效（不用重启）
dsai egress log 20                 # 出站审计：放行的和拒绝的都在
```

三档策略现在各自的行为是确定的：

| 档位 | 无凭证时 | 有凭证时 | `enforced` | `cap_required` |
|---|---|---|---|---|
| `open` | 放行 | — | 1 | false |
| `gated` | **拒绝** `E_NO_CAP`（退出码 6） | 放行，审计记 `cap_id` | 1 | true |
| `never` | **拒绝** `E_POLICY` | **仍然拒绝**——凭证不能覆盖 `never` | 1 | false |

这里有两个字段容易被混成一个，特意分开：

- **`enforced`** 回答「这次判定完整跑完了吗」。M3 时代 `gated` 返回 0，是承认判定没跑全。
- **`cap_required`** 回答「这个档位 / 这个目标类型本来要不要凭证」。

混在一起的后果是 `never` 档也报「未执行」——它明明执行了，只是结论是拒绝。

七个新拒绝码，统一映射**退出码 6**（原先是 4 个凭证类码，这次补齐）：

| 拒绝码 | 什么情况 |
|---|---|
| `E_NO_CAP` | 需要凭证但没带 |
| `E_CAP_INVALID` | 结构错 / 验签失败 / 被篡改 |
| `E_CAP_SCOPE` | 凭证的 `res` / `cap` 不覆盖这个引用或这个动作 |
| `E_CAP_EXPIRED` | 过期 |
| `E_CAP_REVOKED` | 已撤销 |
| `E_USES_EXCEEDED` | 次数用尽 |
| `E_RESHARE_FORBIDDEN` | 数据带 `no-reshare` 标签，却又想再导出 |

**校验顺序是有讲究的**，写死为九步：

```
结构完整 → 验签 → 是否撤销 → 是否过期 → 次数 → aud 对得上吗
→ res / cap 覆盖吗 → no_reshare 冲突吗 → 才消耗额度
```

先查撤销再查次数，是因为反过来会把「已撤销」误报成「次数用尽」——用户看到后者会去申请新凭证，
而真正的问题是他的旧凭证泄露了。顺序错了，错误提示就开始骗人。

最后一步才消耗额度也有原因：判定失败不该扣次数。反过来说，**判定成功就立即扣**，
所以同一张凭证重复提交同一个请求，第二次可能被拒——这是设计而非缺陷，见「已知边界」。

### M8 设备凭证：一次授权，整次同步

`sync push` 是把整个库推到远端。为每条数据签一张凭证不现实，所以给一个**设备级**凭证：

```bash
dsai egress cap issue --ttl 72 --limit 5
```

- `res="*"` + `res_type="all"` + `inherit.device=true`——覆盖全部条目
- `aud` = **本机自己的 DID**。同步是同一身份的一致性问题，不是交易，所以凭证收件人是自己
- 存 `~/.dsai/.meta/egress-device-cap.json`，**故意不绑远端地址**——绑了就等于把「推到哪」写死，
  换远端要重签，而远端地址本身不是安全属性
- **只能由用户签发**，闸门不代劳。闸门自己发凭证，等于让被审计者兼审计

`sync push` 现在是整体闸门：推之前判定（`ACTION_SYNC_PUSH` / `TARGET_STORAGE` / `target_id=远端根`），
成功后记 allow + 字节数。放行也留痕——只记拒绝的审计，会让「到底谁把库推出去了」无从回答。

### M8 三端口：把「自觉」变成「没有别的路」

```python
from dsai.core.ports import InternalPort, EgressPort, IngressPort
```

| 端口 | 谁在用 | 过不过闸门 | `read()` | 关键方法 |
|---|---|---|---|---|
| `InternalPort` | 命令、UI 预览、回顾 | 不过（只过 ACL） | 有 | `read` / `write` / `find` / `search` |
| `EgressPort` | 导出、同步、bundle | **过，判定先于解密** | **没有** | `fetch` / `read_for` / `record_done` |
| `IngressPort` | 收到别人的 bundle | 复核后落库 | 无 | `review` / `accept` |

三个决定值得说明：

1. **内部端口没有任何出站方法**。想发出去必须换端口，换端口就必然过闸门。这不是约定，是类型上没有。
2. **出站端口没有 `read()`**，只有 `fetch()`，返回 `(data, decision)`。
   `read_for()` 返回 `bytes` 是给「已经拿到 decision 的调用方」用的。
   第一版让 `read_for()` 只返回明文，结果 bundle 导出拿到了数据却没有判定结果，
   审计漏了一条——把判定和明文绑成一个返回值，漏不掉。
3. **入站一律隔离落库**：`/ingress/<来源 DID 前 8 位>`，分类强制 `shared`，策略强制 `gated`，
   打 `no-reshare` 标签。收到的东西默认不许再转发。

`no-reshare` 不是一个标签，是**两类限制**，实现得两个都查：

| 载体 | 管什么 |
|---|---|
| 凭证 `inherit.no_reshare` | 这张凭证不能用来做「允许再分发」的交付 |
| 条目 `tags` 含 `no-reshare` | **这条数据本身不许被转发**，任何凭证都不行 |

判定顺序是「先标签、后凭证」。凭证说有权限，不等于数据属于你——
B 收到 A 的包之后，完全可以给自己签一张允许再分发的 lease 再转给 C，
只查凭证的话这一步会畅通无阻。

入站复核的规则里有一条踩过坑：「`reversible=True` 就拒」会把**合法交付**也拒掉。
没检出 PII 时，副本就是原文，`reversible=True` 只是诚实的风险标注，不构成拒收理由。
真正的威胁是「检出过 PII 却仍声称可还原」——说明用的是可逆替换表，等于没脱敏。
所以判据是 `reversible and pii_types`，两者都成立才拒。

### M8 脱敏副本 bundle

```bash
dsai trade export-bundle <引用...> --to <DID> --purpose analysis \
     --cap device-cap.json --out ./bundle-a --no-reshare
dsai trade inspect-bundle ./bundle-a    # 只读校验，不解密
dsai trade import-bundle ./bundle-a     # 验包 → 解密 → 入站复核 → 隔离落库
```

目录结构（规范里的定义，参考实现逐字对齐）：

```
bundle-a/
├── MANIFEST.json      # 清单：格式、bundle_id、双方 DID、epk、kdf、密文条目、许可
├── MANIFEST.sha256    # 清单摘要（算的是规范化 JSON，不是磁盘字节）
├── LICENSE.json       # 许可条款（用途、期限、次数、no_reshare）
├── CAPABILITY.json    # 随包携带的凭证（可选）
├── items/<ref8>.enc   # 单条密文
└── proofs/<ref8>.json # 该条的脱敏证明（PII 类型、可逆性、重标识风险）
```

**密钥交换不引入新依赖。** 两个身份各自只有一个 Ed25519 DID，没有现成的加密公钥。
可选路只有两条：让对方额外交付一张 X25519 公钥（多一步操作、多一份要保管的东西），
或者从 Ed25519 **直接换算**。选后者：

```
公钥：y = LE(pk)[:255]；u = (1 + y) / (1 - y) mod p，p = 2²⁵⁵ − 19
私钥：h = SHA512(seed)；a = clamp(h[:32])   # 248 / 127 / 64
```

纯数学两步，安全性仍由 `cryptography` 的 X25519 保证。于是「有 DID 就能收 bundle」，
不需要额外的密钥发布环节。

**每个 bundle 一把内容密钥。** A 每次导出生成临时密钥对 `(esk, epk)`，
`ECDH(esk, B_pub)` + bundle 级随机 salt → HKDF-SHA256 → 内容密钥，`epk` 明文写进清单。
B 用 `ECDH(b_priv, epk)` 得到同一把。前向安全：`esk` 随用随弃。

**密文的 AAD 是 `bundle_id/ref8`。** 防的是把 A 包的条目挪到 B 包、或包内两条互换位置后
仍能解开——AAD 对不上，GCM 直接报错。

清单摘要算的是**规范化 JSON**（`sort_keys` / `separators=(",",":")` / `ensure_ascii=False`），
不是磁盘字节。算字节的话，编辑器换个换行符、工具改个缩进，整包就失效。
导入侧以磁盘清单**重算**摘要，不信清单自报的值。

### M8 两份规范：验收线是「能写出第二个实现」

| 文档 | 章数 | 内容 |
|---|---|---|
| `docs/egress-gate-spec.md` | 12 | 三层职责、三条硬规矩、三端口、三档策略、判定算法九步、动作表、拒绝码与退出码、设备凭证、审计字段、12 条互通清单 |
| `docs/trade-protocol.md` | 11 | 角色与流程、目录结构、MANIFEST 字段、bundle_id 推导、摘要口径、**字节级测试向量**、密文格式、许可与证明、入站复核、拒绝码、11 条互通清单 |

`trade-protocol.md` 里带了可逐位对照的测试向量：

```
seed 0x00..0x1f  →  ed25519 pub  03a107bf…31b8
                 →  x25519  priv 3894eea4…8e6f
                 →  x25519  pub  4701d084…ca01
B 的 x25519 pub                  5730800a…233e
ECDH shared                      f6f92efb…4b7d
salt 0000000000000000ffffffffffffffff  →  content_key 0f420c92…4ab2
```

第二实现不必读本仓库任何一行 Python，对着这些数字就能验自己算得对不对。

---

## 升级须知（契约变更）

| 变更 | 旧行为 | 新行为 |
|---|---|---|
| **`sync push`** | 直接推送 | **需要设备凭证**。没有则 `E_NO_CAP` / 退出码 6。先跑一次 `dsai egress cap issue` |
| `egress` | `policy` / `log` | 新增 `cap`：`issue` / `list` / `revoke`。`list` 同时显示活跃 lease |
| `trade` | `price`/`review`/`lease`/`anonymize`/… | 新增 `export-bundle` / `inspect-bundle` / `import-bundle` |
| `trade lease` | 只打印凭证 | 新增 `--save <文件>`，落盘后可交给 `export-bundle --cap` |
| 退出码 | 4 个凭证类码 → 6 | **7 个新码也映射 6**。脚本里判 `exit 6` 的不用改，判 `exit 1` 的会少踩坑 |
| 存储结构 | `.meta/` 下无凭证文件 | 新增 `egress-device-cap.json`、`leases.json` |
| 既有命令 | — | **零变更**。0/1/2/3/4/5/6 语义与 v0.8.0 一致 |
| 数据库 | — | **无新表**。凭证与 lease 走 JSON 文件，撤销表仍是 `revocations.json` |

`sync push` 这一条是**破坏性变更**。为什么不给个「无凭证也能推」的降级：那一降级就等于把
v0.6.0 的 `enforced=0` 原样保留再包装一遍，而这版存在的意义就是消掉它。

---

## 已知边界（不假装已解决）

- **许可条款靠双方自觉**。`LICENSE.json` 是声明，不是强制——A 说「只能用于分析」，
  没有任何机制拦住 B 拿去训练。能强制的只有「不许再转发」。
- **`no-reshare` 标签对 `sync push` 无效**。同步是整体动作、不带 `ref`，标签检查不会触发。
  理由是这个动作推的是**你自己身份**的密文库（算备份不算转发）；
  代价是「让数据彻底不出本机」得靠把策略改成 `never`。
- **`no-reshare` 标签是纯本地的**。它写在条目标签里，不是签名声明，对方可以伪造或省略。
  它能约束「本实现不做转发」，不能约束「别的实现不做转发」。
- **撤销不同步到对方**。你撤销了一张已经交出去的 lease，对方手上那份副本不受影响——
  撤销的是「你的库还认不认这张凭证」，不是对方的文件。
- **bundle 是加密，不是脱敏**。脱敏发生在打包之前（`trade anonymize`），
  加密只保证传输过程。包交给对方后，对方就是明文持有者。
- **不防流量分析**。包的大小、条目数、导出时间都可见。要藏这些得上填充和批量混淆，本版没做。
- **设备凭证不绑远端地址**。拿到 `.meta/egress-device-cap.json` 就能推到你指定的任意远端。
  它防的是「没授权就推」，不防「授权后推到哪」。
- **`limit` 判定即消耗**。同一张凭证重复提交同一请求，第二次可能被拒。实现里按 `cap_id` 去重，
  但跨进程并发仍可能多扣——这是已知的窄窗口。
- **设备凭证丢了要重签**。它不在 `.keys/identity.json` 里，没有找回机制。
- **入站只复核证明的自洽性**。「`pii_types` 为空所以判为原文」是被交付方的话，
  本机无法验证对方到底脱没脱敏。

---

## 顺带修掉的两个既有缺陷

**1. `RevocationRegistry` 跨实例不可见。**

注册表在构造时读一次 `revocations.json`，之后再不重读。于是「刚撤销、同进程里再判一次」
仍然放行——这恰好是最危险的一秒。改成按 mtime 惰性重载（`_reload_if_changed()`），
撤销立即生效，不用重启进程。

**2. 新拒绝码漏进退出码映射。**

七个凭证码写进了 `EgressGate`，但 `_CODE_TO_EXIT` 里没有，于是 `E_NO_CAP` 落到**退出码 1**
（通用失败）而不是 6（策略拒绝）。`python -m pytest` 全绿，因为测试断言的是 `code` 不是 `exit_code`。
这条是写 `test_key_sync_cli` 的拒绝用例时发现的——**只断言错误码不断言退出码，会漏掉整层脚本契约**。
发布前的检查项已补上这一条。

---

## 发布验证时抓出来的一个漏洞

真机跑双身份闭环时发现：B 收到带 `no-reshare` 的包、条目也打上了标签，但 B 只要
`trade lease` 给自己签一张**不带 `no_reshare`** 的凭证，就能把这条数据原样转出去。

原因很直接：闸门只查了 `cap.inherit.no_reshare`，**没查条目的 `no-reshare` 标签**。
标签落了库、README 也写了「收到的东西不许再转发」，但判定链里没有这一步。

修法是把标签判定插进 `judge()` 的第 6 步（外部目标、凭证之前），并且只要带标签就**无条件拒**，
与「本包允不允许再分发」无关——把交付降级成 `--no-reshare` 也是转发。

这条为什么值得单独写：**标签是「数据属于谁」，凭证是「谁被授权」。两者不互相覆盖。**
只做后者的系统，看起来每一跳都有授权，实际上可以无限传下去。

新增 6 个测试钉住它（含「标签判定必须先于凭证判定」的顺序断言），冒烟加 1 条。

---

## 模型离线包：仍沿用 v0.6.0

模型权重一字未改，`dsai-models-zh-lite.zip` 与 `dsai-models-qwen05.zip` 继续挂在
[v0.6.0 Release](https://github.com/jiubianjushi/DSAI-OS/releases/tag/v0.6.0)。

```bash
./dsai model import dsai-models-zh-lite.zip
./dsai model status bge-small-zh
```

---

## 验证

- 全量测试 **726 passed**（v0.8.0 基线 668，本版新增 58 项：
  `test_egress_cap.py` / `test_ports.py` / `test_bundle.py`）
- CLI 冒烟 **79/79**（新增「闸门层」7 条：无凭证拒绝、设备凭证签发、放行留痕、
  bundle 摘要校验、双身份入站隔离、入站不许再转发、撤销即失效）
- **双身份闭环实测**：A `export-bundle --no-reshare` → B `import-bundle` 解密成功、
  内容**逐字节一致**、落 `/ingress/<did8>`、分类 `shared`、策略 `gated`；
  B 再尝试导出 → `E_RESHARE_FORBIDDEN`（即便 B 给自己另签了一张允许再分发的凭证）
- 凭证行为实测：撤销后立刻 `E_CAP_REVOKED` 且进程退出码 **6**；`egress cap list`
  显示 `无效/已过期/已撤销` 与 `次数 剩余 4/5`；无凭证 `sync push` → `E_NO_CAP`、退出码 **6**
- 源码实测：`--version` → `DSAI-OS v0.9.0`；`--help` 的退出码说明已补 6（原先只到 5）
- **打包产物实测**（PyInstaller 单文件，非源码运行，`USERPROFILE` 隔离）：
  `--version` → `v0.9.0`；`put` 自动识别 2 个实体；
  无凭证 `sync push` → `E_NO_CAP`、退出码 **6**；
  `egress cap issue --ttl 24 --limit 3` → 凭证落 `.meta/egress-device-cap.json`、`次数上限: 3 次`；
  带上凭证 `sync push` → 上传 1 条成功；`egress cap revoke` 后 `egress cap list` 报
  `无效/已过期/已撤销`、`次数 剩余 2/3`，再 push → `E_CAP_REVOKED`、退出码 **6**

---

## 下一站

v1.0 分发：安装与升级路径（多平台安装包、版本迁移、备份恢复）、首次运行引导、
失败可诊断（`dsai doctor`）。这一版之后，「装不上、升坏、说不清哪出问题」才不再是常态。

---

**完整变更**：`git log v0.8.0..v0.9.0`
**规划与实现说明**：`docs/delivery-roadmap.md`（V3.3，§8.1 实现说明 / §8.2 发布收尾）
