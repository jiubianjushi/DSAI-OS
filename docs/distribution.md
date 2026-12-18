# 安装、升级与分发

> 适用于 **v1.1.0（当前已发布版本）**。v2.0.0 尚未发版——代码里版本号已是 2.0.0，tag 与 Release 资产正在发布；安装请仍按 v1.1.0 走，发版后需同步更新本页的资产名与哈希。本文同时是用户安装指南与维护者发布手册。
> 「仓库里已有清单」不等于「已提交到 winget / Homebrew 官方仓库」；
> 「本地 wheel 安装验证通过」也不等于「已上传 PyPI」。实际状态见文末。

## 1. 三条安装路径

### 1.1 单文件二进制（推荐）

从 [GitHub Releases](https://github.com/jiubianjushi/DSAI-OS/releases/tag/v1.1.0)
下载对应资产和同目录的 `SHA256SUMS`。Release 另附 wheel 与 sdist，可在没有 PyPI
可达性的环境里做本地安装：

| 平台 | 资产 | 运行命令 |
|---|---|---|
| Windows x64 | `dsai-windows-x64.exe` | `.\dsai-windows-x64.exe --version` |
| macOS arm64 | `dsai-macos-arm64` | `chmod +x dsai-macos-arm64 && ./dsai-macos-arm64 --version` |
| Linux x64 | `dsai-linux-x64` | `chmod +x dsai-linux-x64 && ./dsai-linux-x64 --version` |

校验（Windows 可用 `certutil -hashfile <文件> SHA256` 后对照 `SHA256SUMS`）：

```bash
sha256sum -c --ignore-missing SHA256SUMS
```

二进制由 tag 触发的 GitHub Actions 构建；它们**没有额外的平台公证、
代码签名或沙箱保证**。macOS Gatekeeper 与 Windows SmartScreen 可能提示未知发布者。
不要绕过校验去下载第三方“分流包”。

### 1.2 Python 包

要求 Python 3.10+：

```bash
python -m pip install dsai-os
dsai --version
dsai doctor
```

离线或内网环境可复制 v1.1.0 Release 中的 wheel 后安装：

```bash
python -m pip install dsai_os-1.1.0-py3-none-any.whl
# 或直接从官方 Release URL 安装（校验字节后再执行）
python -m pip install \
  https://github.com/jiubianjushi/DSAI-OS/releases/download/v1.1.0/dsai_os-1.1.0-py3-none-any.whl
```

核心依赖是 `cryptography`、`qrcode`、`numpy`。模型权重不随 wheel 分发；
没有模型时规则检索仍可用，`ask` 不会偷偷调用云模型。

### 1.3 源码

```bash
git clone https://github.com/jiubianjushi/DSAI-OS.git
cd DSAI-OS
python -m pip install -r requirements-lock.txt
python dsai.py --version
```

可复现构建应使用锁文件；只装 `setup.py` 的下限依赖得到的是“受支持范围”，
不是与 CI 完全相同的依赖集合。

## 2. 首次运行与升级

首次运行任一命令会创建 `~/.dsai`、DID 与加密身份文件。先设置强主密码，再执行：

```bash
dsai doctor
```

`doctor` 在登录前运行；有密码时可用 `DSAI_PASSWORD` 或 `--password-stdin`
补齐解锁、保险箱和密文检查。退出码：0 正常，5 有警告或检查不完整，1 有必须处理项。

**升级不删数据目录。** 新版本直接替换二进制或升级包：

```bash
python -m pip install --upgrade dsai-os
# 升级前，关闭正在运行的 dsai / UI，并做离线备份
```

备份整个 `~/.dsai`，至少包含 `.keys/`、`.meta/`、`raw/`、SQLite 数据库与配置。
只备份 `raw/` 无法恢复。主密码、身份文件或满足门限的密钥分片是恢复前提；
开发方无法重置密码或远程解锁。

降级前先备份；跨版本降级不在自动兼容承诺内。不要同时让两个版本写同一数据目录。

## 3. 维护者：Python 包发布

版本号唯一源是 `dsai/__init__.py::__version__`，`setup.py` 构建时读取它。

```bash
python -m pip install -U build twine
rm -rf dist-pypi build-pypi *.egg-info       # Windows 请手动删除对应目录
python -m build --outdir dist-pypi
python -m twine check dist-pypi/*
```

在**干净虚拟环境**验证 wheel，而不是在源码目录里“假安装”：

```bash
python -m venv /tmp/dsai-install-check
/tmp/dsai-install-check/bin/python -m pip install dist-pypi/*.whl
HOME=/tmp/dsai-install-home USERPROFILE=/tmp/dsai-install-home \
  /tmp/dsai-install-check/bin/dsai --version
HOME=/tmp/dsai-install-home USERPROFILE=/tmp/dsai-install-home \
  DSAI_PASSWORD='<仅用于测试的密码>' \
  /tmp/dsai-install-check/bin/dsai put <测试文本> note
```

Windows 使用 `Scripts/python.exe` 与 `Scripts/dsai.exe`。测试身份必须靠
`HOME` + `USERPROFILE` 隔离；`DSAI_HOME` 不是受支持变量。

确认测试与 Release 资产无误后，才执行实际上传：

```bash
python -m twine upload dist-pypi/*            # 需要维护者自己的 PyPI 凭据
# 或先走 https://test.pypi.org/：
python -m twine upload --repository testpypi dist-pypi/*
```

凭据应交给 CI secret 或本机 keyring，不写入仓库、命令历史或发布说明。

文档站无需构建，可直接用浏览器打开 `docs/site/index.html`。若要用本地 HTTP 预览：

```bash
python -m http.server 8080 --directory docs/site
# 打开 http://127.0.0.1:8080/
```

站点所有链接均为相对路径并指向仓库文档；离线打开时不要把 `docs/` 拆开。

## 4. 维护者：winget / Homebrew

仓库内清单位于：

- `packaging/winget/Jiubianjushi.DSAIOS.{yaml,locale.en-US.yaml,installer.yaml}`
- `packaging/homebrew/dsai-os.rb`

它们指向 GitHub Release 的单文件资产。发布时必须用服务端 digest 回填真实
`InstallerSha256` / `sha256`，不能拿旧版本哈希凑数。

```bash
gh release view v1.1.0 --json assets \
  --jq '.assets[] | [.name, .digest] | @tsv'
```

本地可做 YAML/Ruby 语法检查；最终验收仍依赖官方管道：

```bash
winget validate --manifest packaging/winget/       # 需 Windows winget
winget install --manifest packaging/winget/        # 本机安装测试
brew audit --new-formula packaging/homebrew/dsai-os.rb
brew install --build-from-source packaging/homebrew/dsai-os.rb
```

官方分发还需把清单提交到 `microsoft/winget-pkgs`，以及把 formula 提交到
Homebrew tap 或 `homebrew-core`（以各自当期政策为准）。本仓库不伪装成已完成这些外部提交。

## 5. 本次验证记录与外部状态

当前记录对应 **v1.1.0**（tag `v1.1.0`，源码提交 `be289e9`）。

- `python -m build`：已产出 sdist 与纯 Python wheel（`dsai_os-1.1.0-*`）。
- `twine check dist-pypi/*`：两个产物均 **PASSED**。
- 干净 venv 安装 wheel：`dsai --version` 为 **v1.1.0**。
- 源码验证：全量 **967 passed + 1 skipped**、CLI 冒烟 **83/83**；前端 `node --check` 通过，
  页面视图与 `VIEWS` 差集为空且无外链。
- PyPI：**尚未上传**；`pip install dsai-os` 是发布流程目标，不应被读成当前可安装事实。
- Release：三平台二进制来自 tag 触发的同一次全绿构建 `48111328486`
  （`ubuntu-latest` / `macos-15` arm64 / `windows-latest` 全部 success，未再出现 v1.0.0 的 macOS 容量排队取消）；
  wheel/sdist 在本地从同一 tag 代码构建后上传，五个资产均进入同目录 `SHA256SUMS`（wheel 与 sdist 的
  服务端 digest 与本地产物哈希逐一核对一致）。
- 资产哈希：Linux `7a22a67c…` / macOS `2b63fbcd…` / Windows `381e69ed…` /
  wheel `4ee162ae…` / sdist `b73c8108…`（完整值见 Release 附件 `SHA256SUMS` 与
  [`release-notes-v1.1.0.md`](release-notes-v1.1.0.md)）。
- winget / Homebrew：**仓库内清单已提供并指向 v1.1.0 资产、用服务端 digest 回填；
  官方仓库收录与本机包管理器安装尚待外部流程**。
