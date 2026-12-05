# DSAI-OS 本地权限分级 ACL 模型

> 版本：V1.0　|　状态：设计定稿　|　日期：2026-12-05

---

## 更新明细

| 版本 | 日期 | 变更内容 | 章节定位 |
|---|---|---|---|
| V1.0 | 2026-12-05 | 首版：确立四级权限总序、主体/资源作用域、默认策略、与授权凭证的双层分工及落地方案 | 全文 |

---

## 1. 定位

本地权限分级 ACL（Access Control List）是数据主权体系的**「本地守门人」**：在授权凭证（Capability，密码学授权、可验证、可传播）之上，叠加一层数据所有者本地可改、可即时撤销的权限策略，把「谁对什么数据能做什么」落到可分级、可审计的本地规则。

它回答的问题与授权凭证不同：

| 层 | 回答的问题 | 载体 | 传播性 |
|---|---|---|---|
| 授权凭证 Capability | 谁给谁、对什么、做什么、什么条件 | 签名 JSON | 可公开传播 |
| 本地 ACL | 在本机本地、此刻，这个主体被允许做到哪一级 | 私有策略 JSON | 仅所有者私有 |

两者**正交**，共同构成「凭证授权 + 本地分级」的双层闸门：凭证证明「授权确有其事、不可伪造」，ACL 决定「授权到了本机，被放行到哪一级」。

---

## 2. 权限分级（总序）

采用四级总序，值越大权限越高：

| 分级 | 值 | 含义 |
|---|---|---|
| `deny` | 0 | 显式拒绝（优先级最高，覆盖任何授权） |
| `read` | 1 | 只读 |
| `write` | 2 | 读写（含创建 / 更新 / 删除） |
| `manage` | 3 | 读写 + 转授（grant） |

动作与最低分级对应：

| 动作 | 最低分级 |
|---|---|
| `read` | read |
| `write` | write |
| `grant` | manage |

总序保证「高分级蕴含低分级」：授予 `write` 即隐含 `read`；授予 `manage` 即隐含 `read + write + grant`。

---

## 3. 主体与资源作用域

### 3.1 主体（subject）

- 用 DID 标识（`did:dsai:...`）。
- 支持通配 `*`（任意主体），用于对公开数据批量放行。
- **所有者（owner_did）永久拥有 `manage`**：数据主权者不可被授权，也不可被 `deny` 封禁——这是「主权不可剥夺」的落地。

### 3.2 资源作用域（resource_type）

| 作用域 | 资源标识 | 匹配语义 |
|---|---|---|
| `single` | 某条数据 ref | 精确匹配该 ref |
| `schema` | schema 名（note/file/health…） | 匹配该类型全部数据 |
| `classification` | 分类名（critical/sensitive/personal/public） | 匹配该分类全部数据 |
| `all` | `*` | 匹配全部数据 |

判定时，调用方需提供资源的全部作用域维度（ref / schema / classification），由 ACL 逐类匹配。最窄作用域（single）配合最宽作用域（all）可组合出精细化策略。

---

## 4. 默认策略与冲突解决

**默认拒绝，显式授权**——与整个体系的安全模型一致。

| 场景 | 结果 |
|---|---|
| 主体 = 所有者 | 一律放行（manage） |
| 命中任意 `deny` 条目 | 一律拒绝（显式拒绝优先） |
| 命中其他条目 | 取命中条目中的最高分级，满足动作最低分级则放行 |
| 未命中任何条目，且分类为 `public` | 非 owner 只读 |
| 未命中任何条目，其余分类 | 拒绝 |

**冲突解决规则**：

1. 所有者短路（最高优先，不可封禁）。
2. 显式 `deny` 优先于一切授权（即便存在更宽的 grant，也能精确封禁某条数据）。
3. 多条授权命中时取最高分级（权限并集语义）。
4. 无命中时回落到默认策略。

---

## 5. 与授权凭证的双层校验

一次带凭证的数据访问，经过**两层**校验：

```
凭证校验（密码学层）          本地 ACL（策略层）
验签 → 查撤销 → 查过期        owner 短路 → deny 优先 → 分级比对
→ 查约束 → 回溯委托链         → 默认策略
→ 资源匹配(res_type)          （以凭证持有者 aud 为主体）
```

- `read_with(ref, credential, verifier)`：凭证验签 + `res` 匹配 + ACL 读分级。
- `write_with(ref, packet, credential, verifier)`：凭证验签 + `mutate` 能力 + `res` 匹配 + ACL 写分级。

`res` 匹配已从 Phase 1 的「仅 single」扩展为支持 `schema` / `classification`（按数据元数据判定），`collection` 集合作用域当前无对应原语，默认拒绝，留待后续阶段。

---

## 6. 落地方案

| 模块 | 内容 |
|---|---|
| `core/acl.py` | `LocalACL`：grant / revoke / check，四级总序，四类作用域，通配主体，JSON 持久化 |
| `core/vault.py` | 新增 `get_meta(ref)`：单条数据元数据查询，供作用域匹配 |
| `core/udi.py` | 接入 `acl` 参数；`read_with` 增加 ACL 检查；新增 `write_with`；`_credential_matches` 扩展 schema/classification |
| `cli.py` | 新增 `acl grant/revoke/list/check` 命令与作用域解析 |

ACL 存储于 `data_dir/.meta/acl.json`（与 vault 索引同级），JSON 结构：

```json
{
  "version": 1,
  "owner": "did:dsai:...",
  "entries": [
    {"subject": "did:dsai:...", "resource": "note", "resource_type": "schema", "tier": "read"}
  ]
}
```

---

## 7. 边界与后续

- **本期边界内**：本地单机 ACL（分级、作用域、默认策略、撤销、持久化）；凭证 `res` 匹配扩展 schema/classification；读/写双层校验。
- **留待后续**：`collection` 集合作用域（需先有集合原语）、跨设备 / 网络 ACL 同步（成熟期）、ACL 与隐私计算分层（`privacy` 字段）的联动（交易期）。
- **不变式**：ACL 是「长」在 UDI 之上的本地策略层，不改变统一数据接口 UDI 的形态；未启用 ACL 时，系统退回「仅凭证校验」，保持向后兼容。
