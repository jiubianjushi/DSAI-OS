# Web UI v2 规划：从只读看板到本机驾驶舱（含受控文件操作）

> 状态：规划已定稿，只读驾驶舱 + 受控写操作实现中
> 版本基线：v1.0.0
> 相关：`docs/delivery-roadmap.md` §3.3 / §6、`docs/security-boundary-facts.md`

> **v2.1 变更（安全边界演进）**：用户明确要求加入完整文件操作（put/import/get/export/mkdir/mv/rm），
> 并选择「二次确认 + 审计」。这推翻了路线图 D3/P18 的「Web UI v1 只读」决策——
> 但**不是回到无约束写入**，而是升级为「受控写入」：写端点走与读端点同一套 token + Host 校验，
> 叠加二次确认与命令层自带审计。原只读驾驶舱的其余不变式全部保留。详见 §8。

## 1. 为什么做

v0.7.0 的本地 Web UI 是**只读看板**：目录 / 时间线 / 问答 / 状态四个视图。
到 v1.0.0，命令层已经具备大量能力，但界面里**完全看不到**：

- 出站闸门凭证（`egress cap list`）
- 出站决策日志（`egress log`）
- 审计足迹（`audit`）
- 同步细节（远端 / 墓碑 / 冲突 / 版本向量）
- 环境自检（`doctor`）
- 知识实体与关系（`entity list` / `entity graph`）

用户被迫在浏览器和终端之间来回切换，才能回答"我现在安全吗、有没有要处理的问题"。
v2 的目标是把这些**已经存在、且本来就只读**的信号收拢到一屏，让本机状态一眼可辨。

**明确不做的事**：不做桌面 App、不开写操作、不暴露公网、不让 UI 解密或写入 vault。
路线图 §6 的 D3 / P18 决策（Web UI v1 只读，写操作 v2 再评估）在本版**继续维持**——
"更进一步"指的是信息架构与可读性，不是权限扩张。

## 2. 不变式（不可动摇）

| 不变式 | 实现 | 验证 |
|---|---|---|
| 只绑 loopback | `UiServer` 构造拒绝非 `127.0.0.1`/`localhost`，无外部绑定开关 | `test_cannot_bind_external_address` |
| 一次性 token | 进程内 `secrets.token_urlsafe(24)`，退出即失效，cookie 为 `HttpOnly; SameSite=Strict` | `test_index_sets_httponly_cookie_and_strips_token` |
| Host 校验 | `Host` 必须是 loopback，挡 DNS rebinding | `test_host_header_must_be_loopback` |
| 只读 | 只注册 `GET`/`HEAD`，其余 405 `E_READ_ONLY` | `test_read_only_rejects_writes` |
| 复用命令层 | 数据一律经 `DSAIOS._dispatch(..., capture=True)`；UI 不新开业务逻辑 | 新增 API 全部走 `_cmd()` |
| UI 不碰 vault 明文 | 不调用 `vault.get()`/`read()`；仅元数据端点经 `preview` 命令限长读取 | `test_inspect_exposes_preview_capability` |
| 资源自包含 | HTML/CSS/JS 仍是模块内字符串常量，无 CDN、无构建链 | `test_static_assets_are_self_contained` |

### 2.1 唯一的例外：`doctor`

`doctor` 是本版**唯一**不经 `_dispatch` 的视图，直接复用只读内核
`Doctor(app.identity, app.vault, app._egress_gate_or_none()).run()`。理由：

1. `_cmd_doctor` 在 `summary.warn > 0` 或 `fail > 0` 时**故意抛 `CliError`**（退出码 5 / 1），
   导致命令层拿不到报告本身。而驾驶舱恰恰需要把"有问题"的检查项显示出来——
   只显示健康、隐藏问题等于说谎。
2. `Doctor.run()` 是纯只读的：不写 `access_log`、不改 `access_count`、不代签设备凭证、
   不解密任何条目明文。它读的是环境变量、目录权限、计数与文件存在性，
   与"UI 不碰 vault 明文"的约束不冲突。
3. `doctor` 本来就设计为**未解锁也能跑**，是环境诊断而非数据读取。

边界：UI 只调 `Doctor.run()`，不得调用任何带修复语义的方法；这一例外仅限 doctor。

## 3. 信息架构

顶栏常驻：品牌 + 「本机驾驶舱」标识 + 全局搜索 + 安全状态徽章（只读 / 出站默认策略 / 版本）。

