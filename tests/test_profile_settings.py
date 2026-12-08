"""多档案、设置与会话的核心不变式。

这里测的是**约束**，不是界面：
- 档案之间零共享（I1）
- 新条目出站下限只往严改，且真的作用到 put
- 设置键白名单（拼错的键不静默生效）
- 会话消息是真条目（可数、可删、有角色）
"""

import pytest

from dsai.core import profile as P
from dsai.core import session as S
from dsai.core import settings as SET
from dsai.core.identity import SovereignIdentity
from dsai.core.vault import DataVault

PW = "test-pass-9f3a"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """把 ~ 指到临时目录——profile.root() 走 Path.home()。"""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


@pytest.fixture
def ident(home):
    identity = SovereignIdentity(str(P.resolve(P.DEFAULT_SLUG)))
    identity.register(PW)
    return identity


# ---- 档案 ----

def test_default_profile_is_root(home):
    """默认档案就是 ~/.dsai 本身，不做目录迁移。"""
    assert P.resolve("default") == P.root()
    assert P.resolve("work") == P.root() / "profiles" / "work"


def test_slug_validation(home):
    for bad in ("", "Work", "../escape", "a b", "_x", "-x"):
        with pytest.raises(P.ProfileError):
            P.resolve(bad) if bad else P.create(bad)
    with pytest.raises(P.ProfileError):
        P.create("default")          # 保留名


def test_profiles_are_isolated(home):
    """I1：两个档案的 DID、条目、统计完全独立。"""
    a = SovereignIdentity(str(P.resolve("default")))
    a.register(PW)
    b = SovereignIdentity(str(P.create("work")))
    b.register(PW)

    assert a.did != b.did

    va = DataVault(a.data_dir, a.get_master_key())
    vb = DataVault(b.data_dir, b.get_master_key())
    va.put("note", b"alpha-only", name="a.txt")

    assert va.stats()["total_items"] == 1
    assert vb.stats()["total_items"] == 0

    # 另一个档案看不到它的条目
    assert vb.items_under("/") == []


def test_default_cannot_be_destroyed(home, ident):
    with pytest.raises(P.ProfileError, match="默认档案不能删除"):
        P.destroy("default")


def test_destroy_removes_dir_and_registry(home):
    path = P.create("temp")
    identity = SovereignIdentity(str(path))
    identity.register(PW)
    P.backfill_did("temp", identity.did)

    assert path.exists()
    assert "temp" in P.slugs()

    result = P.destroy("temp")
    assert result["slug"] == "temp"
    assert not path.exists()
    assert "temp" not in P.slugs()


def test_switch_persists_choice(home, ident):
    path = P.create("work")
    SovereignIdentity(str(path)).register(PW)

    assert P.current() == "default"
    P.set_current("work")
    assert P.current() == "work"

    with pytest.raises(P.ProfileError):
        P.set_current("ghost")


def test_verify_password(home, ident):
    assert P.verify_password(ident, PW) is True
    assert P.verify_password(ident, "wrong") is False
    assert P.verify_password(None, PW) is False


# ---- 设置 ----

def test_settings_defaults(ident):
    values = SET.load(ident)
    # 下限默认 open = 不额外加严：这样新条目仍按分类定档，与 v1.0 行为一致。
    # 若默认成 gated，公开内容会被一个没人调过的默认值静默抬严。
    assert values["security.default_egress_policy"] == "open"
    assert values["interconnect.archive_enabled"] is False
    assert values["ui.theme"] == "dark"


def test_settings_roundtrip(ident):
    SET.apply(ident, {"ui.theme": "light", "ui.page_size": 120})
    values = SET.load(ident)
    assert values["ui.theme"] == "light"
    assert values["ui.page_size"] == 120


def test_settings_unknown_key_rejected(ident):
    with pytest.raises(SET.SettingsError, match="未知设置项"):
        SET.apply(ident, {"ui.theme2": "dark"})
    # 拼错的键不能静默写进去
    assert "ui.theme2" not in SET.load(ident)


def test_settings_type_and_range(ident):
    with pytest.raises(SET.SettingsError):
        SET.apply(ident, {"ui.page_size": 5})          # 小于 min
    with pytest.raises(SET.SettingsError):
        SET.apply(ident, {"ui.theme": "neon"})         # 不在 choices
    with pytest.raises(SET.SettingsError):
        SET.apply(ident, {"ui.page_size": "abc"})


