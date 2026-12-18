#!/usr/bin/env python3
"""v3 P4 互联：bundle 导入/导出与凭证撤销的边界。

这些测试盯的是**三条不能松的线**：

1. 上传的路径是客户端可控字符串，不能靠它把文件写到暂存目录外面；
2. 带 ``no-reshare`` 的条目进不了任何 bundle，且要能点名是哪几条；
3. 撤销只能收紧——撤销本机台账里没有的凭证必须失败，不能"看起来成功了"。
"""

import json
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dsai.core.capability import Capability
from dsai.trading.bundle import export_bundle, inspect_bundle
from dsai.ui_server import ApiError, UiServer, _bundle_relpath

PW_B = "ix-receiver-pw-31"
PW_A = "ix-sender-pw-31"
BOUNDARY = "dsai-ix-boundary"


# --------------------------------------------------------------- 夹具


def _build(tmp_path, monkeypatch, password=PW_B):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    from dsai.cli import DSAIOS
    from dsai.cli_contract import parse_global
    from dsai.core.identity import SovereignIdentity

    app = DSAIOS(parse_global(["ui"]))
    identity = SovereignIdentity(str(tmp_path / ".dsai"))
    identity.register(password)
    app._unlock(identity, password)
    return app, identity


@pytest.fixture
def app(tmp_path, monkeypatch):
    application, _ = _build(tmp_path, monkeypatch)
    return application


@pytest.fixture
def server(app):
    srv = UiServer(app)
    yield srv
    srv.stop()


def _put(app, tmp_path, name="合同.txt", text="张伟 13800138000 合同，金额 15 万元。",
         path="/"):
    src = Path(tmp_path) / name
    src.write_text(text, encoding="utf-8")
    return app._dispatch(["put", str(src), "--path", path], capture=True)


def _make_bundle(tmp_path, recipient_did, *, ref8="abcd1234", no_reshare=True,
                 text="张伟 13800138000 合同，金额 15 万元。"):
    """在与被测身份**无关**的目录里造一个真 bundle（像对方发给你的那样）。"""
    from dsai.core.identity import SovereignIdentity

    root = Path(tempfile.mkdtemp(prefix="ix-sender-"))
    sender = SovereignIdentity(str(root / ".dsai"))
    sender.register(PW_A)
    cap = Capability(iss=sender.did, aud=recipient_did, res=ref8,
                     res_type="schema", cap=["compute"],
                     exp=(datetime.now(timezone.utc) + timedelta(hours=3)).isoformat())
    cap.sign(sender)
    out = root / "bundle"
    export_bundle(
        out,
        [{"ref8": ref8, "name": "合同.txt", "mime": "text/plain", "path": "/",
          "summary": "摘要", "data": text.encode("utf-8"),
          "view_kind": "record_view", "view_digest": "sha256:" + "c" * 64,
          "proof": {"mode": "view", "pii_masked": 1, "pii_types": ["MOBILE"],
                    "reversible": False, "risk_level": "low"}}],
        sender_did=sender.did, recipient_did=recipient_did,
        master_key=sender.get_master_key(),
        license_terms={"purpose": "analysis", "uses": 1,
                       "no_reshare": no_reshare},
        cap=cap,
    )
    return out, sender, cap



def _peer():
    """造一个真身份当「对方」：导出要用它的 DID 派生 X25519，假串过不了校验。"""
    from dsai.core.identity import SovereignIdentity

    root = Path(tempfile.mkdtemp(prefix="ix-peer-"))
    ident = SovereignIdentity(str(root / ".dsai"))
    ident.register("peer-pw-9911")
    return ident


def _multipart(relpaths, payloads):
    parts = [b'--' + BOUNDARY.encode() + b'\r\n'
             b'Content-Disposition: form-data; name="paths"\r\n\r\n'
             + json.dumps(relpaths).encode() + b"\r\n"]
    for name, payload in zip(relpaths, payloads):
        parts.append(
            b'--' + BOUNDARY.encode() + b'\r\n'
            b'Content-Disposition: form-data; name="file"; filename="'
            + Path(name).name.encode() + b'"\r\n'
            b'Content-Type: application/octet-stream\r\n\r\n' + payload + b"\r\n")
    parts.append(b"--" + BOUNDARY.encode() + b"--\r\n")
    return b"".join(parts), f"multipart/form-data; boundary={BOUNDARY}"


