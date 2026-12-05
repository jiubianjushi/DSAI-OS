#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 命令行入口
"""

import sys
import json
import getpass
from pathlib import Path
from datetime import datetime, timezone, timedelta

from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket
from dsai.core.acl import LocalACL
from dsai.core.capability import (
    Capability,
    CredentialVerifier,
    RevocationRegistry,
    UsageTracker,
)
from dsai.ai.classifier import SeedClassifier


class DSAIOS:
    """数据主权 AI 操作系统 — 成长期"""

    def __init__(self):
        self.identity = None
        self.vault = None
        self.udi = None
        self.acl = None
        self.revocations = None
        self.usage = None
        self.verifier = None
        self.ai = SeedClassifier()
        self._prompt = "dsai> "

    def start(self):
        """启动系统"""
        print("=" * 50)
        print("  DSAI-OS 成长期 v0.2.0")
        print("  数据主权 · AI原生 · 渐进生长")
        print("=" * 50)

        id_sys = SovereignIdentity()

        if not (id_sys.keys_dir / "identity.json").exists():
            self._register(id_sys)
        else:
            self._login(id_sys)

        self._repl()

    def _register(self, id_sys: SovereignIdentity):
        """引导注册"""
        print("\n🌱 欢迎！创建你的数据主权账号")

        password = getpass.getpass("设置主密码: ")
        confirm = getpass.getpass("确认密码: ")

        if password != confirm:
            print("❌ 密码不匹配")
            sys.exit(1)

        if len(password) < 8:
            print("❌ 密码至少 8 位")
            sys.exit(1)

        hint = input("密码提示（可选）: ")

        result = id_sys.register(password, hint)
        print("\n✅ 账号创建成功！")
        print(f"   DID: {result['did']}")
        print(f"   数据目录: {result['data_dir']}")
        print(f"\n⚠️  重要：请备份 {result['data_dir']}/.keys/identity.json")
        print("   这是恢复账号的唯一凭证！")

        self._unlock(id_sys, password)

    def _login(self, id_sys: SovereignIdentity):
        """登录"""
        print("\n🔐 解锁你的数据保险箱")

        for attempt in range(3):
            password = getpass.getpass("主密码: ")

            if id_sys.unlock(password):
                print(f"✅ 欢迎回来！{id_sys.did[:20]}...")
                self.identity = id_sys
                self.vault = DataVault(id_sys.data_dir, id_sys._master_key)
                self.acl = LocalACL(id_sys.data_dir / ".meta" / "acl.json", id_sys.did)
                self.revocations = RevocationRegistry(
                    id_sys.data_dir / ".meta" / "revocations.json"
                )
                self.usage = UsageTracker(id_sys.data_dir / ".meta" / "usage.json")
                self.verifier = CredentialVerifier(
                    revocation_registry=self.revocations,
                    usage_tracker=self.usage,
                )
                self.udi = UDI(self.vault, acl=self.acl)
                return
            else:
                print(f"❌ 密码错误（还剩 {2 - attempt} 次）")

        print("🔒 账号已锁定")
        sys.exit(1)

    def _unlock(self, id_sys, password):
        """解锁并初始化"""
        id_sys.unlock(password)
        self.identity = id_sys
        self.vault = DataVault(id_sys.data_dir, id_sys._master_key)
        self.acl = LocalACL(id_sys.data_dir / ".meta" / "acl.json", id_sys.did)
        self.revocations = RevocationRegistry(
            id_sys.data_dir / ".meta" / "revocations.json"
        )
        self.usage = UsageTracker(id_sys.data_dir / ".meta" / "usage.json")
        self.verifier = CredentialVerifier(
            revocation_registry=self.revocations,
            usage_tracker=self.usage,
        )
        self.udi = UDI(self.vault, acl=self.acl)

    def _repl(self):
        """交互式命令行"""
        print("\n输入 'help' 查看命令")

        while True:
            try:
                cmd = input(self._prompt).strip().split()
                if not cmd:
                    continue

                action = cmd[0].lower()

                if action in ("quit", "exit"):
                    print("👋 再见！你的数据已安全锁定")
                    break
                elif action == "help":
                    self._show_help()
                elif action == "put":
                    self._cmd_put(cmd)
                elif action == "get":
                    self._cmd_get(cmd)
                elif action == "ls":
                    self._cmd_list(cmd)
                elif action == "rm":
                    self._cmd_delete(cmd)
                elif action == "stats":
                    self._cmd_stats()
                elif action == "search":
                    self._cmd_search(cmd)
                elif action == "classify":
                    self._cmd_classify(cmd)
                elif action == "audit":
                    self._cmd_audit(cmd)
                elif action == "monitor":
                    self._cmd_monitor()
                elif action == "dedup":
                    self._cmd_dedup()
                elif action == "summarize":
                    self._cmd_summarize(cmd)
                elif action == "mask":
                    self._cmd_mask(cmd)
                elif action == "acl":
                    self._cmd_acl(cmd)
                elif action == "cap":
                    self._cmd_cap(cmd)
                elif action == "export":
                    self._cmd_export(cmd)
                elif action == "debug":
                    self._cmd_debug(cmd)
                else:
                    print(f"未知命令: {action}")

            except KeyboardInterrupt:
                print("\n使用 'quit' 退出")
            except Exception as e:
                print(f"错误: {e}")

    def _show_help(self):
        print("""
