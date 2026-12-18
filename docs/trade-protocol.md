# 交易协议：授权交付 bundle

> 版本：`dsai-bundle/1`（离线受限视图交付）· `dsai-delivery/1`（在线交付，T4）· `dsai-trade-envelope/1`（交易信封，T4）· `dsai-directory/1`（授权撮合目录，T5）· `dsai-federation/1`（跨设备联邦，T6）
> 适用：DSAI-OS v0.9.0 起；在线交付、交易信封、授权撮合目录与跨设备联邦自 v2.0.0 起（2026-12-19，原 v1.3.0/v2.0/v2.x 细分合为一版发布）
> 配套实现：`dsai/trading/bundle.py`、`dsai/trading/delivery.py`、`dsai/trading/envelope.py`、`dsai/trading/directory.py`、`dsai/trading/federated.py`
>
> **T6 补编（2026-12-19）**：新增 §15 跨设备联邦协议 `dsai-federation/1`（只传 `{weights, bias, n}`，夹带原始数据字段即拒；披露阈值 `min_group ≥ 20`；握手复用 lease 授权校验并写回执；默认仅回环、`--lan` 仅信任局域网；边界见 `docs/trading-federation-boundary.md`）。
>
> **T5 补编（2026-12-19）**：新增 §14 授权撮合目录协议 `dsai-directory/1`（只收签名元数据与披露摘要、条件引荐、无价格/资金入口；默认仅回环、`--lan` 仅信任局域网）；目录不中继交付，不持有条目密文与密钥（边界见 `docs/trading-directory-boundary.md`）。
>
> **T4 补编（2026-12-19）**：新增 §12 在线交付协议 `dsai-delivery/1`、§13 交易信封 `dsai-trade-envelope/1`；§1 补两条交付通道与撤销语义；§3 补 `items[].view_kind` / `items[].view_digest` / `license.channel`；§7.2 与 §8 补视图标识校验；§11 重述「离线包落地即不可召回，撤销只约束后续」。
>
> **语义修订（2026-12-11）**：本文原题为「脱敏副本 bundle」。因产品边界改为**个人数据不可交易、只做授权使用**，bundle 的定位已从「可售副本」改为「**授权范围内的受限视图交付容器**」。**字节格式一个字都没变**（§2–§6 的加密与清单仍然逐字节有效），变的是「装什么」与「证明什么」。

**词表（读旧文档时按左列理解成右列）**

| 旧表述 | 现在的含义 |
|---|---|
| 脱敏副本 | 按凭证当场生成的**受限视图**（只含必要字段，PII 不出） |
| 卖方 / 买方 | 授权方 / 被授权方（不是买卖双方） |
| 定价 / 清算 | 已取消：本产品**不设货币**，对价只是条款 |
| 副本一次性买断 | 已取消：**不提供** `copy` 交易 |

**因此本文 §7.2 的一条拒收规则已收紧**（见该节）：视图若等于原文，视为交付原始字节，**一律拒收**——不是「诚实的风险标注」。

规范目标同 `egress-gate-spec.md`：**一个没有本仓库代码的人，按这份文档能写出
可互通的第二个实现**。下面每个字节级约定都给了测试向量。

本文只规定 **数据怎么装、怎么验、怎么解**。撮合与成交记录是业务层（对象与判定规则见 `docs/trade-model.md`），不属于互通范围；**单价、清算不存在**（不设货币）；许可条款的**字段结构**属于互通范围。

**装什么由模型定，怎么装由本文定**：bundle 的 `items/` 必须是 `ViewSpec`（`record_view` / `aggregate` / `model_update`）的产物，且随包带 `view_digest` 与凭证引用。收到一个「看起来是 bundle、实际装的是条目密文」的包，按 §7.2 拒收。

---

## 1. 角色与流程

| 角色 | 记号 | 说明 |
|---|---|---|
| 授权方 | A | 数据主权方，导出按凭证约束裁剪的**受限视图**（不导出原始条目字节） |
| 被授权方 | B | 接收方，独立身份（独立 `register`） |

```
1 提案   A 的 AI 拟条款（用途 / 次数 / 期限 / 互惠或署名义务 / 是否可再分发）
         ——本产品无货币，条款里没有金额字段
2 授权   A 的用户批准，签发 Capability（lease）→  cap.json
3 交付   A: trade export-bundle --to B --purpose P --cap cap.json
         ——导出的是「按凭证裁剪后的受限视图」，不是条目的原始字节
4 接收   B: trade import-bundle <目录>
5 复核   B 的入站端口：来源可解析 / 收件人是我 / 条目带证明 / 许可有用途
6 落库   B: /ingress/<A 的 did 前 8 位>，分类 shared，策略 gated
```

**与同步的区别**（必须分清，混为一谈会得出错误结论）：

| 问题域 | 身份关系 | 目的 |
|---|---|---|
| 同步 `sync push/pull` | 同一身份（同一 keyfile） | 多设备间保持一致 |
| 交易 `export/import-bundle` | **两个不同身份** | 一个 DID 向另一个 DID 交付数据 |

### 1.1 两条交付通道（T4）

| 通道（`channel`） | 协议 | 交付物 | 撤销语义 |
|---|---|---|---|
| `online`（主路径） | §12 `dsai-delivery/1`（`trade serve` + `trade fetch`） | 请求时在卖方本地执行视图，响应端到端加密 | **下一次请求入口即拒**并写 `refused` 回执（不消耗次数） |
| `offline`（降级） | 本文 §2–§8 `dsai-bundle/1` | 一次性受限视图 bundle | **落地即不可召回，撤销只约束后续** |

凭证的 `channel` 写入签名 cav（`lease.issue(..., channel=…)`）；离线 bundle 导出**只接受 `channel=offline` 凭证**，在线端点只接受 `channel=online` 凭证——两种语义不可混用。端点不可达时（不同网络且无隧道）走离线 bundle 降级；可达时（同机回环/隧道或信任局域网，见 `trading-phase-boundary.md` §6.7）优先在线。

---

## 2. 目录结构

```
<bundle>/
  MANIFEST.json          清单（本文 §3）
  MANIFEST.sha256        清单摘要（§4）
  LICENSE.json           许可条款（与 MANIFEST.license 内容相同，便于人工阅读）
  CAPABILITY.json        可选：本次交付对应的授权凭证引用（用于事后对账，不用于续期）
  items/<ref8>.enc       密文条目，每条约 8 字符 ref 前缀命名
  proofs/<ref8>.json     该条目的脱敏证明（§7）
```

实现要求：

- `items/` 与 `proofs/` 的**文件名必须与清单里的 `ref8` 一致**；
  任何 `../`、绝对路径、盘符必须拒绝。
- 整个目录可打包成 zip/tar 传输；本文不规定外层容器格式。
- **明文不得出现在 bundle 里的任何位置**（含临时文件、日志、`LICENSE.json`）。

---

## 3. MANIFEST.json

