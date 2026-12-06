# DSAI-OS v0.6.0

> 数据主权 AI 操作系统 —— 从「能用」走向「能自动化、能进团队、能断网装」。

v0.5.2 修的是**不要替用户删备份**；v0.6.0 补的是**让它能被脚本调用、被多人共享、被离线部署**。
四块能力（M1–M4）已全部落地，另有 M5 收尾：版本号、三平台二进制、官方离线包。

---

## 本版做了什么

### M1 非交互入口（F1）

`dsai` 不再只能是交互式 REPL。任意命令可直接在 shell 里跑，`--json` 输出可解析结构，退出码是契约而不是给人读的文本。

```bash
dsai --json stats
dsai --json ls /work --sensitive
DSAI_PASSWORD=... dsai --json --no-prompt search "合同"
```

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 通用错误 |
| 2 | 参数错误（含非交互下缺 `--yes`） |
| 3 | 数据不存在 / 引用无法解析 |
| 4 | 认证失败（含拿不到主密码） |
| 5 | 部分成功（批量有失败项） |
| 6 | 策略拒绝（`never` 档 / `--offline` / 域名不在白名单） |

- `--password-stdin`：密码从管道读，不落 argv、不进 shell history
- `--no-prompt`：非 tty 环境缺密码立即 `E_AUTH` 退出，**绝不挂起等输入**
- 12 条只读命令产出结构化数据：`ls` / `stats` / `get` / `search` / `summarize` / `audit` / `monitor` / `sec` / `llm status` / `model list` / `sync status` / `debug`

### M2 目录、文件与批量导入（F2–F4）

此前「入库即丢文件名」——`items` 表只有 ref 和分类，导回来是一堆 `export_<ref8>.bin`。

- `items` 补 `name` / `mime` / `path`（幂等迁移，旧条目回填 `/`）
- **虚拟目录**：`mkdir` / `mv` / `paths` / `ls /dir`，路径只是元数据投影，`ref` 与内容寻址不变
- **批量导入**：`import ~/Documents --into /work`，递归扫描、按内容指纹去重、先出 dry-run 报告再确认；跳过 `.git` / `node_modules` 等噪声目录
- **导出还原**：`export --tree <目录>` 按虚拟目录重建真实目录树；`get --out` 恢复原文件名与扩展名

实测：1000 个文件导入 24.5 秒（40.8 文件/秒），二次导入新增 0，导出往返字节级一致。

### M3 出站策略（F5）

数据离开本机这件事，第一次有了显式档位与审计。

| 档位 | 含义 | 谁设 |
|---|---|---|
| `open` | 可出站 | 按分类默认（`public` / `shareable`） |
| `gated` | 可出站，需留痕 | 按分类默认（其余，含带 PII 的 `sensitive`） |
| `never` | 连密文都不出本机 | **只能由用户显式设定**，迁移绝不自动给 |

收编了三个真实出站点：

- `export`：单条先判定再解密（`never` 档连明文都不读）；批量逐条跳过并报出，全被跳过才整体拒绝
- `sync push`：`never` 条目不上传、不进清单，并撤回远端历史密文
- `model update`：域名白名单在**每次发请求前**校验（白名单从模型注册表推导，不手写），拒绝不触发镜像回退

```bash
dsai egress policy                      # 概览
dsai egress policy <引用> never         # 改档
dsai egress log 20                      # 审计（只存 HMAC 摘要，不含明文 ref）
```

### M4 同步合并 + 模型离线包（F6–F7）

**同一身份双设备终于能真合并。** 新增 `sync_merge.py`，`plan()` 是纯函数，`push` / `pull` / `status` 共用同一套规则——两套优先级（push 本地优先、pull 远端优先）会让交替同步来回覆盖，而每次覆盖都像成功。

| 情形 | 结果 |
|---|---|
| 有墓碑且条目 `rev` 更高 | 条目复生（删完又改，以编辑为准） |
| 有墓碑，其余 | 移除（`墓碑 rev ≥ 条目 rev`） |
| 两侧都有 | `rev` → `updated_at` → `origin_device` 字典序小者胜 |
| 只在一侧有 | 保留，不推断成删除 |

- 删除的唯一权威是**墓碑**（`sync_tombstones`），`rm` 即时销毁并写墓碑，删除随同步传播
- 并发元数据冲突落 `sync_conflicts`，`sync conflicts --keep/--drop` 处理，**不静默丢弃**
- `sync gc` 清理已被墓碑覆盖的本地密文