命令：
  put <file> [schema]     存入文件（自动分类 + 摘要，--mask 存脱敏副本）
  get <引用>               读取数据
  ls [schema]             列出数据（--sensitive 仅看敏感）
  rm <引用>               删除数据
  search <关键词>          搜索（按标签/分类）
  classify <文本>          AI分类测试
  summarize <引用>         查看某条数据的摘要
  mask <引用> [输出路径]    脱敏导出（身份证/手机号/银行卡等打码）
  audit [条数]             查看访问审计日志
  monitor                  数据监控报告（规模/访问/敏感/重复）
  dedup                    检测疑似重复数据
  acl grant/revoke/list/check  权限分级管理（谁可读/可写）
  cap issue/verify/revoke      授权凭证（签发/校验/撤销，共享不失去主权）
  stats                    数据统计
  export <引用> [路径]      导出数据
  debug --system-info     系统信息
  help                     显示帮助
  quit                     退出
        """)

    def _cmd_put(self, cmd):
        """存入数据"""
        if len(cmd) < 2:
            print("用法: put <文件路径> [模式] [--mask]")
            return

        file_path = Path(cmd[1])
        if not file_path.exists():
            print(f"文件不存在: {file_path}")
            return

        schema = cmd[2] if len(cmd) > 2 and not cmd[2].startswith("--") else "file"
        want_mask = "--mask" in cmd

        with open(file_path, "rb") as f:
            data = f.read()

        text_preview = data[:1024].decode('utf-8', errors='ignore')
        classification_scores = self.ai.classify(text_preview)
        detected_class = max(classification_scores, key=classification_scores.get)

        sensitive = self.ai.detect_sensitive(text_preview)
        pii_types = []
        if sensitive:
            pii_types = sorted({f["type"] for f in sensitive})
            print(f"⚠️  检测到 {len(sensitive)} 处敏感信息")
            for finding in sensitive[:10]:
                print(f"   - {finding['type']} @ 位置 {finding['start']}-{finding['end']}")
            if not want_mask:
                print("   提示：可用 put <文件> <模式> --mask 同时存一份脱敏副本")

        tags = self.ai.suggest_tags(text_preview)
        summary = self.ai.summarize(text_preview)

        packet = UDIPacket(
            schema=schema,
            payload=data,
            classification=detected_class,
            tags=tags,
            summary=summary,
            pii=pii_types,
        )

        ref = self.udi.create(packet)
        print(f"✅ 已存储: {ref[:16]}...")
        print(f"   分类: {detected_class}")
        print(f"   标签: {', '.join(tags)}")
        if summary and summary != text_preview.strip():
            print(f"   摘要: {summary[:80]}")
        print(f"   大小: {len(data)} bytes")
        if pii_types:
            print(f"   PII: {', '.join(pii_types)}")

        # 一键脱敏副本：检测到 PII 且用户要求 --mask
        if want_mask and sensitive:
            try:
                full_text = data.decode('utf-8')
                masked = self.ai.mask_sensitive(full_text)
                masked_ref = self.udi.create(UDIPacket(
                    schema=f"{schema}-masked",
                    payload=masked.encode('utf-8'),
                    classification="public",
                    tags=tags + ["masked", "derived"],
                    summary=f"脱敏副本（源自 {ref[:16]}...）",
                    pii=[],
                ))
                print(f"🛡️  已存脱敏副本: {masked_ref[:16]}...（{len(sensitive)} 处打码，分类=public）")
            except (UnicodeDecodeError, ValueError):
                print("⚠️  文件非纯文本，无法生成脱敏副本")

    def _cmd_get(self, cmd):
        """读取数据"""
        if len(cmd) < 2:
            print("用法: get <引用>")
            return

        ref = cmd[1]
        data = self.udi.read(ref)

        if data is None:
            print("❌ 数据不存在")
            return

        # PII 提示：读取含敏感信息的数据时，提醒可生成脱敏副本
        meta = self.vault.get_meta(ref)
        if meta and meta.get("pii"):
            print(f"⚠️  该数据含敏感信息: {', '.join(meta['pii'])}")
            print(f"   提示：可用 mask {ref[:16]}... 生成脱敏副本")

        try:
            text = data.decode('utf-8')
            print(text[:2000])
            if len(text) > 2000:
                print(f"... ({len(text)} 字符)")
        except Exception:
            print(f"<二进制数据: {len(data)} bytes>")

    def _cmd_list(self, cmd):
        """列出数据"""
        if "--sensitive" in cmd:
            items = list(self.udi.find(classification="sensitive"))
        else:
            schema = cmd[1] if len(cmd) > 1 else None
            items = list(self.udi.find(schema=schema))

        if not items:
            print("暂无数据")
            return

        print(f"\n{'引用':<18} {'类型':<10} {'分类':<10} {'大小':<9} {'时间':<10} PII")
        print("-" * 82)

        for item in items:
            ref_short = item['ref'][:16] + "..."
            size = self._format_size(item['size'])
            pii = item.get('pii') or []
            pii_str = ",".join(pii) if pii else "-"
            print(f"{ref_short:<18} {item['schema']:<10} "
                  f"{item['classification']:<10} {size:<9} "
                  f"{item['created'][:10]:<10} {pii_str}")

    def _cmd_delete(self, cmd):
        """删除数据"""
        if len(cmd) < 2:
            print("用法: rm <引用>")
            return

        ref = cmd[1]
        confirm = input(f"确认删除 {ref[:16]}...? [y/N] ")

        if confirm.lower() == 'y':
            if self.udi.delete(ref, "用户手动删除"):
                print("✅ 已删除（密码学销毁）")
            else:
                print("❌ 删除失败")

    def _cmd_stats(self):
        """数据统计"""
        stats = self.vault.stats()

        print("\n📊 数据保险箱统计")
        print(f"   总条目: {stats['total_items']}")
        print(f"   总大小: {self._format_size(stats['total_size'])}")
        print("\n按分类:")

        for cls, info in stats.get('by_classification', {}).items():
            print(f"   {cls:<12} {info['count']:>4} 条  "
                  f"{self._format_size(info['size']):>10}")

    def _cmd_summarize(self, cmd):
        """查看某条数据的摘要"""
        if len(cmd) < 2:
            print("用法: summarize <引用>")
            return

        ref = cmd[1]
        for item in self.udi.find():
            if item['ref'].startswith(ref):
                summary = item.get('summary', '')
                print(f"\n引用: {item['ref'][:16]}... [{item['schema']}]")
                print(f"分类: {item['classification']}")
                print(f"标签: {', '.join(item.get('tags', []))}")
                pii = item.get('pii') or []
                print(f"PII:  {', '.join(pii) if pii else '无'}")
                print(f"摘要: {summary or '(无摘要)'}")
                return
        print("❌ 数据不存在或无摘要")

    def _cmd_mask(self, cmd):
        """脱敏导出：读取数据，将 PII 打码后输出到文件或控制台"""
        if len(cmd) < 2:
            print("用法: mask <引用> [输出路径]")
            return

        ref = cmd[1]
        data = self.udi.read(ref)
        if data is None:
            print("❌ 数据不存在")
            return

        try:
            text = data.decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            print("❌ 仅支持文本数据脱敏（二进制数据无法打码）")
            return

        masked = self.ai.mask_sensitive(text)
        findings = self.ai.detect_sensitive(text)

        if not findings:
            print("✅ 未检测到敏感信息，无需脱敏")
            return

        if len(cmd) > 2:
            path = cmd[2]
            with open(path, "w", encoding="utf-8") as f:
                f.write(masked)
            print(f"✅ 已脱敏导出到 {path}（{len(findings)} 处打码）")
        else:
            print(f"\n🛡️  脱敏结果（{len(findings)} 处打码）:")
            print("-" * 50)
            print(masked[:2000])
            if len(masked) > 2000:
                print(f"... ({len(masked)} 字符)")

    def _cmd_audit(self, cmd):
        """查看访问审计日志"""
        limit = 20
        if len(cmd) > 1 and cmd[1].isdigit():
            limit = int(cmd[1])

        rows = self.vault.audit_log(limit=limit)
        if not rows:
            print("暂无访问记录")
            return

        print(f"\n🔍 访问审计日志（最近 {len(rows)} 条）")
        print(f"{'ID':<5} {'动作':<16} {'引用':<18} {'时间'} {'详情'}")
        print("-" * 80)
        for r in rows:
            print(f"{r['id']:<5} {r['action']:<16} {r['ref'][:16]:<18} "
                  f"{r['timestamp']} {r['details']}")

    def _cmd_monitor(self):
        """数据监控报告"""
        report = self.vault.monitor_report()

        print("\n📈 数据监控报告（成长期守卫视图）")
        print(f"   总条目: {report['total_items']}")
        print(f"   总大小: {self._format_size(report['total_size'])}")
        print(f"   敏感数据: {report['sensitive_count']} 条")
        print(f"   疑似重复: {report['suspected_duplicates']} 组")
        print(f"   访问总量: {report['access']['total']}")

        pii_by_type = report.get("pii_by_type", {})
        if pii_by_type:
            print(f"\n🛡️  PII 分布（{report.get('pii_items', 0)} 条数据含敏感信息）:")
            for ptype, count in sorted(pii_by_type.items(), key=lambda x: -x[1]):
                print(f"   {ptype:<14} {count} 处")

        by_action = report['access'].get('by_action', {})
        if by_action:
            print("\n访问模式:")
            for action, count in sorted(by_action.items()):
                print(f"   {action:<18} {count}")

        by_class = report.get('by_classification', {})
        if by_class:
            print("\n按分类:")
            for cls, info in by_class.items():
                print(f"   {cls:<12} {info['count']:>4} 条  "
                      f"{self._format_size(info['size']):>10}")

    def _cmd_dedup(self):
        """检测重复数据（精确 + 疑似）"""
        dups = self.vault.find_duplicates()
        exact = dups["exact"]
        suspected = dups["suspected"]

        if not exact and not suspected:
            print("✅ 未发现重复数据")
            return

        if exact:
            print(f"\n🔴 精确重复（内容完全相同）：{len(exact)} 组")
            for d in exact:
                schemas = "/".join(d["schemas"])
                print(f"   [{schemas}] {d['count']} 条相同内容")
                for r in d["refs"]:
                    print(f"      - {r[:16]}...")

        if suspected:
            print(f"\n🟡 疑似重复（同类型+大小，内容可能不同）：{len(suspected)} 组")
            for d in suspected:
                print(f"   [{d['schema']}] {self._format_size(d['size'])} "
                      f"× {d['count']} 条")
                for r in d["refs"]:
                    print(f"      - {r[:16]}...")

    def _cmd_acl(self, cmd):
        """权限分级 ACL 管理入口"""
        if len(cmd) < 2:
            self._acl_help()
            return
        sub = cmd[1].lower()
        if sub == "grant":
            self._acl_grant(cmd[2:])
        elif sub == "revoke":
            self._acl_revoke(cmd[2:])
        elif sub == "list":
            self._acl_list()
        elif sub == "check":
            self._acl_check(cmd[2:])
        else:
            self._acl_help()

    def _acl_help(self):
        print("""
