#!/usr/bin/env python3
"""
DSAI-OS 成长期 — 命令行入口（兼容直接运行 ``python dsai.py``）
"""

import sys

from dsai.cli import main

if __name__ == "__main__":
    sys.exit(main())