```json
{
  "format": "dsai-bundle/1",
  "bundle_id": "<见 §3.1>",
  "created": "2026-12-07T10:00:00+00:00",
  "sender_did": "did:dsai:<base58(ed25519 pub)>",
  "recipient_did": "did:dsai:<base58(ed25519 pub)>",
  "epk": "<base64(临时 X25519 公钥，32B)>",
  "kdf": {
    "algo": "X25519-HKDF-SHA256",
    "info": "dsai-bundle/content-key",
    "salt": "<base64(随机 16B)>"
  },
  "cipher": "AES-256-GCM",
  "key_bits": 256,
  "items": [
    {
      "ref8": "abcd1234",
      "name": "合同.txt",
      "mime": "text/plain",
      "path": "/",
      "summary": "……",
      "bytes": 46,
      "sha256_cipher": "<hex，密文文件的 sha256>",
      "proof": "proofs/abcd1234.json",
      "view_kind": "aggregate",
      "view_digest": "sha256:<规范 JSON 序列化的 ViewSpec 摘要>"
    }
  ],
  "license": { "...": "见 §7（含 channel）" },
  "cap_id": "<可选：凭证 id>"
}
```

字段要求：

| 字段 | 必需 | 说明 |
|---|---|---|
| `format` | 是 | 必须精确等于 `dsai-bundle/1` |
| `bundle_id` | 是 | 见 §3.1 |
| `created` | 是 | UTC ISO 8601，秒精度 |
| `sender_did` | 是 | 必须能解析出 Ed25519 公钥 |
| `recipient_did` | 是 | 收件方身份；接收方必须比对 |
| `epk` | 是 | 本次 bundle 的临时 X25519 公钥 |
| `kdf.salt` | 是 | 16 字节随机，**每个 bundle 不同** |
| `items[].sha256_cipher` | 是 | 解密前必须校验 |
| `items[].view_kind` | 是 | `record_view` / `aggregate` / `model_update`；**导出缺即拒，导入缺即拒**（F48：不接受把原始条目密文装进 `items/` 的包） |
| `items[].view_digest` | 是 | `sha256:…`，等于该条目披露规格 `view_digest`（与 Grant cav 的 `view` 对得上） |
| `license.purpose` | 是 | 空则拒收 |
| `license.channel` | 否（T4 起导出必带） | 离线 bundle 导出恒为 `offline` |

**导出端校验（F48）**：`export_bundle` 在写盘前要求每项带 `view_kind`（三类之一）、`view_digest`（`sha256:…`）、非空 `proof` 且 `proof.reversible` 不为 `true`，否则抛 `ValueError`——不写半成品包。`cli._trade_export_bundle` 更进一步：只认 `channel=offline` 且签发方为本机的凭证，逐条目先 `EgressGate.judge(..., consume=False)` → 按规格本地执行视图 → `consume` 核销（落 `delivered` 回执）→ 打包；包内是视图 JSON，不是条目密文。

**不写** `sha256_plain`。原文指纹等于「可离线确认某份文件是否在这个包里」，
是脱敏副本不该付的代价。

### 3.1 bundle_id

```
bundle_id = hex( SHA256( canonical_json({
    "sender": sender_did,
    "created": created,
    "epk": base64(epk),
    "refs": sorted([ref8, ...])
}) ) )
```

`canonical_json` = `json.dumps(obj, sort_keys=True, separators=(",", ":"),
ensure_ascii=False)` 的 UTF-8 字节。**不接受别的规范化方案**——差一个空格
两个实现就算不出同一个 id，密文 AAD 立刻对不上。

---

## 4. MANIFEST.sha256

单行文本，与 `sha256sum` 兼容：

```
<hex(sha256(canonical_json(MANIFEST)))>  MANIFEST.json\n
```

注意：**摘要算的是规范化 JSON，不是磁盘上的字节**。所以重新格式化
（缩进、换行）不影响校验，但改任何一个值都会。这样第二个实现可以
自己控制序列化风格而不破坏互通。

导入方必须：读完 `MANIFEST.json` → 自行规范化 → 重算 → 与 `MANIFEST.sha256`
比对。**不得信任清单里自报的摘要**。

---

## 5. 密钥派生（字节级）

### 5.1 从 Ed25519 换算 X25519

两个身份各自只有一个 Ed25519 DID，没有现成的加密公钥。规范采用标准双有理映射，
**不需要额外交付加密公钥**：

**公钥（32B → 32B）**

```
y = int.from_bytes(pk, "little") & ((1 << 255) - 1)
若 y >= p 或 (1 - y) % p == 0  → 拒绝（非法公钥）
u = (1 + y) * inverse(1 - y, p) mod p
X25519_pub = u.to_bytes(32, "little")
其中 p = 2**255 - 19
```

**私钥（Ed25519 seed 32B → X25519 私钥 32B）**

```
h = SHA512(seed)
a = h[0:32]
a[0]  &= 248
a[31] &= 127
a[31] |= 64
X25519_priv = a
```

`seed` 是身份的 Ed25519 种子。本实现由 `master_key` 经 HKDF-SHA256
（salt=`b"dsai-ed25519-v1"`, info=`b"signing-key"`）确定性派生，
从而「有 DID 就能收 bundle」。

### 5.2 内容密钥

```
shared      = X25519(esk, B_pub)          # 卖方侧：临时私钥 × 买方公钥
shared      = X25519(b_priv, epk)          # 买方侧：长期私钥 × 清单里的 epk
content_key = HKDF-SHA256(ikm=shared, salt=kdf.salt,
                          info=b"dsai-bundle/content-key", length=32)
```

`esk` 每次导出新生成、用后即弃 → 历史 bundle 泄露不影响将来的包。

### 5.3 测试向量（必须逐字节复现）

```
seed (= 0x00..0x1f)         000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f
ed25519 pub                 03a107bff3ce10be1d70dd18e74bc09967e4d6309ba50d5f1ddc8664125531b8
x25519 priv                 3894eea49c580aef816935762be049559d6d1440dede12e6a125f1841fff8e6f
x25519 pub                  4701d08488451f545a409fb58ae3e58581ca40ac3f7f114698cd71deac73ca01

B seed (0x20..0x3f)         ...
B x25519 pub                5730800ab340fcb18ce5111eda9d705f91388b41e4544cbd103ba5942db2233e
ECDH shared                 f6f92efb32945aff683324a1c984c5001f46aaea513f3453138d740b3a604b7d
salt                       0000000000000000ffffffffffffffff
content_key                 0f420c920805a2b4a07bece960ecb275386e5db0b96181b8c88a1a5b9ce74ab2
```

另有两个规范化示例（用于 §3.1 与 §4）：

```
canonical({"format":"dsai-bundle/1","bundle_id":"x",
           "created":"2026-12-07T00:00:00+00:00"})
= cdde2cd89d26ca65c8701dabbd13cc6105b0ca920dc82aa10077bfd0aa53f356
```