def test_security_tier_needs_password(ident):
    with pytest.raises(SET.SettingsError, match="需要输入密码"):
        SET.apply(ident, {"security.allow_plaintext_preview": False})
    with pytest.raises(SET.SettingsError, match="密码不正确"):
        SET.apply(ident, {"security.allow_plaintext_preview": False},
                  password="wrong")
    SET.apply(ident, {"security.allow_plaintext_preview": False}, password=PW)
    assert SET.load(ident)["security.allow_plaintext_preview"] is False


def test_default_policy_only_tightens(ident):
    """下限只能收紧——放宽必须被拒，否则历史数据会被一键变得可外传。"""
    assert SET.load(ident)["security.default_egress_policy"] == "open"
    # 默认档就是最松档，重复设同一个值不算放宽（也不是错）
    SET.apply(ident, {"security.default_egress_policy": "open"}, password=PW)

    SET.apply(ident, {"security.default_egress_policy": "never"}, password=PW)
    assert SET.load(ident)["security.default_egress_policy"] == "never"

    # 已经到 never 之后，往 gated 也是放宽，同样拒绝
    with pytest.raises(SET.SettingsError, match="只能往严改"):
        SET.apply(ident, {"security.default_egress_policy": "gated"}, password=PW)
    # 也不能退回 open
    with pytest.raises(SET.SettingsError, match="只能往严改"):
        SET.apply(ident, {"security.default_egress_policy": "open"}, password=PW)


def test_settings_describe_groups(ident):
    data = SET.describe(ident)
    assert set(data["groups"]) == {"general", "security", "interconnect"}
    keys = {item["key"] for item in data["groups"]["security"]}
    assert "security.default_egress_policy" in keys
    assert all("label" in item and "value" in item
               for group in data["groups"].values() for item in group)


# ---- 会话 ----

def _make_app(home):
    from dsai.cli import DSAIOS
    from dsai.cli_contract import GlobalOptions

    opts = GlobalOptions()
    opts.command = ["__test__"]
    app = DSAIOS(opts)
    identity = SovereignIdentity(str(P.resolve(P.DEFAULT_SLUG)))
    if not (identity.keys_dir / "identity.json").exists():
        identity.register(PW)
    else:
        identity.unlock(PW)
    app._profile_slug = P.DEFAULT_SLUG
    app._unlock(identity, PW)
    return app


def test_session_messages_are_entries(home):
    """会话即条目：一轮对话产生两条可枚举、可删除的加密条目。"""
    app = _make_app(home)
    created = S.new_session(app, "不变式")
    path = created["path"]
    assert path.startswith(S.SESSION_ROOT + "/")

    result = S.chat(app, path, "第一条消息")
    assert result["mode"] in ("model", "rules")

    messages = S.transcript(app, path)
    assert len(messages) == 2
    assert messages[0]["role"] == "用户"
    assert messages[0]["content"] == "第一条消息"
    assert messages[1]["role"] == "助手"
    assert all(m["ref"] for m in messages)

    # 条目真的在库里（能数、能被 rm 找到）
    refs = {item["ref"] for item in app.vault.items_under(path)}
    assert {m["ref"] for m in messages} <= refs


def test_session_rules_mode_is_honest(home):
    """模型未就绪时不能返回像答案的文本。"""
    app = _make_app(home)
    path = S.new_session(app, "规则")["path"]
    result = S.chat(app, path, "帮我分析合同风险", mode="rules")
    assert result["mode"] == "rules"
    assert "规则模式" in result["reply"]
    assert "无法进行生成式回答" in result["reply"]


def test_session_empty_message_rejected(home):
    app = _make_app(home)
    path = S.new_session(app, "空消息")["path"]
    with pytest.raises(ValueError):
        S.chat(app, path, "   ")


def test_session_delete_leaves_no_entry(home):
    """删除会话里的条目走既有 rm 语义，删完遍历不到。"""
    app = _make_app(home)
    path = S.new_session(app, "删除")["path"]
    S.chat(app, path, "待删除")
    messages = S.transcript(app, path)
    assert len(messages) == 2

    for msg in messages:
        assert app.vault.delete(msg["ref"]) is True

    assert S.transcript(app, path) == []
    assert app.vault.items_under(path) == []


