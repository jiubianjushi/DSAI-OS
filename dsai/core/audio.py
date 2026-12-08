#!/usr/bin/env python3
"""音频容器探测 —— 只回答一个问题：这条音频有多长。

为什么不用 ffmpeg / mutagen / pydub
-----------------------------------
运行期依赖目前只有 ``cryptography`` / ``qrcode`` / ``numpy``，加一个解码库等于把
「``pip install`` 三行」变成打包问题（见 ``docs/distribution.md``）。而这里需要的
字段全在文件头（MP4 在 ``moov`` box 里），纯字节解析足够，且**不解码**——不解码
就没有解码器的攻击面。

只认能**确定性**算出时长的容器
------------------------------
`单条不超过 10 分钟` 是一条要执行的规则，不是提示。所以：

- WAV / FLAC / M4A：字段明确，能精确算 → 接受
- MP3 / OGG：时长依赖帧扫描或文件尾的 granule 位置，边角情况多（VBR 无 Xing 头、
  截断帧、ID3 干扰）。写错的方向有两个，一个是错误拒绝，另一个是**错误接受超长
  音频**——后者会让上限形同虚设。所以宁可拒绝并给出转换命令 → 不接受

拒绝时如实说明「本实现不解析这个容器」，而不是笼统的「格式不支持」。
"""

from typing import Optional

#: 单条音频时长上限（秒）。10 分钟 = 600 秒。
#: 换算成体积参考：16kHz / 16bit / 单声道 WAV 约 32KB/s，10 分钟约 19MB。
MAX_DURATION = 600.0

#: 容器 → MIME / 编解码器说明
CONTAINERS = {
    "wav": {"mime": "audio/wav", "label": "WAV"},
    "flac": {"mime": "audio/x-flac", "label": "FLAC"},
    "m4a": {"mime": "audio/mp4", "label": "M4A/AAC"},
}

#: 明确不解析、但用户很可能拿到的容器 → 给一句能照做的转换提示
UNSUPPORTED = {
    "mp3": "MP3",
    "ogg": "OGG/Opus",
    "webm": "WebM/Opus",
    "amr": "AMR",
}

#: 按扩展名判断"这**可能**是语音"。内容仍以文件头为准——扩展名只用来决定
#: 该不该去探测，不用来下结论：把 .wav 改成 .txt 也躲不过探测。
AUDIO_EXTS = {
    ".wav", ".wave", ".flac", ".m4a", ".aac",
    ".mp3", ".ogg", ".oga", ".opus", ".amr", ".webm",
}


class AudioError(ValueError):
    """音频探测失败。``code`` 供命令层映射成错误码。"""

    def __init__(self, message: str, code: str = "E_AUDIO_FORMAT"):
        super().__init__(message)
        self.message = message
        self.code = code


