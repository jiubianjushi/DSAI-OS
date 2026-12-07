#!/usr/bin/env python3
"""``dsai doctor`` 的诊断内核（v1.0 M9）。

分发版本最怕的不是功能缺失，是**装上了但说不清哪不对**。所以这里的原则是：

1. **只读**。doctor 不改任何东西——能自动修的就不叫诊断，叫修复，该是另一个命令。
2. **每条检查都要给出下一步**。报「索引不一致」而不说怎么办，等于把问题丢回给用户。
3. **不知道就说不知道**。拿不到的（比如远端是否存在、模型是否完整）标 ``skip``，
   不去猜一个「看起来没问题」。
4. **检查项之间互相独立**。一项崩了不影响其他项——诊断工具自己挂掉最没有价值。

等级三档：

- ``ok``   正常
- ``warn`` 能用，但有风险或偏离推荐
- ``fail`` 用不了 / 数据可能已损坏
- ``skip`` 拿不到判断依据（没配置、未启用）
"""

import os
import platform
import sqlite3
import sys
import tempfile
from pathlib import Path

OK = "ok"
WARN = "warn"
FAIL = "fail"
SKIP = "skip"

#: 类 Unix 上数据目录理想权限：只有本人可读写。
_TIGHT_MODE = 0o700


def _check(cid, level, title, detail="", hint=""):
    return {"id": cid, "level": level, "title": title,
            "detail": detail, "hint": hint}


