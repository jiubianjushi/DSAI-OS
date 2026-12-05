#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 安装脚本
"""

from setuptools import setup, find_packages

with open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

setup(
    name="dsai-os-seed",
    version="0.3.0",
    author="DSAI-OS Team",
    author_email="hello@dsai-os.org",
    description="数据主权 AI 操作系统 — 成熟期",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/jiubianjushi/dsai-os-seed",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Intended Audience :: End Users/Desktop",
        "Topic :: Security :: Cryptography",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
    ],
    python_requires=">=3.10",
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
)
