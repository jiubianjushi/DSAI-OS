# DSAI-OS v0.7.0

> 数据主权 AI 操作系统 —— 从「命令行」走向「看得见」，但窗口只开在本机。

v0.6.0 让 DSAI 能被脚本调用、被多人共享、被断网部署，代价是一堆命令要背。
v0.7.0 补的是**一扇窗**：`dsai ui` 起一个只绑 `127.0.0.1` 的只读 Web UI，
目录、详情、搜索、时间线、状态在浏览器里看。它不是把保险箱搬到网上——
不绑外部地址、没有写端点、不做多用户，进程一退，入口和解密后的明文一起消失。

---

## 本版做了什么

### M6 本地只读视图（门面）

```bash
dsai ui                      # 随机端口 + 自动生成 token + 自动开浏览器
dsai ui --port 8080          # 固定端口
dsai ui --idle 10            # 空闲 10 分钟自动退出（默认 30）
dsai ui --no-browser         # 无 GUI 环境：只打印 URL
```

三个视图：**目录**（树 + 面包屑）、**时间线**（按入库日期分组）、**状态**（版本 / DID / 同步 / 出站策略 / LLM / 模型）。

| 视图 | 后端命令 | 说明 |
|---|---|---|
| 目录 | `ls <path>` | 虚拟目录树，点进去看下一层 |
| 详情 | `inspect <ref>` | 元数据 + 可预览性 + 该条目的审计足迹 |
| 正文预览 | `preview <ref> [--bytes]` | 仅文本类；默认 64KB / 上限 256KB；条目 > 8MB 不预览 |
| 搜索 | `search <q> --limit N` | 按标签/分类，默认 100、上限 500 |
| 时间线 | `timeline [--limit]` | 默认 200、上限 1000 |
| 状态 | `stats` + `egress policy` + `sync status` + `llm status` + `model list` | 一眼看全当前身份与能力阶梯 |

**没有一条 UI 专用后门**：新增的 `inspect` / `preview` / `timeline` 三条都是正式命令，
在 shell 与 `--json` 下同样可用、同样有退出码契约。UI 的每个视图都只是
`app._dispatch(cmd, capture=True)` 的一次调用——权限、审计、脱敏只有一套实现。

### 安全边界（这是本版的主要工作量）

浏览器里渲染的是**解密后的明文**。它没有离开本机，但它离开了进程边界——
截图、录屏、共享窗口都会把它带出去。所以边界要写死：

| 威胁 | 做法 |
|---|---|
| 局域网/公网访问 | 只绑 `127.0.0.1`；构造时传 `0.0.0.0` 或任何非 loopback **直接抛 `ValueError`**，没有「关掉这个开关」的选项 |
| URL 泄漏 token | URL `?t=` 校验通过后 `Set-Cookie: HttpOnly; SameSite=Strict`，立刻 **302** 到 `/`——地址栏、浏览器历史、截图里都不留 token |
| DNS rebinding | `Host` 头必须是 `127.0.0.1:<port>` 或 `localhost:<port>`，否则 403。光绑 loopback 挡不住恶意域名把 A 记录指到 127.0.0.1 |
| CSRF | 数据端点要 `HttpOnly` cookie 或 `X-DSAI-Token` 头；第三方页面读不到 HttpOnly cookie，也加不上自定义头 |
| 误加写接口 | 只注册 `do_GET` / `do_HEAD`，其余方法统一 **405 `E_READ_ONLY`**。「忘了加鉴权的写接口」在这里不可能发生——没有写接口 |
| 点击劫持 / XSS | `X-Frame-Options: DENY`；`Content-Security-Policy: default-src 'self'`；响应一律 `no-store` |
| 日志泄漏 | 覆盖 `log_message`，不把含 token 的 URL 写进任何日志 |
| 忘了关的进程 | watchdog 线程按 `idle_timeout/4` 巡检，空闲超时 `shutdown()`；token 生命周期 = 进程生命周期 |