左侧分组导航，取代原来的四个平铺标签：

| 分组 | 视图 | 来源 | 状态 |
|---|---|---|---|
| — | 概览（落地页） | 聚合多个只读命令 | 新增 |
| 资料库 | 目录 / 时间线 / 搜索 | `ls` / `timeline` / `search` | 沿用 |
| 智能 | 问答 / 知识实体 | `ask` / `entity list` | 问答沿用，实体新增 |
| 安全 | 凭证 / 出站日志 / 审计 | `egress cap list` / `egress log` / `audit` | 新增 |
| 系统 | 同步 / 诊断 / 模型 | `sync status` / `doctor` / `model list` | 新增 |

原有四个视图的功能与路由**全部保留**，不做删除式重构——老用户不会失去入口。

## 4. 后端 API 设计

所有新端点沿用既有约定：`GET` + token、`{"ok": true, "data": ...}` 包装、
`_send_json` 统一安全响应头、错误映射 `CliError.code → HTTP status`。

| 端点 | 命令/内核 | 返回要点 |
|---|---|---|
| `/api/overview` | `stats` + `egress policy` + `sync status` + `entity list` + `egress cap list` | 一屏聚合：计数、策略分布、同步摘要、实体数、凭证数 |
| `/api/caps` | `egress cap list` | 设备凭证状态 + 租约列表（未签发为 `device_cap=None`） |
| `/api/egress-log?limit=` | `egress log <limit>` | 决策日志条目（`ref_digest` 而非原 ref） |
| `/api/audit?limit=` | `audit <limit>` | 最近 N 条审计（注意 CLI 只认数字 limit） |
| `/api/entities?limit=` | `entity list --limit N` | 实体列表 + 统计（`entities`/`links`/`corrections` 等） |
| `/api/entity-graph` | `entity graph` | 实体关系边（按共享条目数） |
| `/api/doctor` | `Doctor.run()`（见 §2.1） | 完整报告：`status`/`checks`/`summary`，含 warn/fail |
| `/api/models` | `model list` | 模型就绪状态 |
| `/api/sync` | `sync status` | 原始同步状态 + UI 补 `configured` 语义 |

约束：

- 任何会写的命令变体（`egress policy <ref> <policy>`、`egress cap issue/revoke`、
  `rm`、`put`、`sync push/pull` 等）**一律不接入 UI**。
- `ahead`/`behind` 在命令层是 ref 列表，UI 快照按现有 `_sync_snapshot()` 语义转成数量，
  保持与旧状态页一致。

## 5. 前端设计

- 单页、原生 JS、无构建链；视图切换由 `state.view` 驱动。
- 概览页信息层级：问候与本机状态 → 四个指标卡（条目 / 体积 / 实体 / 凭证）→
  出站策略与同步两张卡 → 最近活动。
- 每个新视图给出"无数据/未配置"的明确文案，不把正常空状态画成故障。
- 诊断视图按 `ok/warn/fail/skip` 分级展示，每条带 `hint`，且**不隐藏**问题项。
- 深浅色沿用现有 `prefers-color-scheme`；新增 CSS 只复用既有变量。

## 6. 版本与验证策略

- 本版是**功能增量**，不改命令契约、不改退出码、无 schema 迁移。
- 版本策略：UI v2 作为一次独立发布（建议 v1.1.0），bump 唯一源 `dsai/__init__.py`，
  更新 README 与发布说明后走既有 tag → 三平台 Release 流程。
- 验证口径：
  - `pytest -q` 全绿（新增 UI 测试必须覆盖鉴权 / 只读 / 新端点数据结构 / doctor 不隐藏问题）；
  - `tests/smoke_cli.py` 冒烟不回退；
  - PyInstaller 单文件产物实测 UI 能开、新视图有数据、无白屏（资源仍在模块内）。

## 7. 风险与边界

| 风险 | 处置 |
|---|---|
| doctor 绕过命令层被误用为"UI 能执行任意内核" | 代码注释与本节写死：例外仅限 `Doctor.run()` |
| 聚合端点一次调多条命令变慢 | `_cmd` 已有串行锁；概览页只取轻量计数，不做全文检索 |
| 空状态被误读为故障 | 每个视图专门处理未配置/无数据文案 |
| 明文经截图/录屏外泄 | 沿用既有 banner 警示与只读约束，风险明示不变 |

## 8. 受控文件操作（v2.1）

