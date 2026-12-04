"""DSAI-OS 种子期 — 命令行入口测试"""

from dsai.cli import DSAIOS, main


def test_main_is_callable():
    """入口函数存在且可调用（不实际启动交互 REPL）"""
    assert callable(main)


def test_app_instantiates():
    """应用可实例化"""
    app = DSAIOS()
    assert app.ai is not None
