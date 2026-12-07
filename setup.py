#!/usr/bin/env python3
"""DSAI-OS 打包脚本（v1.0 分发）。

版本号唯一源是 ``dsai/__init__.py``，这里只是把它读出来——
两份手写的版本号迟早会漂移，而 ``pip install`` 装的正是这里写的那个。
"""

from pathlib import Path

from setuptools import find_packages, setup

HERE = Path(__file__).parent


def _version():
    """从唯一源读版本号。"""
    for line in (HERE / "dsai" / "__init__.py").read_text("utf-8").splitlines():
        if line.startswith("__version__"):
            return line.split("=")[1].strip().strip("\"'")
    raise RuntimeError("dsai/__init__.py 里找不到 __version__")


LONG_DESC = (HERE / "README.md").read_text("utf-8")

setup(
    name="dsai-os",
    version=_version(),
    author="DSAI-OS Team",
    author_email="hello@dsai-os.org",
    description="数据主权 AI 操作系统 — 本地加密、可审计、可交易的个人数据底座",
    long_description=LONG_DESC,
    long_description_content_type="text/markdown",
    url="https://github.com/jiubianjushi/DSAI-OS",
    project_urls={
        "Homepage": "https://github.com/jiubianjushi/DSAI-OS",
        "Documentation": "https://github.com/jiubianjushi/DSAI-OS/tree/master/docs",
        "Source": "https://github.com/jiubianjushi/DSAI-OS",
        "Changelog": "https://github.com/jiubianjushi/DSAI-OS/releases",
        "Security": ("https://github.com/jiubianjushi/DSAI-OS/blob/master/"
                     "SECURITY.md"),
        "Roadmap": ("https://github.com/jiubianjushi/DSAI-OS/blob/master/"
                    "docs/delivery-roadmap.md"),
    },
    keywords=["privacy", "sovereignty", "local-first", "encryption",
              "personal-data", "audit", "did", "cli"],
    packages=find_packages(exclude=("tests", "tests.*", "build*", "dist*")),
    classifiers=[
        "Development Status :: 5 - Production/Stable",
        "Environment :: Console",
        "Intended Audience :: End Users/Desktop",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: MIT License",
        "Natural Language :: Chinese (Simplified)",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Topic :: Security :: Cryptography",
        "Topic :: System :: Archiving :: Backup",
        "Topic :: Utilities",
    ],
    python_requires=">=3.10",
    # 只列真正必需的：``pip install dsai-os`` 装三个包就能用全部核心能力。
    # 语义检索/本地 LLM 是可选加速项，放 extras——把 1GB 权重塞进必装依赖，
    # 会让「先试试看」的人直接放弃。
    install_requires=[
        "cryptography>=3.4.8",
        "qrcode>=7.4",
        "numpy>=1.24",
    ],
    extras_require={
        "dev": [
            "pytest>=7.0",
            "pytest-cov>=4.0",
            "bandit>=1.7",
            "build>=1.0",
            "twine>=5.0",
        ],
        # 可选：进阶本地 LLM 推理运行时（GGUF/ONNX），按需安装
        "llm": [
            "llama-cpp-python>=0.2.0",
        ],
    },
    entry_points={
        "console_scripts": [
            "dsai=dsai:main",
        ],
    },
    zip_safe=False,
)