### 8.1 决策与范围

用户选择：**完整文件操作** + **二次确认 + 审计**。开放的能力：

| 操作 | 命令 | 说明 |
|---|---|---|
| 上传入库 | `put <临时文件> --name <原名> --path <目录>` | 浏览器 multipart → 服务端临时文件 → 命令层；多选时逐个 `put`，单次请求返回 `{uploaded, failed}` |
| 导出下载 | `export <ref> --out <临时文件>` | **下载统一走 export，不走 get**（见 8.3） |
| 新建目录 | `mkdir <路径>` | 虚拟目录 |
| 移动/改名 | `mv <源> <目标>` | 条目或目录 |
| 删除 | `rm <ref> --yes` | 即时密码学销毁 + 墓碑 |

`import`（目录批量导入）**不进 UI**：浏览器无法可靠提交目录树，而逐文件 `put` 已覆盖多选上传；
需要递归导入时仍在命令行用 `dsai import <目录> --into <虚拟目录>`。

**不开放**：`egress cap issue/revoke`、`egress policy <ref> <policy>`、`sync push/pull`、
`oblivion`、`heal`。这些或涉及凭证签发、或改变出站策略、或触发同步，风险等级高于普通文件操作，
继续留在命令行（与"闸门不可被 UI 绕过"一致）。

### 8.2 四道防线

1. **身份**：写端点与读端点共用一次性 token + Host loopback 校验，无 token/跨 host 一律拒绝。
2. **方法**：只新增 `POST`（读仍 `GET`/`HEAD`）；`PUT`/`PATCH`/`DELETE` 仍 405。
3. **二次确认**：`rm`（不可逆销毁）与 `export` 批量覆盖类操作，前端必须弹确认，
   后端要求请求体带 `confirm: true`——前端确认只是 UX，后端标志才是真防线。
4. **审计**：所有写命令经 `_dispatch` 执行，命令层自带审计——
   `put`/`import` 写 `access_log` 的 `CREATE`、`export` 写 `egress_log`（过闸门）+ `READ`、
   `rm` 写 `DELETE` + `sync_tombstones` + 三次覆写销毁。`mkdir`/`mv` 命令层本身不写审计
   （既有行为），UI 不额外伪造审计记录，如实呈现。

### 8.3 两条路径的安全处理（关键）

上传路径（`put` / `import`）：

- `put` 读的是**服务端磁盘路径**，若把前端可控字符串直接拼进去，等于给攻击者本机任意文件读取
  （符号链接也会跟随）。因此 UI **只接受 multipart 上传的字节**，服务端写入自己生成的临时目录
  与随机文件名，临时文件名绝不暴露为可传入参数。
- 浏览器原始文件名经 `--name` 传入，但该字段在命令层**未做落盘安全清洗**，恶意名会在后续
  `export` 时穿出目标目录。UI 侧用 `vpath.safe_segment` 清洗后再传 `--name`。
- 空文件 / >100MB 在 UI 侧预检返回 4xx，不让命令层的裸 `ValueError` 变成 500。
- 临时文件在 `finally` 中删除，不残留明文。

下载路径（`export` 而非 `get`）：

- **`get --out` 不经过站闸门**，`never` 档数据也能读出明文写到磁盘——这与 `never` 不变式冲突。
  所以 UI 下载**一律走 `export`**（先过 `EgressGate`，`never` 档拒、`gated` 需凭证），
  再把服务端临时文件读回 HTTP 响应。`get` 不接入 UI 写端点。
- `--out` 目标路径同样只用服务端自己生成的临时路径，绝不拼接前端字符串。
- 读回后删临时文件；读一次命令层会记 `READ` + `access_count +1`，审计如实留痕。
- `_STATUS` 补 `E_POLICY_NEVER → 403`，避免 `never` 拒绝表现为 500。

### 8.4 不变式复核

- `rm` = 即时密码学销毁，**不降级为软删除**；删除靠 `sync_tombstones` 传播——沿用命令层，UI 不改。
- 闸门判定零绕过：下载过闸门、`export` 走统一判定，UI 不实现第二套优先级。
- `never` 不上传、不进清单、撤回远端历史密文——下载被闸门拒即遵守。
- 入站 `no-reshare` 标签对外部目标导出硬拒绝——命令层已实现，UI 复用。
- 所有写操作复用 `DSAIApp._dispatch`，UI 不实现独立的库写入逻辑。

