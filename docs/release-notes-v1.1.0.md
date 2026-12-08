# DSAI-OS v1.1.0 发布说明

**主题：从命令行到本机驾驶舱。** v1.0 让已有能力可以被安装、诊断和核对；v1.1 让它在不拆安全边界的前提下可以用鼠标操作——九个只读视图、受控写入、多档案与会话，一直到语音的采集与归档。全部界面仍只绑 `127.0.0.1`、仍用一次性 token、仍不碰 CDN。

顺带修掉一处**名不副实的设置项**：`security.default_egress_policy` 原先只影响归档条目与界面徽章，对新入库的条目毫无作用。本版把它的语义定为「新条目出站下限」并真正接进定档路径。

发布日期：2026-12-09　|　版本口径：v1.0.0 之后的第一版，新增 Web UI v2 与 v3 P1–P5a，无破坏性数据变更。

---

## 1. 安装入口

| 渠道 | 状态 | 说明 |
|---|---|---|
| GitHub Release 三平台二进制 | 已发布 | `dsai-linux-x64` / `dsai-macos-arm64` / `dsai-windows-x64.exe`，由 tag 触发的三平台 CI 构建，附 `SHA256SUMS` |
| GitHub Release wheel / sdist | 已发布 | `dsai_os-1.1.0-py3-none-any.whl` / `dsai_os-1.1.0.tar.gz`，本地从 tag 代码构建后上传，不依赖 PyPI 可达性 |
| PyPI | **未上传** | 本仓库仍无 PyPI 凭据；`pip install dsai-os` 是流程目标，不是当前既成事实 |
| winget / Homebrew | 仓库清单已提供 | `packaging/winget/` 与 `packaging/homebrew/dsai-os.rb` 指向 v1.1.0 资产并用服务端 digest 回填；**尚待提交官方仓库并通过其审核** |
| 源码 | 可用 | `git clone` + `pip install -r requirements-lock.txt` + `python dsai.py` |

完整安装、升级、备份与维护者发布步骤见 [`docs/distribution.md`](distribution.md)。

校验：

```bash
sha256sum -c --ignore-missing SHA256SUMS
```

`SHA256SUMS` 五行取自 GitHub 服务端 asset digest，并与本地构建产物哈希逐一核对一致（具体值见本页末尾）。

`SHA256SUMS` 只证明所下载字节与 Release 上的摘要一致；它不是代码签名、公证或发布者身份证明。二进制未宣称 bit-for-bit 可复现。

**升级注意**：新版本直接替换二进制或升级包，**不删数据目录**。v1.1.0 打开 v1.0.0 的旧库时会自动执行 `ALTER TABLE items ADD COLUMN media_meta TEXT`（语音时长等元数据），无需手工迁移；升级前仍建议关掉正在运行的 `dsai` 与界面并备份整个 `~/.dsai`。降级不在自动兼容承诺内。

---

## 2. 本机驾驶舱（Web UI v2）

`dsai ui` 起一个只绑 `127.0.0.1` 的本地服务，浏览器里就是操作台。

**权限面没有扩张，只是把命令层搬到看得见的地方。** 硬约束仍是那几条：随机端口、一次性 token + cookie、Host 校验（防 DNS rebinding）、空闲自动退出、复用命令层 `_dispatch` 而不在服务端另写业务逻辑。

写入面是一个**逐个列名的白名单**：上传、建目录、移动、复制、删除、导出、设置、档案切换、会话、归档、bundle 导入/导出、凭证撤销。白名单之外的 `POST` 一律 404，`PUT` / `PATCH` / `DELETE` 一律 405——不是「未实现」，是「不提供这个口」。

破坏性操作要确认：删除必须带 `confirm: true`，删目录还要手输目录名。写操作全部经命令层，因此照旧落 `access_log` / `egress_log` / 同步墓碑。

复制条目**继承原档位**：`never` 的副本仍是 `never`，不会被洗成 `gated`——否则「复制一下再导出」就能绕过最严的一档。

---

## 3. v3 P1–P5a：档案、会话、归档、互联、语音

