from basalt_agent import __version__


def test_package_version_is_non_empty() -> None:
    assert isinstance(__version__, str)
    assert __version__ != ""
