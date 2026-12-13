from pathlib import Path
from tempfile import TemporaryDirectory

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if config.option.basetemp is not None:
        return

    # The IDE and terminal can run as different Windows users with private temp directories.
    run_dir = TemporaryDirectory(prefix=".pytest-run-", dir=config.rootpath.resolve())
    config.add_cleanup(run_dir.cleanup)
    config.option.basetemp = str(Path(run_dir.name) / "tmp")
