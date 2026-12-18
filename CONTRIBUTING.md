# 贡献指南 — DSAI-OS 成长期

> **贡献代码之前，请先理解数据主权的含义**

---

## 核心原则

```
┌─────────────────────────────────────────┐
│  所有贡献必须遵守数据主权第一原则          │
│                                         │
│  1. 用户数据不出设备（除非用户明确授权）      │
│  2. 加密在本地完成（无云端密钥托管）         │
│  3. AI 推理本地运行（不上传原始数据）         │
│  4. 开源可审计（所有密码学实现透明）         │
│  5. 无强制依赖（核心功能零网络依赖）          │
└─────────────────────────────────────────┘
```

违反以上原则的贡献将被直接拒绝，无论技术多优秀。

---

## 贡献类型

### 🐛 报告 Bug

```bash
# 提交 Issue 前，请运行：
dsai> stats
dsai> debug --system-info

# 在 Issue 中提供：
# 1. 操作系统版本
# 2. Python 版本
# 3. cryptography 库版本
# 4. 复现步骤（最小示例）
# 5. 错误日志（脱敏后）
```

**脱敏要求**：日志中如包含 DID、数据引用、文件路径，请替换为占位符。

### 💡 功能建议

**当前阶段：交易期**（六阶段的种子 / 成长 / 成熟 / 自愈四期代码层已完成，消亡期 DoD 8/8）。主线是 `docs/trading-delivery-plan.md` 的 T1–T6：

- **T1 语义矫正**（已落地）—— 去货币（无钻/无对价金额）、去 `copy`（个人数据不可交易）、分类矩阵强制。**只做减法，不发版**；
- **T2 契约收口**、**T3 交易界面**（已落地）—— 把已有能力接到 `--json` / 退出码 6 与界面上；
- **T4 双主体链路**（已落地）—— 两台机器之间跑通一次授权，交付的是结果而非条目字节；
- **T5 撮合目录**（已落地）—— 首个服务端组件，**自托管**的授权撮合目录（默认回环、`--lan` 仅信任局域网）：不定价、不托管资金、不存正文、只认签名信封；边界与风险 1 回答见 `docs/trading-directory-boundary.md`；
- **T6 隐私计算产品化**（已落地）—— 跨设备联邦 `dsai-federation/1`（默认回环、`--lan` 仅信任局域网），只传 `{weights, bias, n}`、夹带原始字段即拒；披露阈值 `min_group ≥ 20`；握手复用 lease 授权校验；边界见 `docs/trading-federation-boundary.md`。

**提交交易相关代码前请先读 `docs/trade-model.md`、`trading-delivery-plan.md` §1 与 §7**：本产品**不设货币**、**个人数据不可交易**（`copy` 已作废）、**授权交付的是结果不是数据**、`sensitive` 只出聚合与模型参数（不出逐条视图）。这四条是产品边界，不接受「先实现再讨论」。另注意 §11 列出的十处代码冲突——如果你动到它们，就是在 T1（或 T2）的范围内。

**改交易代码时最容易犯的三个错**（模型里各有一条不变式）：① 顺手加一个「按 ref 读字节」的后门（M1）；② 让调用方自己填 `classification`（M2）；③ 只校验「凭证能验签」而不校验「这次操作要求什么能力」（M6 / 冲突 #9）。

例外（成长期接受）：
- 安全修复
- 性能优化（不引入新依赖）
- 文档改进
- 测试覆盖
- 本地权限分级 ACL / 授权凭证的完善

### 🔧 代码贡献

#### 开发环境

```bash
# 克隆
git clone https://github.com/dsai-os/seed.git
cd seed

# 创建虚拟环境
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# 安装开发依赖
pip install -e ".[dev]"

# 运行测试
pytest tests/ -v --cov=dsai --cov-report=term-missing
```

#### 项目结构

```
dsai-os/
├── dsai/                    # 核心包
│   ├── core/                # 核心模块
│   │   ├── identity.py      # 身份管理（DID + Ed25519）
│   │   ├── did.py           # DID 与密钥工具
│   │   ├── vault.py         # 加密保险箱（含审计/监控/去重）
│   │   ├── udi.py           # 统一数据接口（含凭证/ACL 校验）
│   │   ├── capability.py    # 授权凭证（签发/验签/撤销/委托链）
│   │   └── acl.py           # 本地权限分级 ACL
│   ├── ai/                  # AI 模块
│   │   └── classifier.py    # 规则式分类器（成熟期升级本地 LLM）
│   ├── cli.py               # 命令行入口
│   └── __init__.py
├── tests/                   # 测试
│   ├── test_crypto.py       # 密码学 + 身份测试
│   ├── test_vault.py        # 保险箱测试
│   ├── test_udi.py          # 统一接口测试
│   ├── test_capability.py   # 授权凭证测试
│   ├── test_acl.py          # 权限分级 ACL 测试
│   ├── test_growth.py       # 成长期（审计/监控/去重/摘要）测试
│   └── test_cli.py          # 命令行入口测试
├── docs/                    # 设计文档
├── dsai.py                  # 兼容入口（python dsai.py）
├── setup.py
├── README.md
├── CONTRIBUTING.md           # 本文件
└── SECURITY.md             # 安全政策

> `storage/sync.py`（本地+网络增量同步）、`scripts/`（模糊测试）为成熟期预留，尚未落地。
```

#### 代码规范