### P1 设置与本机多档案

- `dsai/core/profile.py`：默认档案沿用 `~/.dsai` 不做目录迁移；命名档案放在 `profiles/<slug>/`。档案之间**零共享**——边界就是主密钥边界，不是靠 `WHERE` 条件过滤。
- 删档案严格「先逐条 `rm` 销毁并写墓碑，再覆写删目录」；反序会留下孤儿密文。
- `--profile` 指向不存在的档案**报错而不自动新建**：拼错一个字母就静默建出空库，是最难发现的一类数据事故。
- `dsai/core/settings.py`：三档白名单（常规 / 安全 / 互联），安全与互联档改前要主密码，未知键直接拒绝。宽松合并会让一个拼错的键永远不生效而用户以为自己改了。

### P2 AI 文字会话

会话即条目：正文与模型回复都先经命令层 `put` 落库再推理，所以它们可 `rm` 销毁、可同步、有 `CREATE` 审计——聊天记录不是游离在保险箱之外的第二种数据。

模型不可用时 `LocalLLM.generate()` 返回 `None`，会话层降级为规则模式并**明说无法生成**，不编一个看起来像答案的替身。选只本地模型意味着 `never` 档条目也能安全参与推理。

### P3 网页归档（含 SSRF 防护）

这是系统里第一个用户可控的通用入站连接，所以重点全在「抓取器不能变成打内网的跳板」：

- 只允许 `http` / `https`；
- 拒绝回环、私有网段、链路本地（含 `169.254.169.254`）、CGNAT、IPv6 私有段、IPv4 映射地址；
- 域名解析结果**逐一**校验，任一命中即整体拒绝（防混合应答式 rebinding）；
- **TCP 连到已校验的 IP**，Host 与 TLS SNI/证书仍按域名——让 `http.client` 自己再解析一次，就等于把校验和连接之间的窗口重新打开；
- 每次重定向重新校验，最多 3 跳；只发固定几个头，**不带 Cookie / Referer / Authorization**；
- 5MB / 15 秒上限；不执行 JS，只取正文；审计只记 host 不记完整 URL（路径与查询串常带 token）。

### P4 互联 UI 化

复用 M8 的三端口 / bundle / 凭证，只做可视化，不新增协议。

- **导入分两步**：上传 → 校验清单 → 显示「谁给的、多少条、能不能转发」→ 确认才落库。`import_bundle` 一跑完明文就在内存里，不能让人在没看清来源时就已经收下。
- 上传按**形状白名单**落盘：只认顶层四个清单文件与 `items/`、`proofs/` 下的一层文件名；`../`、绝对路径、盘符、多级目录一律忽略且不落盘。清洗规则总有想不到的边界，所以不做「清洗后落盘」。
- 导出前扫 `no-reshare` 标签并**点名拒绝**（返回哪几条），页面只给「把这几条移出选择」，不给「仍然继续」；权威判定仍在闸门。
- 产物打成 zip + 一次性下载令牌（浏览器下载不了目录），取走即失效。
- **凭证只能撤销、不能签发**：签发是放宽、撤销是收紧，这个不对称是故意的。撤销只认本机台账里的 ID，找不到返回 404——手打一个不存在的 ID 却看到「已撤销」，比报错危险得多。

### P5a 语音：采集 → 加密归档 → 本机播放

**不引入任何新依赖。** 录音靠浏览器 AudioWorklet，存储与播放复用既有 vault 与命令层。