---

## 6. 密文文件格式

每个 `items/<ref8>.enc`：

```
偏移  长度   内容
0     5      魔数 b"DSAI1"
5     12     nonce（每次加密随机）
17    ..     AES-256-GCM 密文（含 16 字节 tag）
```

```
ciphertext = AESGCM(content_key).encrypt(nonce, plaintext, aad)
aad        = utf8_bytes(bundle_id + "/" + ref8)
```

**AAD 必须绑定 `bundle_id + ref8`**：这防的是把 A 包的条目挪到 B 包、
或包内两条互换位置后仍能解开。少了这一步，密文就只是「有密钥就能解」，
而清单里那条 `sha256_cipher` 也拦不住「整块替换」（替换者可以连摘要一起改）。

---

## 7. 许可条款与披露证明

### 7.1 LICENSE.json

```json
{
  "purpose": "analysis",
  "uses": 3,
  "expires": "2027-01-01",
  "no_reshare": true,
  "channel": "offline",
  "issued_at": "2026-12-07T10:00:00+00:00",
  "note": "……",
  "cap_id": "<凭证 id>"
}
```

| 字段 | 必需 | 说明 |
|---|---|---|
| `purpose` | 是 | `analysis` / `modeling` / `training`；空则拒收 |
| `uses` | 否 | 次数上限（业务层执行） |
| `expires` | 否 | 许可到期（业务层执行） |
| `no_reshare` | 否 | 接收方不得再分发；接收方应据此打标签 |
| `channel` | 否（T4 起导出必带） | 离线 bundle 恒为 `offline`；在线交付不用本文件 |
| `cap_id` | 否 | 对应 `CAPABILITY.json` 的 id |

### 7.2 proofs/<ref8>.json

**语义**：证明的对象是「**本次交付的受限视图**不可重标识」，不是「一份可售副本已脱敏」。两者差别很大——前者回答「我给出去的这点东西会不会反推出是谁」，后者回答「我卖出去的数据还能不能还原」。

```json
{
  "mode": "view",
  "view_kind": "aggregate",
  "view_digest": "sha256:…",
  "pii_masked": 0,
  "pii_types": [],
  "residual_identifiers": 0,
  "risk_level": "low",
  "reversible": false,
  "note": "按披露规格执行得到的受限视图（非原始条目字段）"
}
```

（历史 `mode: "text"` 的字段级脱敏证明仍按下表判定；T4 起在线交付与离线 bundle 统一由 `delivery.execute_view` 产出 `mode: "view"` 证明，`view_kind`/`view_digest` 与 MANIFEST 同项一致。）

拒收规则（接收方执行）：

| 条件 | 结论 |
|---|---|
| 无 `proof` | 拒收 |
| `reversible=true` 且 `pii_types` 非空 | 拒收——**打码了却仍可还原**，等于没脱敏 |
| `risk_level == "critical"` | 拒收 |
| `reversible=true` 且 `pii_types` 为空 | **拒收**——这意味着视图等于原文，即交付了原始条目字节，违反「授权交付的是结果不是数据」。旧版本文档把这条写作「诚实的风险标注」，在授权语义下不再成立 |

`core/ports.IngressPort.review` 对上述两条 `reversible=true` 分支分别给出「交付物是可逆脱敏」「交付物等于原文」两种拒收原因（T4 收紧）。

旧 `mode=binary` 说明：二进制条目无法做字段级脱敏，不能生成 `ViewSpec` 视图。
`extract_records` 对非 UTF-8 / 空内容直接 `ViewRejected`，不会原样交付。

---

## 8. 入站复核（接收方必做）

按顺序，任一失败即整包拒绝（不落库）：

1. `MANIFEST.sha256` 与重算值一致
2. `format == "dsai-bundle/1"`
3. 每条 `items[].view_kind ∈ {record_view, aggregate, model_update}` 且 `view_digest` 以 `sha256:` 开头（缺即拒，见 §3/§7.2）
4. `recipient_did == 本机 DID`（不是给我的就不收）
5. `sender_did` 能解析出 Ed25519 公钥
6. 每条 `sha256_cipher` 与磁盘文件一致
7. 解密成功（GCM tag 校验通过）
8. 每条 `proof` 存在且过 §7.2 规则（`reversible=true` 一律拒、`critical` 拒）
9. `license.purpose` 非空

落库要求：

| 项 | 强制值 |
|---|---|
| 路径 | `/ingress/<sender did 前 8 位>` |
| 分类 | `shared`（不继承对方的 `public` 声明） |
| 出站策略 | `gated`（对方声明不作数） |
| 标签 | `ingress`、`from:<did8>`、`<purpose>`、`no-reshare`（若条款要求） |
| 文件名 | 清洗掉 `/ \ : * ? " < > \|` 与控制字符，点串折叠 |

**入站不等于信任**：进来的条目在本地仍是 `gated`，要再出去必须重新签凭证。
若条款带 `no_reshare`，条目还会被打上 `no-reshare` 标签，**签了凭证也出不去**——
标签是数据侧的限制，凭证是权限侧的限制，两者互不覆盖（见
`docs/egress-gate-spec.md` §6.4）。所以 `no_reshare` 不是「礼貌请求」，是硬拦截。

---

## 9. 拒绝与错误

| 情形 | 失败点 | 建议码 |
|---|---|---|
| 缺 `MANIFEST.json` | 读包 | `E_BUNDLE_MISSING` |
| 摘要不符 | §8.1 | `E_BUNDLE_DIGEST` |
| 格式不认识 | §8.2 | `E_BUNDLE_FORMAT` |
| 条目缺 `view_kind` / `view_digest`（或 `view_kind` 未知 / `view_digest` 非 `sha256:`） | §8.3 | `E_BUNDLE_FORMAT`（实现消息：「拒绝把原始条目密文装进 items」） |
| 不是给我的 | §8.4 | `E_BUNDLE_RECIPIENT` |
| 密文摘要不符/解密失败 | §8.6/8.7 | `E_BUNDLE_INTEGRITY` |
| 越界路径 | 读文件时 | `E_BUNDLE_PATH` |
| 解包体积超上限 | 解密中 | `E_BUNDLE_TOO_LARGE` |
| 入站复核不通过 | §8.8/8.9 | `E_INGRESS_REJECTED` |
| 交付端点不可达（断网/未启动/端口关闭/结果解密失败） | §12 | `E_DELIVERY_UNREACHABLE`（退出码 1） |
| 交付被拒（已撤销/已过期/次数用尽/缺规格/能力不足/通道不符/篡改请求规格） | §12 | `E_DELIVERY_REFUSED`（退出码 6，带 `refused` 回执） |
| 信封格式/签名/收件人/字段非法，或重复导入同一对象 | §13 | `E_ENVELOPE_INVALID`（退出码 6） |