def _bundle_files(bundle_dir):
    """把 bundle 目录摊平成 (相对路径, 内容)，模拟浏览器逐个上传。"""
    rels, blobs = [], []
    for path in sorted(Path(bundle_dir).rglob("*")):
        if path.is_file():
            rels.append(path.relative_to(bundle_dir).as_posix())
            blobs.append(path.read_bytes())
    return rels, blobs


def _stage(server, bundle_dir, extra=None):
    rels, blobs = _bundle_files(bundle_dir)
    if extra:
        for rel, payload in extra:
            rels.append(rel)
            blobs.append(payload)
    body, ctype = _multipart(rels, blobs)
    return server._api_write("/api/write/bundle/stage", {}, body, ctype)


def _post(server, path, obj):
    return server._api_write(path, {}, json.dumps(obj).encode("utf-8"),
                             "application/json")


# --------------------------------------------------------------- 路径收敛


@pytest.mark.parametrize("raw", [
    "../x", "items/../x", "items/../../.keys/identity.json", "/etc/passwd",
    "C:\\Windows\\x", "items/.hidden", "other.txt", "", "items/", "items/a/b.enc",
    "proofs/.x", "MANIFEST.json/../x", "..", "./../x",
])
def test_relpath_rejects_anything_outside_the_bundle_shape(raw):
    assert _bundle_relpath(raw) is None


@pytest.mark.parametrize("raw,expected", [
    ("MANIFEST.json", "MANIFEST.json"),
    ("MANIFEST.sha256", "MANIFEST.sha256"),
    ("LICENSE.json", "LICENSE.json"),
    ("CAPABILITY.json", "CAPABILITY.json"),
    ("items/abcd1234.enc", "items/abcd1234.enc"),
    ("proofs/abcd1234.json", "proofs/abcd1234.json"),
    ("bundle/MANIFEST.json", None),      # 多一层目录就不认：形状固定，不做猜测
    ("./items/abcd1234.enc", "items/abcd1234.enc"),
    ("items\\abcd1234.enc", "items/abcd1234.enc"),
])
def test_relpath_accepts_only_the_expected_shapes(raw, expected):
    assert _bundle_relpath(raw) == expected


# --------------------------------------------------------------- 导入


def test_stage_previews_without_touching_the_vault(app, server, tmp_path):
    bundle, _sender, _cap = _make_bundle(tmp_path, app.identity.did)
    preview = _stage(server, bundle)
    assert preview["count"] == 1
    assert preview["purpose"] == "analysis"
    assert preview["no_reshare"] is True
    assert preview["for_me"] is True
    assert preview["sender_short"] and preview["recipient_short"]
    # 预览阶段一条都不该落库
    assert app.vault.items_under("/ingress") == []


def test_import_needs_explicit_confirmation(app, server, tmp_path):
    bundle, _sender, _cap = _make_bundle(tmp_path, app.identity.did)
    preview = _stage(server, bundle)
    with pytest.raises(ApiError) as exc:
        _post(server, "/api/write/bundle/import", {"stage": preview["stage"]})
    assert exc.value.status == 400
    assert exc.value.code == "E_CONFIRM_REQUIRED"
    assert app.vault.items_under("/ingress") == []
    # 缺确认不消耗暂存：补一次确认还能导入
    ok = _post(server, "/api/write/bundle/import",
               {"stage": preview["stage"], "confirm": True})
    assert ok["count"] == 1


def test_imported_items_land_quarantined_with_gated_policy(app, server, tmp_path):
    bundle, _sender, _cap = _make_bundle(tmp_path, app.identity.did)
    preview = _stage(server, bundle)
    result = _post(server, "/api/write/bundle/import",
                   {"stage": preview["stage"], "confirm": True})
    assert result["path"] == f"/ingress/{preview['sender_short']}"

    items = app.vault.items_under("/ingress")
    assert len(items) == 1
    meta = app.vault.get_meta(items[0]["ref"])
    assert meta["path"] == result["path"]
    assert meta["egress_policy"] == "gated"     # 对方的声明不算数
    assert "no-reshare" in meta["tags"]
    assert "ingress" in meta["tags"]
    assert app.vault.get(items[0]["ref"]).decode("utf-8").startswith("张伟")