- **容器探测 `dsai/core/audio.py`（新）**：纯字节解析 WAV / FLAC / M4A 的时长，**不解码**——不解码就没有解码器攻击面，也不必引入 ffmpeg 或 mutagen。MP3 / OGG / WebM / AMR 明确拒绝并给转换命令：它们的时长要靠帧扫描或文件尾 granule 推，边角情况多，而写错的一个方向是**错误接受超长音频**，那上限就形同虚设。
- **10 分钟上限在服务端执行**（`check_limit()`，600 秒；599 通过、600 通过、600.4 拒绝）。页面上的倒计时只是体验，不是规则。
- 存储：`items` 新增 `media_meta` 列（JSON：duration / sample_rate / channels / bits / codec），走既有 `ALTER TABLE` 迁移，旧库自动补列；复制条目一并继承，否则副本字节一样却显示「时长未知」。
- 入库走独立分支：不喂文本分类器（实测二进制恒为 `personal: 0.5`，那是噪声不是判断）、强制 `schema=audio`、`--mask` 直接报错——文本脱敏是把片段替换成 `***`，语音里没有等价操作，变声不是脱敏。
- 分类 `sensitive`、标签 `audio` + `voiceprint`、默认档 `gated`，**不自动给 `never`**。「never 只能人显式给」是不变式，语音不例外。
- **能播 ≠ 能导出**：播放走 `GET /api/media/<ref>`，是本地读取（与 `preview` 同语义、留 `PLAY` 审计），不过出站闸门；导出仍走 `export` → `EgressGate`，`never` 档 403。若把「不能出站」理解成「不能听」，用户只能把语音存成 `gated` 才敢用，等于把最严的一档逼成摆设。
- AudioWorklet 必须从 `/audio-worklet.js` **同源**加载：CSP 是 `script-src 'self'`，`blob:` 会被拦。放宽 CSP 等于拆掉 XSS 防线，为一段录音处理不值得。
- 采集 Float32 PCM 后由主线程拼 44 字节 WAV 头，绕开 MediaRecorder 的 webm/opus——服务端要算时长就得先解码 opus，那是另一个工程。
- 界面在资料组新增「语音」视图：录音、倒计时与自动停止、试听、目录与策略、已存列表可播放可销毁。切走视图立即关麦克风。

**本版不做转写。** 仓库里没有 ASR 引擎，也不写一个只会返回「不可用」的壳——转写属 P5b，需要引入新模型依赖，单独立项评估。

---

## 4. 一处语义修正：设置项是「下限」，不是「默认档」

`security.default_egress_policy` 此前只被网页归档和顶栏徽章读取，`put` 新条目完全不看它。用户在设置里收紧，新存的东西却毫无变化——这比没有这个设置项更糟。

定语义时排除了两条看着自然其实都有问题的路：把它当「默认档」并**覆盖**分类定档，一个 `open` 就能把带 PII 的条目一并变成可外传；把它当只读展示，则名不副实。

最终定为**下限**：

- 只把按分类算出的档位往上抬，绝不放宽；
- 默认值因此是 **`open`**，含义是「不额外加严」——新条目仍按分类定档（公开内容 `open`、其余 `gated`），行为与 v1.0 一致。下限的默认值若本来就落在严的方向，一个没人调过的默认值就会把公开内容静默抬严；
- 定档收口到 `egress.tighten()` / `floor_policy()` 一个入口，`cli` 与 `webarchive` 不再各写一份排序表——两处算出的下限不一致，比下限失效更难查；
- **显式 `--policy` 优先于下限**：下限说的是「没说的时候怎么算」，`--policy` 说的是「这一条我要这样」。显式更松时终端会打一行提示，不静默覆盖人的选择。

设置项在界面上改名为「新条目出站下限」并附说明文字，顶栏徽章由「策略 x」改为「下限 x」——「下限」这个词不解释就是歧义。

---

## 5. 模型联网的数据规则（本版审计结论）

- 模型下载请求头只有 `User-Agent: dsai-os`（去掉版本号：版本是可追踪指纹），URL 来自内置注册表；不带 ref、不带条目统计、不带 DID、不读 Cookie。**这条路径本来就带不出用户数据**，所以没有为它加脱敏层——加了只是给一个不存在的泄露面做装饰。
- 新增显式代理 `proxy_for()`：优先级 `DSAI_PROXY` > `HTTPS_PROXY`/`HTTP_PROXY` > `ALL_PROXY`；`DSAI_PROXY` 设为**空串**表示显式直连（连环境变量也不读）——「我不想走代理」与「我没配代理」是两件事。
- **`archive` 明确不走代理**：让代理自己解析域名，会把「TCP 连已校验 IP」这条防护拆掉，rebinding 窗口重新打开。
- 真正需要脱敏的是未来 P5b 的转写上链路，本版不存在该路径。

