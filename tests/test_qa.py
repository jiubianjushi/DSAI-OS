#!/usr/bin/env python3
"""v0.8.0 提炼层：知识库问答（M7 / F10）。

这里测的不是「答得准不准」（那是模型的事），而是**不许编**这条硬约束：
没有模型就不生成、生成的每句要么有来源、要么被明确标为「没有来源」、
凭空出现的 ref 必须被剔除。这些都能在不让模型参与的前提下断言。
"""

import io
from contextlib import redirect_stdout

import pytest

from dsai.ai.kg import KnowledgeBase
from dsai.ai.qa import AskEngine
from dsai.cli import DSAIOS
from dsai.core.identity import SovereignIdentity

PW = "qa-test-password-99"

DOCS = {
    "合同-腾讯.txt": "与腾讯科技有限公司签署服务合同，金额 15万元，签署日期 2026年12月7日。",
    "会议纪要.txt": "腾讯科技有限公司二期项目预算 8万元，2026年12月10日交付。",
    "银行流水.md": "招商银行股份有限公司账户，2026年12月5日支出 3000元。",
}


class FakeLLM:
    """确定性假模型：把 prompt 里的第一个 ref 抄回来，便于断言回源。"""

    is_neural = True
    backend_name = "fake"

    def __init__(self, template=None):
        self.template = template
        self.prompt = ""

    def generate(self, prompt, max_tokens=256):
        self.prompt = prompt
        if self.template is not None:
            return self.template
        import re
        refs = re.findall(r"ref:([0-9a-f]{8})", prompt)
        return f"金额为 15 万元。 [ref:{refs[0]}]"


class BoomLLM:
    is_neural = True
    backend_name = "boom"

    def generate(self, prompt, max_tokens=256):
        raise RuntimeError("模型炸了")