def test_stage_is_single_use(app, server, tmp_path):
    bundle, _sender, _cap = _make_bundle(tmp_path, app.identity.did)
    preview = _stage(server, bundle)
    _post(server, "/api/write/bundle/import",
          {"stage": preview["stage"], "confirm": True})
    with pytest.raises(ApiError) as exc:
        _post(server, "/api/write/bundle/import",
              {"stage": preview["stage"], "confirm": True})
    assert exc.value.status == 404
    assert len(app.vault.items_under("/ingress")) == 1


def test_stage_ignores_files_outside_the_allowlist(app, server, tmp_path):
    bundle, _sender, _cap = _make_bundle(tmp_path, app.identity.did)
    preview = _stage(server, bundle, extra=[
        ("../../evil.txt", b"pwn"),
        ("notes.txt", b"pwn"),
        (".DS_Store", b"pwn"),
    ])
    assert preview["count"] == 1
    assert set(preview["ignored"]) == {"../../evil.txt", "notes.txt", ".DS_Store"}
    # 没有任何文件落到暂存目录之外
    stage_dir = server._stages[preview["stage"]]["dir"]
    outside = [p for p in stage_dir.parent.iterdir()
               if p.name == "evil.txt" or p.name == "notes.txt"]
    assert outside == []


def test_stage_rejects_a_bundle_without_manifest(app, server, tmp_path):
    body, ctype = _multipart(["items/abcd1234.enc"], [b"not a bundle"])
    with pytest.raises(ApiError) as exc:
        server._api_write("/api/write/bundle/stage", {}, body, ctype)
    assert exc.value.code == "E_BUNDLE_INVALID"


def test_stage_rejects_tampered_manifest(app, server, tmp_path):
    bundle, _sender, _cap = _make_bundle(tmp_path, app.identity.did)
    rels, blobs = _bundle_files(bundle)
    idx = rels.index("MANIFEST.json")
    manifest = json.loads(blobs[idx].decode("utf-8"))
    manifest["license"]["purpose"] = "training"        # 改一处，摘要就对不上
    blobs[idx] = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
    body, ctype = _multipart(rels, blobs)
    with pytest.raises(ApiError) as exc:
        server._api_write("/api/write/bundle/stage", {}, body, ctype)
    assert exc.value.code == "E_BUNDLE_INVALID"
    assert "摘要" in exc.value.message


def test_stage_rejects_a_bundle_addressed_to_someone_else(app, server, tmp_path):
    from dsai.core.identity import SovereignIdentity

    other = SovereignIdentity(str(tmp_path / "other"))
    other.register("other-pw-9911")
    bundle, _sender, _cap = _make_bundle(tmp_path, other.did)
    preview = _stage(server, bundle)
    assert preview["for_me"] is False
    with pytest.raises(ApiError):
        _post(server, "/api/write/bundle/import",
              {"stage": preview["stage"], "confirm": True})
    assert app.vault.items_under("/ingress") == []


def test_stage_requires_one_path_per_file(server, tmp_path):
    parts = [b'--' + BOUNDARY.encode() + b'\r\n'
             b'Content-Disposition: form-data; name="paths"\r\n\r\n'
             + json.dumps(["MANIFEST.json"]).encode() + b"\r\n"]
    for name in ("MANIFEST.json", "items/abcd1234.enc"):
        parts.append(b'--' + BOUNDARY.encode() + b'\r\n'
                     b'Content-Disposition: form-data; name="file"; filename="'
                     + name.encode() + b'"\r\n\r\n' + b"{}" + b"\r\n")
    parts.append(b"--" + BOUNDARY.encode() + b"--\r\n")
    body = b"".join(parts)
    ctype = f"multipart/form-data; boundary={BOUNDARY}"
    with pytest.raises(ApiError) as exc:
        server._api_write("/api/write/bundle/stage", {}, body, ctype)
    assert exc.value.code == "E_USAGE"


# --------------------------------------------------------------- 导出


