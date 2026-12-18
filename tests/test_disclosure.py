"""DSAI-OS 交易期 T2 — 披露规格（ViewSpec）事前判定测试

覆盖 docs/trade-model.md §4 的判定链与分类 × 用途矩阵：
三类 kind、直接标识符、transform、min_group≥20、sensitive DP ε≤1.0、
字段白名单、Offer 上限、分类派生（M2）与 view_digest。
"""

import pytest

from dsai.trading.disclosure import (
    VIEW_RECORD,
    VIEW_AGGREGATE,
    VIEW_MODEL_UPDATE,
    VIEW_KINDS,
    MIN_GROUP_FLOOR,
    derive_classification,
    claimed_matches,
    purpose_allowed,
    set_disclosure_class,
    judge_view,
    view_digest,
)


def _agg(**kw):
    base = {
        "kind": VIEW_AGGREGATE,
        "group_by": ["age_band"],
        "metrics": [{"name": "count"}],
        "min_group": 20,
        "dp": {"epsilon": 1.0},
    }
    base.update(kw)
    return base


def _record(fields=None):
    return {
        "kind": VIEW_RECORD,
        "fields": fields or [{"name": "age_band", "transform": "band10"}],
    }


def _rules(result):
    return {u["rule"] for u in result["unsatisfied"]}


class TestViewKinds:
    def test_only_three_kinds(self):
        assert set(VIEW_KINDS) == {"record_view", "aggregate", "model_update"}

    def test_unknown_kind_rejected(self):
        r = judge_view({"kind": "raw_dump"}, classification="public",
                       purpose="analysis")
        assert r["ok"] is False
        assert "unknown_kind" in _rules(r)

    def test_non_dict_rejected(self):
        r = judge_view("aggregate", classification="public", purpose="analysis")
        assert r["ok"] is False
        assert "unknown_kind" in _rules(r)

    def test_no_fourth_kind_like_table_export(self):
        for kind in ("table_export", "raw_bytes", "record", None):
            r = judge_view({"kind": kind}, classification="public",
                           purpose="analysis")
            assert r["ok"] is False


class TestDirectIdentifiers:
    @pytest.mark.parametrize("field", ["name", "phone", "id_card", "email",
                                       "address", "身份证", "手机号"])
    def test_direct_identifier_never_in_view(self, field):
        r = judge_view(_record([{"name": field, "transform": "mask"}]),
                       classification="public", purpose="analysis")
        assert r["ok"] is False
        assert "direct_identifier" in _rules(r)

    def test_disclosure_class_illegal_with_identifier(self):
        spec = _record([{"name": "phone"}])
        assert set_disclosure_class(spec, classification="personal") == "illegal"


class TestRecordView:
    def test_non_public_record_view_needs_transform(self):
        spec = _record([{"name": "age_band"}])  # 无 transform
        r = judge_view(spec, classification="personal", purpose="analysis")
        assert r["ok"] is False
        assert "transform_required" in _rules(r)
        ok = judge_view(_record([{"name": "age_band", "transform": "band10"}]),
                        classification="personal", purpose="analysis")
        assert ok["ok"] is True

    def test_public_record_view_without_transform_ok(self):
        r = judge_view(_record(["city"]), classification="public",
                       purpose="analysis")
        assert r["ok"] is True

    def test_personal_training_record_view_blocked(self):
        r = judge_view(_record(), classification="personal", purpose="training")
        assert r["ok"] is False
        assert "classification_purpose" in _rules(r)

    def test_sensitive_record_view_blocked_even_analysis(self):
        r = judge_view(_record(), classification="sensitive", purpose="analysis")
        assert r["ok"] is False
        assert "classification_purpose" in _rules(r)


class TestAggregate:
    def test_min_group_floor_20(self):
        assert MIN_GROUP_FLOOR == 20
        bad = judge_view(_agg(min_group=19), classification="personal",
                         purpose="analysis")
        assert bad["ok"] is False
        assert "min_group_too_small" in _rules(bad)
        ok = judge_view(_agg(min_group=20), classification="personal",
                        purpose="analysis")
        assert ok["ok"] is True

    def test_min_group_cannot_exceed_available_rows(self):
        r = judge_view(_agg(min_group=30), classification="personal",
                       purpose="analysis", available_rows=10)
        assert r["ok"] is False
        assert "min_group_too_small" in _rules(r)

    def test_missing_min_group_rejected(self):
        spec = _agg()
        spec.pop("min_group")
        r = judge_view(spec, classification="personal", purpose="analysis")
        assert r["ok"] is False
        assert "min_group_too_small" in _rules(r)

    def test_sensitive_aggregate_requires_dp(self):
        spec = _agg()
        spec.pop("dp")
        r = judge_view(spec, classification="sensitive", purpose="analysis")
        assert r["ok"] is False
        assert "dp_required" in _rules(r)

    def test_sensitive_aggregate_epsilon_ceiling(self):
        bad = judge_view(_agg(dp={"epsilon": 1.5}), classification="sensitive",
                         purpose="analysis")
        assert bad["ok"] is False
        assert "dp_epsilon_too_large" in _rules(bad)
        ok = judge_view(_agg(dp={"epsilon": 1.0}), classification="sensitive",
                        purpose="analysis")
        assert ok["ok"] is True

    def test_personal_aggregate_does_not_require_dp_but_respects_offer(self):
        spec = _agg()
        spec.pop("dp")
        assert judge_view(spec, classification="personal",
                          purpose="analysis")["ok"] is True
        r = judge_view(spec, classification="personal", purpose="analysis",
                       offer_disclosure={"dp": {"required": True}})
        assert r["ok"] is False and "dp_required" in _rules(r)