@pytest.fixture()
def env(tmp_path):
    app = DSAIOS()
    ident = SovereignIdentity(str(tmp_path / "home"))
    ident.register(PW)
    with redirect_stdout(io.StringIO()):
        app._unlock(ident, PW)
    for name, text in DOCS.items():
        p = app.vault.data_dir / name
        p.write_text(text, encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            app._cmd_put(["put", str(p), "file"])
    return app


def engine(env, llm=None, **kw):
    return AskEngine(env.vault, llm=llm, embedder=env.embedder,
                     kb=KnowledgeBase(env.vault), **kw)


class TestDegraded:
    """无模型时必须降级为「只检索」，一个字都不生成。"""

    def test_no_llm_returns_retrieval(self, env):
        r = engine(env).ask("腾讯的合同金额")
        assert r["ok"] is True
        assert r["mode"] == "retrieval"
        assert r["answer"] is None
        assert r["digest"], "降级模式也必须给出检索摘要"
        assert any("未生成任何文字" in w for w in r["warnings"])

    def test_rule_backend_is_not_generation(self, env):
        """规则后端不是生成模型：不能拿模板冒充问答。"""
        r = engine(env, llm=env.ai).ask("腾讯的合同金额")
        assert r["mode"] == "retrieval" and r["answer"] is None

    def test_no_llm_flag_overrides_model(self, env):
        llm = FakeLLM()
        r = engine(env, llm=llm).ask("腾讯的合同金额", allow_llm=False)
        assert r["mode"] == "retrieval"
        assert llm.prompt == "", "允许调用时都不该调模型，--no-llm 下更不能"

    def test_model_error_downgrades(self, env):
        r = engine(env, llm=BoomLLM()).ask("腾讯的合同金额")
        assert r["mode"] == "retrieval"
        assert any("生成失败" in w for w in r["warnings"])


class TestGenerated:
    def test_answer_with_claims(self, env):
        r = engine(env, llm=FakeLLM()).ask("腾讯的合同金额")
        assert r["mode"] == "generated"
        assert r["answer"]
        assert r["claims"] and r["claims"][0]["refs"]

    def test_prompt_binds_evidence(self, env):
        llm = FakeLLM()
        engine(env, llm=llm).ask("腾讯的合同金额")
        assert "只能依据下面的资料回答" in llm.prompt
        assert "资料中没有足够信息" in llm.prompt
        # 每条证据都以 ref: 前缀进 prompt，模型才可能标对来源
        assert llm.prompt.count("ref:") >= 1

    def test_unknown_ref_removed(self, env):
        r = engine(env, llm=FakeLLM("答案在这里。[ref:deadbeef]")).ask("腾讯")
        assert r["unsupported_refs"] == ["deadbeef"]
        assert not r["claims"]
        assert any("不在本次证据集合内" in w for w in r["warnings"])

    def test_unattributed_flagged(self, env):
        r = engine(env, llm=FakeLLM("完全凭空的一句结论。")).ask("腾讯")
        assert r["unattributed"] == ["完全凭空的一句结论。"]
        assert any("没有标注来源" in w for w in r["warnings"])

    def test_ref_after_period_belongs_to_previous_sentence(self, env):
        """模型的排版常把标注写在句号后面，归属不能错位。"""
        llm = FakeLLM()
        probe = engine(env, llm=llm).ask("腾讯")
        ref8 = probe["evidence"][0]["ref8"]
        r = engine(env, llm=FakeLLM(f"金额是 15 万元。 [ref:{ref8}] 别的先不说。")).ask("腾讯")
        assert r["claims"][0]["text"].startswith("金额是 15 万元")
        assert r["claims"][0]["refs"] == [probe["evidence"][0]["ref"]]
        assert r["unattributed"] == ["别的先不说。"]


class TestRetrieval:
    def test_empty_question(self, env):
        assert engine(env).ask("   ")["ok"] is False

    def test_empty_vault(self, tmp_path):
        app = DSAIOS()
        ident = SovereignIdentity(str(tmp_path / "home2"))
        ident.register(PW)
        with redirect_stdout(io.StringIO()):
            app._unlock(ident, PW)
        r = AskEngine(app.vault, kb=KnowledgeBase(app.vault)).ask("随便问问")
        assert r["ok"] is False and r["reason"] == "empty_vault"

    def test_entity_channel_matches_short_name(self, env):
        """用户不会写全称：问题里的「腾讯」要能命中「腾讯科技有限公司」。"""
        r = engine(env).ask("腾讯的合同金额")
        assert r["channels"]["entity"] >= 1
        names = [e["name"] for e in r["evidence"]]
        assert "合同-腾讯.txt" in names

    def test_keyword_channel(self, env):
        r = engine(env).ask("银行流水")
        assert r["channels"]["keyword"] >= 1
        assert r["evidence"][0]["name"] == "银行流水.md"

    def test_top_k_bounds(self, env):
        r = engine(env, top_k=1).ask("腾讯")
        assert len(r["evidence"]) <= 1

    def test_deterministic(self, env):
        a = engine(env).ask("腾讯的合同金额")
        b = engine(env).ask("腾讯的合同金额")
        assert [e["ref"] for e in a["evidence"]] == [e["ref"] for e in b["evidence"]]

    def test_evidence_has_ref_and_channels(self, env):
        r = engine(env).ask("腾讯")
        for ev in r["evidence"]:
            assert ev["ref"] and ev["ref8"] == ev["ref"][:8]
            assert ev["channels"]


class TestCli:
    def test_cmd_ask_structured(self, env):
        with redirect_stdout(io.StringIO()):
            r = env._cmd_ask(["ask", "腾讯的合同金额", "--top-k", "3"])
        assert r["ok"] and r["mode"] in ("generated", "retrieval")
        assert r["top_k"] == 3

    def test_cmd_ask_rejects_bad_topk(self, env):
        from dsai.cli_contract import CliError
        with pytest.raises(CliError):
            with redirect_stdout(io.StringIO()):
                env._cmd_ask(["ask", "腾讯", "--top-k", "999"])

    def test_cmd_ask_needs_question(self, env):
        from dsai.cli_contract import CliError
        with pytest.raises(CliError):
            with redirect_stdout(io.StringIO()):
                env._cmd_ask(["ask", "--top-k", "3"])