class Doctor:
    """跑一遍环境 + 数据 + 凭证的自检。

    ``vault`` 为空时只做环境层检查（身份还没建好也能跑）。
    """

    def __init__(self, identity, vault=None, gate=None):
        self.identity = identity
        self.vault = vault
        self.gate = gate

    # ------------------------------------------------------------ 入口
    def run(self) -> dict:
        checks = []
        # 名字写死而不是取 ``fn.__name__``：检查项被替换/装饰时，报告里的 id
        # 不该跟着变——脚本会按 id 做断言与告警抑制。
        steps = (
            ("runtime", self.check_runtime),
            ("data_dir", self.check_data_dir),
            ("identity", self.check_identity),
            ("vault", self.check_vault),
            ("ciphertext", self.check_ciphertext),
            ("egress", self.check_egress),
            ("remote", self.check_remote),
            ("model", self.check_model),
            ("backup", self.check_backup),
        )
        for name, fn in steps:
            # 每一项都单独兜住异常：医生不能因为一个病人死了就不看别的病人。
            try:
                checks.extend(fn())
            except Exception as exc:                       # noqa: BLE001
                checks.append(_check(
                    f"internal:{name}", FAIL, f"检查项异常：{name}",
                    f"{type(exc).__name__}: {exc}",
                    "这是 doctor 自身的问题，请附上本行输出反馈"))
        counts = {k: sum(1 for c in checks if c["level"] == k)
                  for k in (OK, WARN, FAIL, SKIP)}
        status = FAIL if counts[FAIL] else (WARN if counts[WARN] else OK)
        return {"status": status, "checks": checks, "summary": counts}

    # ------------------------------------------------------------ 各检查项
    def check_runtime(self):
        frozen = bool(getattr(sys, "frozen", False))
        py = platform.python_version()
        bits = platform.architecture()[0]
        pretty = f"{platform.system()} {platform.release()} · Python {py} {bits}"
        ok_py = sys.version_info >= (3, 10)
        level = OK if ok_py else FAIL
        hint = "" if ok_py else "本版要求 Python 3.10 及以上"
        out = [_check("runtime", level, "运行环境", pretty, hint)]
        out.append(_check(
            "runtime.form", OK, "发行形态",
            "单文件二进制（PyInstaller，自带运行时）" if frozen
            else "源码 / pip 安装（依赖系统 Python）",
            "" if frozen else
            "源码运行时，`username`/`version` 取决于所装包；"
            "要给非技术用户，用 Release 里的单文件二进制"))
        # 32 位解释器能跑但很快会撞上文件大小与内存上限
        if bits != "64bit":
            out.append(_check("runtime.bits", WARN, "解释器位数", bits,
                              "建议换 64 位 Python：大文件与模型推理会撞上限"))
        return out

    def check_data_dir(self):
        d = Path(self.identity.data_dir)
        if not d.exists():
            return [_check("data_dir", FAIL, "数据目录", f"{d} 不存在",
                           "运行任意命令会在首次使用时创建；若无权创建，换一个 HOME")]
        out = []
        # 可写性：写一个立即删除的探针文件，比看权限位可靠（ACL / 只读挂载）
        probe_ok, probe_err = True, ""
        try:
            with tempfile.NamedTemporaryFile(dir=d, prefix=".doctor-",
                                             delete=True):
                pass
        except OSError as exc:
            probe_ok, probe_err = False, str(exc)
        out.append(_check(
            "data_dir.writable", OK if probe_ok else FAIL, "数据目录可写",
            str(d) if probe_ok else probe_err,
            "" if probe_ok else "数据目录不可写：检查磁盘满/只读挂载/权限"))
        if os.name == "posix":
            mode = d.stat().st_mode & 0o777
            # 只看「组/其他可写」：CI 与常见 umask 会给 0755，目录可读但
            # 敏感子目录/文件另有权限；把 0755 报成警告会让每次自检都黄，
            # 用户很快学会忽略它。真正危险的是别人能往数据目录里写。
            writable_by_others = (mode & 0o022) != 0
            out.append(_check(
                "data_dir.mode",
                WARN if writable_by_others else OK, "数据目录权限",
                oct(mode),
                "" if not writable_by_others else
                f"同机其他用户可写。建议 `chmod {_TIGHT_MODE:#o} {d}`"))
        # 明文索引：分类/标签/摘要/文件名都在里面。这是设计取舍，得说清楚。
        idx = d / ".meta" / "index.db"
        if idx.exists():
            out.append(_check(
                "data_dir.index_plaintext", OK, "索引元数据形态",
                "index.db 为明文 SQLite（分类/标签/摘要/文件名/出站策略）",
                "这是设计取舍：加密索引会让启动与搜索变慢一个量级。"
                "敏感文件**内容**始终加密；若元数据也不能落盘，本版不支持"))
        return out

    def check_identity(self):
        if self.identity is None:
            return [_check("identity", FAIL, "身份", "未初始化", "先完成注册")]
        out = []
        keys = Path(self.identity.data_dir) / ".keys" / "identity.json"
        if not keys.exists():
            # 没注册不是错误：新装的人第一次跑 doctor 就是这个状态。
            return [
                _check("identity", SKIP, "身份", "尚未初始化（没有 identity.json）",
                       "运行 `dsai` 或任意命令会在首次使用时引导注册"),
                _check("data_dir", OK, "数据目录待用",
                       str(self.identity.data_dir),
                       "注册后 .keys/ 与 .meta/ 会写入这里"),
            ]
        did = getattr(self.identity, "did", "") or ""
        if not did:
            # 未解锁时对象上还没有 DID，但 identity.json 里是明文存的。
            # 读它，别把「没解锁」报成「DID 坏了」——诊断结论错一次，后面全不信。
            try:
                import json
                did = json.loads(keys.read_text("utf-8")).get("did") or ""
            except Exception:                              # noqa: BLE001
                did = ""
        parse_err = ""
        try:
            from dsai.core.did import public_key_from_did
            public_key_from_did(did)
        except Exception as exc:                            # noqa: BLE001
            parse_err = str(exc)
        out.append(_check(
            "identity.did", OK if not parse_err else FAIL, "身份 DID",
            did or "(空)", "" if not parse_err else f"DID 无法解析：{parse_err}"))
        out.append(_check(
            "identity.keys", OK, "身份文件", str(keys),
            ""))
        unlocked = bool(getattr(self.identity, "is_unlocked", False))
        out.append(_check(
            "identity.unlocked", OK if unlocked else WARN, "解锁状态",
            "已解锁" if unlocked else "未解锁",
            "" if unlocked else "多数命令需要主密码；脚本里用 --password-stdin"))
        return out

    def check_vault(self):
        if self.vault is None:
            return [_check("vault", SKIP, "保险箱", "未解锁，跳过内容检查",
                           "先 `dsai` 登录或提供密码后再跑")]
        out = []
        db = Path(self.vault.db_path)
        ok_db = db.exists()
        integrity, it_err = "", ""
        if ok_db:
            try:
                conn = sqlite3.connect(str(db))
                row = conn.execute("PRAGMA integrity_check").fetchone()
                conn.close()
                integrity = (row or ["unknown"])[0]
            except Exception as exc:                        # noqa: BLE001
                it_err = f"{type(exc).__name__}: {exc}"
        out.append(_check(
            "vault.index", OK if ok_db and integrity == "ok" else (
                SKIP if not ok_db else FAIL), "索引完整性",
            integrity or it_err or "index.db 不存在",
            "" if integrity == "ok" else
            "索引损坏。先 `heal check` 看自愈能否收敛，再考虑从远端 pull 重建"))
        try:
            st = self.vault.stats()
            out.append(_check(
                "vault.stats", OK, "条目统计",
                f"{st['total_items']} 条 / {_human(st['total_size'])}",
                "" if st["total_items"] else "库是空的：`dsai put <文件>` 存第一条"))
        except Exception as exc:                            # noqa: BLE001
            out.append(_check("vault.stats", FAIL, "条目统计",
                              f"{type(exc).__name__}: {exc}",
                              "统计都失败说明索引层有问题，先看上一项"))
        # 解密探针：拿一条真数据试着解，验证主密钥与密文匹配。
        # 只取一条——诊断不该变成全库解密（大库会跑几分钟）。
        try:
            refs = [r["ref"] for r in self.vault.query()][:1]
            if refs:
                # 不能直接 vault.get()：它会 _update_access + _log_access，
                # doctor 因此会把「自检」写进用户审计并改变热度计数。
                # 这里只读密文、只做解密，不产生任何访问留痕。
                ref = refs[0]
                blob = (Path(self.vault.raw_dir) / ref[:2] / ref[2:]).read_bytes()
                self.vault._decrypt(blob)
                out.append(_check("vault.decrypt", OK, "解密探针",
                                  f"抽样解密成功（{ref[:8]}…）"))
            else:
                out.append(_check("vault.decrypt", SKIP, "解密探针",
                                  "库里没有条目可抽"))
        except Exception as exc:                            # noqa: BLE001
            out.append(_check("vault.decrypt", FAIL, "解密探针",
                              f"{type(exc).__name__}: {exc}",
                              "密文解不开：主密码/密钥文件与数据不匹配。"
                              "**先别再写任何东西**，从备份恢复身份文件"))
        return out

    def check_ciphertext(self):
        """条目与密文文件是否一一对得上。这是最容易悄悄腐烂的地方。"""
        if self.vault is None:
            return [_check("ciphertext", SKIP, "密文一致性", "未解锁，跳过")]
        try:
            items = [r["ref"] for r in self.vault.query()]
        except Exception as exc:                            # noqa: BLE001
            return [_check("ciphertext", FAIL, "密文一致性",
                           f"读条目失败：{type(exc).__name__}: {exc}")]
        raw = Path(self.vault.raw_dir)
        missing = []
        for ref in items:
            if not (raw / ref[:2] / ref[2:]).exists():
                missing.append(ref)
        on_disk = {p.name for p in raw.glob("*/*")} if raw.exists() else set()
        referenced = {ref[2:] for ref in items}
        orphan = on_disk - referenced
        out = []
        out.append(_check(
            "ciphertext.missing", OK if not missing else FAIL, "密文文件缺失",
            "全部条目都有对应密文" if not missing
            else f"{len(missing)} 条索引有记录但密文文件不在（如 {missing[0][:8]}…）",
            "" if not missing else
            "磁盘被外部删过或未完成同步。从远端 `sync pull` 或备份恢复"))
        # 孤儿密文不一定是错：并发删除的窗口、gc 未跑。所以是 warn 而非 fail。
        out.append(_check(
            "ciphertext.orphan", OK if not orphan else WARN, "孤儿密文",
            "无" if not orphan else f"{len(orphan)} 个密文文件没有索引记录",
            "" if not orphan else "`sync gc` 可清理已墓碑的本地密文；"
            "若数量在涨，说明有进程在异常中断"))
        return out

    def check_egress(self):
        if self.gate is None:
            return [_check("egress", SKIP, "出站闸门", "未解锁，跳过")]
        out = []
        try:
            rows = self.gate.entries(100000) or []
        except Exception:                                   # noqa: BLE001
            rows = []
        denied = sum(1 for r in rows if r.get("decision") == "deny")
        out.append(_check(
            "egress.audit", OK, "出站审计",
            f"记录 {len(rows)} 条（拒绝 {denied} 条）",
            "" if rows else "还没有出站记录：说明数据没离开过本机"))
        cap = None
        try:
            cap = self.gate.load_device_cap()
        except Exception:                                   # noqa: BLE001
            cap = None
        has_remote = (Path.home() / ".dsai-remote").exists()
        if cap is None:
            # 没有远端就永远不 push，缺设备凭证不是问题——把「用不到的组件未配置」
            # 报成警告，只会训练用户忽略自检结果。
            out.append(_check(
                "egress.device_cap", WARN if has_remote else SKIP, "设备凭证",
                "未签发" if has_remote else "未签发（未配置远端，不需要）",
                "`sync push` 会被拒（E_NO_CAP）。要同步先 `dsai egress cap issue`"
                if has_remote else "要用双活同步时再签发"))
        else:
            ok = bool(self.gate.verifier.verify(cap))
            if ok:
                out.append(_check("egress.device_cap", OK, "设备凭证", "有效"))
            else:
                # 撤销/过期的凭证只有在真要同步时才是问题。没有远端还报警，
                # 就是在为一个用不到的组件制造黄灯。
                out.append(_check(
                    "egress.device_cap", WARN if has_remote else SKIP, "设备凭证",
                    "无效/已过期/已撤销" if has_remote else
                    "已失效（未配置远端，不影响）",
                    "重新签发：`dsai egress cap issue`" if has_remote else ""))
        # 策略分布：never 条目多说明用户很谨慎，也说明同步会跳过它们——都要让人知道
        try:
            items = self.vault.query() if self.vault else []
            counts = {"open": 0, "gated": 0, "never": 0}
            for it in items:
                counts[it.get("egress_policy") or "gated"] = \
                    counts.get(it.get("egress_policy") or "gated", 0) + 1
            out.append(_check(
                "egress.policy", OK, "出站策略分布",
                f"open {counts['open']} / gated {counts['gated']} / "
                f"never {counts['never']}",
                "never 档不会同步到远端，也不会被导出" if counts["never"] else ""))
        except Exception:                                   # noqa: BLE001
            pass
        return out

    def check_remote(self):
        remote = Path.home() / ".dsai-remote"
        if not remote.exists():
            return [_check("remote", SKIP, "远端存储", f"{remote} 不存在",
                           "不配远端也能用（纯本地）。要双活：`sync push --remote <路径>`")]
        n = len(list(remote.glob("*")))
        return [_check("remote", OK, "远端存储",
                       f"{remote}（{n} 个顶层文件）",
                       "远端只存密文与加密清单；明文不在那里")]

    def check_model(self):
        try:
            from dsai.ai.model_store import ModelStore
            store = ModelStore()
            rows = store.list_models()
        except Exception as exc:                            # noqa: BLE001
            return [_check("model", SKIP, "本地模型",
                           f"无法读取模型注册表：{type(exc).__name__}")]
        ready = [n for n, v in rows.items() if v.get("ready")]
        if ready:
            return [_check("model", OK, "本地模型",
                           f"就绪 {len(ready)} 个：" + ", ".join(ready[:4]))]
        # 一个文件都没有 = 从没装过，这是**正常状态**，不该报警：
        # 把「可选组件未安装」做成警告，会让每次自检都有一条黄，久了就没人看。
        present = any((v.get("present") or []) for v in rows.values())
        if not present:
            return [_check(
                "model", SKIP, "本地模型", "未安装（规则引擎兜底）",
                "想要生成式问答再装：`dsai model import <离线包>`。"
                "没有模型时 `ask` 只检索不生成——这是设计，不是故障")]
        return [_check(
            "model", WARN, "本地模型", "已安装但文件不全（部分权重缺失）",
            "重跑 `dsai model import <离线包>` 补齐；残缺权重会静默退化成规则引擎")]

    def check_backup(self):
        """备份就绪度：只做「有没有可备份的东西」与「多久没动」的判断。"""
        d = Path(self.identity.data_dir)
        keys = d / ".keys" / "identity.json"
        if not keys.exists():
            return [_check("backup", SKIP, "备份就绪",
                           "尚未注册，没有需要备份的东西")]
        import time
        age_days = (time.time() - keys.stat().st_mtime) / 86400
        return [_check(
            "backup", OK, "备份就绪",
            f"身份文件 {age_days:.0f} 天前写入；备份对象：.keys/ 与 .meta/ 与 raw/",
            "整目录复制即可；单独复制 raw/ 没用（密钥在 .keys/）")]


def _human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"
