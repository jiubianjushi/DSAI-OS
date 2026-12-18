# DSAI-OS 授权凭证（Capability）规范

> 版本：V1.0　|　状态：设计定稿（待逐项确认）　|　日期：2026-12-05

---

## 更新明细

| 版本 | 日期 | 变更内容 | 章节定位 |
|---|---|---|---|
| V1.0 | 2026-12-05 | 首版：确立 capability 五要素、字段规范、五种凭证类型、核心机制、与现有代码映射及落地方案 | 全文 |

---

## 1. 概述

授权凭证（Capability）是数据主权体系的**核心技术件**，统一承载「交易期的交易凭证」与「协作场景的授权凭证」两个角色。

一张凭证回答五个问题：**谁给谁（iss→aud）、对什么（res）、做什么（cap）、什么条件下（约束）、如何验证（签名）**。

设计参考 UCAN（User-Controlled Authorization Networks）的核心思想，但保持轻量，贴合 DSAI-OS 现有原语。

---

## 2. 凭证字段规范

| 分组 | 字段 | 类型 | 含义 |
|---|---|---|---|
| 身份 | `iss` | string | 签发者 DID（源数据主权者） |
| 身份 | `aud` | string | 持有者 DID（被授权者） |
| 身份 | `prf` | string[] | 上级凭证引用，串起委托链 |
| 资源 | `res` | string | 资源标识（Vault ref / 集合 / schema / 分类） |
| 资源 | `res_type` | string | 资源类型：single / collection / schema / classification |
| 能力 | `cap` | string[] | 允许操作：read / derive / compute / mutate |
| 能力 | `cav` | object[] | 衰减约束（只能缩小权限，不能扩大） |
| 约束 | `nbf` | string | 生效时间（ISO8601） |
| 约束 | `exp` | string | 过期时间（ISO8601） |
| 约束 | `limit` | int | 访问次数上限（lease 用完即撤） |
| 约束 | `privacy` | int | 隐私计算层级 0–5 |
| 约束 | `inherit` | object | 继承约束（禁止二次共享 / 禁止转授等） |
| 血缘 | `derived_from` | string[] | 衍生链指针，指向源数据血缘 |
| 签名 | `alg` | string | 签名算法（Ed25519） |
| 签名 | `sig` | string | 签发者私钥签名 |

**凭证本身可公开传播**（不含明文数据），签名保证不可伪造；校验方只需验签即可信任。

---

## 3. 五种凭证类型

| 类型 | 对应关系 | cap | 特征 |
|---|---|---|---|
| `read-grant` | 交互 | read | 授权读取，不复制 |
| `derive-grant` | 衍生 | read + derive | 可算不可看（隐私计算） |
| `mutate-grant` | 变异 | read + mutate | 协作修改，版本分支 |
| `lease` | 交易·使用权 | **compute**（+ derive，若走隐私计算） | 强时效 + limit，用完即撤。**不给 `read`**：`read` 在语义上允许读条目，而授权只允许「按 ViewSpec 算一个视图」；`lease.issue` 默认 `cap=["compute"]`，`LeaseManager.verify()` 默认 `require_cap="compute"`（T1 已矫正，`trade-model.md` §3.4） |
| ~~`copy-grant`~~ | — | — | ❌ **不提供**（2026-12-11 决策：个人数据不可交易，副本买断路线作废；见 `trading-delivery-plan.md` §1.2） |

---

## 4. 核心机制

### 4.1 衰减（Attenuation）

持有者转授时**只能缩小权限**：B 拿到 A 的 `read+derive+compute`，转授给 C 时最多给 `read+derive`，不能扩大。这是最小权限原则的落地。

### 4.2 委托链（Delegation Chain）

`prf` 指针串联 A → B → C 的凭证链；校验时回溯整条链，确认每一环都合法。

### 4.3 约束继承（Constraint Inheritance）

`inherit` 字段（禁止二次共享、隐私级别等）沿委托链传播，下游**技术上无法移除**——这是「共享不失去主权」的机制保障。

### 4.4 撤销（Revocation）

源主撤销 root 凭证，整条委托链即时失效。撤销粒度可配置：整链 / 单节点 / 派生内容。校验时必查撤销注册表。

### 4.5 审计（Audit）

凭证使用记录与 Vault 的 `access_log` 联动，记录「用哪张凭证、何时、访问了什么」，构成交易与协作的审计证据链。

---

## 5. 安全模型与校验流程

**默认拒绝，显式授权**。校验顺序：

```
验签 → 查撤销 → 查过期/次数 → 查约束 → 回溯委托链 → 放行
```

任何一步失败即拒绝访问。凭证不含明文数据，泄露凭证本身不等于泄露数据（还需持有者身份 + 资源校验）。

---

## 6. 与现有代码的映射

| 现有原语 | 凭证中的角色 | 需要新增 |
|---|---|---|
| `did:dsai:...` | `iss` / `aud` | ⚠️ Ed25519 密钥对（当前仅对称 master_key，无法签名） |
| Vault `ref` | `res` 资源标识 | 无 |
| UDI `read`/`create` | 凭证校验入口 | 增加 credential 校验钩子 |
| `access_log` 表 | 审计联动 | 记录凭证使用 |
| `Classification` | `privacy` 约束 | 无 |

### 关键缺口：签名密钥

现有 `identity.py` 的 DID 为 `did:dsai:{sha256(master_key)[:32]}`，只有对称密钥，**无法签名**。落地凭证必须：

1. 引入 Ed25519 非对称密钥对（公钥 / 私钥）。
2. DID 升级为公钥指纹：`did:dsai:{base58(ed25519_pubkey)}`。
3. 私钥与 master_key 一样加密存储、由主密码派生保护。

---

## 7. 落地方案（分阶段）

| 阶段 | 内容 |
|---|---|
| Phase 1 | 引入 Ed25519 密钥对；定义凭证 JSON 结构与签名 / 验签；UDI 增加 credential 校验钩子 |
| Phase 2 | 委托链、衰减、约束继承；撤销注册表；审计联动 |
| Phase 3 | 与隐私计算分层对接（derive/compute 落到具体隐私计算方案） |

---

## 8. 待确认清单

| # | 待确认项 | 说明 |
|---|---|---|
| 1 | 撤销注册表的存储位置 | 本地 / 网络 / 分布式，是否可公开 |
| 2 | 撤销传播的默认粒度 | 整链 / 单节点 / 派生内容的默认语义 |
| 3 | 凭证格式载体 | 纯 JSON / JWT（UCAN 式）/ CBOR，选型 |
| 4 | Ed25519 密钥的备份与恢复 | 与 master_key 恢复方案统一 |
| 5 | DID 升级的向后兼容 | 现有 `did:dsai:{sha256}` 与新版公钥指纹的迁移 |
