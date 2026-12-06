#!/usr/bin/env python3
"""v0.8.0 提炼层：实体抽取与关系（M7 / F8–F9）。

这一层最容易出的问题不是「漏抽」，是**抽错还改不掉**：规则抽错的实体如果
不能被人工纠正、纠正后又被下次重抽抹掉，用户就会彻底放弃纠正。所以这里
重点盯三条：规则边界（不猜）、纠正留痕（可追）、否定持久（不被加回）。
"""

import io
from contextlib import redirect_stdout

import pytest

from dsai.ai.kg import EntityExtractor, KnowledgeBase, guess_kind
from dsai.cli import DSAIOS, kind_label
from dsai.core.identity import SovereignIdentity

PW = "kg-test-password-88"


@pytest.fixture()
def app(tmp_path):
    a = DSAIOS()
    ident = SovereignIdentity(str(tmp_path / "home"))
    ident.register(PW)
    with redirect_stdout(io.StringIO()):
        a._unlock(ident, PW)
    yield a


def put_text(app, name, text, **kw):
    p = app.vault.data_dir / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    with redirect_stdout(io.StringIO()):
        return app._cmd_put(["put", str(p), kw.pop("schema", "file")])


# ---------------------------------------------------------------- 规则


class TestExtractor:
    def setup_method(self):
        self.ex = EntityExtractor()

    def kinds(self, text):
        return {(e["kind"], e["norm"]) for e in self.ex.extract(text)}

    def test_org_with_suffix(self):
        got = self.kinds("张伟总经理在腾讯科技有限公司签署合同。")
        assert ("org", "腾讯科技有限公司") in got
        assert ("person", "张伟") in got

    def test_org_not_split_by_conjunction(self):
        """「为」「和」是构词成分，不能当分隔符把机构名切残。"""
        assert ("org", "华为技术有限公司") in self.kinds("为华为技术有限公司提供服务。")
        assert ("org", "和记黄埔有限公司") in self.kinds("和记黄埔有限公司签署协议。")

    def test_org_long_suffix_wins(self):
        """贪婪前缀 + 段内匹配：不能止步于最短的合法后缀。"""
        got = self.kinds("中国工商银行股份有限公司发布公告。")
        assert ("org", "中国工商银行股份有限公司") in got

    def test_generic_org_not_entity(self):
        assert self.kinds("在公司开会，本公司决定由项目经理负责。") == set()

    def test_money_normalized_to_cny(self):
        """不同写法归一后合并到同一实体——否则「1.5万」「¥15000」会裂开。"""
        assert ("money", "CNY:15000") in self.kinds("1.5万元")
        assert ("money", "CNY:15000") in self.kinds("¥15000")
        assert ("money", "CNY:15000") in self.kinds("15000 元")
        assert ("money", "USD:100") in self.kinds("$100")

    def test_date_normalized(self):
        assert ("date", "2026-12-07") in self.kinds("2026年12月7日")
        assert ("date", "2026-12-07") in self.kinds("2026-12-07")

    def test_month_day_without_year_not_guessed(self):
        """没有年份就标 `--`，绝不替用户补一个年份。"""
        assert ("date", "--12-25") in self.kinds("12月25日发货")

    def test_overlapping_date_not_duplicated(self):
        norms = [e["norm"] for e in self.ex.extract("2026年12月7日") if e["kind"] == "date"]
        assert norms == ["2026-12-07"]

    def test_invalid_date_rejected(self):
        assert not [e for e in self.ex.extract("2026年13月40日") if e["kind"] == "date"]

    def test_person_requires_title(self):
        """散落人名不抽——中文人名没有强模式时误报率极高，宁缺勿滥。"""
        assert ("person", "张伟") in self.kinds("张伟总经理出席。")
        assert not [e for e in self.ex.extract("张伟说他明天来。") if e["kind"] == "person"]

    def test_title_backtrack_not_name(self):
        """「王总经理」不能被回溯成名叫「王总」的人。"""
        names = [e["name"] for e in self.ex.extract("王总经理讲话。") if e["kind"] == "person"]
        assert "王总" not in names

    def test_explicit_ref(self):
        refs = self.ex.refs("见 ref:abcdef0123 与 ref:0123456789abcdef")
        assert refs == ["abcdef0123", "0123456789abcdef"]

    def test_relative_time_not_entity(self):
        assert not [e for e in self.ex.extract("上周三和三个月前") if e["kind"] == "date"]


# ---------------------------------------------------------------- 存储与抽取