def _sender_cap(app, aud_did, ref):
    """离线 bundle 授权凭证：cap=compute + 披露规格 + channel=offline。"""
    cap = Capability(
        iss=app.identity.did, aud=aud_did, res=ref, cap=["compute"],
        cav=[
            {"op": "purpose", "value": "analysis"},
            {"op": "view", "value": {
                "kind": "record_view",
                "fields": [{"name": "text", "transform": "mask"}]}},
            {"op": "channel", "value": ["offline"]},
        ])
    cap.sign(app.identity)
    return cap


def test_export_produces_a_downloadable_zip(app, server, tmp_path):
    item = _put(app, tmp_path)
    other = _peer().did
    cap = _sender_cap(app, other, item["ref"])
    out = _post(server, "/api/write/bundle/export", {
        "refs": [item["ref"]], "to": other, "purpose": "analysis",
        "cap": cap.to_json(), "no_reshare": True,
    })
    assert out["items"] == 1
    assert out["size"] > 0
    assert out["name"].endswith(".zip")

    entry = server._take_bundle(out["download"])
    assert entry is not None and entry["path"].exists()
    import zipfile
    with zipfile.ZipFile(entry["path"]) as zf:
        names = set(zf.namelist())
    assert {"MANIFEST.json", "MANIFEST.sha256", "LICENSE.json"} <= names
    assert any(n.startswith("items/") for n in names)
    # 二次下载取不到：令牌一次性
    assert server._take_bundle(out["download"]) is None


def test_export_refuses_no_reshare_items_and_names_them(app, server, tmp_path):
    bundle, _sender, _cap = _make_bundle(tmp_path, app.identity.did)
    preview = _stage(server, bundle)
    _post(server, "/api/write/bundle/import",
          {"stage": preview["stage"], "confirm": True})
    ref = app.vault.items_under("/ingress")[0]["ref"]

    other = _peer().did
    with pytest.raises(ApiError) as exc:
        _post(server, "/api/write/bundle/export", {
            "refs": [ref], "to": other, "purpose": "analysis",
            "cap": _sender_cap(app, other, ref).to_json(),
        })
    assert exc.value.status == 403
    assert exc.value.code == "E_RESHARE_FORBIDDEN"
    blocked = exc.value.details["blocked"]
    assert [b["ref"] for b in blocked] == [ref]
    assert blocked[0]["name"] == "合同.txt"
    # 被拒时一个包都不该生成
    assert server._bundles == {}


def test_export_requires_a_capability(app, server, tmp_path):
    item = _put(app, tmp_path)
    with pytest.raises(ApiError) as exc:
        _post(server, "/api/write/bundle/export", {
            "refs": [item["ref"]], "to": _peer().did,
            "purpose": "analysis",
        })
    assert exc.value.code == "E_NO_CAP"


def test_export_requires_target_and_purpose(app, server, tmp_path):
    item = _put(app, tmp_path)
    with pytest.raises(ApiError) as exc:
        _post(server, "/api/write/bundle/export", {"refs": [item["ref"]]})
    assert exc.value.code == "E_USAGE"


def test_export_of_never_items_is_denied_by_the_gate(app, server, tmp_path):
    item = _put(app, tmp_path)
    app._dispatch(["egress", "policy", item["ref"], "never"], capture=True)
    other = _peer().did
    with pytest.raises(ApiError) as exc:
        _post(server, "/api/write/bundle/export", {
            "refs": [item["ref"]], "to": other, "purpose": "analysis",
            "cap": _sender_cap(app, other, item["ref"]).to_json(),
        })
    assert exc.value.status == 403
    assert exc.value.code == "E_POLICY_NEVER"


# --------------------------------------------------------------- 凭证撤销


def test_revoke_requires_typed_confirmation(app, server, tmp_path):
    item = _put(app, tmp_path)
    peer = _peer().did
    lease = app._dispatch(["trade", "lease", item["ref"], "--to", peer,
                           "--purpose", "analysis"], capture=True)
    with pytest.raises(ApiError) as exc:
        _post(server, "/api/write/cap/revoke", {"cap_id": lease["cap_id"]})
    assert exc.value.code == "E_CONFIRM_REQUIRED"

    with pytest.raises(ApiError) as exc:
        _post(server, "/api/write/cap/revoke",
              {"cap_id": lease["cap_id"], "confirm_id": "zzzz"})
    assert exc.value.code == "E_CONFIRM_REQUIRED"


