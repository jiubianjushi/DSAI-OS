#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 端到端演示脚本

展示一条完整的「数据主权」链路，覆盖成熟期解锁的全部能力：

1. 主权身份：本地注册 DID（主密钥 + 派生签名密钥）
2. 数据写入：多类型数据（健康/财务/笔记/联系人，含 PII）
3. 语义搜索：真实 MiniLM 权重下的语义召回（改几个字也能命中）
4. 语义去重：近重复条目召回（仅建议，不自动删）
5. 深度分析：跨条目关联，可解释报告（每条结论附血缘 refs）
6. 个性化洞察：主动建议，可追溯数据来源
7. 安全评估：写入时敏感扫描 + 异常访问

运行：``./venv/Scripts/python.exe examples/end_to_end_demo.py``

依赖：``numpy``（语义向量化用）；MiniLM 模型权重须已下载
（``dsai model update`` 或手动放置于 ~/.dsai/models/minilm/）。
无模型权重时自动降级到哈希向量（仍可跑通，但语义召回较弱）。
"""

import os
import sys
import tempfile
from pathlib import Path

# 保证以仓库根为工作目录时可直接导入 dsai 包
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault
from dsai.core.udi import UDI, UDIPacket
from dsai.core.security_assess import SecurityAssessor
from dsai.ai.llm import LocalLLM
from dsai.ai.embedding import LocalEmbedder
from dsai.ai.insights import DeepAnalyzer


SEP = "=" * 66


def section(title: str):
    print("\n" + SEP)
    print("  " + title)
    print(SEP)


def main():
    # ---- 0. 环境自检 ----
    print(SEP)
    print("  DSAI-OS 成熟期 — 端到端演示")
    print(SEP)

    workdir = Path(tempfile.mkdtemp(prefix="dsai_demo_"))
    print(f"工作目录: {workdir}")

    llm = LocalLLM()  # 初始 0 条数据 → L0 规则引擎（AI 能力随数据量自动解锁）
    embedder = LocalEmbedder()
    print(f"LLM 阶梯: {llm.tier}（{llm.backend_name}，{'神经网络' if llm.is_neural else '规则兜底'}）")
    print(f"语义后端: {embedder.backend_name}（{'神经网络' if embedder.is_neural else '哈希兜底'}，{embedder.dim} 维）")

    # ---- 1. 主权身份 ----
    section("1. 主权身份（本地注册 DID）")
    identity = SovereignIdentity(str(workdir / "identity"))
    result = identity.register("demo-password-123")
    print(f"DID: {result['did']}")
    print("主密钥 + 派生 Ed25519 签名密钥，明文不出本机")

    # ---- 2. 数据写入 ----
    section("2. 数据写入（多样数据，含 PII）")
    vault = DataVault(identity.data_dir, identity.get_master_key())
    udi = UDI(vault, embedder=embedder)

    records = [
        UDIPacket(schema="note", payload="今天天气非常好，阳光明媚，适合去公园散步".encode(),
                  tags=["生活"], classification="public"),
        UDIPacket(schema="note", payload="今天天气很棒，阳光灿烂，适合去公园走走".encode(),
                  tags=["生活"], classification="public"),
        UDIPacket(schema="health", payload="血压偏高 145/95，医生建议清淡饮食并定期复查".encode(),
                  tags=["健康", "复诊"], pii=["health"]),
        UDIPacket(schema="health", payload="最近血压有点高，医生叮嘱饮食清淡、按时吃药".encode(),
                  tags=["健康", "用药"], pii=["health"]),
        UDIPacket(schema="finance", payload="我的银行卡余额是五千元，身份证号 110101199003071234".encode(),
                  tags=["财务"], pii=["bank_card", "id_card"]),
        UDIPacket(schema="finance", payload="账户存款大概 5000 块，准备下个月交房租".encode(),
                  tags=["财务", "房租"]),
        UDIPacket(schema="contact", payload="张三的手机号是 13800138000，微信同号".encode(),
                  tags=["联系人"], pii=["phone"]),
    ]

    refs = []
    for rec in records:
        ref = udi.create(rec)
        refs.append(ref)
        print(f"  写入 [{rec.schema}] {ref[:12]}… (classification={rec.classification})")

    # AI 能力阶梯随数据量自动解锁（决策 #1）：演示仅写 8 条，仍处 L0 规则引擎；
    # 为展示神经质量，显式刷新到「≥50 条」的 L1 轻量神经（模拟已积累足够数据的用户）。
    llm.refresh(200)
    print(f"\n  数据写入后 AI 阶梯: {llm.tier}（{llm.backend_name}）")

    # ---- 3. 语义搜索 ----
    section("3. 语义搜索（改几个字也能命中）")
    for q in ("天气怎么样", "看病吃药", "银行卡里有多少钱", "联系方式"):
        hits = list(udi.semantic_search(q, top_k=2))
        print(f"\n  查询「{q}」→")
        for h in hits:
            print(f"    score={h['score']:.4f}  [{h['schema']}] {h['ref'][:12]}…")

    # ---- 4. 语义去重 ----
    section("4. 语义去重（近重复召回，仅建议）")
    dups = vault.find_duplicates()
    print(f"  精确重复: {len(dups['exact'])} 组 · 语义近重复: {len(dups['semantic'])} 组")
    for d in dups["semantic"]:
        print(f"    相似度 {d['similarity']} → {d['count']} 条 [{', '.join(d['schemas'])}]")
        for r in d["refs"]:
            print(f"      - {r[:16]}…")

    # ---- 5. 深度分析 ----
    section("5. 深度分析（跨条目关联，可解释报告 + 血缘）")
    analyzer = DeepAnalyzer(vault, llm=llm, embedder=embedder)
    report = analyzer.analyze()
    print(analyzer.format_report(report))

    # ---- 6. 个性化洞察 ----
    section("6. 个性化洞察（主动建议，可回源）")
    insights = analyzer.suggest()
    print(analyzer.format_insights(insights))

    # ---- 7. 安全评估 ----
    section("7. 安全评估（写入时敏感扫描 + 异常访问）")
    assessor = SecurityAssessor(vault)
    daily = assessor.assess_daily()
    print(f"  每日异常访问评估: {daily['level']}")
    for a in daily.get("anomalies", []):
        print(f"    - {a.get('detail', a)}")

    # ---- 收尾 ----
    section("完成")
    print(f"数据已加密存于本机（不联网）。演示数据目录: {workdir}")
    print("所有结论的血缘 refs 均可用 `get <ref>` 回源核实。")


if __name__ == "__main__":
    main()