ACL 用法：
  acl grant <did> <tier> <scope>   授权（tier: deny/read/write/manage）
  acl revoke <did> [scope]         撤销（scope 省略则撤销该 did 全部）
  acl list                         列出所有条目
  acl check <did> <ref>            检查某 did 对某数据的权限
作用域 scope：*（全部）| schema:<类型> | class:<分类> | <引用>
分级 tier：deny < read < write < manage（owner 永久 manage）
        """)

    def _acl_grant(self, args):
        if len(args) < 3:
            print("用法: acl grant <did> <tier> <scope>")
            return
        did, tier, scope = args[0], args[1].lower(), args[2]
        rt, res = self._parse_scope(scope)
        try:
            self.acl.grant(did, res, rt, tier)
            print(f"✅ 已授权 {did[:20]}... 对 {scope} → {tier}")
        except ValueError as e:
            print(f"❌ {e}")

    def _acl_revoke(self, args):
        if len(args) < 1:
            print("用法: acl revoke <did> [scope]")
            return
        did = args[0]
        rt = res = None
        if len(args) > 1:
            rt, res = self._parse_scope(args[1])
        n = self.acl.revoke(did, res, rt)
        print(f"✅ 已撤销 {n} 条授权")

    def _acl_list(self):
        entries = self.acl.entries()
        print(f"\nACL 条目（{len(entries)} 条）—— owner: {self.acl.owner_did[:20]}...")
        if not entries:
            print("（空）默认策略：非 owner 对 public 只读，其余一律拒绝")
            return
        print(f"{'主体':<22} {'作用域':<28} {'分级'}")
        print("-" * 60)
        for e in entries:
            if e["resource_type"] in ("single", "all"):
                scope = e["resource"]
            else:
                scope = f"{e['resource_type']}:{e['resource']}"
            print(f"{e['subject'][:20]:<22} {scope:<28} {e['tier']}")

    def _acl_check(self, args):
        if len(args) < 2:
            print("用法: acl check <did> <ref>")
            return
        did, ref = args[0], args[1]
        meta = self.vault.get_meta(ref)
        if meta is None:
            print("❌ 数据不存在")
            return
        read_ok = self.acl.check(
            did, "read", ref=ref, schema=meta["schema"],
            classification=meta["classification"],
        )
        write_ok = self.acl.check(
            did, "write", ref=ref, schema=meta["schema"],
            classification=meta["classification"],
        )
        print(f"主体: {did[:20]}...")
        print(f"数据: {ref[:16]}... [{meta['schema']}/{meta['classification']}]")
        print(f"   read:  {'✅ 允许' if read_ok else '❌ 拒绝'}")
        print(f"   write: {'✅ 允许' if write_ok else '❌ 拒绝'}")

    @staticmethod
    def _parse_scope(s):
        """解析作用域：* → all；schema:x → schema；class:x → classification；其余 → single ref"""
        if s in ("*", "all"):
            return ("all", "*")
        if s.startswith("schema:"):
            return ("schema", s.split(":", 1)[1])
        if s.startswith(("class:", "classification:")):
            return ("classification", s.split(":", 1)[1])
        if s.startswith("ref:"):
            return ("single", s.split(":", 1)[1])
        return ("single", s)

    def _cmd_cap(self, cmd):
        """授权凭证（Capability）管理入口"""
        if len(cmd) < 2:
            self._cap_help()
            return
        sub = cmd[1].lower()
        if sub == "issue":
            self._cap_issue(cmd[2:])
        elif sub == "verify":
            self._cap_verify(cmd[2:])
        elif sub == "decode":
            self._cap_decode(cmd[2:])
        elif sub == "revoke":
            self._cap_revoke(cmd[2:])
        elif sub == "list-revoked":
            self._cap_list_revoked()
        else:
            self._cap_help()

    def _cap_help(self):
        print("""