本实现把 bundle 的前八类统一成 `E_BUNDLE_INVALID`（退出码 1）并在消息里说明具体原因，
入站复核单独 `E_INGRESS_REJECTED`。在线交付与信封用上方 T4 新增三码（见
`cli_contract._CODE_TO_EXIT`）。码名不参与互通，**判定顺序参与**。

---

## 10. 互通检查清单

第二个实现要通过这 14 条：

1. 用 §5.3 的向量算出同一个 `content_key`
2. 收到本实现生成的 bundle 能解密，明文逐字节一致
3. 本实现能解开它生成的 bundle
4. 改 `MANIFEST.json` 任一字段 → 摘要检查失败
5. 改 `.enc` 一个字节 → 完整性检查失败
6. 用错身份的主密钥 → 解密失败（不是「解出乱码」）
7. `items/<ref8>.enc` 换成 `../x` → 路径检查失败
8. `recipient_did` 换成第三个 DID → 收件人检查失败
9. `no_reshare=true` 的包，入站后条目带 `no-reshare` 标签
10. 带该标签的条目**再导出必然被拒**（`E_RESHARE_FORBIDDEN`），即便本地另签了一张
    允许再分发的凭证；降级成「本包也不许再分发」同样被拒
11. 目标目录已有内容时，默认不覆盖
12. 删掉 `items[].view_kind` 或 `view_digest` 再重算 `MANIFEST.sha256` → 入站拒收（§8.3）；`proof.reversible=true` 的视图条目导出端直接拒
13. 在线交付：持已撤销凭证 / 已过期凭证 / `exp` 到点 / 次数用尽 / 无 view 规格 / `cap=["mutate"]` / `channel=offline` 凭证请求 → 均 `decision:"refused"` 且落 `refused` 回执（`grant_id`、`seq`、`decision/reason`），**不消耗次数**
14. 在线交付：同一凭证并发 N 个请求打 `limit=k` → 恰好 k 个 `delivered`，回执 `seq` 为 `1..k` 无空洞无重复，`limit == delivered + remaining`；响应中只有视图（加密），抓包与落盘均无原始条目字节

---

## 11. 已知边界

- **二进制条目只是加密，不是脱敏**：没有字段级脱敏就不该宣称「已脱敏」。
  T4 起 `extract_records` 对非 UTF-8 / 空内容直接 `ViewRejected`——二进制不能
  生成 `ViewSpec` 视图，也就不能进在线交付或离线 bundle 的 `items/`。
- **许可条款靠双方自觉**：`uses` / `expires` 在发送方签发凭证时约束，
  接收方没有技术手段强制自己不用第二次。真正的强制力在凭证被撤销。
- **离线包落地即不可召回（协议硬声明）**：一旦 B 把包解到磁盘，A 撤销凭证
  **只能约束后续**，无法让 B 手里的那份消失。协议与产品文案都不得承诺
  「撤销即销毁对方持有的数据」。需要真正可撤销，必须走在线路径
  （`channel=online`，每次请求现场校验凭证）；离线 bundle 只收
  `channel=offline` 凭证，两种语义不可混用。见 `trading-delivery-plan.md` §1.4、
  `trading-phase-boundary.md` §6.7。
- **包内只应有受限视图**：T4 起由导出端（`export_bundle` 校验 `view_kind` /
  `view_digest` / 非可逆 `proof`，否则拒写）与入站端（§8.3 先校验再解密）共同强制，
  `proof.reversible=true` 一律拒收（§7.2）——不再只靠实现自律。若视图等于原文
  （`reversible=true` 且 `pii_types` 为空），同样拒收。
- **在线响应端到端加密但不隐藏元数据**：结果以买方 DID 派生的 X25519 公钥
  临时加密（每次新 `esk/epk` + 16B 随机 salt + `HKDF-SHA256(info="dsai-delivery/result")`
  → AES-256-GCM，AAD=`"{grant_id}/{receipt_id}"`），链路中间人看不到结果与凭证
  以外的字段；但请求/响应的时序、大小、`grant_id`（请求里带明文凭证）可见。
  端点只提供 `GET /health` 与 `POST /delivery`，日志静默。
- **不防流量分析**：bundle 的 `bytes` 字段暴露了副本的近似体积；在线响应同理。
- **撤销不同步（Q4：不推送通知）**：撤销方只改本机撤销表与台账；受权方下一次
  请求在入口即被拒（`refused` 回执写明「已撤销」，`seq` 仍按已交付数计算、不消耗次数）。
  不承诺主动通知；已落地的离线副本不可召回，撤销只约束后续。多设备/同身份另一实例
  通过共享 `.meta/{revocations,usage,leases}.json` 的 mtime 重读生效（T4）。
- **`epk` 每次新生成但无时间戳**：无法从包本身判断「这是不是重放的旧包」。
  防重放靠 `created` + 接收方的业务判断；在线交付靠凭证自身的 `uses`/`exp`/撤销。

---

## 12. 在线交付协议 `dsai-delivery/1`（T4）

### 12.1 端点

- 卖方手动开启临时端点：`dsai trade serve [--host H] [--port N] [--ttl 秒] [--lan] [--once]`。
- **默认只绑 `127.0.0.1`**；跨机需显式 `--lan` 才绑 `0.0.0.0`（仅限信任的局域网）。`--ttl` 默认 600 秒；`--once` 处理至少 1 个请求后自动关闭；Ctrl-C 关闭。
- 只有两个路由：
  - `GET /health` → `200 {"ok":true,"service":"dsai-delivery/1","did":"did:dsai:…"}`
  - `POST /delivery` → 交付（请求体上限 4 MiB，`Content-Type: application/json`，`User-Agent: dsai-os`）
- 不做 NAT 穿透、不做中继；日志静默（不打印请求内容与地址）。

### 12.2 请求

```json
{
  "protocol": "dsai-delivery/1",
  "grant": { "...": "Capability.to_dict()：iss/aud/res/cap/cav/exp/sig" },
  "request": {
    "grant_id": "…",
    "view_spec": { "...": "ViewSpec（须与凭证 cav view 的 view_digest 一致；缺省取凭证自带 view）" },
    "at": "2026-12-19T10:00:00+00:00",
    "nonce": "<32 位随机 hex>"
  }
}
```

`grant` 是完整凭证（含签名），服务端用自己的撤销表/台账校验，不依赖客户端自报状态。

### 12.3 响应（HTTP 200）

成功：

```json
{
  "protocol": "dsai-delivery/1",
  "decision": "delivered",
  "receipt": {
    "receipt_id": "rcpt_<16 hex>",
    "grant_id": "…",
    "seq": 1,
    "at": "…",
    "channel": "online",
    "view_digest": "sha256:…",
    "result_digest": "sha256:…",
    "rows": 2,
    "bytes": 120,
    "decision": "delivered",
    "reason": null,
    "remaining": 4
  },
  "result": {
    "cipher": "AES-256-GCM",
    "epk": "<b64 临时 X25519 公钥>",
    "salt": "<b64 16B 随机>",
    "nonce": "<b64 12B>",
    "ciphertext": "<b64 密文+tag>"
  }
}
```

