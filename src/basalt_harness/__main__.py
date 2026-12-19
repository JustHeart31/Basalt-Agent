"""支持通过 `python -m basalt_harness` 启动命令行入口。"""

from basalt_harness.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