# ---- 新条目出站下限（v1.1.0 修掉「设置项名不副实」） ----

def test_tighten_only_raises():
    """下限只抬不放：这是设置项唯一被允许的方向。"""
    from dsai.core.egress import tighten

    assert tighten("gated", "open") == "gated"      # 下限更松 → 不动
    assert tighten("open", "gated") == "gated"      # 抬到下限
    assert tighten("open", "never") == "never"
    assert tighten("never", "open") == "never"      # 已经更严 → 不动
    assert tighten("gated", "gated") == "gated"


def test_floor_policy_falls_back_to_open():
    """设置读不出来时按 open 兜底：不能静默把公开内容抬成 gated。"""
    from dsai.core.egress import floor_policy

    assert floor_policy(None) == "open"


def test_put_honours_floor(home):
    """设置必须真的管 put——原先它只影响归档条目与界面徽章，等于摆设。"""
    from dsai.core.egress import floor_policy

    app = _make_app(home)
    src = home / "note.txt"
    src.write_text("买牛奶和鸡蛋", encoding="utf-8")

    first = app._dispatch(["put", str(src)], capture=True)
    assert first["policy"] == "gated"     # 默认下限 open → 仍按分类定档

    SET.apply(app.identity, {"security.default_egress_policy": "never"}, password=PW)
    assert floor_policy(app.identity) == "never"
    second = app._dispatch(["put", str(src)], capture=True)
    assert second["policy"] == "never"
    # 定档是入库即写死的，不是看设置现算：先存那条仍是 gated
    assert app.vault.get_meta(first["ref"])["egress_policy"] == "gated"


def test_put_explicit_policy_beats_floor(home):
    """``--policy`` 是对「这一条」说的话，下限是对「默认值」说的话：前者优先。"""
    app = _make_app(home)
    SET.apply(app.identity, {"security.default_egress_policy": "never"}, password=PW)
    src = home / "note.txt"
    src.write_text("会议纪要", encoding="utf-8")

    out = app._dispatch(["put", str(src), "--policy", "open"], capture=True)
    assert out["policy"] == "open"
    assert app.vault.get_meta(out["ref"])["egress_policy"] == "open"


# ---- 新条目出站下限（v1.1.0 修掉「设置项名不副实」） ----

def test_tighten_only_raises():
    """下限只抬不放：这是设置项唯一被允许的方向。"""
    from dsai.core.egress import tighten

    assert tighten("gated", "open") == "gated"      # 下限更松 → 不动
    assert tighten("open", "gated") == "gated"      # 抬到下限
    assert tighten("open", "never") == "never"
    assert tighten("never", "open") == "never"      # 已经更严 → 不动
    assert tighten("gated", "gated") == "gated"


def test_floor_policy_falls_back_to_open():
    """设置读不出来时按 open 兜底：不能静默把公开内容抬成 gated。"""
    from dsai.core.egress import floor_policy

    assert floor_policy(None) == "open"


def test_put_honours_floor(home):
    """设置必须真的管 put——原先它只影响归档条目与界面徽章，等于摆设。"""
    from dsai.core.egress import floor_policy

    app = _make_app(home)
    src = home / "note.txt"
    src.write_text("买牛奶和鸡蛋", encoding="utf-8")

    first = app._dispatch(["put", str(src)], capture=True)
    assert first["policy"] == "gated"     # 默认下限 open → 仍按分类定档

    SET.apply(app.identity, {"security.default_egress_policy": "never"}, password=PW)
    assert floor_policy(app.identity) == "never"
    second = app._dispatch(["put", str(src)], capture=True)
    assert second["policy"] == "never"
    # 定档是入库即写死的，不是看设置现算：先存那条仍是 gated
    assert app.vault.get_meta(first["ref"])["egress_policy"] == "gated"


def test_put_explicit_policy_beats_floor(home):
    """``--policy`` 是对「这一条」说的话，下限是对「默认值」说的话：前者优先。"""
    app = _make_app(home)
    SET.apply(app.identity, {"security.default_egress_policy": "never"}, password=PW)
    src = home / "note.txt"
    src.write_text("会议纪要", encoding="utf-8")

    out = app._dispatch(["put", str(src), "--policy", "open"], capture=True)
    assert out["policy"] == "open"
    assert app.vault.get_meta(out["ref"])["egress_policy"] == "open"
