"""
DSAI-OS 成长期
数据主权 AI 操作系统
"""

__version__ = "0.2.0-growth"
__author__ = "DSAI-OS Team"


def main():
    """命令行入口（供 console_scripts 的 ``dsai=dsai:main`` 调用）"""
    from dsai.cli import main as _cli_main
    return _cli_main()