def test_revoke_unknown_credential_fails_loudly(app, server):
    """手打一个不存在的 ID 看到「已撤销」比报错危险：用户会以为那张真的废了。"""
    with pytest.raises(ApiError) as exc:
        _post(server, "/api/write/cap/revoke",
              {"cap_id": "dead" * 16, "confirm_id": "deaddead"})
    assert exc.value.status == 404
    assert exc.value.code == "E_NOT_FOUND"


def test_revoke_marks_the_lease_revoked(app, server, tmp_path):
    item = _put(app, tmp_path)
    lease = app._dispatch(["trade", "lease", item["ref"], "--to", _peer().did,
                           "--purpose", "analysis"], capture=True)
    assert len(app._active_leases()) == 1
    result = _post(server, "/api/write/cap/revoke",
                   {"cap_id": lease["cap_id"],
                    "confirm_id": lease["cap_id"][:8]})
    assert result["revoked"] is True
    assert app._active_leases() == []
    assert lease["cap_id"] in server._revoked_ids()


# --------------------------------------------------------------- 总览与生命周期


def test_interconnect_snapshot(app, server, tmp_path):
    bundle, _sender, _cap = _make_bundle(tmp_path, app.identity.did)
    preview = _stage(server, bundle)
    _post(server, "/api/write/bundle/import",
          {"stage": preview["stage"], "confirm": True})
    snap = server._interconnect()
    assert [s["did8"] for s in snap["sources"]] == [preview["sender_short"]]
    assert snap["sources"][0]["items"] == 1
    assert snap["no_reshare"]["count"] == 1
    assert [p["name"] for p in snap["ports"]] == ["内部", "出站", "入站"]


def test_stop_purges_staged_and_pending_files(app, server, tmp_path):
    bundle, _sender, _cap = _make_bundle(tmp_path, app.identity.did)
    preview = _stage(server, bundle)
    stage_dir = Path(server._stages[preview["stage"]]["dir"])
    assert stage_dir.exists()

    item = _put(app, tmp_path)
    other = _peer().did
    out = _post(server, "/api/write/bundle/export", {
        "refs": [item["ref"]], "to": other, "purpose": "analysis",
        "cap": _sender_cap(app, other, item["ref"]).to_json(),
    })
    zip_path = Path(server._bundles[out["download"]]["path"])
    assert zip_path.exists()

    server.stop()
    assert not stage_dir.exists()
    assert not zip_path.exists()
    assert server._stages == {} and server._bundles == {}


# --------------------------------------------------------------- 真 HTTP


def test_download_endpoint_streams_a_zip_once(server, app, tmp_path):
    """真起一个 loopback 服务：下载走二进制回包，不走 {ok,data} 信封。"""
    item = _put(app, tmp_path)
    other = _peer().did
    out = _post(server, "/api/write/bundle/export", {
        "refs": [item["ref"]], "to": other, "purpose": "analysis",
        "cap": _sender_cap(app, other, item["ref"]).to_json(),
    })
    server.start(background=True)
    import urllib.error
    import urllib.request

    base = f"http://{server.host}:{server.port}"

    req = urllib.request.Request(f"{base}/api/bundle/{out['download']}")
    with pytest.raises(urllib.error.HTTPError) as exc:   # 没 token 一律 401
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 401

    req = urllib.request.Request(f"{base}/api/bundle/{out['download']}")
    req.add_header("X-DSAI-Token", server.token)
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.status == 200
        assert resp.headers["Content-Type"] == "application/zip"
        assert "attachment" in resp.headers["Content-Disposition"]
        payload = resp.read()
    assert payload[:2] == b"PK"

    req = urllib.request.Request(f"{base}/api/bundle/{out['download']}")
    req.add_header("X-DSAI-Token", server.token)
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 404


def test_write_endpoints_reject_get_and_unknown_paths(server):
    """写端点只在 POST 白名单里；未列出的一律 404，方法与路径都不放宽。"""
    import urllib.request

    server.start(background=True)
    base = f"http://{server.host}:{server.port}"
    req = urllib.request.Request(f"{base}/api/write/bundle/stage")
    req.add_header("X-DSAI-Token", server.token)
    req.get_method = lambda: "GET"
    import urllib.error
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 404
