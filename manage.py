#!/usr/bin/env python3
import os
import sys

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    if sys.argv[1:2] == ["demo"]:
        from pathlib import Path

        os.environ["RECOVERAI_AGENT"] = "local"
        os.environ["RECOVERAI_GATEWAY"] = "sandbox"
        os.environ["RECOVERAI_DATA_DIR"] = str(
            Path(os.getenv("RECOVERAI_DEMO_DIR", Path(__file__).resolve().parent / "var" / "demo"))
        )
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
