# 交易协议：脱敏副本 bundle

> 版本：`dsai-bundle/1`　|　适用：DSAI-OS v0.9.0 起　|　配套实现：`dsai/trading/bundle.py`

规范目标同 `egress-gate-spec.md`：**一个没有本仓库代码的人，按这份文档能写出
可互通的第二个实现**。下面每个字节级约定都给了测试向量。

本文只规定 **数据怎么装、怎么验、怎么解**。定价、撮合、清算是业务层，
不属于互通范围；许可条款的**字段结构**属于。

---

## 1. 角色与流程

| 角色 | 记号 | 说明 |
|---|---|---|
| 卖方 | A | 数据主权方，导出脱敏副本 |
| 买方 | B | 接收方，独立身份（独立 `register`） |

```
1 提案   A 的 AI 拟条款（用途 / 次数 / 期限 / 是否可再分发）
2 授权   A 的用户批准，签发 Capability  →  cap.json
3 交付   A: trade export-bundle --to B --purpose P --cap cap.json
4 接收   B: trade import-bundle <目录>
5 复核   B 的入站端口：来源可解析 / 收件人是我 / 条目带证明 / 许可有用途
6 落库   B: /ingress/<A 的 did 前 8 位>，分类 shared，策略 gated
```

**与同步的区别**（必须分清，混为一谈会得出错误结论）：

| 问题域 | 身份关系 | 目的 |
|---|---|---|
| 同步 `sync push/pull` | 同一身份（同一 keyfile） | 多设备间保持一致 |
| 交易 `export/import-bundle` | **两个不同身份** | 一个 DID 向另一个 DID 交付数据 |

---

## 2. 目录结构

```
<bundle>/
  MANIFEST.json          清单（本文 §3）
  MANIFEST.sha256        清单摘要（§4）
  LICENSE.json           许可条款（与 MANIFEST.license 内容相同，便于人工阅读）
  CAPABILITY.json        可选：卖方签发的授权凭证副本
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
      "proof": "proofs/abcd1234.json"
    }
  ],
  "license": { "...": "见 §7" },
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
| `license.purpose` | 是 | 空则拒收 |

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

## 7. 许可条款与脱敏证明

### 7.1 LICENSE.json

```json
{
  "purpose": "analysis",
  "uses": 3,
  "expires": "2027-01-01",
  "no_reshare": true,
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
| `cap_id` | 否 | 对应 `CAPABILITY.json` 的 id |

### 7.2 proofs/<ref8>.json

```json
{
  "mode": "text",
  "pii_masked": 1,
  "pii_types": ["MOBILE"],
  "residual_identifiers": 0,
  "risk_level": "low",
  "reversible": false,
  "note": "已对检出的 PII（身份证/手机号/银行卡/邮箱等）做打码……"
}
```

拒收规则（接收方执行）：

| 条件 | 结论 |
|---|---|
| 无 `proof` | 拒收 |
| `reversible=true` 且 `pii_types` 非空 | 拒收——**打码了却仍可还原**，等于没脱敏 |
| `risk_level == "critical"` | 拒收 |
| `reversible=true` 且 `pii_types` 为空 | 允许——没检出 PII，副本就是原文，这是诚实的风险标注 |

二进制条目无法做字段级脱敏，`mode` 记 `binary`，`pii_types` 为空，
风险级别 `medium`。接收方应知道这类交付**只是加密，不是脱敏**。

---

## 8. 入站复核（接收方必做）

按顺序，任一失败即整包拒绝（不落库）：

1. `MANIFEST.sha256` 与重算值一致
2. `format == "dsai-bundle/1"`
3. `recipient_did == 本机 DID`（不是给我的就不收）
4. `sender_did` 能解析出 Ed25519 公钥
5. 每条 `sha256_cipher` 与磁盘文件一致
6. 解密成功（GCM tag 校验通过）
7. 每条 `proof` 存在且过 §7.2 规则
8. `license.purpose` 非空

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
| 不是给我的 | §8.3 | `E_BUNDLE_RECIPIENT` |
| 密文摘要不符/解密失败 | §8.5/8.6 | `E_BUNDLE_INTEGRITY` |
| 越界路径 | 读文件时 | `E_BUNDLE_PATH` |
| 解包体积超上限 | 解密中 | `E_BUNDLE_TOO_LARGE` |
| 入站复核不通过 | §8.7/8.8 | `E_INGRESS_REJECTED` |

本实现把前七类统一成 `E_BUNDLE_INVALID`（退出码 1）并在消息里说明具体原因，
入站复核单独 `E_INGRESS_REJECTED`。码名不参与互通，**判定顺序参与**。

---

## 10. 互通检查清单

第二个实现要通过这 11 条：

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

---

## 11. 已知边界

- **二进制条目只是加密，不是脱敏**：没有字段级脱敏就不该宣称「已脱敏」。
  证明里 `mode=binary` 就是这个意思。
- **许可条款靠双方自觉**：`uses` / `expires` 在发送方签发凭证时约束，
  接收方没有技术手段强制自己不用第二次。真正的强制力在凭证被撤销。
- **不防流量分析**：`bytes` 字段暴露了副本的近似体积。
- **撤销不同步**：卖方在 A 设备撤销，B 设备（同一卖方身份）不会立刻知道。
- **`epk` 每次新生成但无时间戳**：无法从包本身判断「这是不是重放的旧包」。
  防重放靠 `created` + 接收方的业务判断。
