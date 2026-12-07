# DSAI-OS v1.0.0 发布说明

**主题：分发与可验证性。** M9 交付 `dsai doctor`、Python 包构建链路、winget/Homebrew 清单、文档站、英文 README 与安全边界事实表。v1.0 不新增一套数据功能；它让已有能力可以被安装、诊断、核对，也让项目停止用「数据不出设备」「已审计」「不可恢复删除」这类过强说法描述自己。

发布日期：2026-12-08　|　版本口径：v0.5.x 六阶段工程完成，v1.0 = 可被外部验证的产品形态。

---

## 1. 安装入口

| 渠道 | 状态 | 说明 |
|---|---|---|
| GitHub Release 三平台二进制 | 已发布 | `dsai-linux-x64` / `dsai-macos-arm64` / `dsai-windows-x64.exe`，由 tag 触发的三平台 CI 构建，附 `SHA256SUMS` |
| GitHub Release wheel / sdist | 已发布 | `dsai_os-1.0.0-py3-none-any.whl` / `dsai_os-1.0.0.tar.gz`；可用本地 wheel 安装，不依赖 PyPI 可达性 |
| PyPI | **未上传** | 构建与元数据检查已完成，但本仓库没有 PyPI 凭据；`pip install dsai-os` 是发布流程目标，不是当前既成事实 |
| winget / Homebrew | 仓库清单已提供 | `packaging/winget/` 与 `packaging/homebrew/dsai-os.rb` 指向 v1.0.0 资产并用服务端 digest 回填；**尚待提交官方仓库并通过其审核** |
| 源码 | 可用 | `git clone` + `pip install -r requirements-lock.txt` + `python dsai.py` |

完整安装、升级、备份与维护者发布步骤见 [`docs/distribution.md`](distribution.md)。

Release 资产来自三平台全绿构建 `47888453240`（源码提交 `c6d5c1e`）。最终 tag 是 `18bb422`，两者**代码与构建配置完全相同**，唯一差异是发布说明中补记了 runner 切换过程；tag 构建再次遇到 macOS arm64 容量排队，故没有用失败的 tag 运行覆盖已验证的产物。

校验：

```bash
sha256sum -c --ignore-missing SHA256SUMS
```

`SHA256SUMS` 五行取自 GitHub 服务端 asset digest，并与本地产物哈希逐一核对一致：

```text
182b3cc84485885aa7cb4808daff15af2f4928eb39bdb449dcbf6551531dc80d  dsai-linux-x64
769922fcf14506c28442ea562320b8a17d913e2da8579023b0ade8fadf0dcec2  dsai-macos-arm64
8a78a77484a6e7dee3ff926c3d3e024f49d16e7033fb17f08d03cdfd13b59934  dsai-windows-x64.exe
2832cbe483d8ecdcfb9ff4ddd3940db35b1066991ba811a4bdd720d2a3b9ad71  dsai_os-1.0.0-py3-none-any.whl
2dcfee1cc11364ed97e4e1b008a70b613e3a52e7ce58875ea353a98ca12ca7df  dsai_os-1.0.0.tar.gz
```

`SHA256SUMS` 只证明所下载字节与 Release 上的摘要一致；它不是代码签名、公证或发布者身份证明。二进制未宣称 bit-for-bit 可复现，macOS/Windows 的未知发布者提示应按平台流程处置，不要绕过校验下载第三方分流包。

---

## 2. `dsai doctor`：装上之后先能诊断

新增 `dsai/core/doctor.py`，九组只读检查：

| 组 | 覆盖内容 |
|---|---|
| 运行时 | Python 版本、平台、入口 |
| 数据目录 | `~/.dsai` 位置、可写性、身份存在性 |
| 身份 | DID 可解析、`.keys/identity.json` 存在、密码是否能解开 |
| 保险箱 | SQLite 索引可打开、条目计数、表结构 |
| 密文 | `raw/` 中每个索引条目都有对应密文文件 |
| 出站 | 策略分布、设备凭证状态、`never` 提示 |
| 远端 | 配置的远端是否存在、是否可读；未配置算跳过 |
| 模型 | 就绪模型与离线包提示；无模型算跳过并说明检索降级 |
| 备份 | 备份对象齐全性与文件时间 |

**关键决定：doctor 在登录之前运行。** 装在陌生机器上、密码忘了、密钥与数据不同源时，恰恰最需要诊断；走正常登录流程会先卡在「密码错」，真正的结论永远看不到。因此它是唯一在身份解锁之前分发的命令，不提示、不重试、不注册。

输出支持可读报告与 `--json`。退出码保持既有契约，不新增码：

- `0`：全部正常；
- `5`：有警告或检查不完整（例如没有密码，只查到环境层）；
- `1`：有必须处理项（例如密码无法解开身份文件、密文缺失）。

`doctor` 只诊断，不自动修复。它发现「设备凭证未签发」时会告诉你 `sync push` 将被拒，但不会替你签发——凭证只能由用户签发，这是 v0.9 起的不变式。

---

## 3. Python 包构建链路

`setup.py` 重写为从 `dsai/__init__.py::__version__` 读取版本，避免 CLI 报告版本与安装元数据漂移。新增项目 URL、classifiers（3.10–3.13 / Production/Stable）、keywords；必装依赖只保留 `cryptography`、`qrcode`、`numpy`，LLM 运行时与开发工具进入 extras。

`MANIFEST.in` 明确 sdist 内容：文档、规范、清单与测试保留，`venv/`、`build*/`、`dist*/` 排除。wheel 不含测试，sdist 保留测试供复现验证。

实测链路：

```bash
python -m build --outdir dist-pypi
python -m twine check dist-pypi/*
python -m venv <隔离环境>
<隔离环境>/Scripts/python -m pip install dsai_os-1.0.0-py3-none-any.whl
<隔离环境>/Scripts/dsai --version
<隔离环境>/Scripts/dsai doctor
```