拒绝（仍写回执；**不消耗次数**）：

```json
{
  "protocol": "dsai-delivery/1",
  "decision": "refused",
  "reason": "已撤销",
  "receipt": {
    "receipt_id": "rcpt_…", "grant_id": "…", "seq": 1,
    "at": "…", "channel": "online", "view_digest": "sha256:…",
    "result_digest": null, "rows": 0, "bytes": 0,
    "decision": "refused", "reason": "已撤销"
  }
}
```

- `receipt` 字段：`receipt_id`、`grant_id`、`seq`（已交付序号，1 起严格递增）、`at`、`channel`、`view_digest`（披露规格摘要）、`result_digest`（**结果字节**的 sha256，拒绝时 `null`）、`rows`、`bytes`、`decision`、`reason`，成功时另有 `remaining`。
- `view_digest` = `"sha256:" + sha256(canonical_json_sorted(view_spec))`；`result_digest` = `"sha256:" + sha256(明文视图 JSON 字节)`。二者都不是内容，可安全写审计。
- 格式错：HTTP 400/413/500，`{"error":"…"}`（不回传堆栈）。

### 12.4 服务端处理顺序（单把锁内串行）

1. `protocol == "dsai-delivery/1"`，`grant` 可解析为 `Capability`，`request` 为对象；
2. `grant.iss == 本机 DID`（否则拒：「凭证签发方非本机」）；
3. `LeaseManager.verify(grant)`：验签 → 撤销表（mtime 重读）→ `exp` → 次数上限 → `compute` 能力（`cap=["mutate"]` 等一律拒）；
4. `request.grant_id` 若给出须等于 `grant.id()`；
5. `channel == "online"`（`channel=offline` 拒：「应走离线受限视图 bundle」）；
6. 凭证必须带 `view`（M3 无规格不交付）；请求带 `view_spec` 时其 `view_digest` 必须等于凭证的（不可放宽/篡改）；
7. `purpose ∈ {analysis, modeling, training}`（取自凭证 cav）；
8. 条目存在、不在 tombstone、`egress_policy != "never"`；
9. `disclosure.judge_view` 事后执行视图（`record_view` 只出白名单字段 + `mask/redact/hash/generalize`；`aggregate` 按 `min_group ≥ 20` 抑制小分组、`dp.epsilon` 时注入 Laplace 噪；`model_update` 只出特征均值/可选 DP）；
10. **次数递减在返回前**：`LeaseManager.consume` 核销、`seq = 已交付数 + 1`、写 `delivered` 回执；
11. 写 `LEASE` 审计 `event:"deliver"`（只记回执/摘要，不记视图内容）；
12. 用买方 DID 派生的 X25519 公钥加密结果并返回。

任何一步拒绝走统一的 `refused` 分支：`LeaseManager.record_refusal` 写 `refused` 回执 + `LEASE` 审计 `event:"refused"`。

### 12.5 结果加密

- 明文 = 视图结果 JSON（`json.dumps(...sort_keys=True, separators=(",",":"))` 的 UTF-8 字节）。
- 每次响应新生成临时 X25519 密钥对 `esk/epk` 与 16 字节随机 `salt`；
  `shared = X25519(esk, recipient_pub)`；`key = HKDF-SHA256(salt, info=b"dsai-delivery/result", len=32)`；
  `AES-256-GCM(key, nonce=12B随机, AAD=f"{grant_id}/{receipt_id}".encode())`。
- 接收方：`master_key → derive_ed25519_seed → ed25519_seed_to_x25519_private` 得到 X25519 私钥，
  与 `epk` 交换得 `shared`，同法派生密钥并解密（AAD 必须一致，否则 tag 校验失败 → 不可达错误）。

### 12.6 客户端

`dsai trade fetch <端点URL> --cap <凭证文件> [--view JSON] [--out 结果文件] [--timeout 秒]`

- URL 缺 `/delivery` 时自动补齐；返回 `decision:"delivered"` 时解密结果，`--out` 写明文视图 JSON。
- 连接失败/超时/结果解密失败 → `E_DELIVERY_UNREACHABLE`（退出码 1）；`decision:"refused"` → `E_DELIVERY_REFUSED`（退出码 6），消息含拒绝原因并带 `refused` 回执详情。

### 12.7 并发与次数守恒（M5）

同一凭证的并发请求在服务端锁内串行：`limit=k` 时恰好 `k` 个 `delivered`，回执 `seq` 为 `1..k` 无空洞无重复，`limit == delivered + remaining`；其余为 `refused`（原因「次数用尽」）且各写一条 `refused` 回执，不额外扣次。

---

## 13. 交易信封 `dsai-trade-envelope/1`（T4）

三个对象跨端交换的签名载体（先文件交换；HTTP 为可选通道，当前实现走文件）：

```json
{
  "format": "dsai-trade-envelope/1",
  "envelope_id": "env_<16 hex>",
  "kind": "listing",
  "sender_did": "did:dsai:<base58(ed25519 pub)>",
  "recipient_did": "did:dsai:…（可空）",
  "created": "2026-12-19T10:00:00+00:00",
  "payload": { "...": "listing / demand / match 对象 JSON" },
  "sig": "<hex(Ed25519 sign(canonical(信封除 sig 外)))>"
}
```

- `kind ∈ {listing, demand, match}`；`canonical` = `json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",",":"), default=str).encode()`。
- 校验（任一步失败抛 `EnvelopeInvalid` → CLI `E_ENVELOPE_INVALID`）：`format`、`kind`、`sender_did` 可解析出 Ed25519 公钥、`sig` 验签通过、`created` 为合法 ISO 时间、`payload` 必须是对象。
- **信封不含条目正文**（payload 是挂牌/需求的元数据与条件，或匹配结果摘要）。

导入（`MarketPlatform.import_envelope(envelope, local_did=…)`）：

1. 验签（§13 校验）；
2. `recipient_did` 非空且 `!= local_did` → 拒；
3. **只信签名来源**：`listing.seller_did` 必须为空或等于 `sender_did`（落库强制写为 sender）；`demand.buyer_did` 同理；`match` 的 sender 必须是 `seller_did` 或 `buyer_did`；否则拒（防冒名）；
4. 状态只能 `open`（或空）；拒 `copy` / `critical` / 未知 `disclosure.kinds` / 非法条款 / 非法字段；
5. 重复（同 ID，或同 `seller_did + data_ref + lease` 已有生效挂牌）→ `{"imported": false, "duplicate": true, ...}`，幂等不报错；否则落本机 `market.json`（`imported: true`）。
6. 导入的 `match` 进本地导入匹配表（`market.json` 的 `matches`，`list_imported_matches()` 可查），不自动推进本机挂牌/需求状态。

CLI：