def sniff(data: bytes) -> Optional[str]:
    """按文件头判断容器；认不出返回 ``None``。只看魔术字节，不解码。"""
    if len(data) < 4:
        return None
    # 先认「明确不支持」的那几种：给用户一句能照做的提示，比笼统的
    # 「认不出容器」有用得多（ID3 头只有 10 字节，不能等 len>=12 才判）
    if data[0:3] == b"ID3":
        return "mp3"
    if data[0:4] == b"OggS":
        return "ogg"
    if data[0:5] == b"#!AMR":
        return "amr"
    if len(data) < 12:
        return None
    if data[0:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[0:4] == b"fLaC":
        return "flac"
    if data[4:8] == b"ftyp":
        # MP4 家族（m4a/aac/mp4/video）。品牌不决定是否含音轨，走 box 解析。
        return "m4a"
    if data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
        return "mp3"
    if data[0:4] == b"\x1aE\xdf\xa3":
        return "webm"
    return None


def _pcm_codec(audio_format: int, bits: int) -> str:
    if audio_format == 3:
        return f"pcm_f{bits}le"
    if audio_format == 6:
        return "alaw"
    if audio_format == 7:
        return "mulaw"
    if bits == 8:
        return "pcm_u8"      # 8bit PCM 是**无符号**的，与其余位深不同
    return f"pcm_s{bits}le"


def _probe_wav(data: bytes) -> dict:
    fmt = None
    data_size = None
    pos = 12
    n = len(data)

    while pos + 8 <= n:
        cid = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        body = pos + 8

        if cid == b"fmt ":
            if body + 16 > n:
                raise AudioError("WAV 的 fmt 块被截断")
            audio_format = int.from_bytes(data[body:body + 2], "little")
            channels = int.from_bytes(data[body + 2:body + 4], "little")
            sample_rate = int.from_bytes(data[body + 4:body + 8], "little")
            byte_rate = int.from_bytes(data[body + 8:body + 12], "little")
            bits = int.from_bytes(data[body + 14:body + 16], "little")
            fmt = (audio_format, channels, sample_rate, byte_rate, bits)
        elif cid == b"data":
            # 流式写入的 WAV 会把 size 写成 0 或 0xFFFFFFFF，此时按实际字节算；
            # 声明值大于实际长度说明文件被截断，同样退到实际长度。
            if size in (0, 0xFFFFFFFF) or body + size > n:
                data_size = n - body
            else:
                data_size = size
            if fmt is not None:
                break
        pos = body + size + (size & 1)     # chunk 按偶数字节对齐

    if fmt is None:
        raise AudioError("WAV 缺少 fmt 块")
    if data_size is None:
        raise AudioError("WAV 缺少 data 块")

    audio_format, channels, sample_rate, byte_rate, bits = fmt
    if channels <= 0 or sample_rate <= 0:
        raise AudioError("WAV 的声道数或采样率非法")
    if byte_rate <= 0:
        # 头里没写字节率时用位深推：bits/8 × 声道 × 采样率
        byte_rate = max(1, (bits // 8) * channels * sample_rate)

    return {
        "container": "wav",
        "codec": _pcm_codec(audio_format, bits),
        "duration": data_size / byte_rate,
        "sample_rate": sample_rate,
        "channels": channels,
        "bits": bits,
        "bytes": data_size,
        "exact": True,
    }


def _probe_flac(data: bytes) -> dict:
    pos = 4
    n = len(data)
    while pos + 4 <= n:
        header = data[pos]
        last = bool(header & 0x80)
        btype = header & 0x7F
        length = int.from_bytes(data[pos + 1:pos + 4], "big")
        body = pos + 4

        if btype == 0:      # STREAMINFO
            if body + 18 > n:
                raise AudioError("FLAC 的 STREAMINFO 被截断")
            # 16+16+24+24 = 80 bit 之后是 20(sample_rate) + 3(ch) + 5(bits) + 36(total)
            packed = int.from_bytes(data[body + 10:body + 18], "big")
            sample_rate = (packed >> 44) & 0xFFFFF
            channels = ((packed >> 41) & 0x7) + 1
            bits = ((packed >> 36) & 0x1F) + 1
            total = packed & 0xFFFFFFFFF
            if sample_rate == 0:
                raise AudioError("FLAC 的采样率为 0")
            if total == 0:
                # 边录边写或管道输出的 FLAC 不写总样本数，无法确定时长
                raise AudioError(
                    "FLAC 未记录总样本数（流式写入），无法确定时长；"
                    "请用普通 FLAC 或转成 WAV",
                    "E_AUDIO_UNKNOWN_DURATION",
                )
            return {
                "container": "flac",
                "codec": "flac",
                "duration": total / sample_rate,
                "sample_rate": sample_rate,
                "channels": channels,
                "bits": bits,
                "bytes": len(data),
                "exact": True,
            }

        pos = body + length
        if last:
            break

    raise AudioError("FLAC 缺少 STREAMINFO 块")


def _iter_boxes(data: bytes, start: int, end: int):
    """遍历一层 box。返回 ``(type, payload_start, payload_end)``。

    处理 32 位 size、64 位 largesize（size==1）与「到文件尾」（size==0）三种写法。
    """
    pos = start
    while pos + 8 <= end:
        size = int.from_bytes(data[pos:pos + 4], "big")
        btype = data[pos + 4:pos + 8]
        header = 8
        if size == 1:
            if pos + 16 > end:
                return
            size = int.from_bytes(data[pos + 8:pos + 16], "big")
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            return
        yield btype, pos + header, pos + size
        pos += size


def _probe_mp4(data: bytes) -> dict:
    for btype, start, end in _iter_boxes(data, 0, len(data)):
        if btype != b"moov":
            continue
        for inner, istart, _iend in _iter_boxes(data, start, end):
            if inner != b"mvhd":
                continue
            version = data[istart]
            if version == 0:
                if istart + 20 > len(data):
                    raise AudioError("mvhd 被截断")
                timescale = int.from_bytes(data[istart + 12:istart + 16], "big")
                duration = int.from_bytes(data[istart + 16:istart + 20], "big")
            else:
                if istart + 32 > len(data):
                    raise AudioError("mvhd 被截断")
                timescale = int.from_bytes(data[istart + 20:istart + 24], "big")
                duration = int.from_bytes(data[istart + 24:istart + 32], "big")
            if timescale == 0:
                raise AudioError("MVHD 的 timescale 为 0")
            if duration == 0 or duration == 0xFFFFFFFF:
                raise AudioError(
                    "M4A 未记录时长（分片或未写完），无法确定；请用 WAV",
                    "E_AUDIO_UNKNOWN_DURATION",
                )
            return {
                "container": "m4a",
                "codec": "aac",
                "duration": duration / timescale,
                "sample_rate": 0,   # 采样率在 stsd/mp4a 里，要再下钻一层；不影响时长判定
                "channels": 0,
                "bits": 0,
                "bytes": len(data),
                "exact": True,
            }
    raise AudioError("M4A 缺少 moov/mvhd（可能是未写完的录音或不是音频文件）")


def probe(data: bytes) -> dict:
    """探测音频容器与时长。认不出或算不出时长一律抛 :class:`AudioError`。"""
    if not data:
        raise AudioError("音频内容为空")

    kind = sniff(data)
    if kind == "wav":
        return _probe_wav(data)
    if kind == "flac":
        return _probe_flac(data)
    if kind == "m4a":
        return _probe_mp4(data)
    if kind in UNSUPPORTED:
        raise AudioError(
            f"本实现不解析 {UNSUPPORTED[kind]} 的时长，因而无法执行「单条不超过 "
            f"{int(MAX_DURATION // 60)} 分钟」这条上限。请先转成 WAV："
            "ffmpeg -i 输入 -ac 1 -ar 16000 输出.wav",
            "E_AUDIO_FORMAT",
        )
    raise AudioError(
        "认不出音频容器（只支持 WAV / FLAC / M4A）",
        "E_AUDIO_FORMAT",
    )


def check_limit(meta: dict, max_seconds: float = MAX_DURATION) -> dict:
    """校验时长上限。超限抛 :class:`AudioError`，消息里带实际时长。"""
    duration = float(meta.get("duration") or 0.0)
    if duration > max_seconds + 1e-6:
        raise AudioError(
            f"音频时长 {duration:.1f}s 超过单条上限 {int(max_seconds)}s"
            f"（{max_seconds / 60:.0f} 分钟），请切分后再存",
            "E_AUDIO_TOO_LONG",
        )
    return meta


def format_duration(seconds: float) -> str:
    """``63.4`` → ``1:03``；供命令行与界面共用，避免两处各写一遍。"""
    total = int(round(float(seconds or 0)))
    return f"{total // 60}:{total % 60:02d}"
