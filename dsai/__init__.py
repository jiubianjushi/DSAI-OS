"""
DSAI-OS 成熟期
数据主权 AI 操作系统
"""

__version__ = "0.5.2"
__author__ = "DSAI-OS Team"


def main():
    """命令行入口（供 console_scripts 的 ``dsai=dsai:main`` 调用）。

    返回进程退出码，setuptools 生成的 console script 会 ``sys.exit`` 它。
    """
    from dsai.cli import main as _cli_main
    return _cli_main()