### 8.5 测试与验证口径

写端点必须覆盖：无 token 拒绝、跨 host 拒绝、`PUT`/`PATCH`/`DELETE` 仍 405、
`rm` 无 `confirm` 拒绝、`never` 导出 403、上传往返（文件内容一致 + `CREATE` 审计）、
删除后 `access_log` 有 `DELETE` 且不可恢复、批量操作逐条报告、复制继承策略、
删目录的名称确认与顺序约束。
全量 pytest + 冒烟不回退；发布前 PyInstaller 产物实测上传/下载往返。

### 8.6 风险明示

浏览器现在能写库了。风险边界从「只读窗口」扩大为「本机受控控制台」：

- 顶部徽章从「只读」改为「受控写入」，并在文件操作区明示「操作会真实改动本机加密库」。
- 明文经 multipart 上传与下载响应流过本机 HTTP 环回口——仍不出机，但同机进程可读临时文件；
  临时文件权限设为仅本人可读、用完即删。
- 二次确认防误操作，不防本机恶意进程；token 挡的是别的网页/站点，不是本机进程。

## 9. 资源管理器式批量与目录操作（v2.2）

按「仿 Windows 资源管理器」补齐交互。新增能力与对应的安全取舍：

| 能力 | 端点 | 关键取舍 |
|---|---|---|
| 多选后批量删除 | `POST /api/write/rm` `{refs:[], confirm:true}` | 逐条走 `rm`（密码学销毁 + 墓碑），**单条失败不静默**，按 ref 逐条回报 |
| 多选后批量移动 | `POST /api/write/mv` `{refs:[], dst}` | 逐条走 `mv`；目标不存在即报错，不做「像 shell 那样自动建目录」的猜测 |
| 复制 / 粘贴 | `POST /api/write/copy` `{refs:[], dst}` | 库内 `vault.duplicate`：重新加密产生新 ref（真副本）；**策略/分类/标签/PII 全继承** |
| 删除目录 | `POST /api/write/rmdir` `{path, confirm, confirm_name}` | 先逐条销毁、再清目录行；要求手输目录名；有条目被凭证引用时整批拒绝 |
| 目录重命名 | `POST /api/write/mv` `{src:"/dir", dst:"/newname"}` | 复用 `mv` 的目录分支（整棵子树改挂），不新增语义 |

### 9.1 为什么复制必须继承出站策略

加密是随机的，所以同明文再入库会得到不同的 `ref`——复制是真的第二份，不是硬链接。
但 `put` 在没给策略时会按分类重新取默认值（多为 `gated`）。若复制时走默认值，
一条 `never` 数据只要被「复制」一次就获得外传资格，这是绕过 `EgressGate` 最省事的路径。
因此 `vault.duplicate` 强制继承源条目的 `egress_policy`，并有回归测试锁住
（`tests/test_vault.py::test_duplicate_is_real_copy_and_inherits_policy`、
`tests/test_ui_server.py::test_copy_creates_real_duplicate_and_inherits_policy`）。

### 9.2 为什么删目录要先销毁再清目录行

`vault.remove_dir` **只动 `dirs` 表，绝不碰条目密文**，并且在发现目录下仍有条目时直接报错。
顺序反过来会得到「不存在的目录里的孤儿条目」：数据还加密躺在 `raw/`，索引里却挂在一个
已删除的路径下，既不产生墓碑也无法被正常遍历。所以 `rmdir` 的顺序是硬约束：
预检 lease → 逐条 `rm`（销毁 + 墓碑）→ 清目录行。

### 9.3 批量上限

单次批量 500 项（`MAX_BATCH`）。再多就该用命令行批处理，而不是点网页——网页端每个动作
都在持锁串行执行，量大了容易让人误以为「没反应」而重复点击。

### 9.4 前端交互约定

- 单击选中，双击打开详情（Windows 习惯）；`Ctrl`/`Shift` 连选，表头复选框全选。
- 拖拽投放目标：左侧目录行、面包屑每一级。拖回原目录不产生动作。
- 右键菜单按上下文变化（条目 / 目录 / 空白）。快捷键：`Ctrl+A/C/X/V`、`Del`、`F2`、`Enter`、`Esc`。
- 删目录的确认框要求**手输目录名**，输错即取消——不给「差不多就行」的余地。
- 深链 `#browse:/path` 可直达某个目录；`#doctor` 等可直达任意视图。刷新后停在同一页。