```
dsai trade envelope export listing <挂牌ID> --to <DID> [--out 文件]
dsai trade envelope export demand  <需求ID>  --to <DID> [--out 文件]
dsai trade envelope export match   <挂牌ID> <需求ID> --to <DID> [--out 文件]
dsai trade envelope import <文件>
dsai trade envelope peek <文件>        # 只验签，不落盘
```

只可导出本机挂牌 / 本机登记需求 / 当事一方的匹配；条件不相容不能导出 `match` 信封（`E_TRADE_BLOCKED`）。

---

## 14. 授权撮合目录 `dsai-directory/1`（T5）

目录只做「元数据登记 + 条件引荐 + 成交事件」的**公告板**，不是交易所：不定价、不托管资金、不存正文、不签发凭证、不中继交付。边界与威胁模型见 `docs/trading-directory-boundary.md`。

### 14.1 传输与形态

- HTTP/1.1（JSON，UTF-8）；服务端 `Server: dsai-directory/1`；所有响应带 `Cache-Control: no-store`；不写请求日志；请求体上限 2 MiB（超限 413）。
- 默认绑 `127.0.0.1`（`--lan` 才 `0.0.0.0`，仅信任局域网）；`--ttl` 秒到点关闭，`--once` 在第一次成功业务请求后关闭（`/health` 不计）；无账号、无注册、无登录、无 TLS（本版）。
- 请求体为 JSON 对象；`POST` 体形如 `{"envelope": <dsai-trade-envelope/1 信封>}`（见 §13）。信封 `kind` 必须匹配路由：`/listings` → `listing`，`/demands` → `demand`，`/deals` → `match`。
- 目录只信信封的 `sender_did`（Ed25519 验签）：挂牌 `seller_did` / 需求 `buyer_did` 为空或与之相等，成交 `sender_did` 必须是 `seller_did` 或 `buyer_did`；不一致即拒。信封篡改、签名不符、格式非法均拒。

### 14.2 路由全集（其余一律 404）

| 方法与路径 | 请求 | 响应（成功） |
|---|---|---|
| `GET /health` | — | `{ok: true, service: "dsai-directory/1", listings: <open 数>, demands: <open 数>, deals: <事件数>, pricing: false, custody: false}` |
| `POST /listings` | `{"envelope": <listing 信封>}`；载荷字段见 §14.3 | `{kind: "listing", id, registered: bool, duplicate: bool, seller_did, ref8, disclosure_digest, proof_digest, status}`（撤回时为 `{withdrawn: true, status: "withdrawn"}`） |
| `GET /listings` | 可选查询 `purpose` / `schema` / `domain` / `classification` / `include_withdrawn=1` | `{listings: [<挂牌公开投影>], count}`。`purpose` 命中 `purpose` 或 `constraints.purposes`；默认只列 `open` |
| `POST /demands` | `{"envelope": <demand 信封>}`；字段见 §14.3 | `{kind: "demand", id, registered: bool, duplicate: bool, buyer_did, wanted_view_digest, status}`（撤回同上） |
| `GET /demands` | 可选查询 `purpose` / `schema` / `domain` / `include_withdrawn=1` | `{demands: [<需求公开投影>], count}` |
| `GET /refer` | **必须且只能**给 `order_id=<需求ID>` 或 `listing_id=<挂牌ID>` 之一 | `{kind: "referral", for: "demand"|"listing", demand_id|listing_id, matches: [...], count}`；每项为对应公开投影 + `satisfied: ["R1", …]` |
| `POST /deals` | `{"envelope": <match 信封>}`，载荷须带 `credential_id` | `{kind: "deal", id, registered: bool, duplicate: bool, credential_id, sender_did}` |
| `GET /deals` | — | `{deals: [<成交事件>], count}` |

**没有** 价格、余额、充值、提现、托管、结算、支付类路由（`/price` `/balance` `/deposit` `/payment` `/settle` `/clear` `/payout` `/credits` 等全部 404）。

**错误响应**：业务拒绝为 `{"error": "<原因>", "code": "E_DIRECTORY_REJECTED"}`，HTTP 400（校验/拒收）或 404（对象不在目录 / 未知路由的 `{"error": "not found"}`）；请求体问题 400/413；内部异常 500（不回堆栈）。客户端约定：

- HTTP 非 2xx 且响应体是 JSON 且带 `error` → `DirectoryRejected`（`status`、`code`；CLI 中 404 → `E_NOT_FOUND`，其余 → `E_DIRECTORY_REJECTED` 退出码 6）；
- HTTP 非 2xx 且不是目录 JSON（如代理 502 页面）或连接失败/超时/非 JSON → `DirectoryUnreachable`（CLI `E_DIRECTORY_UNREACHABLE` 退出码 1）；
- 回环/私网/链路本地目标直连（绕过 `HTTP_PROXY`），其余沿用环境代理。

### 14.3 载荷字段约束（只收元数据）

- 顶层白名单：
  - `listing`：`listing_id, seller_did, data_ref, schema, classification, tags, size, trade_type, purpose, terms, description, disclosure, constraints, domain, status, created_at, proof`；
  - `demand`：`order_id, buyer_did, listing_id, schema, trade_type, purpose, ttl_hours, uses, wanted_view, necessity, accepts, domain, status, created_at`；
  - `match`：`deal_id, listing_id, order_id, seller_did, buyer_did, data_ref, trade_type, purpose, terms, satisfied, credential_id, view_digest, recorded_at`。
- **禁词拒收**（逐键，顶层与嵌套均扫）：`price/amount/currency/balance/deposit/credit/payment/fee/escrow/settle/cash/money/cost/…` 及中文 价格/金额/余额/货币/充值/提现/托管/支付/结算 → 拒；`content/body/text/plaintext/raw/data/records/rows/file/blob/master_key/key/secret/seed/shard/shards/key_shares/mapping/reversible_map/reidentify_map/…` 及中文 正文/原文/内容/密钥/分片/映射 → 拒。
- 未知字段：顶层不在白名单 → 拒；`constraints` / `disclosure` / `accepts` 含未声明键 → 拒。
- 值域：`trade_type` 默认 `lease`，`copy` 拒（`RETIRED_TRADE_TYPES`）；`purpose ∈ PURPOSES`；`classification ∈ CLASSIFICATIONS` 且 `critical` 拒；`terms` 走 `lease.validate_terms`；`wanted_view` 走 `lease.validate_view_spec_shape`；`disclosure.kinds ⊆ VIEW_KINDS`、`min_group ≥ MIN_GROUP_FLOOR(20)`；`size` 为非负 int；`ttl_hours` / `uses` 为正整数或 null；`status` 只有 `open`（默认）与 `withdrawn`。
- **只按白名单落盘**：挂牌存 `listing_id, seller_did, schema, classification, tags, size, trade_type, purpose, terms, domain, constraints, disclosure, ref8(=data_ref[:8]), disclosure_digest(=view_digest(disclosure)), proof_digest(有 proof 时), status, registered_at`（撤回加 `withdrawn_at`）；**不存** `description`、`proof` 正文、完整 `data_ref`。需求存 `order_id, buyer_did, listing_id, schema, trade_type, purpose, ttl_hours, uses, wanted_view, wanted_view_digest, accepts, domain, status, registered_at`；**不存** `necessity`。成交事件存 `deal_id, listing_id, order_id, seller_did, buyer_did, credential_id, terms, purpose, view_digest, recorded_at`；无金额。
- 幂等与撤回：同 ID 重复（同来源）→ `registered: false, duplicate: true`；同 ID 已被另一来源占用 → 拒；撤回 = 本人重发同 ID 且 `status: "withdrawn"` 的信封（未登记撤回落 404）；撤回后 `browse`（默认）/ `refer` 不见，`include_withdrawn=1` 可列。
- 公开投影：挂牌含 `listing_id, seller_did, schema, classification, tags, size, trade_type, purpose, terms, domain, constraints, disclosure, ref8, disclosure_digest, proof_digest, status, registered_at`；需求含 `order_id, buyer_did, listing_id, schema, trade_type, purpose, ttl_hours, uses, wanted_view, wanted_view_digest, accepts, domain, status, registered_at`。