```python
# Python 风格：PEP 8 + 严格类型提示

from typing import Optional, Iterator
from pathlib import Path

def encrypt_data(
    plaintext: bytes,
    key: bytes,
    associated_data: Optional[bytes] = None
) -> bytes:
    """
    加密数据。

    Args:
        plaintext: 待加密数据，最大 100MB
        key: 32 字节 AES 密钥
        associated_data: 附加认证数据（可选）

    Returns:
        加密后的数据（nonce + ciphertext + tag）

    Raises:
        ValueError: 密钥长度不正确
        OverflowError: 数据超过 100MB

    Security:
        使用 AES-256-GCM，nonce 随机生成，绝不重用
    """
    # 实现...
```

**强制要求**：
- 所有函数必须有类型提示
- 所有密码学函数必须有 `Security:` 文档
- 所有用户数据操作必须有审计日志
- 所有异常必须处理，禁止静默失败

#### 提交规范

```bash
# 提交信息格式
<type>(<scope>): <subject>

<body>

<footer>

# 示例
feat(crypto): 添加 ChaCha20-Poly1305 支持

为 ARM 设备提供比 AES-GCM 更快的加密选项。
基准测试显示在 Raspberry Pi 4 上提升 40%。

Security: nonce 使用 12 字节随机数，通过 os.urandom 生成
Closes #123
```

**类型**：
- `feat`: 新功能
- `fix`: 修复
- `sec`: 安全修复（优先处理）
- `perf`: 性能优化
- `docs`: 文档
- `test`: 测试
- `refactor`: 重构

**范围**：
- `crypto`: 密码学
- `vault`: 保险箱
- `udi`: 统一接口
- `ai`: AI 模块
- `cli`: 命令行

---

## 安全贡献特别流程

发现安全漏洞？**不要公开提交 Issue**。

```bash
# 1. 邮件发送至 358978726@qq.com
#    PGP 加密通道：规划中

# 2. 邮件内容：
#    - 漏洞描述
#    - 复现步骤
#    - 影响评估
#    - 建议修复（如有）

# 3. 等待回复（回复时限：规划中）

# 4. 协调披露时间线
```

详见 [SECURITY.md](SECURITY.md)

---

## 密码学贡献要求

任何修改密码学代码的贡献，必须通过：

```
┌─────────────────────────────────────────┐
│  1. 代码审查：至少 2 名维护者批准           │
│  2. 测试覆盖：100% 分支覆盖               │
│  3. 静态分析：bandit + semgrep 无告警      │
│  4. 模糊测试：100 万次随机输入无崩溃        │
│  5. 独立审计：重大变更需第三方密码学家审计    │
└─────────────────────────────────────────┘
```

---

## 测试要求

```python
# 测试模板：密码学函数

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

def test_encrypt_decrypt_roundtrip():
    """加密解密往返测试"""
    key = os.urandom(32)
    plaintext = b"hello, sovereign data"
    aad = b"associated data"

    # 加密
    ciphertext = encrypt_data(plaintext, key, aad)

    # 解密
    decrypted = decrypt_data(ciphertext, key, aad)

    assert decrypted == plaintext

def test_decrypt_with_wrong_key_fails():
    """错误密钥解密必须失败"""
    key = os.urandom(32)
    wrong_key = os.urandom(32)
    plaintext = b"secret"

    ciphertext = encrypt_data(plaintext, key)

    with pytest.raises(ValueError):
        decrypt_data(ciphertext, wrong_key)

def test_tampered_ciphertext_detected():
    """篡改密文必须被检测"""
    key = os.urandom(32)
    plaintext = b"important"

    ciphertext = bytearray(encrypt_data(plaintext, key))
    ciphertext[16] ^= 0xFF  # 篡改第 17 字节

    with pytest.raises(ValueError):
        decrypt_data(bytes(ciphertext), key)

def test_nonce_never_reused():
    """nonce 绝不重用（统计测试）"""
    key = os.urandom(32)
    nonces = set()

    for _ in range(1000):
        ct = encrypt_data(b"x", key)
        nonce = ct[:12]
        assert nonce not in nonces
        nonces.add(nonce)
```

---

## 文档贡献

```markdown
# 文档改进直接提交 PR，无需 Issue

接受范围：
- 翻译（需母语者审核）
- 教程（需测试步骤可复现）
- API 文档（需与代码同步）
- 安全指南（需维护者审核）

不接受：
- 商业推广
- 未经验证的安全建议
- 侵犯用户隐私的"技巧"
```

---

## 行为准则

```markdown
1. 尊重用户主权：不假设用户愿意分享数据
2. 尊重隐私：不在日志、测试中包含真实数据
3. 尊重多样性：技术讨论对所有人开放
4. 尊重时间：回复 Issue 不超过 7 天
```

违反者将被警告，严重者移除贡献权限。

---

## 维护者

| 模块 | 维护者 | DID |
|------|--------|-----|
| 密码学 | @crypto-lead | did:dsai:github:crypto-lead |
| 存储 | @storage-lead | did:dsai:github:storage-lead |
| AI | @ai-lead | did:dsai:github:ai-lead |
| 接口 | @api-lead | did:dsai:github:api-lead |

---

## 许可证

代码：MIT License

文档：CC BY-SA 4.0

**注意**：贡献即表示同意将代码授权为 MIT，不可撤销。

---

```
┌─────────────────────────────────────────┐
│                                         │
│   感谢贡献。                             │
│   每一行代码都在捍卫数据主权。              │
│                                         │
└─────────────────────────────────────────┘
```