`/api/` 接口清单（全部只读）：`ping` / `stats` / `tree` / `item` / `item/text` / `search` / `timeline` / `status` / `egress`，
外加 `app.css` / `app.js`。CLI 错误码 → HTTP 状态码只做映射，不改语义（`E_USAGE`→400、`E_AUTH`→401、`E_NOT_FOUND`→404、`E_PARTIAL`→207）。

---

## 升级须知（契约变更）

| 变更 | 旧行为 | 新行为 |
|---|---|---|
| `dsai ui` | 无此命令 | 新增。**长驻命令，不支持 `--json`**（给一个 JSON 只会诱导人写 `$(dsai --json ui)` 然后挂住） |
| `inspect` / `preview` / `timeline` | 无此命令 | 新增三条只读命令，shell 与 `--json` 下均可用 |
| `search` | 关键词后不能再接参数 | 支持 `--limit N`（默认 100）；多词关键词仍按原样拼接，不被拆成多参数 |
| 既有命令 | — | **零变更**。退出码 0/1/2/3/4/5/6 与 v0.6.0 完全一致，无需改脚本 |
| 数据库 | — | 无迁移。本版没有动 schema |

> 发布二进制与 v0.6.0 的差异只有门面层：新增 `dsai/ui_server.py`（443 行）、`dsai/ui_web.py`（662 行），
> 界面资源写成模块内字符串常量——单文件打包时漏登记一个 `datas` 就是「源码能跑、发布版白屏」。

## 已知边界（不假装已解决）

- **只读就是只读**。UI 里不能 put / import / mv / rm / sync。要写，回命令行——这是刻意的，不是没做完。
- **没有 heal check、没有标签过滤、没有分页**。条目多到几千时时间线会很长，目前靠 `--limit` 兜。
- **明文已经越过进程边界**。浏览器渲染即解密，之后归操作系统管：共享屏幕、录屏、浏览器缓存都可能带走它。启动时会打印一句警告，但那只是警告。
- **`gated` 仍然没有凭证层**。v0.6.0 的诚实边界原样保留：`gated` 放行但记 `enforced=0` / `E_OK_UNENFORCED`，「无凭证不放行」的兑现点是 v0.9.0。
- **模型包 sha256 仍未逐文件固定**。注册表支持该字段（声明即强制），本版未逐文件填写。
- **只 push 不 pull 连推第二轮会被判 `stale`**。这是「先追平再发布」的设计，正确节奏 `pull → push`。

## 模型离线包：沿用 v0.6.0

本版**没有重新发布** `dsai-models-zh-lite.zip` 与 `dsai-models-qwen05.zip`——模型权重一字未改，
为同样的字节再传 1.04 GB 只是让用户多下一次。需要断网装模型，去
[v0.6.0 Release](https://github.com/jiubianjushi/DSAI-OS/releases/tag/v0.6.0) 下那两个包，装法不变：

```bash
./dsai model import dsai-models-zh-lite.zip
./dsai model status bge-small-zh
```

## 验证

- 全量测试 **604 passed**（v0.6.0 基线 581，本版新增 23 项：`tests/test_ui_server.py`）
- CLI 冒烟 **68/68**（新增「门面层：只读视图安全边界」一段）
- 打包产物实测（PyInstaller 单文件，非源码运行）：`static=200`（首页）、`api=200`（带 token）、`notoken=401`（无 token 被拒）
- 手动验证：传 `0.0.0.0` 抛 `ValueError`；`Host: evil.com` 403；`POST /api/stats` 405；`--json` 报 `E_USAGE` 并提示改用其他命令

## 下一站

v0.8.0 提炼：知识库问答（RAG）+ 实体与关系 + 周期回顾。门面已经在了，提炼层才有地方显示。
v0.9.0：UDI 三端口拆分 + 凭证层，把 `gated` 真正收紧为「无凭证不放行」。

---

**完整变更**：`git log v0.6.0..v0.7.0`
**规划与实现说明**：`docs/delivery-roadmap.md`（V2.9）
