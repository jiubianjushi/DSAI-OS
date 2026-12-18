#!/usr/bin/env python3
"""交易期 T5 — 授权撮合目录测试（首个服务端组件）。

验收面（docs/trading-delivery-plan.md §5 T5 / docs/trading-directory-boundary.md）：
- 目录整库 dump 后全文搜索搜不到任何用户数据正文；被完全攻破只得元数据/摘要/凭证 ID；
- 服务端拒收正文/密钥分片/可逆映射字段，也拒收价格/金额/余额/托管字段；
- 目录无价格入口：无价格/余额路由（404）、模块无价格/余额函数、响应无金额字段；
- 条件匹配/引荐复用 R1–R7（含候选范围），返回全部相容项，不排序、不竞价；
- 登记以签名信封为凭：冒名/篡改/类型不符均拒；重复幂等、撤回生效；
- HTTP 服务 + 客户端 + CLI 全流程；重启后元数据仍在。
"""

import ast
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from dsai.cli import DSAIOS
from dsai.cli_contract import CliError
from dsai.core.identity import SovereignIdentity
from dsai.core.udi import UDI
from dsai.core.vault import DataVault
from dsai.trading import directory as directory_mod
from dsai.trading.directory import (
    DIRECTORY_PROTOCOL,
    DIRECTORY_ROUTES,
    DirectoryClient,
    DirectoryRejected,
    DirectoryServer,
    DirectoryService,
    DirectoryUnreachable,
)
from dsai.trading.envelope import build_envelope
from dsai.trading.market import Order

RAW_MARKER = "RAW_SECRET_MARKER_9f3a"

AGG_VIEW = {
    "kind": "aggregate",
    "group_by": ["age_band"],
    "metrics": [{"name": "count"}, {"name": "avg", "field": "cost"}],
    "min_group": 20,
}
AGG_JSON = json.dumps(AGG_VIEW, ensure_ascii=False)

_LISTING_RECORD_KEYS = {
    "kind", "listing_id", "seller_did", "schema", "classification", "tags",
    "size", "trade_type", "purpose", "terms", "domain", "constraints",
    "disclosure", "ref8", "disclosure_digest", "proof_digest", "status",
    "registered_at", "withdrawn_at",
}
_DEMAND_RECORD_KEYS = {
    "kind", "order_id", "buyer_did", "listing_id", "schema", "trade_type",
    "purpose", "ttl_hours", "uses", "wanted_view", "wanted_view_digest",
    "accepts", "domain", "status", "registered_at", "withdrawn_at",
}
_DEAL_RECORD_KEYS = {
    "kind", "deal_id", "listing_id", "order_id", "seller_did", "buyer_did",
    "credential_id", "terms", "purpose", "view_digest", "recorded_at",
}


def _records():
    rows = []
    for i in range(40):
        rows.append({
            "age_band": "60-69" if i < 20 else "30-39",
            "cost": 100 + i,
            "name": f"patient-{i}",
            "note": f"{RAW_MARKER}-{i}",
        })
    return rows


def _full_app(tmp_path, name):
    """一台「机器」：独立身份 + 保险箱（同在身份目录，与 CLI 路径一致）。"""
    app = DSAIOS()
    s = SovereignIdentity(str(tmp_path / name / "ident"))
    s.register("pw-" + name)
    vault = DataVault(s.data_dir, s.get_master_key())
    app.identity = s
    app.vault = vault
    app.udi = UDI(vault)
    app.ai = None
    return app


def _put_records(app, marker=RAW_MARKER):
    raw = json.dumps(_records(), ensure_ascii=False).replace(
        RAW_MARKER, marker).encode("utf-8")
    return app.vault.put(
        "records", raw, classification="personal", name="visits.json",
        mime="application/json", summary="住院记录", pii=[],
    )


def _listing_env(app, lid, *, identity=None, payload_patch=None):
    listing = app._market_platform().get_listing(lid)
    assert listing is not None
    payload = listing.to_dict()
    if payload_patch:
        payload.update(payload_patch)
    return build_envelope("listing", payload, identity=identity or app.identity)


def _demand_env(app, did, *, identity=None, payload_patch=None):
    order = app._market_platform().get_order(did)
    assert order is not None
    payload = order.to_dict()
    if payload_patch:
        payload.update(payload_patch)
    return build_envelope("demand", payload, identity=identity or app.identity)


