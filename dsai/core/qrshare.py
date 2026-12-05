#!/usr/bin/env python3
"""
DSAI-OS 成熟期 — 分片二维码载体

把受口令保护的分片编码为二维码（决策 #3：离线文件 + 二维码载体），
支持 PNG（stdlib 手写，零 PIL 依赖）与 SVG（打印友好）两种输出，
便于打印或存储于不同物理位置，实现「任意单点泄露不危及主密钥」。

依赖：``qrcode``（纯 Python，仅用其编码器与矩阵；PNG 由本模块自写）。
"""

import zlib
import struct
from typing import List

import qrcode
import qrcode.image.svg

from dsai.core.shamir import (
    Share,
    share_to_qr_payload,
    DEFAULT_PBKDF2_ITERATIONS,
)


def _write_png(matrix: List[List[bool]], path, scale: int = 10, border: int = 4) -> None:
    """把 QR 布尔矩阵渲染为 8-bit 灰度 PNG（stdlib zlib + struct，无 PIL）。

    ``matrix`` 为模块矩阵（True = 深色），不含静区；``border`` 为静区模块数，
    ``scale`` 为每模块像素数。
    """
    n = len(matrix)
    size = (n + 2 * border) * scale

    rows = []
    for y in range(size):
        row = bytearray()
        for x in range(size):
            mx = x // scale - border
            my = y // scale - border
            dark = 0 <= mx < n and 0 <= my < n and matrix[my][mx]
            row.append(0 if dark else 255)
        # 每行前加 filter 字节（0 = None）
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)

    def chunk(typ: bytes, data: bytes) -> bytes:
        c = struct.pack(">I", len(data)) + typ + data
        c += struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
        return c

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)  # 8-bit 灰度
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", ihdr)
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")

    with open(path, "wb") as f:
        f.write(png)


def _qr_matrix(payload: str, border: int = 4):
    qr = qrcode.QRCode(border=border, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(payload)
    qr.make(fit=True)
    return qr.get_matrix()


def share_to_qr_png(share: Share, password: str, path,
                    iterations: int = DEFAULT_PBKDF2_ITERATIONS,
                    box_size: int = 10, border: int = 4) -> str:
    """把口令保护分片编码为 PNG 二维码，返回文件路径。"""
    payload = share_to_qr_payload(share, password, iterations)
    matrix = _qr_matrix(payload, border=border)
    _write_png(matrix, path, scale=box_size, border=border)
    return str(path)


def share_to_qr_svg(share: Share, password: str, path,
                    iterations: int = DEFAULT_PBKDF2_ITERATIONS,
                    border: int = 4) -> str:
    """把口令保护分片编码为 SVG 二维码（打印友好），返回文件路径。"""
    payload = share_to_qr_payload(share, password, iterations)
    qr = qrcode.QRCode(border=border, image_factory=qrcode.image.svg.SvgImage)
    qr.add_data(payload)
    qr.make(fit=True)
    svg = qr.make_image().to_string().decode("utf-8")
    with open(path, "w", encoding="utf-8") as f:
        f.write(svg)
    return str(path)