---

## 6. 已知边界

- 界面是本机可信环境下的一扇窗：本机恶意进程、恶意浏览器扩展或已被控账户仍可能访问回环 HTTP；它不是对本地攻击者的沙箱。
- 归档只取正文文本：不抓图片、不执行 JS；SPA 页面只能拿到骨架。
- 语音不支持 MP3 / OGG / WebM / AMR，也不处理视频音轨。
- **批量 `import` 仍跳过音频文件**：语音只走单文件 `put` 与界面上传（那条路才有容器探测与 10 分钟上限）。
  把整目录录音丢给 `import` 会计入「不支持的类型」——批量路径接上同一条校验之前，别把它当成已支持。
- 转写（P5b）未实现；全仓无 ASR、无视觉模型。
- `never` 档条目不参与同步——这是 `never` 的定义，不是缺陷。
- PyPI 未上传；winget / Homebrew 清单在仓库里，官方仓库未收录。本仓库不伪装成已完成这些外部提交。
- 二进制没有代码签名与平台公证，`SHA256SUMS` 不是签名。

逐条事实与验证方式见 [`docs/security-boundary-facts.md`](security-boundary-facts.md)，状态分「代码强制 / 有条件成立 / 不成立」。

---

## 7. 验证口径

- 全量回归：**967 passed + 1 skipped**（157 秒）。v1.0.0 为 742 passed + 1 skipped。
- CLI 冒烟：**83 / 83 PASS**。
- 前端静态检查：`node --check` 通过主脚本与 Worklet 脚本；页面 17 个视图与 `VIEWS` 数组差集为空、无重复 id、HTML 内不出现外链。
- 真实服务实测：`GET /audio-worklet.js` 200（`application/javascript`）；`GET /api/media/<ref>` 200 带 `Accept-Ranges: bytes`；Range 请求 206；越界 416；`never` 档导出 403 `E_POLICY_NEVER`；无 token 请求 401。
- 新增测试：`tests/test_audio.py` 37 项、`tests/test_model_egress.py` 9 项、`tests/test_web_archive.py` 46 项、`tests/test_interconnect.py` 44 项、`tests/test_profile_settings.py` 22 项，以及 UI 端点回归。

---

## 附：资产哈希

`SHA256SUMS` 五行取自 GitHub 服务端 asset digest，其中 wheel 与 sdist 另与本地产物哈希逐一核对一致：

```text
7a22a67c8012285041d144acee6f746021f1cede8ba7e14ddd9968d19717d3b1  dsai-linux-x64
2b63fbcd4db08f17829d1f8db804cba9a6dd2bc29e845a7717c51cc99b0b7c24  dsai-macos-arm64
381e69ed35f8924223db8c994f1c1eaee0fc381c1103ac8e3c1561fe2967d1fb  dsai-windows-x64.exe
4ee162ae8467839190f3f7ba3195c3322ee2c2f5c249b50018cd271101919c14  dsai_os-1.1.0-py3-none-any.whl
b73c8108df96b7b920a887dbca4689f795c7eb74c3b02da57bc357bc21a05230  dsai_os-1.1.0.tar.gz
```

- 三平台二进制来自 **tag 触发的同一次全绿构建** `48111328486`（源码提交 `be289e9`）。三个矩阵 job 全部 success：`ubuntu-latest` / `macos-15`（arm64）/ `windows-latest`。这次 macOS 没有出现 v1.0.0 那样的容量排队取消，因此不存在「用其它构建产物顶替」的情况。
- wheel / sdist 在本地从同一 tag 代码 `python -m build` 构建后上传，`twine check` 双产物 PASSED；干净 venv 安装 wheel 后 `dsai --version` 为 **v1.1.0**。
- 二进制体积：Linux 48.4 MB / macOS 19.9 MB / Windows 27.3 MB。