cap 用法（授权凭证 — 共享不失去主权）：
  cap issue <aud_did> <res> [--type single|schema|classification]
            [--cap read,derive,mutate] [--exp 天数] [--limit 次数] [--privacy 0-5]
      用你的身份私钥签发一张授权凭证，输出凭证 JSON（交给持证方）
  cap verify <json|文件>    校验凭证（验签 + 查撤销 + 查过期 + 查约束）
  cap decode <json|文件>    解析并展示凭证内容（不验签）
  cap revoke <凭证id>       撤销一张凭证（依赖它的委托链整链失效）
  cap list-revoked          列出已撤销的凭证
        """)

    def _cap_issue(self, args):
        if len(args) < 2:
            print("用法: cap issue <aud_did> <res> [--type ...] [--cap ...] "
                  "[--exp 天数] [--limit 次数] [--privacy 0-5]")
            return
        aud, res = args[0], args[1]
        res_type = "single"
        caps = ["read"]
        exp_days = None
        limit = None
        privacy = 0

        i = 2
        while i < len(args):
            a = args[i]
            try:
                if a == "--type" and i + 1 < len(args):
                    res_type = args[i + 1]; i += 2
                elif a == "--cap" and i + 1 < len(args):
                    caps = [c.strip() for c in args[i + 1].split(",") if c.strip()]; i += 2
                elif a == "--exp" and i + 1 < len(args):
                    exp_days = int(args[i + 1]); i += 2
                elif a == "--limit" and i + 1 < len(args):
                    limit = int(args[i + 1]); i += 2
                elif a == "--privacy" and i + 1 < len(args):
                    privacy = int(args[i + 1]); i += 2
                else:
                    print(f"未知参数: {a}"); return
            except ValueError:
                print(f"参数值无效: {a} {args[i + 1] if i + 1 < len(args) else ''}"); return

        if res_type not in ("single", "schema", "classification"):
            print("❌ --type 须为 single/schema/classification")
            return

        exp = None
        if exp_days is not None:
            exp = (datetime.now(timezone.utc) + timedelta(days=exp_days)).isoformat()

        cap = Capability(
            iss=self.identity.did, aud=aud, res=res, res_type=res_type,
            cap=caps, exp=exp, limit=limit, privacy=privacy,
        )
        cap.sign(self.identity)

        print("✅ 已签发授权凭证")
        print(f"   凭证 ID: {cap.id()}")
        print(f"   iss: {cap.iss}")
        print(f"   aud: {cap.aud}")
        print(f"   res: {cap.res} ({res_type})")
        print(f"   cap: {','.join(cap.cap)}")
        if exp:
            print(f"   过期: {exp}")
        if limit is not None:
            print(f"   次数上限: {limit}")
        print("\n----- 凭证 JSON（交给持证方）-----")
        print(cap.to_json())

    def _cap_verify(self, args):
        cap = self._load_cap_arg(args)
        if cap is None:
            return
        if self.verifier.verify(cap):
            print("✅ 凭证有效")
        else:
            print("❌ 凭证无效（验签失败/已撤销/已过期/约束不符/委托链断裂）")

    def _cap_decode(self, args):
        cap = self._load_cap_arg(args)
        if cap is None:
            return
        for k, v in cap.to_dict().items():
            print(f"  {k}: {v}")

    def _cap_revoke(self, args):
        if not args:
            print("用法: cap revoke <凭证id>")
            return
        cid = args[0]
        self.revocations.revoke(cid)
        print(f"✅ 已撤销凭证 {cid[:16]}...（依赖它的委托链整链失效）")

    def _cap_list_revoked(self):
        revoked = self.revocations.list_revoked()
        if not revoked:
            print("暂无已撤销凭证")
            return
        print(f"已撤销凭证（{len(revoked)} 张）：")
        for cid in revoked:
            print(f"  - {cid[:16]}...")

    def _load_cap_arg(self, args):
        if not args:
            print("用法: cap verify/decode <json|文件>")
            return None
        src = " ".join(args)
        try:
            if Path(src).is_file():
                with open(src, "r", encoding="utf-8") as f:
                    src = f.read()
            return Capability.from_json(src)
        except Exception as e:
            print(f"❌ 无法解析凭证: {e}")
            return None

    def _cmd_search(self, cmd):
        """搜索"""
        if len(cmd) < 2:
            print("用法: search <关键词>")
            return

        query = " ".join(cmd[1:])
        results = list(self.udi.search(query))

        print(f"\n找到 {len(results)} 条结果:")
        for item in results:
            pii = item.get('pii') or []
            pii_tag = f" [PII:{','.join(pii)}]" if pii else ""
            print(f"   {item['ref'][:16]}... [{item['schema']}] "
                  f"({item['classification']}){pii_tag}")

    def _cmd_classify(self, cmd):
        """AI分类测试"""
        text = " ".join(cmd[1:]) if len(cmd) > 1 else input("输入文本: ")

        scores = self.ai.classify(text)
        print("\n分类结果:")
        for cls, score in sorted(scores.items(), key=lambda x: -x[1]):
            bar = "█" * int(score * 20)
            print(f"   {cls:<12} {bar:<20} {score:.2%}")

        sensitive = self.ai.detect_sensitive(text)
        if sensitive:
            print("\n⚠️  敏感信息:")
            for f in sensitive:
                print(f"   {f['type']} (置信度: {f['confidence']})")
            masked = self.ai.mask_sensitive(text)
            print("\n🛡️  脱敏后:")
            print(f"   {masked[:200]}")

        summary = self.ai.summarize(text)
        print(f"\n摘要: {summary}")

    def _cmd_export(self, cmd):
        """导出数据"""
        if len(cmd) < 2:
            print("用法: export <引用> [路径]")
            return

        ref = cmd[1]
        path = cmd[2] if len(cmd) > 2 else f"export_{ref[:8]}.bin"

        data = self.udi.read(ref)
        if data is None:
            print("❌ 数据不存在")
            return

        with open(path, "wb") as f:
            f.write(data)

        print(f"✅ 已导出到: {path}")

    def _cmd_debug(self, cmd):
        """调试信息"""
        if "--system-info" in cmd:
            import platform
            print("\n系统信息:")
            print(f"   OS: {platform.system()} {platform.release()}")
            print(f"   Python: {platform.python_version()}")
            print(f"   数据目录: {self.identity.data_dir}")
            print(f"   DID: {self.identity.did}")
            print(f"   解锁状态: {self.identity.is_unlocked}")

    def _format_size(self, size: int) -> str:
        """格式化文件大小"""
        for unit in ['B', 'KB', 'MB', 'GB']:
            if size < 1024:
                return f"{size:.1f}{unit}"
            size /= 1024
        return f"{size:.1f}TB"


def main():
    """命令行入口"""
    _configure_console()
    app = DSAIOS()
    app.start()


def _configure_console():
    """在 Windows 控制台启用 UTF-8，避免 emoji 等字符按 GBK 编码报错。"""
    import sys
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:
            pass


if __name__ == "__main__":
    main()
