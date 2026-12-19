"""基础包导入与版本号冒烟测试。"""

from basalt_harness import __version__


def test_package_version_is_non_empty() -> None:
    """确保包可正常导入且版本号非空。"""
    assert isinstance(__version__, str)
    assert __version__ != ""
