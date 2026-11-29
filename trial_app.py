"""Run the Bus Stop Check interface in public sample-only mode."""

from pathlib import Path
from runpy import run_path


if __name__ == "__main__":
    run_path(
        str(Path(__file__).with_name("app.py")),
        init_globals={"ONLINE_TRIAL": True},
        run_name="__main__",
    )
