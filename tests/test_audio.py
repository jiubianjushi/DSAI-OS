#!/usr/bin/env python3
"""v3 P5 语音：容器探测、10 分钟上限、入库与定档。

这些测试盯两件事：

1. **上限是真在服务端执行的**。浏览器端的倒计时是体验，不是规则——
   删掉前端那几十行 JS，上限必须照样生效。
2. **语音不会被当成文本对待**。二进制喂给文本分类器只会得到恒定噪声，
   拿噪声定档比没有分类更糟，所以这里要能证明音频走的是另一条路。
"""

import os
import struct
import tempfile
from pathlib import Path

import pytest

from dsai.core import audio as A

PW = "audio-test-pw-31"


# --------------------------------------------------------------------------
# 构造样本（不依赖任何外部文件，也不生成真实可听音频——这里只测头部解析）
# --------------------------------------------------------------------------

def make_wav(seconds, sample_rate=16000, channels=1, bits=16,
             stream_size=False, extra_chunk=False):
    block = sample_rate * channels * bits // 8
    payload = b"\x00" * max(0, int(block * seconds))
    body = b""
    if extra_chunk:
        # LIST 之类的未知块，解析器必须能跳过（奇数长度还要吃一个填充字节）
        body += b"LIST" + struct.pack("<I", 5) + b"abcde\x00"
    fmt = b"fmt " + struct.pack("<IHHIIHH", 16, 1, channels, sample_rate,
                                block, channels * bits // 8, bits)
    data_hdr = b"data" + struct.pack("<I", 0xFFFFFFFF if stream_size else len(payload))
    riff = struct.pack("<I", 4 + len(fmt) + len(data_hdr) + len(payload) + len(body))
    return b"RIFF" + riff + b"WAVE" + fmt + body + data_hdr + payload


def make_flac(seconds, sample_rate=44100, channels=2, bits=16, total=None):
    if total is None:
        total = int(seconds * sample_rate)
    packed = (sample_rate << 44) | ((channels - 1) << 41) | ((bits - 1) << 36) | total
    streaminfo = b"\x00" * 10 + packed.to_bytes(8, "big") + b"\x00" * 16
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + streaminfo


def make_m4a(seconds, timescale=44100, version=0):
    if version == 0:
        body = bytes([0, 0, 0, 0]) + b"\x00" * 8 + struct.pack(
            ">II", timescale, int(seconds * timescale))
    else:
        body = bytes([1, 0, 0, 0]) + b"\x00" * 16 + struct.pack(
            ">IQ", timescale, int(seconds * timescale))
    mvhd = struct.pack(">I", 8 + len(body)) + b"mvhd" + body
    moov = struct.pack(">I", 8 + len(mvhd)) + b"moov" + mvhd
    ftyp = struct.pack(">I", 16) + b"ftyp" + b"M4A " + b"\x00\x00\x02\x00"
    return ftyp + moov


# --------------------------------------------------------------------------
# 探测
# --------------------------------------------------------------------------

def test_wav_duration_is_exact():
    meta = A.probe(make_wav(63.4))
    assert meta["container"] == "wav"
    assert meta["codec"] == "pcm_s16le"
    assert meta["duration"] == pytest.approx(63.4, abs=0.01)
    assert meta["sample_rate"] == 16000
    assert meta["channels"] == 1
    assert meta["exact"] is True


def test_wav_with_streaming_size_falls_back_to_real_length():
    """边录边写的 WAV 把 data 长度写成 0xFFFFFFFF，要按实际字节算而不是信头。"""
    assert A.probe(make_wav(3, stream_size=True))["duration"] == pytest.approx(3.0, abs=0.01)


def test_wav_skips_unknown_chunks():
    meta = A.probe(make_wav(2, extra_chunk=True))
    assert meta["duration"] == pytest.approx(2.0, abs=0.01)


def test_wav_declared_size_larger_than_file_is_clamped():
    """头里声明的 data 长度大于实际文件 → 按实际算（截断的录音不该算出更长的时长）。"""
    blob = bytearray(make_wav(1))
    blob[40:44] = struct.pack("<I", 10 ** 7)     # 谎报 data 长度
    assert A.probe(bytes(blob))["duration"] < 2.0


def test_wav_8bit_is_unsigned_codec():
    assert A.probe(make_wav(1, bits=8))["codec"] == "pcm_u8"


def test_flac_duration_from_streaminfo():
    meta = A.probe(make_flac(12.5))
    assert meta["container"] == "flac"
    assert meta["duration"] == pytest.approx(12.5, abs=0.01)
    assert meta["channels"] == 2


def test_flac_without_total_samples_is_refused():
    with pytest.raises(A.AudioError) as exc:
        A.probe(make_flac(1, total=0))
    assert exc.value.code == "E_AUDIO_UNKNOWN_DURATION"


@pytest.mark.parametrize("version", [0, 1])
def test_m4a_duration_for_both_mvhd_versions(version):
    meta = A.probe(make_m4a(90, version=version))
    assert meta["container"] == "m4a"
    assert meta["duration"] == pytest.approx(90.0, abs=0.01)


def test_m4a_without_moov_is_refused():
    """未写完的录音没有 moov，必须拒绝而不是猜一个时长。"""
    with pytest.raises(A.AudioError):
        A.probe(b"\x00\x00\x00\x10ftypM4A \x00\x00\x02\x00")


@pytest.mark.parametrize("label,blob", [
    ("mp3-id3", b"ID3\x03\x00\x00\x00\x00\x00\x00rest"),
    ("ogg", b"OggS" + b"\x00" * 24),
    ("webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 20),
    ("amr", b"#!AMR\n" + b"\x00" * 12),
])
def test_unsupported_containers_are_named_not_guessed(label, blob):
    """拒绝时要说出**是哪个容器**不支持，用户才知道下一步做什么。"""
    with pytest.raises(A.AudioError) as exc:
        A.probe(blob)
    assert exc.value.code == "E_AUDIO_FORMAT"
    assert "WAV" in exc.value.message       # 给出可照做的转换方向


@pytest.mark.parametrize("blob", [b"", b"hello world, not audio", b"RIFF\x10\x00\x00\x00WAVEfmt "])
def test_garbage_is_refused(blob):
    with pytest.raises(A.AudioError):
        A.probe(blob)


# --------------------------------------------------------------------------
# 上限
# --------------------------------------------------------------------------

@pytest.mark.parametrize("seconds,ok", [
    (599.0, True), (599.9, True), (600.0, True), (600.4, False), (601.0, False),
])
def test_ten_minute_limit_boundary(seconds, ok):
    meta = A.probe(make_wav(seconds))
    if ok:
        assert A.check_limit(meta)["duration"] == pytest.approx(seconds, abs=0.01)
    else:
        with pytest.raises(A.AudioError) as exc:
            A.check_limit(meta)
        assert exc.value.code == "E_AUDIO_TOO_LONG"


def test_limit_message_carries_actual_duration():
    with pytest.raises(A.AudioError) as exc:
        A.check_limit(A.probe(make_wav(601)))
    assert "601.0" in exc.value.message and "600" in exc.value.message


def test_format_duration():
    assert A.format_duration(63.4) == "1:03"
    assert A.format_duration(600) == "10:00"
    assert A.format_duration(0) == "0:00"


# --------------------------------------------------------------------------
# 入库
# --------------------------------------------------------------------------

def _build(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    from dsai.cli import DSAIOS
    from dsai.cli_contract import parse_global
    from dsai.core.identity import SovereignIdentity

    app = DSAIOS(parse_global(["put"]))
    ident = SovereignIdentity(str(tmp_path / ".dsai"))
    ident.register(PW)
    app._unlock(ident, PW)
    return app


@pytest.fixture
def app(tmp_path, monkeypatch):
    return _build(tmp_path, monkeypatch)


def test_audio_is_stored_with_metadata(app, tmp_path):
    src = tmp_path / "rec.wav"
    src.write_bytes(make_wav(63.4))
    out = app._dispatch(["put", str(src)], capture=True)

    assert out["schema"] == "audio"
    meta = app.vault.get_meta(out["ref"])
    assert meta["schema"] == "audio"
    assert meta["mime"] == "audio/wav"
    assert meta["media_meta"]["duration"] == pytest.approx(63.4, abs=0.01)
    assert "audio" in meta["tags"] and "voiceprint" in meta["tags"]
    assert meta["summary"].startswith("语音")


def test_audio_is_gated_by_default_not_never(app, tmp_path):
    """按不变式：``never`` 只能由人显式设，不能因为"是语音"就自动给。

    自动给 never 会让用户在 sync 之后莫名其妙发现语音全没了，
    而 ``never`` 的代价（连密文都出不了本机）必须由人明确承担。
    """
    src = tmp_path / "rec.wav"
    src.write_bytes(make_wav(5))
    out = app._dispatch(["put", str(src)], capture=True)
    assert out["policy"] == "gated"
    assert app.vault.get_meta(out["ref"])["egress_policy"] == "gated"


def test_audio_accepts_explicit_never(app, tmp_path):
    src = tmp_path / "rec.wav"
    src.write_bytes(make_wav(5))
    out = app._dispatch(["put", str(src), "--policy", "never"], capture=True)
    assert app.vault.get_meta(out["ref"])["egress_policy"] == "never"


def test_audio_over_limit_is_refused_by_the_server(app, tmp_path):
    """上限在服务端执行：就算前端倒计时被绕过，这里也进不来。"""
    from dsai.cli_contract import CliError

    src = tmp_path / "long.wav"
    src.write_bytes(make_wav(601))
    with pytest.raises(CliError) as exc:
        app._dispatch(["put", str(src)], capture=True)
    assert exc.value.code == "E_AUDIO_TOO_LONG"
    assert exc.value.exit_code == 2


def test_audio_disguised_as_text_is_still_audio(app, tmp_path):
    """改扩展名躲不过探测——判据是文件头，不是名字。"""
    src = tmp_path / "notes.txt"
    src.write_bytes(make_wav(7))
    out = app._dispatch(["put", str(src)], capture=True)
    assert out["schema"] == "audio"


def test_fake_wav_extension_is_refused(app, tmp_path):
    from dsai.cli_contract import CliError

    src = tmp_path / "fake.wav"
    src.write_bytes(b"this is not audio at all")
    with pytest.raises(CliError) as exc:
        app._dispatch(["put", str(src)], capture=True)
    assert exc.value.code == "E_AUDIO_FORMAT"


def test_mask_is_refused_for_audio(app, tmp_path):
    """声纹不能打码——拒绝比"打了一堆星号但其实还是原声"诚实。"""
    from dsai.cli_contract import CliError

    src = tmp_path / "rec.wav"
    src.write_bytes(make_wav(5))
    with pytest.raises(CliError) as exc:
        app._dispatch(["put", str(src), "--mask"], capture=True)
    assert exc.value.code == "E_USAGE"
    assert "声纹" in exc.value.message


def test_explicit_schema_for_audio_is_refused(app, tmp_path):
    from dsai.cli_contract import CliError

    src = tmp_path / "rec.wav"
    src.write_bytes(make_wav(5))
    with pytest.raises(CliError) as exc:
        app._dispatch(["put", str(src), "note"], capture=True)
    assert exc.value.code == "E_USAGE"


def test_duplicate_keeps_media_meta(app, tmp_path):
    """复制音频必须带走时长，否则副本在界面上显示"时长未知"，而字节明明一样。"""
    src = tmp_path / "rec.wav"
    src.write_bytes(make_wav(42))
    out = app._dispatch(["put", str(src)], capture=True)

    new_ref = app.vault.duplicate(out["ref"], name="复制.wav")
    assert new_ref
    assert app.vault.get_meta(new_ref)["media_meta"]["duration"] == pytest.approx(
        42.0, abs=0.01)


def test_media_read_is_local_and_audited(app, tmp_path):
    """本机播放走本地读取（不是出站），并且要留审计。"""
    src = tmp_path / "rec.wav"
    src.write_bytes(make_wav(5))
    out = app._dispatch(["put", str(src), "--policy", "never"], capture=True)

    data, meta = app.read_media(out["ref"])
    assert data == make_wav(5)
    assert meta["mime"] == "audio/wav"

    actions = [e["action"] for e in app.vault.audit_log(limit=20)]
    assert "PLAY" in actions


def test_never_audio_can_be_played_but_not_exported(app, tmp_path):
    """不对称是故意的：不能出站 ≠ 不能听。

    如果"不能出站"被理解成"不能听"，用户只能把语音存成 gated 才敢用，
    等于把最严的那一档逼成摆设。
    """
    from dsai.cli_contract import CliError

    src = tmp_path / "rec.wav"
    src.write_bytes(make_wav(5))
    out = app._dispatch(["put", str(src), "--policy", "never"], capture=True)

    # 能播
    assert app.read_media(out["ref"])[0]

    # 不能导出
    with pytest.raises(CliError) as exc:
        app._dispatch(["export", out["ref"], "--out",
                       str(tmp_path / "out.wav")], capture=True)
    assert exc.value.code == "E_POLICY_NEVER"


def test_old_vault_gets_media_meta_column(tmp_path, monkeypatch):
    """旧库（没有 media_meta 列）打开后要能自动补列，而不是报错。"""
    import sqlite3

    from dsai.core.identity import SovereignIdentity
    from dsai.core.vault import DataVault

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    ident = SovereignIdentity(str(tmp_path / ".dsai"))
    ident.register(PW)

    vault = DataVault(ident.data_dir, ident.get_master_key())
    conn = sqlite3.connect(str(vault.db_path))
    conn.execute("ALTER TABLE items DROP COLUMN media_meta")
    conn.commit()
    conn.close()

    again = DataVault(ident.data_dir, ident.get_master_key())
    conn = sqlite3.connect(str(again.db_path))
    cols = [r[1] for r in conn.execute("PRAGMA table_info(items)")]
    conn.close()
    assert "media_meta" in cols


def test_audio_is_not_embedded(app, tmp_path):
    """音频不参与语义向量化。

    把 19MB 的 WAV 解成字符串再送进编码器，算出来的是对噪声的向量：检索不到
    任何东西，却能把一次入库拖到几十秒。这不是性能优化，是「这条数据的语义
    不在它的字节里」这个事实。
    """
    seen = []

    class _SpyEmbedder:
        def embed(self, text):
            seen.append(len(text))
            return [0.0] * 8

    app.udi.embedder = _SpyEmbedder()

    audio_src = tmp_path / "rec.wav"
    audio_src.write_bytes(make_wav(2))
    app._dispatch(["put", str(audio_src)], capture=True)
    assert seen == [], "音频被送去算向量了"

    text_src = tmp_path / "note.txt"
    text_src.write_text("这是一段普通笔记，应该照常算向量。", encoding="utf-8")
    app._dispatch(["put", str(text_src)], capture=True)
    assert seen, "文本反而没算向量——排除逻辑写反了"