### 14.4 条件引荐规则（与本地撮合同一判定）

- 候选范围复用 `market.candidate_listings(order, listings)`：需求定向 `listing_id` 时只看该挂牌；否则按 `schema` 过滤；需求无 `schema` 且无 `domain` 时返回空（不猜测）；双方 `domain` 均非空且不等时跳过。挂牌侧反向引荐同理逐条需求判定。
- 相容判定复用 `market.compatible(listing, order)`（R1–R7 全部规则）：只返回 `ok` 的项，并附**全部已满足规则** `satisfied`（不返回 `unsatisfied` 列表——命中项已无未满足项）。
- **返回全部相容项**（按登记顺序），不排序、不评分、无价格；引荐只读（不改状态、不写成交、不扣次数）。
- 目录不推进 `matched` / `granted`：状态推进与凭证签发仍在本机 `MarketPlatform` / 交易终端完成。

### 14.5 成交事件

- 仅当事一方可登记：`sender_did ∈ {seller_did, buyer_did}`，且为 `match` 信封签名来源；
- 必填 `listing_id / order_id / seller_did / buyer_did / credential_id`；`trade_type` 须为 `lease`（`copy` 拒）；`purpose` 合法；`terms` 合法；`view_digest` 可选；
- `deal_id` 可自带，否则 `deal_<sha256("listing_id|order_id|credential_id")[:16]>`；重复幂等；
- 目录只存 `credential_id`（引用），**不存凭证本体**，不验签/不查撤销/不签发/不延期——凭证有效性只由 `LeaseManager` / `DeliveryService`（§12）判定。

### 14.6 客户端与 CLI

- `DirectoryClient(base_url, timeout=15)`：`health / publish_listing / publish_demand / browse_listings / browse_demands / refer / record_deal / deals`。
- CLI：`trade directory serve [--host] [--port] [--lan] [--ttl 秒] [--once] [--store 文件]`、`status --url`、`publish listing|demand <ID> --url`、`browse --url [--purpose] [--schema] [--domain] [--classification] [--demands]`、`refer --url (--demand <ID> | --listing <ID>)`、`deal <挂牌ID> <需求ID> --credential <凭证ID> --url`、`deals --url`。`publish` 只发本机条目且状态须为 `open` / `withdrawn`；`deal` 要求本机存在该挂牌与需求、条件相容且本机为当事一方。

### 14.7 互通检查清单

1. 不实现任何价格/余额/托管/结算路由与字段；遇到带禁词的载荷必须拒绝，不能忽略后继续。
2. 登记前必须验签信封并核对 `kind`、来源 DID 与载荷中的 `seller_did` / `buyer_did` 一致。
3. 整库导出不得包含条目正文、完整 `data_ref`、主密钥/分片、可逆映射、`description` / `necessity` 正文或凭证本体。
4. 引荐结果必须包含全部相容项且不排序；不能只返回第一条，也不能引入价格/信誉打分。
5. 撤回只能由原登记来源以同 ID 的 `withdrawn` 信封发起；未登记 ID 的撤回应报错（404），不是静默成功。
6. 成交事件不是结算：不能据此宣称资金已付或凭证一定有效。

---

## 15. 跨设备联邦 `dsai-federation/1`（T6）

联邦从「进程内数组列表」变为「跨进程/跨设备的一步权重交换」：数据方起临时端点，受权方持 Grant 请求一次本地更新；端点只返回 `{weights, bias, n}`。边界与威胁模型见 `docs/trading-federation-boundary.md`。

### 15.1 传输与形态

- HTTP/1.1（JSON，UTF-8）；服务端 `Server: DSAI-Federation/1`；所有响应带 `Cache-Control: no-store`、`Connection: close`；不写请求日志；请求体上限 2 MiB（超限 413）。
- 路由只有两条：`GET /health`、`POST /federation`；其余一律 404（`{"error": "not found"}`）。
- 默认绑 `127.0.0.1`（`--lan` 才 `0.0.0.0`，仅信任局域网）；`--ttl` 秒到点关闭（默认 600，须 >0）；`--once` 在第一次成功处理业务请求后关闭（`/health` 不计入 `served`）；无账号、无注册、无登录、无 TLS（本版）。
- 服务端身份只来自本机 `SovereignIdentity`；握手凭证须为该身份签发。

### 15.2 请求与响应

请求（`POST /federation`）：

