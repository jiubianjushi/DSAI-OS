#!/usr/bin/env python3
"""v0.8.0 提炼层：周期回顾（M7 / F11）。

「周报」的价值全在**增量**：窗口外的数据一条都不该进来。这里主要盯窗口
边界——统计数字错了，报告看起来一样「正常」，比崩溃更难发现。
"""

import io
import sqlite3
from contextlib import redirect_stdout
from datetime import datetime, timedelta

import pytest

from dsai.ai.kg import KnowledgeBase
from dsai.ai.review import PERIODS, ReviewBuilder
from dsai.cli import DSAIOS
from dsai.core.identity import SovereignIdentity

PW = "review-test-password-11"


@pytest.fixture()
def env(tmp_path):
    app = DSAIOS()
    ident = SovereignIdentity(str(tmp_path / "home"))
    ident.register(PW)
    with redirect_stdout(io.StringIO()):
        app._unlock(ident, PW)
    for name, text in {
        "新合同.txt": "与腾讯科技有限公司签约，金额 15万元。",
        "旧合同.txt": "与招商银行股份有限公司签约，金额 3000元。",
    }.items():
        p = app.vault.data_dir / name
        p.write_text(text, encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            app._cmd_put(["put", str(p), "file"])
    return app


def backdate(app, name, days):
    """把条目 created 改到 N 天前，用来验证窗口边界。"""
    conn = sqlite3.connect(str(app.vault.db_path))
    conn.execute(
        "UPDATE items SET created = ? WHERE name = ?",
        ((datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"), name),
    )
    conn.commit()
    conn.close()


class TestWindow:
    def test_default_week(self, env):
        r = ReviewBuilder(env.vault).build("week")
        assert r["days"] == PERIODS["week"] == 7
        assert r["added"] == 2

    def test_old_item_excluded(self, env):
        backdate(env, "旧合同.txt", 20)
        r = ReviewBuilder(env.vault).build("week")
        assert r["added"] == 1
        assert [x["name"] for x in r["latest"]] == ["新合同.txt"]

    def test_old_item_included_in_longer_window(self, env):
        backdate(env, "旧合同.txt", 20)
        assert ReviewBuilder(env.vault).build("month")["added"] == 2
        assert ReviewBuilder(env.vault).build("quarter")["added"] == 2

    def test_days_override(self, env):
        backdate(env, "旧合同.txt", 10)
        r = ReviewBuilder(env.vault, ).build("week", days=3)
        assert r["days"] == 3 and r["added"] == 1
        r2 = ReviewBuilder(env.vault).build("week", days=15)
        assert r2["added"] == 2

    def test_days_clamped(self, env):
        assert ReviewBuilder(env.vault).build(days=0)["days"] == 1
        assert ReviewBuilder(env.vault).build(days=99999)["days"] == 3650


class TestContent:
    def test_aggregations(self, env):
        r = ReviewBuilder(env.vault).build("week")
        assert sum(r["by_class"].values()) == 2
        assert r["by_path"].get("/") == 2
        assert r["bytes"] > 0

    def test_entities_new(self, env):
        r = ReviewBuilder(env.vault, kb=KnowledgeBase(env.vault)).build("week")
        names = [e["name"] for e in r["new_entities"]]
        assert "腾讯科技有限公司" in names

    def test_pii_listed(self, env):
        p = env.vault.data_dir / "身份证.txt"
        p.write_text("身份证 110101199003072316", encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            env._cmd_put(["put", str(p), "file"])
        r = ReviewBuilder(env.vault).build("week")
        assert r["pii_count"] >= 1
        assert any(x["name"] == "身份证.txt" for x in r["pii_items"])

    def test_hotspots_count_reads(self, env):
        items = list(env.vault.query())
        env.vault.get(items[0]["ref"])
        r = ReviewBuilder(env.vault).build("week")
        assert r["hotspots"] and r["hotspots"][0]["reads"] >= 1

    def test_markdown_shape(self, env):
        b = ReviewBuilder(env.vault, kb=KnowledgeBase(env.vault))
        md = b.to_markdown(b.build("week"))
        assert md.startswith("# 周期回顾")
        assert "最近 7 天" in md
        assert "新增条目" in md
        assert "滚动窗口" in md
        assert "未联网" in md

    def test_empty_vault_markdown(self, tmp_path):
        app = DSAIOS()
        ident = SovereignIdentity(str(tmp_path / "home2"))
        ident.register(PW)
        with redirect_stdout(io.StringIO()):
            app._unlock(ident, PW)
        b = ReviewBuilder(app.vault)
        r = b.build("week")
        assert r["added"] == 0
        assert "没有新增条目" in b.to_markdown(r)


class TestCli:
    def test_cmd_review(self, env):
        with redirect_stdout(io.StringIO()):
            r = env._cmd_review(["review", "--week"])
        assert r["ok"] and r["days"] == 7 and r["markdown_chars"] > 100

    def test_cmd_review_month(self, env):
        with redirect_stdout(io.StringIO()):
            assert env._cmd_review(["review", "--month"])["days"] == 30

    def test_cmd_review_out(self, env, tmp_path):
        target = tmp_path / "out" / "review.md"
        with redirect_stdout(io.StringIO()):
            r = env._cmd_review(["review", "--days", "7", "--out", str(target)])
        assert target.exists()
        text = target.read_text(encoding="utf-8")
        assert text.startswith("# 周期回顾")
        assert r["out"] == str(target)

    def test_cmd_review_days(self, env):
        with redirect_stdout(io.StringIO()):
            assert env._cmd_review(["review", "--days", "5"])["days"] == 5