干净环境里 `dsai --version` 为 `v1.0.0`；真实写入一条含手机号的记录，PII 检测与实体识别正常；`doctor` 为 **16 正常 / 0 注意 / 0 需处理 / 3 跳过，退出码 0**。

测试身份一律用 `HOME` + `USERPROFILE` 隔离；`DSAI_HOME` 不是受支持变量，设了它只会让命令落到真实数据目录。

---

## 4. winget / Homebrew 清单

- `packaging/winget/Jiubianjushi.DSAIOS.yaml`
- `packaging/winget/Jiubianjushi.DSAIOS.locale.en-US.yaml`
- `packaging/winget/Jiubianjushi.DSAIOS.installer.yaml`
- `packaging/homebrew/dsai-os.rb`

URL 指向 v1.0.0 Release 资产；`InstallerSha256` / `sha256` 用 GitHub 服务端返回的 asset `digest` 回填，不从本地文件猜。Homebrew formula 覆盖 macOS arm64 与 Linux x64，安装为 `dsai` 命令；Windows 使用 portable 类型。

仓库里有清单，不等于官方渠道已经收录。提交到 `microsoft/winget-pkgs` 与 Homebrew tap/core、通过其值守和审核，是发布后的独立外部流程。

---

## 5. 文档与口径修正

新增 [`docs/security-boundary-facts.md`](security-boundary-facts.md)，把每条安全主张标为「代码强制 / 有条件成立 / 不成立」，覆盖明文路径、密文同步、密钥持有、PII 检测、bundle 加密与脱敏、流量分析、模型下载、多设备撤销、供应链与二进制来源。每个结论都有验证方式。

同步修正 `SECURITY.md`：威胁模型改为「当前实际防范范围」和「明确不在保证范围内」；删掉把规划当现状的措辞（独立审计、形式化验证、恒定时间、内存即时零化、TEE、弱密码下暴力破解不可行）；测试命令只列仓库里真正有的工具，手动检查改为实际清单。README 的威胁模型与「成长期边界」旧段也一起改为 v1.0 口径。

新增 [`README.en.md`](../README.en.md) 与 [`docs/site/index.html`](site/index.html)。文档站是纯 HTML + CSS，无脚本、无外部字体、可离线打开，包含首页、快速开始、导入指南、协议规范、安全边界、命令参考与 FAQ；正文只做导航和摘要，细节链接回仓库规范，避免维护两份互相漂移的说法。

---

## 6. 验证

- 全量 pytest **743 passed**（v0.9.0 基线 726；POSIX 权限位用例在 Windows 本地跳过、在 Linux CI 执行）
- 独立 CLI 冒烟 **83/83**（新增「分发层」：`doctor` 健康、缺密码退 5、损坏可发现、JSON 包络与登录前执行）
- 复查时又抓到两个 doctor 自身的问题：① 解密探针原先用 `vault.get()`，会顺手写 `access_log` 并增加访问计数，污染现场，已改为只读解密并加回归断言；② 数据目录权限把常见 `0755`（CI 默认 umask）误报成警告，会让每次自检都黄，改为只在「组/其他可写」时报警。CI 3.10 矩阵因此在首次发布构建中失败，修复后才重新打 tag
- Release 构建期间 `macos-latest` 连续排队超时被取消，`macos-14` 报 runner 配置不支持；固定到 `macos-15` arm64 后三平台全绿才发布。GitHub 也提示 arm64 runner 可能排队较久——这是平台容量问题，不是产物构建失败
- `python -m build` 产出 sdist 与 wheel；`twine check dist-pypi/*` 两个产物均 **PASSED**
- 干净 venv 安装 wheel：`--version` `v1.0.0`、真实 `put` 成功、`doctor` 退出码 0
- Release 资产以 GitHub 服务端 digest 生成 `SHA256SUMS`；本机不依赖下载 Release 二进制
- `python -m compileall -q dsai tests/smoke_cli.py` 通过；文档站 25 个链接与 7 个锚点全部可解析

测试期间发现并修掉一处版本升级遗留：`test_version_json_parseable` 写死 `version.startswith("0.")`，在 v1.0.0 会无条件失败。改成与 `__version__` 唯一源比较。这种断言在 v0.x 期间一直绿，只有版本跨过 1.0 才暴露。

---

## 7. 已知边界

- **PyPI 未上传、包管理器未收录**：本版提供可验证的构建产物和清单，不提供第三方商店的可用性承诺。
- **无第三方审计 / 形式化验证**：仓库内测试、内部检查和发布实测都不是外部背书。
- **内置远端是目录抽象**：S3/WebDAV 是扩展点，不是 v1.0 内置客户端；网络元数据和流量分析不在保证范围。
- **加密不等于脱敏**：bundle 接收方可解密，清单是明文 JSON；PII 规则会漏报；许可用途依赖对方履约。
- **`no-reshare` 是本地实现约束**：其他实现可忽略；撤销不同步到已交付副本；`sync push` 是同身份备份，不按条目标签拦截。
- **删除不保证物理不可恢复**：应用层覆写受 SSD 磨损均衡、快照、导出副本与离线设备影响。
- **模型包清单证明传输完整性**：不是上游签名，不证明训练来源、行为或许可合规。
- **二进制未平台签名、未宣称可复现**：SHA-256 只做字节一致性对照。

---

## 8. 升级

升级不删除数据目录。先关闭程序，完整备份 `~/.dsai`（至少 `.keys/`、`.meta/`、`raw/` 与数据库），再替换二进制或升级包，然后运行 `dsai doctor`。跨版本降级不在自动兼容承诺内。