def _register_demand(service, app, **overrides):
    """直接构造并登记一条需求（用于逐条验证 R1–R7 的引荐筛选）。"""
    params = dict(
        buyer_did=app.identity.did, schema="records", trade_type="lease",
        purpose="analysis", ttl_hours=12, uses=3, wanted_view=dict(AGG_VIEW),
        accepts={"attribution": False, "reciprocal": False}, domain="health",
    )
    params.update(overrides)
    order = Order(**params)
    env = build_envelope("demand", order.to_dict(), identity=app.identity)
    res = service.register_demand(env)
    return res, order.order_id


def _walk_keys(obj):
    """遍历 JSON 结构里所有字典键（用于断言无禁入字段）。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_keys(item)


@pytest.fixture
def pair(tmp_path):
    a = _full_app(tmp_path, "A")
    b = _full_app(tmp_path, "B")
    ref = _put_records(a)
    offer = a._trade_market_offer([
        ref, "--purpose", "analysis", "--ttl", "24", "--limit", "5",
        "--terms", "grant", "--view", AGG_JSON, "--domain", "health",
    ])
    demand = b._trade_market_demand([
        "--to", b.identity.did, "--purpose", "analysis", "--schema", "records",
        "--ttl", "12", "--uses", "3", "--view", AGG_JSON, "--domain", "health",
    ])
    return {"a": a, "b": b, "ref": ref, "lid": offer["offer_id"],
            "did": demand["demand_id"], "tmp": tmp_path}


# ----------------------------------------------------------------------
# 存储约束、字段拒收、无价格入口（F64 / F70 / F71）
# ----------------------------------------------------------------------
class TestDirectoryStorage:
    def test_dump_carries_only_metadata_digests_and_no_content(self, pair):
        a, b, ref, lid, did = (pair["a"], pair["b"], pair["ref"],
                               pair["lid"], pair["did"])
        tmp = pair["tmp"]
        store = tmp / "directory.json"
        svc = DirectoryService(str(store))

        # 正文、文件名、原始引用、主密钥、证明正文都不应进入目录
        env = _listing_env(a, lid, payload_patch={
            "description": RAW_MARKER,
            "proof": {"mode": "view", "view_digest": "sha256:" + "a" * 64,
                      "pii_masked": 1, "reversible": False,
                      "note": RAW_MARKER},
        })
        res = svc.register_listing(env)
        assert res["registered"] is True and res["duplicate"] is False
        assert res["seller_did"] == a.identity.did
        assert res["ref8"] == ref[:8]
        assert res["disclosure_digest"].startswith("sha256:")
        assert res["proof_digest"].startswith("sha256:")
        assert len(svc.listings[lid]["ref8"]) == 8

        dres = svc.register_demand(_demand_env(b, did))
        assert dres["registered"] is True
        assert dres["wanted_view_digest"].startswith("sha256:")

        dump = svc.dumps()
        on_disk = store.read_text("utf-8")
        master_hex = a.identity.get_master_key().hex()
        for blob in (dump, on_disk):
            assert RAW_MARKER not in blob
            assert "patient-" not in blob
            assert "visits.json" not in blob
            assert ref not in blob                 # 完整引用不入库，只有 ref8
            assert master_hex not in blob          # 主密钥不入库
            assert "description" not in blob       # 去标识化描述不入库
            assert "necessity" not in blob         # 必要性声明不入库
            assert "data_ref" not in blob
        parsed = json.loads(dump)
        rec = parsed["listings"][0]
        assert set(rec) <= _LISTING_RECORD_KEYS
        assert set(parsed["demands"][0]) <= _DEMAND_RECORD_KEYS

    def test_rejects_content_key_material_and_mapping_fields(self, pair):
        a, lid, tmp = pair["a"], pair["lid"], pair["tmp"]
        svc = DirectoryService(str(tmp / "dir.json"))
        forbidden = ["content", "contents", "body", "plaintext", "text",
                     "raw", "data", "records", "rows", "entry", "file",
                     "bytes", "master_key", "key", "shards", "key_shares",
                     "secret", "mapping", "reversible_map", "reidentify_map",
                     "正文", "密钥", "分片", "映射"]
        for key in forbidden:
            env = _listing_env(a, lid, payload_patch={key: RAW_MARKER})
            with pytest.raises(DirectoryRejected) as ei:
                svc.register_listing(env)
            assert "不接受字段" in str(ei.value), key
            assert svc.listings == {}
        # 嵌套字段同样拒收
        listing = a._market_platform().get_listing(lid)
        nested_constraints = dict(listing.constraints, content=RAW_MARKER)
        env = _listing_env(a, lid, payload_patch={
            "constraints": nested_constraints})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "不接受字段" in str(ei.value)
        # 未声明字段（即使名字不含禁词）也不收
        env = _listing_env(a, lid, payload_patch={"extra_blob": "x"})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "只收元数据" in str(ei.value)
        assert svc.listings == {}
        assert not (tmp / "dir.json").exists()

    def test_rejects_money_fields_and_has_no_price_surface(self, pair):
        a, lid, tmp = pair["a"], pair["lid"], pair["tmp"]
        svc = DirectoryService(str(tmp / "dir.json"))
        for key in ["price", "amount", "currency", "balance", "deposit",
                    "credit", "credits", "payment", "fee", "escrow",
                    "settle", "价格", "金额", "余额", "货币", "充值", "提现",
                    "托管", "支付", "结算"]:
            env = _listing_env(a, lid, payload_patch={key: 100})
            with pytest.raises(DirectoryRejected) as ei:
                svc.register_listing(env)
            assert "不定价" in str(ei.value) or "资金" in str(ei.value), key
        # 条款里夹带金额
        env = _listing_env(a, lid, payload_patch={
            "terms": {"basis": "grant", "amount": 10}})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "不定价" in str(ei.value) or "资金" in str(ei.value)
        assert svc.listings == {}

        # 目录侧没有价格/余额/托管入口：声明与路由
        health = svc.health()
        assert health["pricing"] is False and health["custody"] is False
        assert health["service"] == DIRECTORY_PROTOCOL
        banned = {"price", "prices", "balance", "deposit", "pay", "payment",
                  "amount", "currency", "charge", "refund", "settle",
                  "settlement", "escrow", "credits"}
        for route in DIRECTORY_ROUTES:
            assert not (set(route.strip("/").split("/")) & banned), route
            assert not (set(route.strip("/").split("-")) & banned), route
        # 模块里没有任何价格/余额/支付函数（AST 可证）
        src = Path(directory_mod.__file__).read_text("utf-8")
        tree = ast.parse(src)
        names = [n.name for n in ast.walk(tree)
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                                   ast.ClassDef))]
        for name in names:
            tokens = set(name.strip("_").lower().split("_"))
            assert not (tokens & banned), name

    def test_envelope_signature_impersonation_and_kind_rejected(self, pair):
        a, b, lid, did, tmp = (pair["a"], pair["b"], pair["lid"],
                               pair["did"], pair["tmp"])
        svc = DirectoryService(str(tmp / "dir.json"))
        # 篡改签名后的内容
        env = _listing_env(a, lid)
        env["payload"]["size"] = 999999
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "信封校验失败" in str(ei.value)
        # 冒名：B 签名但 seller_did 写 A
        payload = a._market_platform().get_listing(lid).to_dict()
        forged = build_envelope("listing", payload, identity=b.identity)
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(forged)
        assert "seller_did 与信封签名来源不一致" in str(ei.value)
        # 冒名需求
        dpayload = b._market_platform().get_order(did).to_dict()
        forged_d = build_envelope("demand", dpayload, identity=a.identity)
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_demand(forged_d)
        assert "buyer_did 与信封签名来源不一致" in str(ei.value)
        # 信封类型不符
        wrong_kind = build_envelope("demand", dpayload, identity=b.identity)
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(wrong_kind)
        assert "信封类型不符" in str(ei.value)
        # 非对象/坏格式
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing({"format": "nope"})
        assert "信封校验失败" in str(ei.value)
        assert svc.listings == {} and svc.demands == {}

    def test_registration_validation_rejects_bad_metadata(self, pair):
        a, b, lid, did, tmp = (pair["a"], pair["b"], pair["lid"],
                               pair["did"], pair["tmp"])
        svc = DirectoryService(str(tmp / "dir.json"))
        # copy 已作废
        env = _listing_env(a, lid, payload_patch={"trade_type": "copy"})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "副本交易不提供" in str(ei.value)
        # critical 不开放授权
        env = _listing_env(a, lid, payload_patch={"classification": "critical"})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "critical" in str(ei.value)
        # 用途非法
        env = _listing_env(a, lid, payload_patch={"purpose": "marketing"})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "用途" in str(ei.value)
        # 披露类型非法
        env = _listing_env(a, lid, payload_patch={
            "disclosure": {"kinds": ["full_dump"]}})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "kinds 非法" in str(ei.value)
        # 聚合 min_group 低于下限
        env = _listing_env(a, lid, payload_patch={
            "disclosure": {"kinds": ["aggregate"], "min_group": 5}})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "min_group" in str(ei.value)
        # 约束含未声明字段
        env = _listing_env(a, lid, payload_patch={
            "constraints": {"purposes": ["analysis"], "discount": 0.5}})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(env)
        assert "未声明字段" in str(ei.value)
        # 需求：用途非法 / use 非正 / 非 open 状态
        env = _demand_env(b, did, payload_patch={"purpose": "marketing"})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_demand(env)
        assert "用途" in str(ei.value)
        env = _demand_env(b, did, payload_patch={"uses": 0})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_demand(env)
        assert "次数" in str(ei.value)
        env = _demand_env(b, did, payload_patch={"status": "matched"})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_demand(env)
        assert "只登记 open" in str(ei.value)
        assert svc.listings == {} and svc.demands == {}

    def test_duplicate_registration_is_idempotent_and_withdraw_works(self, pair):
        a, b, lid, did, tmp = (pair["a"], pair["b"], pair["lid"],
                               pair["did"], pair["tmp"])
        svc = DirectoryService(str(tmp / "dir.json"))
        env = _listing_env(a, lid)
        first = svc.register_listing(env)
        again = svc.register_listing(env)
        assert first["registered"] is True
        assert again["registered"] is False and again["duplicate"] is True
        assert len(svc.listings) == 1

        d1 = svc.register_demand(_demand_env(b, did))
        d2 = svc.register_demand(_demand_env(b, did))
        assert d1["registered"] is True and d2["duplicate"] is True
        assert len(svc.demands) == 1

        # 撤回：挂牌本地 withdrawn → 目录随信封状态标记撤回，不再被引荐
        platform = a._market_platform()
        assert platform.cancel_listing(lid) is True
        wd = svc.register_listing(_listing_env(a, lid))
        assert wd["withdrawn"] is True and wd["status"] == "withdrawn"
        assert svc.browse_listings()["count"] == 0
        assert svc.browse_listings(include_withdrawn=True)["listings"][0][
            "status"] == "withdrawn"
        assert svc.refer(order_id=did)["count"] == 0
        assert svc.refer(listing_id=lid)["count"] == 0

        # 未登记过的撤回请求 → 404
        other = _listing_env(a, lid, payload_patch={
            "listing_id": "offer_never_registered", "status": "withdrawn"})
        with pytest.raises(DirectoryRejected) as ei:
            svc.register_listing(other)
        assert ei.value.status == 404

        # 需求撤回
        b._market_platform().cancel_order(did)
        dwd = svc.register_demand(_demand_env(b, did))
        assert dwd["withdrawn"] is True
        assert svc.browse_demands()["count"] == 0

    def test_referral_uses_r1_r7_returns_all_compatible_no_ranking(self, pair):
        a, b, ref, lid, did, tmp = (pair["a"], pair["b"], pair["ref"],
                                    pair["lid"], pair["did"], pair["tmp"])
        svc = DirectoryService(str(tmp / "dir.json"))
        svc.register_listing(_listing_env(a, lid))
        svc.register_demand(_demand_env(b, did))

        res = svc.refer(order_id=did)
        assert res["for"] == "demand" and res["count"] == 1
        m = res["matches"][0]
        assert m["listing_id"] == lid
        assert m["seller_did"] == a.identity.did
        assert m["ref8"] == ref[:8]
        assert m["disclosure_digest"].startswith("sha256:")
        assert {"R1", "R2", "R3", "R4", "R5", "R6", "R7"} <= set(m["satisfied"])
        assert "data_ref" not in m and "content" not in m
        body = json.dumps(res, ensure_ascii=False)
        assert RAW_MARKER not in body
        assert "price" not in body and "amount" not in body

        back = svc.refer(listing_id=lid)
        assert back["for"] == "listing" and back["count"] == 1
        assert back["matches"][0]["order_id"] == did

        # 逐条不相容的需求都不出现在引荐里
        _, bad_ttl = _register_demand(svc, b, ttl_hours=48)      # R3
        _, bad_uses = _register_demand(svc, b, uses=9)            # R4
        _, bad_domain = _register_demand(svc, b, domain="finance")  # R7
        _, bad_purpose = _register_demand(svc, b, purpose="modeling")  # R2
        _, bad_schema = _register_demand(svc, b, schema="other")  # 候选范围
        _, bad_view = _register_demand(svc, b, wanted_view={
            "kind": "aggregate", "group_by": ["age_band"],
            "metrics": [{"name": "count"}], "min_group": 10})    # R5
        assert svc.refer(order_id=did)["count"] == 1
        for oid in (bad_ttl, bad_uses, bad_domain, bad_purpose,
                    bad_schema, bad_view):
            assert svc.refer(order_id=oid)["count"] == 0, oid

        # 再登记一条同条件挂牌：需求被引荐到**全部**相容项（不是只给第一条）
        ref2 = _put_records(a, marker="SECOND_MARKER_x")
        offer2 = a._trade_market_offer([
            ref2, "--purpose", "analysis", "--ttl", "24", "--limit", "5",
            "--terms", "grant", "--view", AGG_JSON, "--domain", "health",
        ])
        svc.register_listing(_listing_env(a, offer2["offer_id"]))
        both = svc.refer(order_id=did)
        assert both["count"] == 2
        assert [x["listing_id"] for x in both["matches"]] == [
            lid, offer2["offer_id"]]
        # 引荐不改变任何状态、不排序
        assert svc.listings[lid]["status"] == "open"

        # 引荐参数校验
        with pytest.raises(DirectoryRejected):
            svc.refer()
        with pytest.raises(DirectoryRejected):
            svc.refer(order_id=did, listing_id=lid)
        with pytest.raises(DirectoryRejected) as ei:
            svc.refer(order_id="demand_missing")
        assert ei.value.status == 404
        with pytest.raises(DirectoryRejected) as ei:
            svc.refer(listing_id="offer_missing")
        assert ei.value.status == 404

    def test_deal_event_requires_party_and_credential_and_no_money(self, pair):
        a, b, ref, lid, did, tmp = (pair["a"], pair["b"], pair["ref"],
                                    pair["lid"], pair["did"], pair["tmp"])
        svc = DirectoryService(str(tmp / "dir.json"))
        match_payload = {
            "listing_id": lid, "order_id": did,
            "seller_did": a.identity.did, "buyer_did": b.identity.did,
            "data_ref": ref, "trade_type": "lease", "purpose": "analysis",
            "terms": {"basis": "grant"}, "satisfied": ["R1", "R2"],
            "credential_id": "cred_deal_001",
        }
        env = build_envelope("match", match_payload, identity=a.identity)
        res = svc.record_deal(env)
        assert res["registered"] is True and res["id"].startswith("deal_")
        assert res["credential_id"] == "cred_deal_001"
        dup = svc.record_deal(env)
        assert dup["registered"] is False and dup["duplicate"] is True

        deals = svc.list_deals()
        assert deals["count"] == 1
        rec = deals["deals"][0]
        assert set(rec) <= _DEAL_RECORD_KEYS
        assert rec["credential_id"] == "cred_deal_001"
        assert rec["terms"] == {"basis": "grant"}
        dump = svc.dumps()
        assert RAW_MARKER not in dump and ref not in dump
        assert '"amount"' not in dump and '"price"' not in dump

        # 缺凭证 ID
        nope = dict(match_payload)
        nope.pop("credential_id")
        with pytest.raises(DirectoryRejected) as ei:
            svc.record_deal(build_envelope("match", nope, identity=a.identity))
        assert "credential_id" in str(ei.value)
        # 非当事一方签名
        forged = build_envelope("match", match_payload, identity=b.identity)
        forged["payload"]["seller_did"] = a.identity.did  # 不改签名场景另测
        c = _full_app(tmp, "C")
        forged_c = build_envelope("match", match_payload, identity=c.identity)
        with pytest.raises(DirectoryRejected) as ei:
            svc.record_deal(forged_c)
        assert "只能由当事一方登记" in str(ei.value)
        # 条款夹带金额
        with_money = dict(match_payload,
                          terms={"basis": "grant", "amount": 5},
                          credential_id="cred_deal_002")
        with pytest.raises(DirectoryRejected) as ei:
            svc.record_deal(build_envelope("match", with_money,
                                           identity=a.identity))
        assert "不定价" in str(ei.value) or "资金" in str(ei.value)
        # 信封类型不符
        with pytest.raises(DirectoryRejected) as ei:
            svc.record_deal(_demand_env(b, did))
        assert "信封类型不符" in str(ei.value)

    def test_store_persists_and_dump_contains_no_forbidden_key(self, pair):
        a, b, ref, lid, did, tmp = (pair["a"], pair["b"], pair["ref"],
                                    pair["lid"], pair["did"], pair["tmp"])
        store = tmp / "dir.json"
        svc = DirectoryService(str(store))
        svc.register_listing(_listing_env(a, lid))
        svc.register_demand(_demand_env(b, did))
        match_payload = {
            "listing_id": lid, "order_id": did,
            "seller_did": a.identity.did, "buyer_did": b.identity.did,
            "data_ref": ref, "trade_type": "lease", "purpose": "analysis",
            "terms": {"basis": "grant"}, "credential_id": "cred_persist_1",
        }
        svc.record_deal(build_envelope("match", match_payload,
                                       identity=a.identity))

        reloaded = DirectoryService(str(store))
        assert list(reloaded.listings) == [lid]
        assert list(reloaded.demands) == [did]
        assert len(reloaded.deals) == 1
        assert reloaded.refer(order_id=did)["count"] == 1

        # 整库 dump 的每个键都不在禁入集合里；整库 dump 无正文/完整引用/密钥
        dump = json.loads(store.read_text("utf-8"))
        forbidden = (directory_mod.FORBIDDEN_CONTENT_KEYS
                     | directory_mod.FORBIDDEN_MONEY_KEYS)
        low_keys = {k.lower() for k in _walk_keys(dump)}
        assert not (low_keys & forbidden)
        raw = json.dumps(dump, ensure_ascii=False)
        assert RAW_MARKER not in raw and "patient-" not in raw
        assert "visits.json" not in raw and ref not in raw
        assert a.identity.get_master_key().hex() not in raw


# ----------------------------------------------------------------------
# HTTP 服务 + 客户端 + CLI
# ----------------------------------------------------------------------
@pytest.fixture
def directory(pair):
    tmp = pair["tmp"]
    store = tmp / "dir-store.json"
    service = DirectoryService(str(store))
    srv = DirectoryServer(service, host="127.0.0.1", port=0).start_background()
    state = {"service": service, "server": srv, "store": store, **pair}
    yield state
    srv.stop()


class TestDirectoryHttp:
    def test_http_full_flow_and_dump_has_no_content(self, directory):
        a, b, ref, lid, did = (directory["a"], directory["b"],
                               directory["ref"], directory["lid"],
                               directory["did"])
        svc = directory["service"]
        srv = directory["server"]
        store = directory["store"]
        client = DirectoryClient(srv.url)

        health = client.health()
        assert health["ok"] is True
        assert health["service"] == DIRECTORY_PROTOCOL
        assert health["pricing"] is False and health["custody"] is False
        assert health["listings"] == 0

        r1 = client.publish_listing(_listing_env(a, lid))
        assert r1["registered"] is True and r1["ref8"] == ref[:8]
        r2 = client.publish_demand(_demand_env(b, did))
        assert r2["registered"] is True
        r3 = client.publish_listing(_listing_env(a, lid))
        assert r3["duplicate"] is True and r3["registered"] is False

        browse = client.browse_listings(purpose="analysis",
                                        classification="personal",
                                        schema="records", domain="health")
        assert browse["count"] == 1
        assert browse["listings"][0]["listing_id"] == lid
        assert RAW_MARKER not in json.dumps(browse, ensure_ascii=False)
        assert client.browse_listings(purpose="training")["count"] == 0
        assert client.browse_demands()["count"] == 1

        ref_d = client.refer(order_id=did)
        assert ref_d["count"] == 1
        assert ref_d["matches"][0]["listing_id"] == lid
        ref_l = client.refer(listing_id=lid)
        assert ref_l["count"] == 1
        assert ref_l["matches"][0]["order_id"] == did

        match_payload = {
            "listing_id": lid, "order_id": did,
            "seller_did": a.identity.did, "buyer_did": b.identity.did,
            "data_ref": ref, "trade_type": "lease", "purpose": "analysis",
            "terms": {"basis": "grant"}, "credential_id": "cred_http_001",
        }
        deal = client.record_deal(build_envelope(
            "match", match_payload, identity=a.identity))
        assert deal["registered"] is True
        deals = client.deals()
        assert deals["count"] == 1
        assert deals["deals"][0]["credential_id"] == "cred_http_001"
        assert "amount" not in json.dumps(deals, ensure_ascii=False)

        health = client.health()
        assert (health["listings"], health["demands"], health["deals"]) == (
            1, 1, 1)
        assert srv.served >= 8

        # 整库 dump（模拟被完全攻破）：只有元数据、摘要、凭证 ID
        on_disk = store.read_text("utf-8")
        assert RAW_MARKER not in on_disk and "patient-" not in on_disk
        assert "visits.json" not in on_disk
        assert ref not in on_disk
        assert a.identity.get_master_key().hex() not in on_disk
        dump = json.loads(on_disk)
        assert set(dump["listings"][0]) <= _LISTING_RECORD_KEYS
        assert set(dump["demands"][0]) <= _DEMAND_RECORD_KEYS
        assert set(dump["deals"][0]) <= _DEAL_RECORD_KEYS
        low_keys = {k.lower() for k in _walk_keys(dump)}
        assert not (low_keys & (directory_mod.FORBIDDEN_CONTENT_KEYS
                                | directory_mod.FORBIDDEN_MONEY_KEYS))

    def test_http_rejections_and_no_price_routes(self, directory):
        a, b, lid, did = (directory["a"], directory["b"],
                          directory["lid"], directory["did"])
        srv = directory["server"]
        client = DirectoryClient(srv.url)

        # 篡改签名 → 400
        env = _listing_env(a, lid)
        env["payload"]["size"] = 1
        with pytest.raises(DirectoryRejected) as ei:
            client.publish_listing(env)
        assert ei.value.status == 400 and "信封校验失败" in str(ei.value)

        # 正文 / 价格字段 → 400 且不落盘
        env = _listing_env(a, lid, payload_patch={"content": RAW_MARKER})
        with pytest.raises(DirectoryRejected) as ei:
            client.publish_listing(env)
        assert "不接受字段" in str(ei.value)
        env = _listing_env(a, lid, payload_patch={"price": 10})
        with pytest.raises(DirectoryRejected) as ei:
            client.publish_listing(env)
        assert "不定价" in str(ei.value) or "资金" in str(ei.value)

        # 找不到对象 → 404
        with pytest.raises(DirectoryRejected) as ei:
            client.refer(order_id="demand_missing")
        assert ei.value.status == 404
        with pytest.raises(DirectoryRejected) as ei:
            client.refer(listing_id="offer_missing")
        assert ei.value.status == 404

        # 无价格/余额/托管路由：一律 404
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for path in ("/price", "/balance", "/deposit", "/payment", "/settle",
                     "/clear", "/payout", "/credits"):
            with pytest.raises(urllib.error.HTTPError) as ei:
                opener.open(srv.url + path, timeout=5)
            assert ei.value.code == 404, path
            ei.value.close()

        assert directory["service"].listings == {}

    def test_server_stop_then_unreachable(self, pair):
        tmp = pair["tmp"]
        srv = DirectoryServer(DirectoryService(str(tmp / "once.json")),
                              host="127.0.0.1", port=0).start_background()
        client = DirectoryClient(srv.url)
        assert client.health()["ok"] is True
        srv.stop()
        with pytest.raises(DirectoryUnreachable):
            client.health()

    def test_cli_directory_flow(self, directory):
        a, b, lid, did = (directory["a"], directory["b"],
                          directory["lid"], directory["did"])
        url = directory["server"].url

        status = a._trade_directory(["status", "--url", url])
        assert status["ok"] is True and status["pricing"] is False

        pub = a._trade_directory(["publish", "listing", lid, "--url", url])
        assert pub["registered"] is True and pub["ref8"]
        dup = a._trade_directory(["publish", "listing", lid, "--url", url])
        assert dup["registered"] is False and dup["duplicate"] is True
        dpub = b._trade_directory(["publish", "demand", did, "--url", url])
        assert dpub["registered"] is True

        brow = a._trade_directory([
            "browse", "--url", url, "--purpose", "analysis",
            "--classification", "personal"])
        assert brow["count"] == 1 and brow["listings"][0]["listing_id"] == lid
        dbrow = b._trade_directory(["browse", "--url", url, "--demands"])
        assert dbrow["count"] == 1 and dbrow["demands"][0]["order_id"] == did

        refer = b._trade_directory([
            "refer", "--url", url, "--demand", did])
        assert refer["count"] == 1
        assert refer["matches"][0]["listing_id"] == lid
        rback = a._trade_directory([
            "refer", "--url", url, "--listing", lid])
        assert rback["count"] == 1
        assert rback["matches"][0]["order_id"] == did

        # 让 A 的本地市场也有 B 的需求（经交易信封导入），再登记成交事件
        dem_file = directory["tmp"] / "demand.env.json"
        b._trade_envelope(["export", "demand", did, "--to", a.identity.did,
                           "--out", str(dem_file)])
        a._trade_envelope(["import", str(dem_file)])
        deal = a._trade_directory([
            "deal", lid, did, "--credential", "cred_cli_001", "--url", url])
        assert deal["registered"] is True
        assert deal["credential_id"] == "cred_cli_001"
        deals = a._trade_directory(["deals", "--url", url])
        assert deals["count"] == 1
        assert deals["deals"][0]["credential_id"] == "cred_cli_001"
        assert "amount" not in json.dumps(deals, ensure_ascii=False)

        # 不能把对方的挂牌/需求发布到目录（须是本机签发）
        listing_file = directory["tmp"] / "listing.env.json"
        a._trade_envelope(["export", "listing", lid, "--to", b.identity.did,
                           "--out", str(listing_file)])
        b._trade_envelope(["import", str(listing_file)])
        with pytest.raises(CliError) as ei:
            b._trade_directory(["publish", "listing", lid, "--url", url])
        assert ei.value.code == "E_TRADE_BLOCKED"
        assert ei.value.exit_code == 6

        # 参数 / 不可达
        with pytest.raises(CliError) as ei:
            a._trade_directory(["refer", "--url", url])
        assert ei.value.code == "E_USAGE" and ei.value.exit_code == 2
        with pytest.raises(CliError) as ei:
            a._trade_directory(["status", "--url", "http://127.0.0.1:1"])
        assert ei.value.code == "E_DIRECTORY_UNREACHABLE"
        assert ei.value.exit_code == 1

    def test_cli_serve_once_and_health_poll(self, pair, tmp_path):
        a, b, lid, did = pair["a"], pair["b"], pair["lid"], pair["did"]
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        url = f"http://127.0.0.1:{port}"
        store = tmp_path / "serve-once.json"
        holder = {}

        def serve():
            try:
                holder["r"] = a._trade_directory([
                    "serve", "--port", str(port), "--store", str(store),
                    "--ttl", "20", "--once"])
            except Exception as exc:  # noqa: BLE001
                holder["err"] = exc

        th = threading.Thread(target=serve, daemon=True)
        th.start()
        # /health 不计入 --once 的请求数，可用来确认服务已就绪
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.time() + 8
        health = None
        while time.time() < deadline:
            try:
                with opener.open(url + "/health", timeout=1) as r:
                    health = json.loads(r.read().decode("utf-8"))
                break
            except Exception:
                time.sleep(0.05)
        assert health is not None and health["ok"] is True
        assert health["service"] == DIRECTORY_PROTOCOL
        assert th.is_alive()

        client = DirectoryClient(url)
        pub = client.publish_listing(_listing_env(a, lid))
        assert pub["registered"] is True
        th.join(timeout=10)
        assert not th.is_alive(), "serve --once 应在处理一次请求后关闭"
        assert "err" not in holder
        res = holder["r"]
        assert res["served"] == 1
        assert res["url"] == url and res["channel"] == "loopback"
        assert res["port"] == port
        assert res["listings"] == 1
        assert store.exists()
        assert RAW_MARKER not in store.read_text("utf-8")
        # 关闭后不可达
        with pytest.raises(DirectoryUnreachable):
            client.health()