class TestModelUpdate:
    def test_sensitive_training_model_update_ok(self):
        spec = {"kind": VIEW_MODEL_UPDATE, "dp": {"epsilon": 0.5}}
        r = judge_view(spec, classification="sensitive", purpose="training")
        assert r["ok"] is True
        assert r["disclosure_class"] == "personal"  # 模型可能记忆个体

    def test_sensitive_training_needs_dp(self):
        r = judge_view({"kind": VIEW_MODEL_UPDATE},
                       classification="sensitive", purpose="training")
        assert r["ok"] is False and "dp_required" in _rules(r)

    def test_sensitive_analysis_model_update_blocked(self):
        spec = {"kind": VIEW_MODEL_UPDATE, "dp": {"epsilon": 1.0}}
        r = judge_view(spec, classification="sensitive", purpose="analysis")
        assert r["ok"] is False and "classification_purpose" in _rules(r)

    def test_personal_modeling_allows_aggregate_and_model_update(self):
        assert judge_view(_agg(), classification="personal",
                          purpose="modeling")["ok"] is True
        assert judge_view({"kind": VIEW_MODEL_UPDATE},
                          classification="personal",
                          purpose="modeling")["ok"] is True

    def test_critical_blocked_everywhere(self):
        for purpose in ("analysis", "modeling", "training"):
            r = judge_view(_agg(), classification="critical", purpose=purpose)
            assert r["ok"] is False
            assert "classification_purpose" in _rules(r)


class TestOfferDisclosureCeiling:
    def test_field_whitelist(self):
        r = judge_view(_agg(group_by=["medical_record_no"]),
                       classification="personal", purpose="analysis",
                       offer_disclosure={"fields": ["age_band", "city_tier"]})
        assert r["ok"] is False and "field_not_allowed" in _rules(r)

    def test_kind_outside_offer_kinds(self):
        r = judge_view(_agg(), classification="personal", purpose="analysis",
                       offer_disclosure={"kinds": ["aggregate"]})
        assert r["ok"] is True
        r2 = judge_view(_record(), classification="personal", purpose="analysis",
                        offer_disclosure={"kinds": ["aggregate"]})
        assert r2["ok"] is False and "exceeds_offer_disclosure" in _rules(r2)

    def test_offer_can_raise_min_group_floor(self):
        r = judge_view(_agg(min_group=20), classification="personal",
                       purpose="analysis", offer_disclosure={"min_group": 50})
        assert r["ok"] is False and "min_group_too_small" in _rules(r)

    def test_offer_epsilon_max(self):
        r = judge_view(_agg(dp={"epsilon": 0.8}), classification="sensitive",
                       purpose="analysis",
                       offer_disclosure={"dp": {"epsilon_max": 0.5}})
        assert r["ok"] is False and "dp_epsilon_too_large" in _rules(r)

    def test_returns_all_unsatisfied_reasons(self):
        """失败返回全部原因，不是第一条。"""
        spec = _record([{"name": "name"}, {"name": "age"}])
        r = judge_view(spec, classification="sensitive", purpose="analysis")
        rules = _rules(r)
        assert "direct_identifier" in rules
        assert "classification_purpose" in rules


class TestClassificationDerivation:
    def test_derive_takes_highest(self):
        metas = [
            {"classification": "public"},
            {"classification": "sensitive"},
            {"classification": "personal"},
        ]
        assert derive_classification(metas) == "sensitive"

    def test_derive_critical_wins(self):
        assert derive_classification(
            [{"classification": "sensitive"}, {"classification": "critical"}]
        ) == "critical"

    def test_derive_empty_defaults_personal(self):
        assert derive_classification([]) == "personal"
        assert derive_classification([None, {}]) == "personal"

    def test_claimed_must_match(self):
        assert claimed_matches("sensitive", "sensitive") is True
        assert claimed_matches("sensitive", "public") is False
        assert claimed_matches("sensitive", None) is True  # 未申报不冲突

    def test_purpose_allowed_matrix(self):
        assert purpose_allowed("sensitive", "analysis") is True
        assert purpose_allowed("sensitive", "modeling") is False
        assert purpose_allowed("critical", "analysis") is False
        assert purpose_allowed("public", "training") is True


class TestViewDigest:
    def test_digest_stable_and_order_independent(self):
        a = {"kind": VIEW_AGGREGATE, "min_group": 20, "group_by": ["x"]}
        b = {"group_by": ["x"], "min_group": 20, "kind": VIEW_AGGREGATE}
        assert view_digest(a) == view_digest(b)
        assert view_digest(a).startswith("sha256:")

    def test_digest_changes_when_spec_changes(self):
        assert view_digest(_agg(min_group=20)) != view_digest(_agg(min_group=30))

    def test_judge_returns_digest(self):
        spec = _agg()
        r = judge_view(spec, classification="personal", purpose="analysis")
        assert r["view_digest"] == view_digest(spec)