**模型离线包**（全程不出站）：

```bash
dsai model export bge-small-zh --out ./models-zh-lite.zip   # 打包
dsai model import ./models-zh-lite.zip                      # 装包（sha256 校验后落盘）
```

包内 `MANIFEST.json` + `MANIFEST.sha256`，`sha256sum -c` 可独立复核；逐文件校验全过才写入，失败不留半新半旧目录；拒绝 `../` 与包内绝对路径。

---

## 下载

| 平台 | 文件 |
|---|---|
| Windows x64 | `dsai-windows-x64.exe` |
| macOS (Apple Silicon) | `dsai-macos-arm64` |
| Linux x64 | `dsai-linux-x64` |
| 模型离线包（可选） | `dsai-models-zh-lite.zip`（96 MB，bge-small-zh）<br>`dsai-models-qwen05.zip`（1.0 GB，qwen2.5-0.5b） |
| 校验 | `SHA256SUMS` |

```bash
sha256sum -c --ignore-missing SHA256SUMS   # 只校验已下载的文件
certutil -hashfile dsai-windows-x64.exe SHA256   # Windows 手工核对
chmod +x dsai-macos-arm64 dsai-linux-x64
```

## 断网安装三步

```bash
# 1. 拿到二进制与离线包（U 盘 / 内网共享 / Release 附件）
# 2. 校验
sha256sum -c SHA256SUMS
# 3. 装模型（不联网、不过出站闸门）
./dsai model import dsai-models-zh-lite.zip
./dsai model status bge-small-zh
```

## 升级须知（契约变更）

| 变更 | 旧行为 | 新行为 |
|---|---|---|
| `--offline model update` | 退出 1 | 退出 **6**（`E_OFFLINE`），提示改用 `model import` |
| `rm` | 只删本地 | 仍即时销毁，但**额外写同步墓碑**，删除随 `sync push` 传播 |
| `export` 产物名 | 一律 `export_<ref8>.bin` | 有原名时恢复原名与扩展名；旧条目仍退回旧命名 |
| 数据库 | — | 首次启动自动幂等迁移，新增 `name/mime/path/egress_policy/rev/updated_at/origin_device` 与三张新表，无需手工操作 |

## 已知边界（不假装已解决）

- **M3 没有凭证层**。`gated` 档放行但日志记 `enforced=0`、`reason_code=E_OK_UNENFORCED`；`enforced=1` 只出现在 `open` 档。所以「无凭证不放行」在 `gated` 上**尚未成立**，兑现点是 v0.9。那批 `enforced=0` 记录就是「当时确实没拦」的证据。
- **模型包只证明传输完整性**。`MANIFEST.sha256` 校验不通过就拒收，但它不等于「权重来自可信上游」——注册表已支持逐文件 `sha256` 字段（声明即强制），尚未逐文件固定。
- **只 push 不 pull 连推第二轮会被版本向量判 `stale`**。这是「先追平再发布」的设计，不是缺陷；正确节奏是 `pull → push`。
- **仍未收编的出站路径**：`get --out`（内部端口与出站端口要拆开处理）、`trade lease`（凭证层的上游）。清单见 `docs/delivery-roadmap.md` §5.8。
- `qwen2.5-1.5b` / `qwen2.5-7b` 权重未随 Release 附带，需要者用 `model update`（联网）或自行 `model export`。

## 验证

- 全量测试 **581 passed**（v0.5.2 基线 456，本版新增 125 项）
- CLI 冒烟 **67/67**（种子期→成长期→成熟期→自愈期→交易期→消亡期 + 非交互层 + 出站层 + 合并层）
- 双设备收敛实测：A 写 10 条、B 离线写 5 条 → 双方各 15 条；A 删 1 条 → B 拉取后同步消失；pull→push 交替五轮后 `(ref, rev, updated_at, name, path)` 逐项相等

## 下一站

v0.7.0 门面：`127.0.0.1` 只读 Web UI（复用命令层与 `EgressGate` 只读接口，**不允许 UI 直接读 vault**）。
v0.9.0：UDI 三端口拆分 + 凭证层，把 `gated` 真正收紧为「无凭证不放行」。

---

**完整变更**：`git log v0.5.2..v0.6.0`
**规划与实现说明**：`docs/delivery-roadmap.md`（V2.7）