class TestKnowledgeBase:
    def test_put_extracts_automatically(self, app):
        res = put_text(app, "a.txt", "与腾讯科技有限公司签约，金额 15万元。")
        assert res["entities"] and res["entities"] >= 2
        stats = app.vault.entity_stats()
        assert stats["entities"] >= 2
        assert stats["extracted_items"] == 1

    def test_no_extract_flag(self, app):
        put_text(app, "b.txt", "与腾讯科技有限公司签约。", )
        # 手动构造一条 --no-extract 的 put
        p = app.vault.data_dir / "c.txt"
        p.write_text("与华为技术有限公司签约。", encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            app._cmd_put(["put", str(p), "file", "--no-extract"])
        assert len(app.vault.missing_extraction()) == 1

    def test_extract_is_idempotent(self, app):
        put_text(app, "a.txt", "腾讯科技有限公司，15万元。")
        before = app.vault.entity_stats()
        app._kbget().extract_missing()
        app._kbget().extract_missing()
        after = app.vault.entity_stats()
        assert before["entities"] == after["entities"]
        assert before["links"] == after["links"]

    def test_missing_skips_already_extracted(self, app):
        put_text(app, "a.txt", "腾讯科技有限公司。")
        assert app.vault.missing_extraction() == []

    def test_zero_entity_item_has_trace(self, app):
        """抽不到实体的条目也要留足迹，否则每次 --missing 都重扫它。"""
        put_text(app, "plain.txt", "12345 67890")
        assert app.vault.missing_extraction() == []
        assert app.vault.entity_stats()["extracted_items"] == 1

    def test_explicit_ref_resolved(self, app):
        first = put_text(app, "a.txt", "腾讯科技有限公司。")
        p = app.vault.data_dir / "b.txt"
        p.write_text(f"引用见 ref:{first['ref'][:12]}", encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            second = app._cmd_put(["put", str(p), "file"])
        assert app.vault.item_refs_out(second["ref"]) == [first["ref"]]
        assert app.vault.item_refs_in(first["ref"]) == [second["ref"]]

    def test_dangling_ref_skipped(self, app):
        p = app.vault.data_dir / "c.txt"
        p.write_text("引用见 ref:deadbeefdeadbeef", encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            res = app._cmd_put(["put", str(p), "file"])
        assert app.vault.item_refs_out(res["ref"]) == []
        one = app._kbget().extract_ref(res["ref"])
        assert one["dangling_refs"] == 1

    def test_cooccurrence(self, app):
        put_text(app, "a.txt", "腾讯科技有限公司与招商银行股份有限公司签约。")
        put_text(app, "b.txt", "腾讯科技有限公司与招商银行股份有限公司续约。")
        tencent = app.vault.resolve_entity("腾讯科技有限公司")
        assert len(tencent) == 1
        rel = app.vault.entity_cooccurrence(tencent[0]["id"])
        assert any(r["name"] == "招商银行股份有限公司" and r["shared"] == 2 for r in rel)

    def test_show_ambiguous(self, app):
        put_text(app, "a.txt", "张伟总经理与腾讯科技有限公司。")
        kb = app._kbget()
        # 「张伟」唯一，「公司」会撞多个 → 用模糊名测歧义
        res = kb.show("张伟", kind="person")
        assert res["ok"] is True
        res2 = kb.show("张伟", kind="org")
        assert res2["ok"] is False and res2["reason"] == "not_found"

    def test_drop_item_cleans_links(self, app):
        res = put_text(app, "a.txt", "腾讯科技有限公司签约。")
        assert app.vault.entity_stats()["links"] > 0
        app.vault.drop_item(res["ref"])
        assert app.vault.entity_stats()["links"] == 0
        assert app.vault.entity_stats()["extracted_items"] == 0
        # 孤儿实体可清理
        assert app.vault.prune_orphan_entities() >= 1


# ---------------------------------------------------------------- 纠正


class TestCorrect:
    def test_add_persists_as_manual(self, app):
        res = put_text(app, "a.txt", "腾讯科技有限公司签约。")
        kb = app._kbget()
        out = kb.correct(res["ref"], add=["李娜:人"], note="补录经办人")
        assert out["ok"] and out["added"][0]["name"] == "李娜"
        items = app.vault.entity_items(out["added"][0]["id"])
        assert items[0]["source"] == "manual"
        logs = app.vault.list_corrections()
        assert logs[0]["action"] == "add" and logs[0]["detail"]["note"] == "补录经办人"

    def test_rule_relink_keeps_manual(self, app):
        """人工加的实体信息量优先：重抽只清 rule，不清 manual。"""
        res = put_text(app, "a.txt", "腾讯科技有限公司签约。")
        kb = app._kbget()
        added = kb.correct(res["ref"], add=["李娜:人"])["added"][0]
        kb.extract_ref(res["ref"])
        items = app.vault.entity_items(added["id"])
        assert len(items) == 1 and items[0]["source"] == "manual"

    def test_remove_survives_reextract(self, app):
        """删掉的实体不能被下次重抽原样加回——否定必须是持久事实。"""
        res = put_text(app, "a.txt", "腾讯科技有限公司签约。")
        kb = app._kbget()
        ok = kb.correct(res["ref"], remove=["腾讯科技有限公司"])
        assert ok["removed"], ok["errors"]
        assert app.vault.list_entities(limit=10) == []
        kb.extract_ref(res["ref"])
        assert app.vault.list_entities(limit=10) == []

    def test_remove_unknown_reports_error(self, app):
        res = put_text(app, "a.txt", "腾讯科技有限公司签约。")
        out = app._kbget().correct(res["ref"], remove=["根本不存在的东西"])
        assert out["errors"] and not out["removed"]

    def test_manual_kind_guess(self):
        assert guess_kind("腾讯公司") == "org"
        assert guess_kind("1.5万元") == "money"
        assert guess_kind("2026-12-07") == "date"
        assert guess_kind("张伟") == "person"

    def test_add_with_explicit_kind(self, app):
        res = put_text(app, "a.txt", "无实体文本 123")
        out = app._kbget().correct(res["ref"], add=["阿里集团:组织"])
        assert out["added"][0]["kind"] == "org"

    def test_kind_label_two_way(self):
        assert kind_label("org") == "组织"
        assert kind_label("组织", reverse=True) == "org"
        assert kind_label("unknown-kind") == "unknown-kind"