```json
{
  "protocol": "dsai-federation/1",
  "grant": {"iss": "did:dsai:…", "aud": "did:dsai:…", "cap": ["compute"], "cav": [...], "exp": "…", "limit": 3, "sig": "…"},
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

`grant` 为 `Capability` 的 JSON 表示（`Capability.to_dict()`）；`request` 可省略（默认 `{}`）。`request` 中有效参数：`grant_id`（给出时须与凭证 ID 一致）、`steps`（默认 1，非负整数）、`lr`（默认 0.1，正有限数）、`round`（可选，整数或字符串）；`at`/`nonce` 为客户端信息字段，服务端不据此放行或拒绝。

成功响应（200）：

```json
{
  "protocol": "dsai-federation/1",
  "decision": "updated",
  "receipt": {
    "receipt_id": "rcpt_…", "grant_id": "…", "seq": 1,
    "at": "…", "channel": "online", "view_digest": "sha256:…",
    "result_digest": "sha256:…", "rows": 50, "bytes": 512,
    "decision": "delivered", "reason": null, "remaining": 2
  },
  "update": {"weights": [0.123, "…"], "bias": 0.456, "n": 50}
}
```

拒绝响应（仍为 HTTP 200，`decision:"refused"`）：

```json
{"protocol": "dsai-federation/1", "decision": "refused", "receipt": {"decision": "refused", "reason": "…", "…": "…"}, "reason": "…"}
```

- `update` 的键**恰为** `weights` / `bias` / `n` 三个（不夹带任何其他字段）；`weights` 为非空有限数值列表，`bias` 为有限数值，`n` 为正整数（本机样本数）。
- `result_digest` = `sha256(JSON.stringify(update))`（`json.dumps(update, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` 的 UTF-8 字节的 sha256，前缀 `sha256:`）。
- 核销在返回前完成：`receipt.seq` 单调递增，`remaining = limit − delivered`（M5）。

### 15.3 校验顺序与字段约束

| 顺序 | 校验 | 失败行为 |
|---|---|---|
| 1 | payload 为 JSON 对象；`protocol` 缺省或等于 `dsai-federation/1`；`grant` 为对象且 `Capability.from_dict` 成功；`request` 为对象 | `FederationRequestError` → HTTP 400 `{"error": "…"}`；**不写回执、不消耗次数** |
| 2 | `steps` 为非负 int（非 bool）、`lr` 为正有限数（非 bool）、`round` 为 int/str（非 bool） | 同上：400，不写回执、不消耗次数 |
| 3 | 凭证签发方 `iss == 本机 DID` | 拒绝（写 `refused` 回执），原因「凭证签发方非本机（…）」 |
| 4 | 凭证 `channel == "online"` | 拒绝，原因「凭证通道为 offline（联邦握手须 channel=online）」 |
| 5 | 请求 `grant_id` 与凭证 ID 一致（未给则跳过） | 拒绝，原因「请求 grant_id 与凭证不一致」 |
| 6 | `TradeBroker.authorize_federation(cred, allowed=("modeling","training"))`：用途须为 `modeling`/`training`，且 `LeaseManager.verify(require_cap="compute")` 通过（验签、未撤销、未过期、有余量、带 `compute`） | 拒绝（已写 `refused` 回执），原因含「modeling/training」或「授权凭证无效…」 |
| 7 | 本地 `FedClient.local_update(lr, steps)` | 失败时拒绝（写 `refused` 回执），不消耗次数 |
| 8 | 返回前 `LeaseManager.consume` 核销（`channel=online`、`view_digest`、`result_digest`、`rows=n`、`bytes`）→ 写 `LEASE` 审计 `event:"federated_update"` | — |

- **封闭更新字段**：服务端聚合入口 `FedServer.fedavg` / `FedServer.aggregate` / `FedServer.run_round` 与客户端 `FederationClient.validate_update` 只接受 `{weights, bias, n}`；夹带 `X`/`y`/`data`/`features`/`labels`/`raw` 等任何未声明字段一律拒绝（不是忽略）。服务端消息「第 {i} 个更新含未声明字段: …只接受 weights/bias/n，不得携带原始数据」。
- 请求体非法 JSON → 400 `"请求不是合法 JSON"`；超 2 MiB → 413；内部异常 → 500（`"联邦处理失败: …"`，不回堆栈）。
- `GET /health` → 200 `{ok: true, service: "dsai-federation/1", did: "<本机DID>"}`，不写回执、不计入 `served`。

### 15.4 披露阈值（F21）与 DP 可复现

- 聚合口径（`FedServer.fedavg` / `FedServer.aggregate` / `FedServer.run_round` / `FederationClient.aggregate`）：`min_group` 须为 ≥ `MIN_GROUP_FLOOR = 20` 的整数（非 bool），否则 `ValueError`；全部更新 `n` 之和 `total_n < min_group` → 抛 `DisclosureThresholdError`（消息含 `total_n` 与 `min_group`），**不输出聚合结果**。阈值可调高不可调低。
- `FedServer.aggregate(..., dp_epsilon=…)`：`dp_epsilon` 须为正数且非 bool（否则 `ValueError`「dp_epsilon 须 > 0」）；`FederationClient.aggregate(..., seed=…)`：`seed` 须为整数（非 bool），内部 `np.random.default_rng(seed)`——**同一配置两次运行结果一致**。
- 服务端本地更新（`local_update`）不含随机性：同数据同参数两次调用结果一致。

### 15.5 客户端约定与错误码

`FederationClient`：

- `fetch(url, grant, *, steps=1, lr=0.1, round_id=None, timeout=15)`：URL 须为 `http(s)`（非法 → `FederationUnreachable`），路径不是 `/federation` 时自动补齐；回环/私网/链路本地目标直连（绕过环境代理），其余沿用环境代理。
- HTTP 非 2xx：响应体是带 `decision` 的 JSON → 按 `_finish` 处理；否则（含代理错误页/超时/连接失败/非 JSON/非联邦响应/非法更新形状）→ `FederationUnreachable`。
- 结果：`decision == "updated"` 时经 `validate_update` 后返回 `{decision: "updated", receipt, update}`；否则返回 `{decision: "refused", receipt, reason}`。响应只含这些键，不含原始数据或其他字段。
- 契约码（`cli_contract._CODE_TO_EXIT`）：`E_FEDERATION_REFUSED` → 6（拒绝，`details={decision:"refused", reason, receipt}`）；`E_FEDERATION_UNREACHABLE` → 1（端点不可达/超时/非联邦响应）；`E_DISCLOSURE_THRESHOLD` → 6（聚合样本数低于阈值，`details={min_group, samples}`）；参数/输入问题（缺 `--data`/`--cap`、非法更新文件、`--min-group < 20`）→ 2；文件不存在 → `E_NOT_FOUND`(3)。
- CLI：`trade fed serve --data <JSON> [--host] [--port] [--lan] [--ttl 秒] [--once]`、`trade fed fetch <URL> --cap <凭证文件> [--steps] [--lr] [--round] [--out 文件] [--timeout 秒]`、`trade fed aggregate <更新文件...> [--min-group 20] [--dp-epsilon] [--seed] [--out 文件]`；`trade fed demo` 保留为本机演示。

### 15.6 互通检查清单

1. 路由只有 `GET /health` 与 `POST /federation`；其余请求必须 404，不得提供任何价格/余额/资金/正文类路由。
2. 响应中的 `update` 只允许 `{weights, bias, n}` 三个键；收到（或发出）夹带任何原始数据字段的更新必须拒绝，不能忽略后继续。
3. 一律先验签凭证，再核签发方、`channel=online`、`grant_id` 一致、用途 `modeling`/`training`、`compute` 能力、撤销/过期/次数；拒绝必须写 `refused` 回执且**不消耗次数**；格式/参数错误不得写回执、不得扣次。
4. 成功响应前必须完成核销（`delivered` 回执，`seq` 单调、`remaining = limit − delivered`）；并发下同一 Grant 不得超发（M5）。
5. 聚合样本总数低于 `min_group`（≥ 20 的整数）时必须拒绝输出；`min_group` 不得低于 20；同一 DP 配置与 seed 必须产生相同结果。
6. `/health` 不得计入 `--once` 的成功请求计数；除 `/federation` 成功响应外不产生 `delivered` 回执。

