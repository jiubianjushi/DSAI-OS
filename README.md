# 🌿 DSAI-OS 成熟期 (Maturity Phase)

**[English](README.en.md)** | 简体中文

[![CI](https://github.com/jiubianjushi/DSAI-OS/actions/workflows/ci.yml/badge.svg)](https://github.com/jiubianjushi/DSAI-OS/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> **数据主权 AI 操作系统 —— 你的数据，你的 AI，你的主权**

```
┌─────────────────────────────────────────┐
│  版本：v2.0.0-maturity                  │
│  状态：成熟期可交付产品                   │
│  代码量：~30,000 行 Python（含测试）      │
│  依赖：Python 3.10+ + cryptography + qrcode │
│  存储：AES-256-GCM 加密 + SQLite 索引     │
│  网络：本地 + 网络双活（密文托管 + 密钥分片）│
│  交付：跨平台自带运行时（Win/macOS/Linux） │
└─────────────────────────────────────────┘
```

---

## 一句话介绍

**DSAI-OS 成熟期** 是数据主权操作系统的第三阶段。数据稳定高价值，AI 从「规则式」升级为「本地 LLM + embedding」：语义搜索、语义去重、安全评估常态化、深度分析。数据始终加密存储，新增「本地 + 网络双活」——密文托管、增量同步、多设备可迁移，配合 2/3 密钥分片防单点丢失。没有云账号，没有平台锁定，**你就是数据的唯一主人**。

---

## 快速开始

### 方式一：跨平台二进制（推荐，零 Python 依赖）

在 [Releases](https://github.com/jiubianjushi/DSAI-OS/releases) 下载对应平台的单文件二进制（Windows / macOS / Linux），无需安装 Python。

| 平台 | 资产文件名 | 运行 |
|------|-----------|------|
| Windows | `dsai-windows-x64.exe` | 双击，或命令行 `.\dsai-windows-x64.exe`（推荐命令行，见下方提示） |
| macOS (Apple Silicon) | `dsai-macos-arm64` | `chmod +x dsai-macos-arm64 && ./dsai-macos-arm64` |
| Linux (x64) | `dsai-linux-x64` | `chmod +x dsai-linux-x64 && ./dsai-linux-x64` |

> **Windows 输入提示**：若双击运行后停在「设置主密码:」敲键盘无反应，请在命令行（cmd / PowerShell）中 `cd` 到文件所在目录后执行 `.\dsai-windows-x64.exe`。单文件打包的程序双击时个别环境的标准输入句柄会失效，命令行启动最稳（v0.5.1 起已对双击做了控制台重连兜底，仍无反应时请用命令行）。
>
> 若浏览器下载时提示 SSL 错误（如 `ERR_SSL_VERSION_OR_CIPHER_MISMATCH`），多半是第三方下载加速器改写了链接——请绕过加速器，直接用上面的 Releases 官方页面下载。

> 二进制由 GitHub Actions 在 tag `v*` 或手动触发时自动构建（见 `.github/workflows/build.yml`）。

**模型离线包（可选）**：两个免下载权重的离线包发布在 [v0.6.0 Release](https://github.com/jiubianjushi/DSAI-OS/releases/tag/v0.6.0)（模型权重未变，后续版本不重发——为同字节资产每次再传 1 GB 只让用户多下一次）。适合内网/离网机器。

| 资产文件名 | 内容 | 大小 |
|------|------|------|
| `dsai-models-zh-lite.zip` | `bge-small-zh`（中文语义向量，语义搜索基线） | 96 MB |
| `dsai-models-qwen05.zip` | `qwen2.5-0.5b`（L1/L2 轻量神经档） | 1.0 GB |

下载后用 `SHA256SUMS` 校验（只下了一部分可加 `--ignore-missing`）：

```bash
sha256sum -c --ignore-missing SHA256SUMS
dsai model import dsai-models-zh-lite.zip   # 全程不出站
```

### 方式二：Python 包（发布后）

```bash
# Python 3.10+；实际可用状态见 docs/distribution.md
python -m pip install dsai-os
dsai --version
dsai doctor
```

wheel / sdist 已在本仓库完成构建、元数据检查和干净虚拟环境安装实测；
**是否已在 PyPI 上架**以 `docs/distribution.md` 的当前状态为准。
winget 与 Homebrew 清单位于 `packaging/`，仓库清单不等于官方商店已收录。

### 方式三：源码运行

```bash
# 克隆仓库
git clone https://github.com/jiubianjushi/DSAI-OS.git
cd DSAI-OS

# 安装依赖（cryptography + qrcode + numpy）
pip install -r requirements-lock.txt

# 启动
python dsai.py

# 可选：启动后在交互式命令行输入 `model update`
# 按当前数据量阶梯自动补齐所需模型（bge 语义向量 + 对应 LLM 档，镜像回退）
# 下载后深度分析/摘要按数据量阶梯自动升级为神经质量（`llm status` 查看能力阶梯）
```

### 首次使用

```bash
$ python dsai.py
==================================================
  DSAI-OS 成熟期 v2.0.0
  数据主权 · AI原生 · 渐进生长
==================================================

🌱 欢迎！创建你的数据主权账号
设置主密码: ********
确认密码: ********
密码提示（可选）: 我的生日

✅ 账号创建成功！
   DID: did:dsai:a3f2b8...
   数据目录: ~/.dsai

dsai> help
```

### 非交互使用（脚本 / 自动化）

同一个可执行文件既能进 REPL，也能一次跑一条命令后退出——两条路径走**同一份命令解析器**，行为不会漂移。

```bash
# 一次性执行
dsai stats
dsai ls                          # 根目录视图（子目录 + 直属条目）
dsai ls /notes                   # 目录视图
dsai ls note                     # 按类型过滤（v0.5 起的旧用法，保留）
dsai get a3f2b8c9d0e1f2a3        # 支持 ls 显示的短前缀
dsai get a3f2b8c9d0e1f2a3 --out ~/restore/   # 落盘并恢复原文件名与扩展名

# 批量导入：先看报告，确认后加 --yes 才写库
dsai import ~/Documents --into /docs
dsai import ~/Documents --into /docs --yes

# JSON 模式：stdout 只含一个 JSON 文档，可直接管道给 jq
dsai --json ls /docs | jq '.data.items[].name'
dsai --json import ~/Documents --into /docs --yes | jq '.data.imported'
dsai --json stats | jq '.data.total_items'

# 密码来源（按优先级）
echo "$PW" | dsai --password-stdin --json stats
DSAI_PASSWORD="$PW" dsai --json stats     # 同机进程可读，仅限本机自动化

# 禁止任何交互提示；缺信息就失败，不会挂在等待输入上
dsai --no-prompt --json stats

# 不可逆动作必须显式确认，非交互下不加 --yes 直接失败
dsai rm a3f2b8c9d0e1f2a3 --yes

# 禁止联网出站（sync push / model update 被拒绝并提示改用离线包）
dsai --offline model update
dsai --offline sync push

# 出站策略：三档 open / gated / never
dsai egress policy                       # 各档条目数 + 非默认档清单
dsai egress policy a3f2b8c9 open         # 允许直接出（仅留痕）
dsai egress policy a3f2b8c9 never        # 任何凭证都拒绝，密文也不出本机
dsai egress log 20                       # 出站审计（只存 ref 摘要，不含明文）
dsai egress cap issue                    # 设备凭证：sync push 没有它会被拒（E_NO_CAP）
```

**退出码**

| 码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 通用错误 |
| 2 | 参数错误（含非交互下缺少 `--yes`） |
| 3 | 数据不存在 / 引用无法解析 |
| 4 | 认证失败（含拿不到主密码） |
| 5 | 部分成功（批量操作有失败项） |
| 6 | 策略拒绝（`never` 档 / `--offline` / 域名不在白名单 / 凭证缺失·无效·过期·撤销·越界·次数用尽·禁再分发） |

**JSON 形状**

```json
{"ok": true,  "data": { ... }}
{"ok": false, "error": {"code": "E_NOT_FOUND", "message": "数据不存在: xyz", "hint": "..."}}
```

错误码：`E_ERROR` / `E_USAGE` / `E_NOT_FOUND` / `E_AUTH` / `E_PARTIAL` /
`E_POLICY_NEVER` / `E_OFFLINE` / `E_POLICY_INVALID` / `E_HOST_NOT_ALLOWED`。
`ls` / `stats` / `get` / `search` / `summarize` / `audit` / `monitor` / `sec` /
`llm status` / `model list` / `sync status` / `debug` / `import` / `mkdir` /
`mv` / `paths` / `export` / `egress` 已返回结构化数据；其余命令暂以 `data.text` 给出文本，
随版本逐步替换。

---

## 核心功能

### 1. 主权身份 (Sovereign Identity)

```
┌─────────────────────────────────────────┐
│  一个密码 = 一个 DID = 一个数据保险箱      │
│                                         │
│  • DID（去中心化身份）：did:dsai:<公钥指纹> │
│  • 密钥体系：主密钥（AES-256-GCM 加密数据）  │
│               + Ed25519 签名密钥（由主密钥派生）│
│  • 主密钥派生：PBKDF2 50 万次迭代          │
│  • 恢复：主密码 + Shamir 2/3 密钥分片（口令保护）│
│                                         │
│  你的 DID 就是你的数字护照，               │
│  不依赖任何平台，永不丢失。                 │
└─────────────────────────────────────────┘
```

成长期的关键升级：DID 从「主密钥哈希」升级为 **Ed25519 公钥指纹**，使身份不仅能加密，还能**数字签名**——这是授权凭证体系（capability）的根基。成熟期进一步统一为「主密钥唯一根秘密」：签名密钥由主密钥确定性派生，因此恢复主密钥（经 2/3 密钥分片）即可完整恢复身份与 DID。

### 2. 加密保险箱 (Encrypted Vault)

| 特性 | 说明 |
|------|------|
| **自动加密** | 所有数据存入即加密，无需手动操作 |
| **内容寻址** | SHA-256 哈希作为唯一 ID，防篡改 |
| **分类标记** | 自动识别：关键 / 敏感 / 个人 / 公开 |
| **敏感检测** | AI 自动扫描身份证号、银行卡、密码等 |
| **安全删除** | 3 次覆写 + 密钥销毁，密码学级删除 |
| **摘要存储** | 每条数据附带 AI 摘要，快速了解内容 |

### 3. 统一数据接口 (UDI)

所有数据，一个入口：

```bash
# 存入任何类型的数据（自动分类 + 摘要 + 标签）
dsai> put 联系人.csv contact
dsai> put 体检报告.pdf health
dsai> put 家庭照片.zip photo
dsai> put 今日笔记.txt note

# 统一读取
dsai> get <数据引用>

# 搜索（成熟期：启用本地 embedding 后为语义检索，否则关键词匹配）
dsai> search "血压"
# 语义检索返回结果附 score（相似度），相关条目排前
dsai> search "血压偏高"

# 查看全部
dsai> ls
dsai> ls contact      # 按类型筛选
dsai> ls --sensitive  # 仅看敏感数据
```

### 3.1 三端口（内部 / 出站 / 入站）

同一个 `UDI` 实例，按「数据往哪边走」拆成三个端口。不是三个类库，是**三条互不借道**的路：

| 端口 | 谁在用 | 过不过闸门 | 有没有 `read()` |
|---|---|---|---|
| `InternalPort` | 自己的命令、UI 预览、回顾 | 不过（只过 ACL） | 有，但**没有**任何出站方法 |
| `EgressPort` | 导出、同步推送、bundle 导出 | **过**，判定先于解密 | **没有**。只有 `fetch` / `read_for` |
| `IngressPort` | 收到别人的 bundle | 复核后才落库 | 无，只有 `review` / `accept` |

三条硬规矩：

1. **内部端口拿不到「发出去」的能力**——想发出去必须换端口，换端口就必然过闸门。
2. **出站端口没有 `read()`**——`fetch()` 返回 `(data, decision)`，判定结果和明文一起给你，
   拿不到「没有判定的明文」。审计不会漏，因为漏不掉。
3. **入站数据一律隔离**：落 `/ingress/<来源 DID 前 8 位>`，分类强制 `shared`，
   策略强制 `gated`，打 `no-reshare` 标签。**收到的东西不许再转发**——
   这个标签在数据侧，你给自己签一张允许再分发的凭证也解不开它。

内部端口还有个附带好处：`preview` 和 `ask` 这类「人看自己屏幕」的操作不产生出站记录，
但 `access_log` 里留着足迹——出站审计不会被本机读操作污染。

### 4. 成长期 AI (Growth AI)

当前能力：

| 功能 | 示例 |
|------|------|
| **自动分类** | 检测到"血压120/80" → 标记为 `health` + `sensitive` |
| **敏感扫描** | 中文 PII：身份证号（校验位）、手机号、银行卡（Luhn）、统一社会信用代码、车牌；英文：SSN/信用卡/邮箱 |
| **脱敏导出** | `dsai> mask <引用>` 将身份证/手机号/银行卡等打码后导出，共享时泄露最小化 |
| **一键脱敏存储** | `dsai> put <文件> <模式> --mask` 检测到 PII 时同时存一份 `public` 脱敏副本 |
| **标签建议** | 从文本提取关键词，自动打标签 |
| **自动摘要** | 长文本提取核心内容，随数据存储 |
| **冗余去重** | `dsai> dedup` 三档：精确重复（HMAC 指纹）/ 疑似重复（同类型+大小）/ 语义近重复（embedding 相似度 ≥0.90，仅建议） |
| **访问审计** | `dsai> audit` 查看谁在何时读了什么 |
| **数据监控** | `dsai> monitor` 一屏掌握数据健康度 |

### 4.1 成熟期 AI (本地 LLM)

成熟期引入本地大模型抽象层（`dsai/ai/llm.py`），AI 从规则式升级为可插拔的本地推理：

| 能力 | 说明 |
|------|------|
| **本地推理** | 明文不出主权内核，`is_local` 恒为 True，默认离线（决策 #6） |
| **能力阶梯** | AI 推理能力随用户数据量自动解锁：<50 条规则引擎 → 50~500 条轻量神经(0.5B) → 500+ 条深度神经(7B)，非用户可选（决策 #1） |
| **可插拔后端** | 规则 fallback（`RuleBackend`）/ 纯 NumPy decoder（`NumPyDecoderBackend`）/ llama.cpp（GGUF）/ ONNX Runtime，按需懒加载 |
| **纯 NumPy LLM** | Qwen2.5-0.5B 走纯 NumPy 推理（`dsai/ai/numpy_decoder.py`），零原生运行时，仅依赖 numpy（与 embedding 同路径） |
| **无模型可跑** | 未部署模型时自动降级到规则后端，开箱即用 |
| **深度分析** | `analyze()` 产出可解释结构化洞察（主题/情感/统计/敏感概览） |
| **模型分发** | 模型权重随版本更新下发，`model update` 按当前阶梯补齐（决策 #1） |

```python
from dsai.ai.llm import LocalLLM
llm = LocalLLM(item_count=200)   # 按数据量解析能力阶梯（l0/l1/l2）
llm.tier                         # 'l1'
llm.backend_name                 # 'numpy-decoder' | 'rule' | 'llama.cpp' | 'onnxruntime'
llm.analyze(text)                # 深度分析（结构化洞察）
llm.refresh(600)                 # 数据量变化后重新解锁
```

> **选型**：本地 LLM 轻量档为 **Qwen2.5-0.5B-Instruct**（safetensors，bf16，约 988MB），
> 深度档为 **Qwen2.5-7B**（GGUF）；能力随数据量解锁、随版本更新下发，
> `model update` 手动补齐当前阶梯所需模型；中文 prompt + chat 模板适配中文场景。

### 4.2 语义搜索（本地 embedding）

成熟期引入语义向量化（`dsai/ai/embedding.py` + `dsai/ai/minilm.py`），搜索从标签匹配升级为语义相似度检索：

| 能力 | 说明 |
|------|------|
| **向量化** | 文本 → 向量，存入 SQLite `embeddings` 表（明文衍生元数据，不含原文） |
| **语义检索** | 查询向量与全库余弦相似度比对，相关条目排前，结果附 `score` |
| **选型** | 中文默认 `bge-small-zh-v1.5`（512 维，CLS 池化）；英文/多语备用 `all-MiniLM-L6-v2`（384 维） |
| **纯 NumPy 推理** | 无 onnxruntime / torch 依赖，仅 numpy，解析 safetensors 直接前向，避免原生运行时脆弱性 |
| **模型下载** | `model update` 按阶梯补齐（镜像回退：ModelScope → hf-mirror → HuggingFace） |
| **无模型可跑** | 无模型文件时降级为词袋 + 字符 bigram 哈希向量（256 维，纯 Python） |

```python
from dsai.ai.embedding import LocalEmbedder
emb = LocalEmbedder()     # 自动探测：bge-small-zh → minilm → hash fallback
emb.embed(text)           # 向量
emb.similarity(a, b)      # 余弦相似度
```

### 4.5 深度分析与个性化洞察（成熟期解锁）

真实模型权重部署后，成熟期剩余两项 DoD 落地（`dsai/ai/insights.py`）：

| 能力 | 说明 |
|------|------|
| **深度分析** | `analyze()` 跨条目关联：语义主题聚类 + 分类/时间交叉，产出可解释报告 |
| **个性化洞察** | `suggest()` 主动建议：去重/敏感集中/越权/冷启动，按置信度排序 |
| **血缘可追溯** | 每条结论/建议均附 `evidence`（引用 ref 列表 + 理由），可 `get <ref>` 回源核实 |

```bash
dsai> analyze        # 深度分析报告（主题聚类 + 风险 + 血缘）
dsai> insights       # 个性化洞察（主动建议，可回源）
```

### 4.3 语义去重（embedding 相似度）

成熟期 `find_duplicates` 增加第三档，复用语义向量能力：

| 档位 | 判定 | 处置 |
|------|------|------|
| 精确重复 | HMAC 内容指纹相同 | 完全一致 |
| 疑似重复 | 同类型 + 同大小 | 可能误报 |
| **语义近重复** | embedding 相似度 ≥ 0.90（决策 #5） | **仅建议，删除须用户确认** |

语义去重遵循「代理 + 授权」原则：只列出候选 + 相似度，绝不自动删除。

### 4.4 安全评估常态化

成熟期将「审计 + 监控」从被动记录升级为主动评估（决策 #4：写入时 + 每日 + 每周全自动）：

| 评估 | 频率 | 动作 | 风险信号 |
|------|------|------|---------|
| `sec write` | 每次写入 | PII + 分类扫描 | critical/sensitive 分类、含 PII、public 却含 PII |
| `sec daily` | 每日 | 异常访问检测 | 越权尝试（ACCESS_DENIED）、高频凭证主体 |
| `sec weekly` | 每周 | 全面报告 + 处置清单 | 汇总规模/PII/重复/异常，产出可执行建议 |

实现见 `dsai/core/security_assess.py`（`SecurityAssessor`）。它复用成长期的
`audit_log`（访问审计）、`monitor_report`（数据监控）、`items.pii`（PII 元数据），
不另起炉灶；越权尝试由 UDI 拒绝时自动留痕（`ACCESS_DENIED`），是每日异常检测的数据基础。

```bash
dsai> sec write <引用>     # 写入时敏感扫描（风险分级 + 处置建议）
dsai> sec daily            # 每日异常访问（越权 + 高频主体）
dsai> sec weekly           # 每周全面报告（处置清单）
```

### 5. 授权凭证体系 (Capability)

成长期奠定了「共享不失去主权」的技术底座：

| 能力 | 说明 |
|------|------|
| **凭证签发** | Ed25519 签名，不可伪造、不可抵赖 |
| **凭证校验** | 验签 → 查撤销 → 查过期 → 查约束 → 放行 |
| **委托链** | 凭证可层层转授，每层只能缩小权限（衰减） |
| **约束继承** | 「禁止二次共享」沿链传播，下游无法绕过 |
| **撤销** | 撤销根凭证即整链失效，可即时收回 |
| **次数上限** | `lease` 类凭证用完即撤，支持「限次访问」 |

> 该体系由 `dsai/core/capability.py` 与 `did.py` 实现，规范见 `docs/capability-spec.md`。

```bash
dsai> cap issue did:dsai:xxx <引用>              # 签发「读这条数据」的凭证
dsai> cap verify <凭证JSON>                      # 验签 + 查撤销 + 查过期
dsai> cap revoke <凭证id>                        # 撤销，依赖它的委托链整链失效
```

完整示例（限次 + 限时 + 指定能力）：

```bash
# 给协作方 did:dsai:yyy 签发一张凭证：
#   只能读 health 类型数据，有效期 30 天，最多用 3 次，隐私分级 2
dsai> cap issue did:dsai:yyy health --type schema --cap read --exp 30 --limit 3 --privacy 2

# 持证方校验这张凭证
dsai> cap verify <凭证JSON>

# 撤销后，依赖它的整条委托链立即失效
dsai> cap revoke <凭证id>
dsai> cap list-revoked
```

### 6. 权限分级 ACL (Local ACL)

在授权凭证之上，叠加一层本地可改、可即时撤销的权限策略，把「谁对什么数据能做什么」落到四级分级：

| 分级 | 含义 |
|------|------|
| `deny` | 显式拒绝（优先于一切授权） |
| `read` | 只读 |
| `write` | 读写（含创建/更新/删除） |
| `manage` | 读写 + 转授 |

资源作用域支持 `single`（单条）/ `schema`（类型）/ `classification`（分类）/ `all`（全部），默认拒绝、显式授权（非 owner 对 `public` 只读）。带凭证的读/写经「凭证验签 + ACL 分级」双层校验。规范见 `docs/acl-model.md`。

```bash
dsai> acl grant <did> read schema:note    # 授权某 DID 只读全部笔记
dsai> acl revoke <did>                    # 撤销某 DID 全部授权
dsai> acl list                            # 列出 ACL 条目
dsai> acl check <did> <引用>              # 检查某 DID 对某数据的权限
```

### 7. 跨平台自带运行时

不依赖任何单一 OS 的「应用」形态——通过 PyInstaller 产出 Windows / macOS / Linux 三平台**自带运行时**的二进制，用户零 Python 依赖、开箱即用，符合「操作系统、而非某个 OS 的应用」的定位。

### 8. 网络双活与密钥分片 (Network Dual-active & Key Sharding)

成熟期补上「本地 + 网络」的双活能力，核心不变式：**主密钥与明文永不离开本地，网络存储方只见密文**。

| 能力 | 说明 |
|------|------|
| **2/3 密钥分片** | Shamir 秘密分片把主密钥拆 3 份、任意 2 份可恢复，防单点丢失 |
| **口令保护分片** | 每份分片经 PBKDF2 + AES-GCM 加密，即使 2 份泄露、无口令也无法恢复 |
| **离线载体** | 分片输出 `.share` 文件 + PNG/SVG 二维码，可分散存放（多设备/亲友/纸质） |
| **加密托管** | 只上传密文 + 主密钥加密的清单，网络存储方永不接触主密钥或分片 |
| **合并同步** | `sync push` / `sync pull` 用**同一套**合并规则：条目按 `rev` → `updated_at` → `origin_device` 逐级定胜负；两个方向同一份规则，两端才不会来回覆盖 |
| **删除只认墓碑** | 「本地没有」不等于「删了」——默认**永不因缺失删远端**；只有 `rm` 写的墓碑能让条目消失，并随清单传播到其他设备 |
| **冲突不静默** | 并发改同一份元数据时，落败版本存进 `sync conflicts`，可 `--keep` 采用 / `--drop` 丢弃 |
| **同步自恢复** | 指数退避重试 5 次 + 分块断点续传 + 版本向量冲突检测 + 回滚快照 |
| **同身份多设备** | 两台机器写同一身份时由版本向量把关：落后的一方被明确要求先 `pull`，不静默覆盖；`sync status` 显示「写入设备」/ 墓碑数 / 冲突数 |
| **可迁移** | `sync pull` 在新设备重建保险箱；`name`/`mime`/`path` 等元数据一并还原 |

实现见 `dsai/core/shamir.py`（分片）、`dsai/core/qrshare.py`（二维码）、
`dsai/core/sync.py`（同步）、`dsai/core/sync_merge.py`（合并规则）、
`dsai/core/sync_recovery.py`（同步自恢复）。
签名密钥由主密钥确定性派生，因此「恢复主密钥 = 完整恢复身份与 DID」。

**合并规则（per ref，两个方向共用）**

| # | 情形 | 结果 |
|---|---|---|
| 1 | 有墓碑，且条目 `rev > 墓碑 rev` | 条目复生（删完又改，以编辑为准） |
| 2 | 有墓碑，其余情形 | 移除（`墓碑 rev >= 条目 rev`） |
| 3 | 两侧都有条目 | `rev` 大者胜 → `updated_at` 新者胜 → `origin_device` 字典序小者胜 |
| 4 | 只在本地有 | 保留并上传 |
| 5 | 只在远端有 | 保留，等 `pull` 取内容（不推断成删除） |

> **常用节奏是 `sync pull` → `sync push`**：先追平再发布。顺序反过来时若
> 对端已推进，`push` 会被明确阻止（退出码 1，附原因与版本向量），不会静默
> 覆盖别人的更新。

```bash
# 主密钥分片（3 份，任意 2 份可恢复，口令保护，输出文件 + 二维码）
dsai> key split --out ~/key-shares

# 新设备迁移：用任意 2 份分片恢复主密钥，重建身份
dsai> key recover ~/key-shares/share-1-of-3.share ~/key-shares/share-3-of-3.share

# 网络双活：密文托管 + 合并同步 + 多设备迁移
dsai> sync pull --remote /mnt/network-drive/dsai   # 先追平
dsai> sync push --remote /mnt/network-drive/dsai   # 再发布
dsai> sync status --remote /mnt/network-drive/dsai # 含墓碑数 / 冲突数 / 写入设备
dsai> sync conflicts                               # 查看并发元数据冲突副本
dsai> sync gc                                      # 清理已被墓碑覆盖的本地密文
```

> `--remote` 默认 `~/.dsai-remote`（本地目录模拟远端）；生产可对接对象存储 /
> WebDAV / 自建服务（实现 `RemoteStore` 接口即可）。审计日志为设备本地数据，不参与同步。

---

### 9. 批量导入与虚拟目录

**先补的是一笔旧账**：v0.5 的 `items` 表只有 schema/大小/标签，**没有文件名、
内容类型、所在目录**。于是「存进去就认不出是什么」「导出得到 `export_a3f2b8c9.bin`」。
v0.6.0 起三列补齐，旧库打开即自动迁移（`path` 回填 `/`，`name` 留空、显示回退到
ref 前缀——不编造假文件名）。

**导入是幂等的**：去重权威是内容指纹（`HMAC-SHA256(master_key, 明文)`），
不是路径、也不是 `ref`（每次加密 nonce 不同，同一份明文会有不同 `ref`）。
同一目录重复导入，新增数恒为 0。

```bash
# 先出预览报告（不写库）
dsai> import ~/Documents --into /docs
📥 扫描 /home/me/Documents
   目标目录 /docs（保留源目录结构）
   共 1001 个文件：新增 1000 / 重复 0 / 跳过 1
   PII 命中：MOBILE 1000（已标记，未脱敏）
   目录跳过 1 个（噪声/隐藏/符号链接），如 .git/
   跳过明细：
     - 不支持的类型 .png: img.png

# 确认后加 --yes 才写库；非交互下不给 --yes 直接 E_USAGE 退出 2
dsai> import ~/Documents --into /docs --yes
✅ 导入完成：新增 1000 / 重复 0 / 跳过 1 / 失败 0
   耗时 24.5s，40.8 文件/秒
```

| 规则 | 行为 |
|---|---|
| 支持类型 | `.md` `.txt` `.rst` `.log` `.org` → `note`；`.csv` `.tsv` → `table`；`.json` `.jsonl` `.ndjson` → `json` |
| 其它类型 | **显式计入「跳过」并给出原因**，不静默丢弃（图片/音视频/PDF 均属此类） |
| PDF | 未内置解析器（单文件分发不引 pypdf），报「可用 `put` 单文件原样存入」 |
| 扩展名对但内容是二进制 | 计入「跳过（非 UTF-8 文本）」，不入库一坨乱码 |
| 噪声目录 | `.git` / `node_modules` / `__pycache__` / `venv` 等默认不递归，报告里明示 |
| 超大文件 | > 100 MB 跳过 |

**虚拟目录是元数据投影，不是内核文件系统**：`path` 只是 `items` 上的一列，
`ref` 与内容寻址存储完全不变——改路径不改变条目身份。因此：

```bash
dsai> mkdir /work/2026                    # 建目录（自动建祖先）
dsai> mv /work/2026 /archive/2026         # 目标不存在 → 改名 + 移动一步完成
dsai> mv /docs /archive                   # 目标已存在 → 搬进该目录
dsai> ls /archive                         # 子目录 + 直属条目
dsai> paths                               # 全部目录树
dsai> export --tree ~/restore             # 按 path 还原真实目录
dsai> export --flat ~/flat                # 全部平铺（v0.5 行为）
```

> **导出命名变更**：有 `name` 时恢复原名与扩展名；旧数据没有 `name` 才退回
> `export_<ref8>.bin`。既有脚本里写死的 `export_*.bin` 不会突然消失。
> 路径里出现同名条目（不同内容）时自动加 `-2` 后缀，不覆盖。

---

### 10. 出站策略（数据怎么离开本机）

数据的价值在流动，主权也在流动中丢掉。这一层的做法不是「禁止出站」，而是**每条数据
自带一个档位，出站动作统一过闸门、统一留痕**。

| 档 | 适用 | 行为 |
|---|---|---|
| `open` | 公开笔记、非敏感资料 | 直接出，仅留痕 |
| `gated` | **默认**，绝大多数个人数据 | 外部目标（远端/交易）**必须持凭证**；本机导出留痕 + 提示 |
| `never` | 主密钥、私钥、原始 PII 明文、未脱敏健康数据 | 任何凭证都拒绝；不上传、不导出 |

档位在入库时按分类落定（`public`/`shareable` → `open`，其余 → `gated`），
`never` 只能由用户显式设置——系统不会替你决定「这份数据不要备份」。

```bash
dsai> egress policy                        # 各档条目数 + 非默认档清单
dsai> egress policy a3f2b8c9 never         # 冻结某条
dsai> export a3f2b8c9 ~/out.txt            # → 拒绝，退出码 6，提示改档
dsai> export --flat ~/all                  # 跳过 never 并列表报出，其余照常导出
dsai> egress log 20                        # 谁、何时、以什么策略、被放过还是被拒
dsai> egress cap issue --ttl 720           # 签发设备凭证（同身份多设备同步用）
dsai> egress cap list                      # 设备凭证状态 + 活跃 lease
dsai> egress cap revoke <凭证ID>           # 撤销后下一次出站即 E_CAP_REVOKED
```

三个动作被收编：`export`（单条/批量）、`sync push`、`model update`。

- **`sync push`**：`never` 档既不上传密文，也不进清单（清单里有文件名、摘要、PII
  标记——光是元数据也是出站）。远端若留有策略生效前的历史密文，push 会撤回并报告。
- **`model update`**：域名白名单从模型注册表推导，在**每次发请求前**校验；不在白名单
  的地址根本不会建立连接，且拒绝不会触发「换下一个镜像再试」。
- **`--offline`**：挡住所有联网动作，本机导出不受影响。

**凭证层（v0.9.0 起）**。外部目标没有有效 `Capability` 就是 `E_NO_CAP`，七类拒绝码
各自对应可操作的原因（无凭证 / 验签失败 / 范围不符 / 过期 / 已撤销 / 次数用尽 / 禁再分发），
全部退出码 6：

| 目标 | 凭证要求 |
|---|---|
| 人（`export` 落本地盘） | 不要求。按对象三分法「留痕 + 提示，不拦」——数据没离开本机 |
| 外部系统（`sync push` / bundle 交付） | **要求**。`sync push` 用设备凭证（`egress cap issue`，一次授权覆盖全部条目） |
| 外部 AI（`model update` 下载） | 不要求导出凭证。下载是入站，只做域名白名单硬校验 |

> **本次的边界**：人向导出仍不拦（规范如此，不是漏做）；撤销表不同步——跨设备撤销只对
> 签发的那台生效；许可条款的 `uses`/`expires` 靠双方自觉，强制力只在凭证撤销。
> 完整规范见 `docs/egress-gate-spec.md`，bundle 协议见 `docs/trade-protocol.md`。
>
> 审计表只存 `HMAC(master_key, ref)` 摘要而不是明文 ref：本机能反查，日志本身泄露不出
> 条目身份。历史日志里的 `enforced=0` 保留原样——那是「当时确实没拦」的证据。

### 10.1 授权交付：受限视图 bundle 与在线交付（两个身份之间的交付）

同步是**同一身份**的多设备一致；交付是**两个不同身份**之间的事。两者不混用。
授权交付的是**按凭证披露规格当场算出的受限视图 / 结果**，不是原始条目字节：
`trade lease` 的 `--view` 是 ViewSpec（`record_view` / `aggregate` / `model_update`；
`aggregate` 必须 `min_group ≥ 20`），`--channel online|offline` 写进签名的凭证腔
（在线凭证不能拿来导出离线 bundle，反之亦然）。

```bash
# 卖方 A：按披露规格签发授权凭证（--channel offline 用于离线 bundle），再打包
dsai trade lease <引用> --to <B的DID> --purpose analysis --limit 3 \
  --view '{"kind":"aggregate","min_group":20}' --channel offline --save cap.json
dsai trade export-bundle <引用> --to <B的DID> --purpose analysis --cap cap.json --out ./bundle

# 买方 B：先验包（不解密），再入站
dsai trade inspect-bundle ./bundle
dsai trade import-bundle ./bundle        # → 隔离落 /ingress/<A的did8>，分类 shared，策略 gated

# 在线交付（另一条路）：卖方临时开端点，买方持在线凭证取结果（断网 / 撤销即失效）
dsai trade serve --ttl 600               # 默认仅回环 127.0.0.1；--lan 才绑 0.0.0.0
dsai trade fetch <URL> --cap online-cap.json --out result.json
```

- 每条出站**先过闸门再解密**；bundle 条目必须是视图产物（带 `view_kind` 与 `view_digest`，
  可逆即拒），导出与入站两端都校验——**「脱敏副本」这条路已作废**，个人数据不可交易。
- 密钥交换不需要额外交付加密公钥：由双方 Ed25519 DID 直接换算 X25519（双向可验的测试向量在协议文档里）。
- 清单摘要算的是**规范化 JSON**，`sha256sum -c` 之外也能用任意实现复核。
- 入站一律 `gated`——**对方声明「可公开」不作数**，要再出去必须自己重新签凭证。
- `no_reshare` 的包入站后条目带 `no-reshare` 标签，**再导出必被拒**
  （`E_RESHARE_FORBIDDEN`，退出码 6），哪怕你另签一张允许再分发的凭证。
  标签是数据侧的限制，凭证是权限侧的限制，两者互不覆盖。
- 规范：`docs/trade-protocol.md`（`dsai-bundle/1`、`dsai-delivery/1`、`dsai-trade-envelope/1`、
  `dsai-directory/1`、`dsai-federation/1`，含字节级测试向量）；闸门侧见
  `docs/egress-gate-spec.md`（含 14 条互通检查清单）。

---

### 11. 模型离线包（断网也能装）

AI 能力靠权重，而权重需要下载。想在内网、离网机器上用的做法是**独立离线包**：
在一台有网的机器上导出，拷过去导入，全程不需要外网。

官方离线包在 [v0.6.0 Release](https://github.com/jiubianjushi/DSAI-OS/releases/tag/v0.6.0)：
`dsai-models-zh-lite.zip`（bge-small-zh）与 `dsai-models-qwen05.zip`（qwen2.5-0.5b）。
模型权重未变，v0.7.0 起的版本**不重发**这两个资产；下面是自己打包的流程。

```bash
# ① 有网机器：把已就绪的模型打成离线包（zip 或目录）
dsai> model export bge-small-zh --out dsai-models-bge.zip

# ② 拷到离线机器（U 盘 / 内网共享 / Release 附件）

# ③ 离线机器：导入并确认就绪（此步全程不出站）
dsai> model import dsai-models-bge.zip
dsai> model status bge-small-zh
```

包里两份清单：`MANIFEST.json`（机器读，逐文件 `sha256` + 大小）与
`MANIFEST.sha256`（`sha256sum -c` 可直接复核，不必信任本工具）。

> **校验发生在写入之前**：导入先把每个文件读进临时文件并核对哈希，**全部通过**
> 才落到正式路径；半途失败只留 `.import` 临时文件，不会出现「一半新一半旧」的
> 模型目录。包内路径一律拒绝 `../` 与绝对路径——被替换过的 zip 不能借导入写到
> 模型目录之外。
>
> **诚实的边界**：`MANIFEST.sha256` 证明的是「这次拷来的字节就是导出时的字节」
> （传输完整性），不等于「权重来自上游官方」（来源可信性）。后者要等注册表把
> 上游哈希固定下来；`MODEL_REGISTRY` 已支持 `sha256` 字段，声明后本地与下载都会
> 强制核对，目前尚未逐文件填写。

---

### 12. 本机驾驶舱（Web UI，受控写入）

`dsai ui` 在 `127.0.0.1` 上起一个本机驾驶舱：概览、目录树、条目详情、搜索、时间线、
知识实体、凭证、出站日志、审计、同步、诊断、状态。左侧分组导航，顶栏常驻安全徽章。

**受控写入**：目录页按 Windows 资源管理器的习惯做——多选、复制/剪切/粘贴、拖拽移动、
内联重命名、批量删除、目录重命名与删除，全部带二次确认并留审计。
签发/撤销凭证、改出站策略、配置远端、执行同步 **仍在命令行**——这些是风险等级更高的操作，不进 UI。
设计与边界见 `docs/ui-v2-plan.md`（§8 为写操作安全模型）。

| 操作 | 界面入口 | 底层命令 | 具体行为 | 限制 |
|---|---|---|---|---|
| 上传入库 | 「上传文件」（可多选） | `put <临时文件> --name <原名> --path <当前目录>` | 文件落到**当前所在虚拟目录**；多选逐个入库，返回「已入库 N 个 / 失败 M 个」（失败项附原因） | 单文件 ≤ 100MB；空文件拒；文件名经 basename + `safe_segment` 清洗；**同名不覆盖**，会作为独立条目并存 |
| 新建目录 | 「新建目录」 | `mkdir <当前目录>/<名称>` | 在当前目录下建，支持一次写多级（`a/b/c` 自动补祖先） | 已存在则提示「已存在」，不报错 |
| 下载导出 | 行内「下载」/ 右键 | `export <ref> --out <服务端临时文件>` | 过 `EgressGate` 后读回浏览器，按条目原名另存 | `never` 档被拒（403）；**不走 `get`**（`get --out` 不过闸门会泄露 `never` 档） |
| 重命名 | `F2` / 右键 / 工具栏 | `mv <ref> <目录>/<新名>` | 内联输入新名，改名与移动一步完成 | 一次只能改一项；新名同样要带扩展名 |
| 移动 | 拖拽到目录/面包屑、右键「移动到…」、`Ctrl+X`→`Ctrl+V` | `mv <ref>… <目标目录>` | 支持**多选批量移动**；拖回原目录不产生动作 | 目标路径不存在会报错（不像 shell 那样自动建目录） |
| 复制 | `Ctrl+C`→`Ctrl+V` / 右键 | 库内 `duplicate`（重新加密入库） | **真副本**：新 ref、同内容；策略、分类、标签、PII 全部继承源条目 | `never` 档复制出来仍是 `never`——否则复制就成了绕过闸门的后门 |
| 删除 | `Del` / 右键 / 工具栏 | `rm <ref>… --yes` | 逐条即时密码学销毁（三次覆写）+ 写 `sync_tombstones` + 留审计指纹，**不可恢复** | 支持**多选批量**；需弹窗确认 + 请求体 `confirm: true`；有条目存在活跃授权 lease 时该条失败并逐条报告 |
| 删除目录 | 目录右键「删除目录…」 | 逐条 `rm` 后清理目录行 | 递归销毁目录下全部条目，再删目录记录 | **必须手输目录名**才执行；目录删完才清目录行（顺序反了会留孤儿条目）；有条目被凭证引用时整批拒绝 |

**Windows 式交互**：复选框 + `Ctrl`/`Shift` 连选 + 表头全选、点表头排序、右键菜单、
拖拽移动（目录行与面包屑都是投放目标）、快捷键 `Ctrl+A` / `Ctrl+C` / `Ctrl+X` / `Ctrl+V` /
`Del` / `F2` / `Enter`（打开详情）/ `Esc`（取消选择）。单次批量上限 500 项。

**UI 不做的事**：不能目录递归导入（`import` 留在终端）、不能新建空文本条目、
不能改出站策略、不能签发/撤销凭证、不能触发同步、不能修改条目正文。

```bash
dsai ui                      # 随机端口，自动打开浏览器
dsai ui --port 8080          # 指定端口
dsai ui --idle 15            # 空闲 15 分钟自动退出（默认 30）
dsai ui --no-browser         # 只打印 URL，不开浏览器
```

```
🌐 本机驾驶舱已启动（受控写入：上传 / 新建目录 / 复制 / 移动 / 下载 / 删除）
   http://127.0.0.1:51823/?t=Rlr_DPqQGS8kgrKObKhw4DopV81lZ5Lb
   仅本机可访问（127.0.0.1）；空闲 30 分钟自动退出
```

| 视图 | 内容 |
|---|---|
| 概览 | 一屏汇总：条目 / 体积 / 实体 / 凭证计数、出站策略分布、同步摘要、最近活动 |
| 目录 | 左侧虚拟目录树（可右键重命名/删除），右侧条目表（复选框 / 名称 / 类型 / 分类 / 大小 / 时间 / 策略标记 / 操作），支持排序、多选、拖拽 |
| 详情 | 引用、目录、传输类型、标签、PII、摘要、近期审计足迹；文本类点「加载明文预览」才读正文 |
| 搜索 | 名称 / 摘要 / 标签关键词，`--limit` 控制条数 |
| 时间线 | 按入库日期分组，最近的在前 |
| 问答 | 只依据本库条目；无本地模型时只给检索结果，每句结论标注来源 |
| 知识实体 | 提炼出的实体、关系、纠正次数与实体列表 |
| 凭证 | 设备凭证与租约；**可撤销**（撤销要再输一次凭证 ID 前 8 位）。签发仍在终端——签发是放宽，撤销是收紧 |
| 出站日志 | 出站决策记录（动作 / 策略 / 判定 / 原因 / 目标类型，不含原始引用） |
| 审计 | 最近的入库、读取与预览足迹 |
| 同步 | 本机与远端的差异、版本向量、墓碑与冲突（未配置为正常空状态） |
| 诊断 | `dsai doctor` 的完整只读报告，**所有 warn/fail 项都会显示**并附建议 |
| 状态 | 规模、分类分布、能力阶梯、模型就绪、同步状态、出站策略分布 |
| AI 会话 | 会话列表 + 对话区；每条消息都是加密条目，规则模式下明确标注「不生成答案」 |
| 档案 | 本机档案列表与切换（切换要输该档案主密码，主密钥不跨档案缓存） |
| 语音 | 浏览器内录音（10 分钟上限，到点自动停）→ 加密入库 → 列表可播放 / 销毁；wav / flac / m4a 也可直接上传。**转写本版不做** |
| 网页归档 | 输入 URL 抓正文入库；未启用时引导去设置；列出已归档条目与各自策略 |
| 互联 | 拖 bundle 文件夹进来 → **先看清单**（来源 / 条数 / 用途 / 是否禁止再分发）→ 确认才落库；多选条目导出为 bundle 并下载 zip；列出入站来源与三个端口的规则 |
| 设置 | 常规 / 安全 / 互联三档；安全与互联保存时要求主密码 |

**安全边界（逐条落在代码里，不只是文档承诺）**

| 项 | 实现 |
|---|---|
| 绑定 | 只绑 `127.0.0.1` / `localhost`；没有绑定外网地址的开关（传 `0.0.0.0` 直接抛错） |
| 令牌 | 每次启动生成一次性 token，进程退出即失效；`--token` 自定义时强制 ≥ 16 字符 |
| 令牌不留在地址栏 | 带 token 打开后被换成 `HttpOnly` + `SameSite=Strict` cookie，并 302 到不带 token 的地址 |
| DNS rebinding | `Host` 头必须是 loopback，否则 403 |
| 方法白名单 | `GET` / `HEAD` 读、`POST` 写（仅写白名单路径）；`PUT` / `PATCH` / `DELETE` 一律 405 |
| 写操作防线 | 与读端点共用 token + Host 校验；`rm` / `rmdir` 需请求体 `confirm: true`，删目录还要 `confirm_name` 与目录名逐字相同（前端确认只是 UX，后端标志才是防线）；所有写经命令层或 vault 原语，自带 `access_log` / `egress_log` / `sync_tombstones` 审计 |
| 上传安全 | 只收 multipart 字节，服务端写自己生成的临时文件（文件名不可由前端指定，防本机任意文件读取）；原始名经 basename + `safe_segment` 清洗（防导出路径穿越）；空文件与 >100MB 拒；临时文件仅本人可读、用完即删 |
| 下载安全 | 一律走 `export`（过 `EgressGate`），**不走 `get`**——`get --out` 不过闸会让 `never` 档泄露；`never` 被拒返回 403；导出到服务端临时文件后读回，不拼前端路径 |
| 取数路径 | 每个视图都调命令层（`ls` / `inspect` / `preview` / `search` / `timeline` / `egress` / `audit` / `entity` / `sync` / `model` / `put` / `export` / `mkdir` / `mv` / `rm`），UI 不直接读库；唯一例外是诊断视图直接调只读内核 `Doctor.run()`——因为命令层在 warn/fail 时会抛错、拿不到报告，而驾驶舱必须把问题项显示出来（理由见 `docs/ui-v2-plan.md` §2.1） |
| 生命周期 | 空闲超时自动关闭进程，没有常驻后台的守护服务 |
| 页面资源 | 全部内嵌，CSP 为 `default-src 'self'`，不加载任何外部 CDN |
| 语音 | `/api/media/<ref>` 只做本机播放（不过出站闸门，留 `PLAY` 审计），`export` 仍按策略判定；录音只在用户点击后开始，切走视图立即关闭麦克风 |
| 网页归档入口 | `/api/write/archive` 走同一套 token + Host 校验；SSRF 判定在 `dsai/core/webarchive.py`——内网 / 本机 / 元数据端点 / 解析到内网的域名一律拒（HTTP 403），开关未开也 403 |
| 互联入口 | 上传的 bundle **只按形状落盘**：顶层四个清单文件 + `items/`、`proofs/` 下一层，其余（`../`、绝对路径、盘符、多级目录）一律忽略且不落盘；导入分两步，预览阶段不解密不落库；导出的 zip 用**一次性令牌**下载，取走即失效，服务停止时清理暂存目录与未取走的包；`no-reshare` 条目在导出前就被拦下并点名，闸门里还会再判一次 |

> **风险明示**：浏览器里渲染的就是**解密后的明文**。它没有离开本机，但离开了进程边界
> ——截图、录屏、共享窗口都会把它带出去。请在可信环境使用，**不要在共享屏幕或录屏时打开**。
> 这台机器上的其他程序本来就能读 `~/.dsai`，token 挡的是「别的网页/别的站点」，不是本机进程。
> 写操作会**真实改动本机加密库**：`rm` 是即时销毁、不可恢复；下载会生成明文临时文件
> （用完即删，但同机进程在窗口期内可读）。二次确认防的是误操作，不防本机恶意程序。

> 同理，`preview` 命令（UI 的文本预览走它）属**内部端口**：人看自己屏幕上的内容，不经过
> `EgressGate`，但你可以在 `egress log` 里看到 `PREVIEW` 的访问足迹（`egress_log` 记录的是
> 出站，`access_log` 记录的是本机读）。

---

### 13. 提炼层：问答 / 实体 / 回顾

v0.8.0 起，数据不只是「存着」，还能被问、被串、被回顾。三块能力都有命令，
Web UI 里也有对应的「问答」页。

**问答：宁可不答，也不编**

```bash
dsai ask "腾讯那份合同的金额是多少"
dsai ask "上个月的体检报告结论" --top-k 12
dsai ask "合同" --no-llm          # 强制只检索，不调模型
dsai --json ask "合同金额"
```

- 召回三路：**实体**（问题里的词命中已知实体）、**关键词**（名称/标签/摘要）、**语义**（已存向量）。
  三路用 RRF 按名次融合——三路分数量纲不同，直接加权要靠调参凑，换个库就崩。
- 有本地模型才生成，且 prompt 里写明「只能依据资料、每句标 `[ref:xxxxxxxx]`」；
  **没有模型就只给检索结果 + 各条目自带摘要，一个字都不生成**（`mode: "retrieval"`）。
- 生成后做**回源审计**：答案里出现的 ref 必须在本次证据集合内，否则剔除并计入
  `unsupported_refs`；没有任何 ref 的句子单列进 `unattributed`。这不是「修好了」，是**诚实标记**。

```
💡 合同金额为 15 万元。 [ref:1ffe0f80]
   依据：
   · 合同金额为 15 万元。  ← 1ffe0f80
   ⚠️  1 个句子没有标注来源，请自行核对。
```

**实体与关系：先有规则，才谈得上纠正**

```bash
dsai entity extract              # 补抽未抽取的条目（put/import 已自动抽过）
dsai entity extract --all        # 全量重抽（人工纠正不会被抹掉）
dsai entity list --kind 组织
dsai entity show 腾讯科技有限公司  # 提及它的条目 + 共现实体 + 显式引用
dsai entity related 张伟
dsai entity graph --min-shared 2 # 全局最强共现关系
dsai entity correct <ref> --add 李娜:人 --remove 无关实体 --note "补录经办人"
dsai entity corrections          # 纠正留痕
```

抽四类：**组织**（带机构后缀）、**金额**（带币种/单位，`1.5万元` 与 `¥15000` 归一为同一实体）、
**日期**（ISO / 中文写法统一，无年份的只记 `--12-07`，**不猜年份**）、
**人名**（只认「姓名 + 职务/称谓」强模式）。

> **为什么用规则不用模型**：抽取结果是要给人纠正的。模型抽错时用户看不出「为什么这算人名」，
> 换个模型版本整张实体表还会漂移。规则确定、可解释、可复现。

> **关系是派生的，不物化**：共现 = 「两个实体出现在同一批条目里」，由 `item_entities` 自连接
> 聚合得出；显式边 = 正文里写下的 `ref:<8+hex>`。物化成边表后，删条目、重抽、纠正都要同步维护，
> 漏一处就是幽灵关系。

纠正的两条硬规则：**加**的关系标 `manual`，重抽只清 `rule` 不清 `manual`；
**删**的关系写进 `entity_exclusions`，否则下次重抽原样加回——「改了也白改」比「不能改」更伤人。

**周期回顾：只看增量**

```bash
dsai review --week                    # 最近 7 天
dsai review --month --out 月报.md     # 最近 30 天，导出 Markdown
dsai review --days 3
```

报告含：新增条数与大小、分类/目录分布、新出现实体、最强关系、窗口内敏感条目、
读得最多的条目、知识库概览。窗口是**滚动**的（7/30/90 天），不是自然周月——
自然月在月初跑几乎全空。

> 「最强关系」标注为**当前值、不受窗口限制**：共现关系是派生数据，没有时间戳，
> 假装它有增量就是编数字。

**边界（不假装做到）**

- 人名只覆盖「姓名 + 职务」；「张伟说他明天来」这类散落人名不抽。
- 机构只覆盖带后缀的写法；「腾讯」不会自动合并到「腾讯科技有限公司」。
- 相对时间（「上周」「三个月前」）不抽——没有基准日就是不猜。
- 语义通道依赖写入时已存向量；没有向量的库该通道为空，不会静默退化成全库。
- 回源审计能拦住**假引用**，拦不住「引用对但结论错」——后者仍需人核对。

---

### 14. 多档案 · 设置 · AI 会话 · 网页归档 · 互联 · 语音（v3 P1–P5a）

前三个完全在**主权域**内——不新增任何出站路径；网页归档是系统里
第一个**用户可控的入站连接**，所以它的重点不是「能抓到」，而是「抓取器不能变成打内网的跳板」；
互联则是既有 M8 协议的可视化，只把「谁给的、给谁、能不能转发」摆到台面上。
语音是唯一涉及生物特征的数据，所以它的问题不是「能不能录」，而是「录下来之后
还能不能管住」。

**多档案：一台机器多个互不可见的库**

```bash
dsai profile list
dsai profile new work          # 独立主密钥、独立保险库、独立 DID
dsai profile switch work       # 下次启动生效；切换必须重新输密码
dsai --profile work ls /       # 单次命令指定档案
dsai profile remove work --yes # 先逐条销毁，再覆写删目录
```

- 默认档案就是 `~/.dsai` 本身，**不迁移**——升级零感知
- 命名档案在 `~/.dsai/profiles/<slug>/`
- **零共享**：没有跨档案引用、搜索或凭证复用。档案边界 = 主密钥边界
- `--profile` 指向不存在的档案会**报错而不是自动新建**——否则拼错名字会静默产生一个空库，用户以为数据丢了
- 删档案顺序是硬约束：先 `rm` 逐条销毁（写墓碑），**再**删目录。反了会留下「目录没了、密文还在」的孤儿数据

**设置：三档，危险度递增**

| 档位 | 项 | 保护 |
|---|---|---|
| 常规 | 主题、每页条数、时间格式、默认落地页、推理模式 | 无 |
| 安全 | 空闲退出、明文预览开关、**新条目出站下限** | 需主密码 |
| 互联 | 网页归档开关、模型源 | 需主密码 |

两条硬规则：

- **新条目出站下限只能往严改**（`open → gated → never`），且它是**下限**不是默认档：
  默认值 `open` 表示不额外加严，新条目仍按分类定档（公开内容 `open`、其余 `gated`）；
  选 `gated`/`never` 才会把新条目整体抬严。一键放宽会让新条目整体变得更可外传；
  要放宽必须用 `egress policy <ref>` 逐条改。
- **显式 `--policy` 优先于下限**：下限说的是「没说的时候怎么算」，`--policy` 说的是
  「这一条我要这样」。显式值比下限更松时终端会打一行提示，不会静默覆盖你的选择。
- **未知键直接拒绝**，不做宽松合并——拼错的键不会静默写进存储然后永远不生效。

**AI 会话：会话即条目**

```bash
dsai session new 产品讨论
dsai chat /会话/20261208-2215-产品讨论 "把上次的预算结论整理一下"
```

一条消息的路径是固定的：正文写成临时文件 → 命令层 `put` 变成加密条目 → **才**送给本地模型 → 回复同样落库。所以：

- 会话能 `rm` 即时销毁（三次覆写，不降级）
- 会话随库同步（它是普通条目，不是特殊数据）
- 会话在审计里看得见（`put` 本来就记 `CREATE`）
- `never` 档条目也能安全参与对话——推理全在本机，不出机

模型未就绪时**不编答案**：返回 `mode: "rules"` 并明确说明「规则模式，无法生成」，附上装模型的命令。当前能力边界要说清：**文字有本地模型支持；语音/图片/视频目前只做附件存储，不做理解**——仓库里没有 ASR，也没有视觉模型。

**网页归档：只抓正文，不当浏览器用（v3 P3）**

```bash
dsai settings set interconnect.archive_enabled=true   # 先开开关（互联档，需主密码）
dsai archive https://example.com/post                 # 抓正文 → 存成普通加密条目
dsai archive https://example.com/post --path /资料 --policy never
```

- 产物就是**普通条目**：可搜索、可 `rm` 即时销毁、可同步、有 `CREATE` 与 `ARCHIVE` 审计。
  不存在「只在浏览器缓存里」的第三态数据
- 来源 URL、抓取时间、标题写在正文头部（导出/迁移都不丢出处）；审计只记 host，
  **不记完整 URL**——路径与查询串里常有 token
- 策略默认按分类走（一般是 `gated`）；`--policy never` 让它连密文都不出机
- **SSRF 防护是硬要求**，不是加分项：

| 规则 | 行为 |
|---|---|
| 协议 | 只允许 `http` / `https`；`file:` / `ftp:` / `javascript:` / `data:` 一律拒 |
| 目标 | 拒绝回环、私有网段、链路本地（含 `169.254.169.254` 云元数据端点）、CGNAT、IPv6 私有段、IPv4 映射地址 |
| DNS | 解析后**对每个 IP 二次校验**；只要有一条落在禁区就整体拒绝（不是挑一个能用的） |
| 建连 | **用校验过的 IP 建 TCP**，Host 头与 TLS SNI/证书仍按域名——堵住「校验时是公网、连接时变 127.0.0.1」的 rebinding 窗口 |
| 重定向 | 最多 3 次，**每一跳都重新校验** |
| 请求头 | 不发 Cookie、不 Referer、不 Authorization；UA 只有工具名 |
| 体积/时间 | 响应 ≤ 5MB（超出截断并标记）、连接与读取各 15s |
| 内容 | 不执行 JS，只提取正文；非文本类型（PDF/图片/压缩包）直接拒 |

明确不做：通用浏览器、多标签、登录态、JS 渲染、视频流、图片下载。所以对 SPA 站点
只能拿到骨架文本——这是要如实告知的限制，不是待修 bug。

**互联 UI（v3 P4）**

界面不新增协议，只把 M8 已有的三端口、bundle 与凭证搬到页面上。三条判定：

- **导入分两步**：先上传 → 校验清单 → **显示来源 / 条数 / 用途 / 是否禁止再分发**，
  再点「确认导入」。预览阶段不解密、不落库——`import_bundle` 一跑完明文就已经在内存里了，
  不能让人在还没看清是谁给的东西时就已经收下
- **`no-reshare` 是硬拒**：选中的条目里只要有一条带这个标签，导出直接失败，并把**具体哪几条**
  列出来，页面只提供「把这几个移出选择」，不提供「仍然继续」
- **凭证只能撤销，不能签发**：签发是放宽方向、撤销是收紧方向，这个不对称是故意的。
  撤销还要再输一次凭证 ID 前 8 位；撤销**本机台账里没有的**凭证会返回 404 而不是「成功」——
  手打一个不存在的 ID 然后看到已撤销，比报错危险得多

产物的处理也是硬的：导入落到 `/ingress/<来源 did8>`、策略固定 `gated`、标签带 `no-reshare`
（对方声称「可公开」不算数）；导出的 zip 用**一次性令牌**下载，取走即失效，服务停止时
暂存目录与未取走的包一并清理。上传的每个文件按**形状白名单**落盘（顶层四个清单文件 +
`items/` `proofs/` 下一层），`../`、绝对路径、盘符、多级目录一律忽略。

**语音（v3 P5a）**

浏览器里直接录，录完就是一条普通加密条目——和别的条目一样可播、可销毁、可同步、可定档。
这条链路**全程不联网**：不进模型、不上传、不调用任何外部服务。

三种容器能进来：`wav` / `flac` / `m4a`。**MP3 与 OGG 明确拒绝**并给出转换命令，
理由不是偷懒：这两者的时长要靠帧扫描或文件尾的 granule 位置推，边角情况多
（VBR 无 Xing 头、截断帧、ID3 干扰），写错的一个方向就是**错误接受超长音频**，
那上限就形同虚设。WAV/FLAC/M4A 的时长都在文件头里，纯字节解析就能确定，且**不解码**——
不解码就没有解码器的攻击面。

四条判断：

- **上限在服务端**。单条 600 秒（10 分钟）由 `audio.check_limit()` 执行；页面上的倒计时
  只是体验，删掉那段 JS 照样拒。
- **能播 ≠ 能导出**。`never` 档的语音**能播**（本机读取，与 `preview` 同语义），
  但 `export` 仍 403。若把「不能出站」理解成「不能听」，用户只能把语音存成 `gated` 才敢用，
  等于把最严的那一档逼成摆设。
- **不自动给 `never`**。声纹确实不可脱敏（文本里的号码可以打码，声音不行），
  但 `never` 的代价——连密文都出不了本机、不参与同步——必须由人明确承担。
  `default_policy()` 的注释就是这么写的，语音不例外：默认 `gated`，要更严请显式选。
- **`--mask` 对语音直接报错**。把号码换成 `***` 叫脱敏，把声音换掉叫变声，
  两者不是一回事。与其生成一份「看起来脱敏了、其实还是原声」的副本，不如拒绝。

录音用 AudioWorklet 采 PCM 而不是 MediaRecorder：后者给的是 webm/opus，服务端要算时长
就得先解码。采集端直接出 16kHz WAV，服务端读 44 字节头就知道时长。
Worklet 必须从 `/audio-worklet.js` **同源**加载——CSP 是 `script-src 'self'`，
`blob:` 会被拦；放宽 CSP 去迁就它等于把整个界面的 XSS 防线拆掉。

**联网数据规则**（模型下载是系统里唯二的联网动作）

| 动作 | 带出去什么 | 说明 |
|---|---|---|
| 模型下载 | URL + `User-Agent: dsai-os` | 不带 ref、不带条目统计、不带 DID、不带 Cookie。镜像与代理只看得到「某个 IP 在某个时刻取了哪个模型文件」 |
| 走代理 | `DSAI_PROXY` > `HTTPS_PROXY`/`HTTP_PROXY` > `ALL_PROXY` | 显式支持；**`DSAI_PROXY` 设为空串表示显式直连**——「我不想走代理」和「我没配代理」是两件事 |
| 语音 | 什么都不带 | 不进模型、不联网、不上传 |

`webarchive` **明确不走代理**：让代理自己解析域名，会把「TCP 连已校验的 IP」这条防护拆掉，
rebinding 窗口就重新打开了。要抓网页就别挂代理，要挂代理就别指望 SSRF 防护还成立。

**本版不做转写。** 语音识别需要另一个模型与另一套依赖（`faster-whisper` 那类会带进
CTranslate2 与 PyAV 两个原生库，三平台发布物体积、CI 与「pip 三行装完」的承诺都要重估），
所以它被单独拆成 P5b。界面上直接写明这一点，而不是留一个转不动的按钮。


## 命令参考

```
基础操作
  put <文件> [schema] [--path 目录] [--name 名称] [--policy open|gated|never] [--mask]
                          存入文件（自动分类 + 摘要 + 标签，保留文件名/类型/目录）
  get <引用> [--out 路径]  读取解密数据（--out 落盘并恢复原名与扩展名）
  ls [目录|类型] [--sensitive]  列出数据（/ 开头为目录视图；裸词按类型过滤）
  rm <引用>               安全删除（3次覆写）
  inspect <引用>          单条完整元数据（含可预览性与审计足迹）
  preview <引用> [--bytes N]  查看文本内容（本机预览，二进制不预览）
  timeline [--limit N] [--days N]  按入库日期分组的时间线
  ui [--port 0] [--idle 30] [--token auto] [--no-browser]
                          本机驾驶舱（仅 127.0.0.1，一次性令牌，受控写入）

档案（多身份）
  profile list            列出本机档案与当前档案
  profile new <名字>      新建档案（独立主密钥与保险库，需设置密码）
  profile switch <名字>   切换当前档案（下次启动生效，切换必须重新解锁）
  profile rename <旧> <新>  改档案名
  profile remove <名字> --yes [--force]
                          删除档案：先逐条密码学销毁，再覆写删目录
  --profile <名字>        全局开关：本次命令作用于指定档案

设置（加密存储，三档）
  settings list           按 常规 / 安全 / 互联 三档列出
  settings get <键>       读单个键
  settings set k=v [...]  写（安全与互联档需主密码；新条目出站下限只往严改）

AI 会话（会话即条目）
  session list            列出会话
  session new [标题]      新建会话（虚拟目录）
  session show <路径>     读会话内容
  chat <路径> <消息>      一轮对话；消息与回复都成为加密条目
  chat --rules <路径> <消息>  强制规则模式（不生成，只说明状态）

网页归档（v3 P3，入站）
  archive <url> [--path 目录] [--name 名称] [--policy open|gated|never]
                          抓网页正文存为加密条目；内网/本机/元数据端点一律拒（退出码 6）
                          需先开互联开关：settings set interconnect.archive_enabled=true

导入与目录
  import <路径> [--into 目录] [--flat] [--include-hidden] [--yes]
                          批量递归导入（内容指纹去重，默认先出预览报告再确认）
  mkdir <目录> [...]      创建虚拟目录（自动建祖先）
  mv <引用|目录> <目标>    移动/改名（目标是已有目录则搬入，否则末段视为新名）
  paths                   列出全部虚拟目录
  
搜索与AI
  search <关键词> [--limit N]  搜索（启用本地 embedding 后为语义检索，附 score）
  classify <文本>         测试 AI 分类能力
  summarize <引用>        查看某条数据的摘要
  mask <引用> [输出路径]   脱敏导出（身份证/手机号/银行卡等打码）
  analyze                 深度分析（跨条目关联，可解释报告，含血缘）
  ask <问题> [--top-k N] [--no-llm]
                          知识库问答（实体+关键词+语义混合召回；无模型时只检索）
  entity extract|list|show|related|graph|correct|corrections
                          实体抽取（组织/金额/日期/人名）与关系查询、人工纠正
  review [--week|--month|--quarter] [--days N] [--out 路径.md]
                          周期回顾（增量摘要，可导出 Markdown）
  insights                个性化洞察（主动建议，可回源）
  model update               按当前能力阶梯补齐模型（联网，过出站闸门）
  model list/status          模型清单与就绪状态
  model export <名称...> --out <zip|目录> [--force]  打离线包（本地 IO，不出站）
  model import <zip|目录> [--force]  导离线包（sha256 校验后安装，全程不出站）
  llm status              本地 LLM 后端状态（神经/规则兜底）
  stats                   数据资产统计

成长期管理
  audit [条数]            查看访问审计日志（谁在何时读了什么）
  monitor                 数据监控报告（规模/访问/敏感/重复）
  sec write/daily/weekly  安全评估（写入时/每日异常/每周报告）
  dedup                   检测疑似重复数据
  acl grant/revoke/list/check  权限分级管理（谁可读/可写）

出站策略（数据怎么离开本机）
  egress policy [引用] [open|gated|never]  查看概览 / 查看单条 / 改档
  egress cap issue [--ttl 小时] [--limit 次] [--aud DID]
                          签发设备凭证（同身份多设备同步；闸门不代发）
  egress cap list         设备凭证状态 + 活跃 lease
  egress cap revoke <凭证ID>  撤销凭证
  egress log [条数]       出站审计（只存 ref 摘要，不含明文；放行与拒绝都记）
  trade export-bundle <引用...> --to <DID> --purpose <用途> --cap <凭证文件> [--out 目录] [--no-reshare]
                          按凭证披露规格导出受限视图 bundle（须 channel=offline）
  trade inspect-bundle <目录>  只读校验清单摘要与条目（不解密、不动库）
  trade import-bundle <目录>   验包→解密→入站复核→隔离落库 /ingress/<did8>
  export <引用> [路径]    单条导出（过策略判定 + 留痕；never 档拒绝，退出码 6）
  export --tree <目录> [--from /子目录]   按虚拟目录还原真实目录树（跳过 never 并报出）
  export --flat <目录>    全部平铺导出

授权与共享
  cap issue <did> <res> [选项]  签发授权凭证（共享不失去主权）
  cap verify <json|文件>        校验凭证
  cap revoke <凭证id>           撤销凭证（整链失效）
  cap list-revoked              列出已撤销凭证

网络双活与密钥分片
  key split [--out 目录]        主密钥分片（2/3 门限，口令保护，文件+二维码）
  key recover <分片1> <分片2>   用任意 2 份分片恢复主密钥并重建身份
  sync push [--remote 路径] [--prune]  合并同步：上传密文 + 加密清单（退避重试 + 分块续传 + 版本向量 + 回滚；只由墓碑删远端）
  sync pull [--remote 路径]     合并拉取（远端更新覆盖本地、本地更新保留、墓碑落地删除）
  sync status [--remote 路径]   对比本地与远端（ahead/behind + 版本向量 + 写入设备 + 墓碑 + 冲突）
  sync conflicts [--keep ID|--drop ID]  查看/处理并发元数据冲突副本
  sync gc                       清理已被墓碑覆盖的本地密文文件

自愈（规则化自主执行，中低风险自动、高风险授权）
  heal check               存储一致性自检（孤儿密文/孤儿索引/长度漂移）
  heal run                 执行低风险自愈规则（孤儿密文清理、标签规范化），自动留痕
  heal log [条数]          查看自愈审计留痕
  heal rollback <id>       回滚某次自动执行（据快照恢复）
  heal rules               列出内置规则（风险/可回滚）

交易（授权使用，明文永不离开主权内核；无货币、不提供副本交易）
  trade price <引用>       数据价值评估（价值档，不是售价）
  trade review <引用> --type lease [--purpose X] [--ttl H] [--limit N] [--view JSON]
                           授权前合规审查（不合规退出 6）
  trade lease <引用> --to <DID> --purpose <用途> [--ttl H] [--limit N] [--terms 条款]
              [--view JSON] [--channel online|offline] [--save 文件]
                           签发授权凭证（用途非法退出 2；条款 reciprocal/attribution/grant/none；
                           --view 披露规格 ViewSpec；--channel 决定在线交付或离线受限视图 bundle）
  trade serve [--host H] [--port P] [--lan] [--ttl 秒] [--once]
                           临时开在线交付端点（默认仅回环 127.0.0.1；--lan 才绑 0.0.0.0）
  trade fetch <URL> --cap <凭证文件> [--view JSON] [--out 结果文件] [--timeout 秒]
                           买方持凭证请求一次在线交付（被拒退出 6；端点不可达退出 1；撤销即失效）
  trade envelope export|import|peek ...  交易信封（listing/demand/match 签名信封；验签导入）
  trade directory serve|status|publish|browse|refer|deal|deals ...
                           自托管授权撮合目录（只收元数据与摘要、只做条件引荐、无价格/资金入口；默认仅回环）
  trade anonymize <引用>    生成脱敏结果 + 重标识风险报告（披露控制）
  trade revoke <凭证ID>     撤销授权凭证（本机无此凭证退出 6）
  trade leases              查看活跃授权
  trade market offer|offers|withdraw|demand|demands|match|accept|deals|demo
                           挂牌/需求/条件相容匹配/成交（返回全部不排序；无价格）
  trade broker demo         交易编排器演示（预检→审查→挂牌→匹配→凭证→成交）
  trade fed demo|serve|fetch|aggregate
                           跨设备联邦：serve 临时端点（默认仅回环；只返回权重与样本数），
                           fetch 持 modeling/training 凭证取更新，aggregate 聚合多方更新
                           （披露阈值 min_group ≥ 20，样本不足拒绝输出）

消亡（冷数据识别 / 遗忘建议 / 冷归档 / 不可逆销毁，遗忘权）
  oblivion scan              扫描冷数据（连续 180 天未访问）
  oblivion mark <引用>       标记冷数据（进入 cold 态）
  oblivion suggest           遗忘建议（冷数据 + 低价值 + 无活跃授权，可追溯）
  oblivion archive <引用> [--yes]  冷归档（密文打包，本地+网络冷存储，须 --yes）
  oblivion restore <引用> [--yes]  从归档恢复（须 --yes）
  oblivion archives          列出冷归档
  oblivion obliterate <引用> [--reason 理由] [--yes]  端到端遗忘（清理依赖 + 不可逆销毁）
  oblivion destroy <引用> [--reason 理由] [--yes]  不可逆销毁（高风险，须 --yes 二次确认）
  oblivion tombstones [条数] 查看删除审计（指纹留痕，不存原文）

系统
  export <引用> [路径]    单条导出（有原名则恢复原名与扩展名）
  export --tree <目录> [--from /子目录]  按虚拟目录还原真实目录树
  export --flat <目录>    全部平铺到一个目录
  doctor [--json]         环境与保险箱自检（登录前可运行；0/5/1）
  debug --system-info     系统信息
  help                    显示帮助
  quit                    安全退出（锁定保险箱）
```

---

## 数据存储结构

```
~/.dsai/                    # 用户数据主目录
├── .keys/
│   └── identity.json        # 加密身份（DID + Ed25519 私钥加密存储）
├── .meta/
│   ├── vault.enc            # 保险箱元数据（加密）
│   ├── index.db             # SQLite 索引（明文元数据：ref/分类/标签/摘要/访问计数/PII 类型/名称/类型/目录/出站策略/版本三列；含 egress_log 审计表、sync_tombstones 墓碑、sync_conflicts 冲突副本、提炼层六表：entities / item_entities / item_refs / entity_corrections / entity_extracted / entity_exclusions）
│   ├── acl.json             # 本地权限分级 ACL（所有者私有策略）
│   ├── revocations.json     # 已撤销凭证注册表（跨实例按 mtime 自动重载）
│   ├── usage.json           # 凭证使用次数计数（lease 限次）
│   ├── egress-device-cap.json  # 设备凭证（同身份多设备同步用；只能由用户签发）
│   └── leases.json          # 交易 lease 台账（签发 → 使用 → 撤销）
├── .rules/
│   └── classification.json  # 用户自定义分类规则
└── raw/                     # 原始数据（全部加密）
    ├── a3/                  # 按哈希前2字节分目录
    │   └── f2b8...e7d9    # 加密数据文件
    └── b8/
        └── c4d1...f3a2
```

**重要**：`.keys/identity.json` 是恢复账号的唯一凭证，建议备份到离线存储（U盘、纸质密码）。

---

## 安全设计

```
┌─────────────────────────────────────────┐
│  威胁模型            当前措施              │
├─────────────────────────────────────────┤
│  远端直接读正文      条目与清单都加密       │
│  密码破解            PBKDF2 50万次迭代     │
│  单点密钥丢失        离线 Shamir 2/3 分片   │
│  本地密文篡改        AES-GCM 认证 + 完整性检查 │
│  越权访问            凭证校验 + 本地 ACL + 审计 │
│  数据外流            三档策略 + 凭证层        │
│  转发失控            入站 no-reshare 硬拦截  │
└─────────────────────────────────────────┘
```

**当前边界（v1.0）**：
- ❌ 不防已失陷的操作系统、恶意管理员或物理内存取证
- ❌ 不提供匿名网络、流量混淆或操作系统级沙箱
- ❌ 不保证 SSD 物理不可恢复擦除；导出与对方副本不受本地 `rm` 控制
- ❌ 尚无第三方安全审计 / 形式化验证；`SECURITY.md` 中相关项仍是规划

**网页归档的边界**（v3 P3）：
- ✅ 归档目标被拦在内网之外（含云元数据端点、解析到内网的域名、每次重定向重校验）
- ❌ 不等于「抓取的内容可信」：正文照原样入库，钓鱼页/误导页的文本也是文本
- ❌ 不执行 JS，SPA 站点只拿到骨架；图片/视频/附件不下载
- ❌ 抓取行为本身会暴露「本机在何时访问了哪个域名」给对端与网络路径

**互联的边界**（v3 P4）：
- ✅ `no-reshare` 条目进不了 bundle（导出前点名拒绝，闸门里再判一次）
- ✅ 导入必须两步确认，落库策略固定 `gated`，被隔离到 `/ingress/<来源>`
- ✅ 上传的 bundle 只按形状白名单落盘；导出包用一次性令牌，停止即清理
- ❌ 撤销只在本机生效：对方手里那张凭证在别的实现里是否作废，取决于对方查不查撤销表
- ❌ 页面不签发凭证（只在终端签发）；不提供「导入后自动去掉 no-reshare」的快捷方式

**语音的边界**（v3 P5a）：
- ✅ 采集、入库、播放全程不联网；音频是普通加密条目，享受同一套销毁与同步语义
- ✅ 10 分钟上限由服务端执行，不看前端脸色；超限直接拒收
- ✅ `never` 档语音能播不能导出——本地听是「看自己屏幕」，`export` 才是出站
- ❌ 声纹**无法脱敏**：音频一旦导出，说话人身份就跟着走了。这不是待修 bug，是这类数据的性质
- ❌ 不支持 MP3 / OGG（时长无法确定性计算，宁可拒绝）；不支持视频音轨
- ❌ 不做转写（P5b）：没有 ASR 引擎，也没有本地识别能力
- ❌ 播放仍在浏览器里发生：本机恶意进程、录屏、共享窗口都能把它带出去
- ❌ `never` 档语音不参与同步——这是 `never` 的定义，不是缺陷

完整口径见 [`docs/security-boundary-facts.md`](docs/security-boundary-facts.md)——
每条主张都标为「代码强制 / 有条件成立 / 不成立」，并有验证方式。

---

## v1.0 功能边界

| 档位 | 功能 |
|------|------|
| **已实现** | AES-256-GCM 加密存储、虚拟目录与内容指纹去重、中文 PII 检测与脱敏、访问审计、授权凭证（签发/校验/委托链/撤销/次数上限）、ACL、出站三档策略与凭证层、三端口、跨身份 bundle、提炼层实体关系与问答、规则化自愈、同步失败恢复、密文同步与冲突检测、冷归档/不可逆销毁、本地 LLM 与语义检索、只读本地 Web UI、`dsai doctor`、跨平台自带运行时 |
| **边界内可选** | 本地模型离线包；把内置远端目录放到自己控制的挂载/同步目录 |
| **不在 v1.0 保证内** | 内置对象存储/WebDAV 客户端、平台代码签名/公证、第三方审计、跨设备撤销同步、`no-reshare` 对其他实现的强制、物理介质高保证擦除、匿名网络 |

> 历史阶段边界见 `docs/growth-phase-boundary.md` 等文档；当前能力以本节与事实表为准。

---

## 进化路线图

```
种子期 ──────► 成长期 ──────► 成熟期 ──────► 自愈期 ──────► 交易期 ──────► 消亡期
v0.1.0        v0.2.0        v0.5.0        v0.6.0        v0.8.0        v1.0
(已完成)      (已完成)      (已完成)      (已完成)      (已完成)      (已完成)

各阶段 AI 角色随数据增长而增强：
  🌱 规则分类      🌿 摘要/标签/去重/审计/监控   🌳 本地 LLM/语义搜索/深度分析
  🌱 初始加密      🌿 授权凭证体系（共享不失去主权）🌳 安全评估常态化/网络双活
  🌱 本地存储      🌿 跨平台自带运行时           🌳 纯 NumPy 推理（零原生运行时）
  → 成熟期：本地 LLM、语义搜索、深度分析、安全评估常态化、网络双活（见 docs/maturity-phase-boundary.md）
  → 自愈期（成熟期二期）：存储一致性自检、同步失败自恢复、规则化自主执行（见 docs/self-healing-phase-boundary.md）
  → 交易期（v2.0.0）：授权使用（无货币、无副本交易）、条件匹配与自托管撮合目录、在线交付/签名信封/受限视图 bundle、跨设备联邦（见 docs/trade-model.md、docs/trading-facts.md）
  → 消亡期：冷数据识别、遗忘建议、冷归档、不可逆销毁（见 docs/extinction-phase-boundary.md）
```

---

## 贡献与协议

**开源协议**：MIT 许可 + 项目原则（非许可条款）

```
项目原则（非许可条款）：
1. 你的数据永远属于你
2. 平台不拥有、不访问、不分析你的数据
3. AI 在你的设备上运行，不上传原始数据
4. 你可以随时导出、迁移、删除全部数据
```

**贡献代码**：
```bash
# 我们欢迎贡献，但请遵守：
# 1. 所有数据处理必须本地完成
# 2. 不引入任何云端依赖（可选同步除外）
# 3. 密码学实现需通过审计
```

---

## 常见问题

**Q: 忘记密码怎么办？**
> 成长期无恢复机制（设计如此）。请使用密码提示，或记录密码在离线安全处。后续阶段将支持 Shamir 秘密分片恢复。

**Q: 如何备份？**
> 复制整个 `~/.dsai` 目录到加密 U 盘或另一台设备。恢复时覆盖即可。

**Q: 能存多少数据？**
> 仅受磁盘空间限制。SQLite 索引在百万条目内性能良好。

**Q: 数据会泄露吗？**
> 只要密码强度足够，加密数据即使被复制也无法破解（AES-256-GCM）。授权访问需持有效凭证，且全程审计留痕。

**Q: 「内容寻址」真的能去重吗？**
> 不能靠 `ref` 去重。`ref = SHA256(密文)`，加密使用随机 nonce，相同明文会得到不同密文、不同 ref——这是刻意设计（密文哈希不泄露明文指纹）。成长期已引入精确内容去重：用 `HMAC-SHA256(master_key, 明文)` 作为内容指纹（密钥化而非裸哈希，低熵数据不可被字典攻击），相同明文 → 相同指纹，可精确判定重复；`dedup` 现区分「精确重复」与「疑似重复」。详见 `docs/growth-phase-boundary.md`。

**Q: 如何升级到成熟期？**
> 成熟期能力（本地 LLM、语义搜索、网络同步）随版本演进逐步解锁，数据无需迁移、原地升级。

**Q: 如何运行测试？Windows 上偶发崩溃怎么办？**
> `./venv/Scripts/python.exe -m pytest -q`。后端可用性探测用 `importlib.util.find_spec`（只查模块规格、不加载原生 DLL），因此 onnxruntime / llama.cpp 未安装或 DLL 异常时不会拖垮测试进程——探测与加载分离，真正的 DLL 加载推迟到模型实际使用时。若在同一会话反复运行导致 pytest 旧临时目录累积、被环境安全策略拦截（表现为收尾 EXIT=1 但测试全绿），可加 `--basetemp=<空目录>` 把临时目录固定到项目内（已 gitignore）。

**Q: 如何快速验收六阶段全套能力？**
> 运行 `./venv/Scripts/python.exe tests/smoke_cli.py`（独立脚本，不进 pytest 套件）。它在隔离临时目录里复用生产初始化路径，逐条跑种子期→成长期→成熟期→自愈期→交易期→消亡期→提炼层→闸门协议层→分发层共 83 条代表性 CLI 命令，覆盖交易全闭环、消亡期归档守卫/归档→恢复闭环、非交互退出码与墓碑跨设备传播、闸门凭证层与双身份 bundle 闭环、`doctor` 健康/缺密码/损坏可发现/JSON 包络，逐条打印 PASS/FAIL 并汇总。当前 83/83 全通过。

---

## 设计文档

| 文档 | 轴线 | 说明 |
|------|------|------|
| `docs/data-lifecycle-model.md` | 时间轴 | 六阶段生命周期模型（种子→成长→成熟→自愈→交易→消亡） |
| `docs/collaboration-model.md` | 主体轴 | 多用户协作：交互/衍生/变异/继承 |
| `docs/capability-spec.md` | 授权凭证 | 交易与协作交汇的「钥匙」 |
| `docs/egress-gate-spec.md` | **出站闸门** | 判定算法、凭证校验九步、拒绝码、审计字段——**按它可独立实现第二个闸门** |
| `docs/trade-protocol.md` | **交付协议** | `dsai-bundle/1` / `dsai-delivery/1` / `dsai-trade-envelope/1` / `dsai-directory/1` / `dsai-federation/1`：字段与**字节级测试向量**——按它可独立实现第二个导出/交付工具 |
| `docs/trade-model.md` | **交易模型** | 交易的对象是「一次可撤销、有上限、带披露规格的取用权」（V1.0） |
| `docs/trading-facts.md` | **交易期事实表** | 每行指到 `文件:函数`；代码强制 / 有条件成立 / 不成立 |
| `docs/trading-federation-boundary.md` | 阶段边界 | 跨设备联邦 `dsai-federation/1`（只传权重与样本数、披露阈值 `min_group ≥ 20`） |
| `docs/trading-directory-boundary.md` | 阶段边界 | 自托管授权撮合目录 `dsai-directory/1`（只存元数据与摘要、无价格入口） |
| `docs/security-boundary-facts.md` | **安全事实表** | 每条主张的状态、失效条件与验证方式；对外安全口径的事实源 |
| `docs/distribution.md` | **安装与分发** | 安装、升级、备份、PyPI 打包复现与包管理器状态 |
| `docs/site/index.html` | **文档站** | 纯静态、可离线打开；正文细节仍指向上述规范 |
| `docs/growth-phase-boundary.md` | 阶段边界 | 成长期功能边界定义 |
| `docs/maturity-phase-boundary.md` | 阶段边界 | 成熟期功能边界规划（本地 LLM/语义搜索/安全评估/网络双活） |
| `docs/self-healing-phase-boundary.md` | 阶段边界 | 自愈期（成熟期二期）功能边界规划（存储一致性自检/同步自恢复/规则化自主执行） |
| `docs/trading-phase-boundary.md` | 阶段边界 | 交易期功能边界（授权使用、不设货币、个人数据不可交易；V2.2） |
| `docs/trading-delivery-plan.md` | 交付规划 | 交易期六期（T1–T6）功能全集与版本表（V2.6，v2.0.0 含 T1–T6） |
| `docs/extinction-phase-boundary.md` | 阶段边界 | 消亡期功能边界规划（冷数据识别/遗忘建议/不可逆销毁） |

---

## 联系

- 代码仓库：https://github.com/jiubianjushi/DSAI-OS
- 问题反馈：Issues 区（请附 `dsai> monitor` 输出）

---

```
┌─────────────────────────────────────────┐
│                                         │
│   你的数据，你的 AI，你的主权。            │
│                                         │
│   从一颗种子开始，                       │
│   长成属于你的数字森林。                   │
│                                         │
│              🌱 → 🌿 → 🌸 → 🍎           │
│                                         │
└─────────────────────────────────────────┘
```

**DSAI-OS 成熟期 v2.0.0 | 2026-12-19**
