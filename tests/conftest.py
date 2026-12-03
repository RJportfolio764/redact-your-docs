import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Keep tests out of the developer's real ~/Library: data (maps, presets) and, unless the GLiNER tests need the real
# model cache, the cache/jobs folders go to a throw-away folder. Must happen before redactyourdocs.config is imported.
_TEST_HOME = Path(tempfile.mkdtemp(prefix="redactyourdocs-tests-"))
atexit.register(shutil.rmtree, _TEST_HOME, True)
os.environ.setdefault("REDACTYOURDOCS_DATA", str(_TEST_HOME / "data"))
if os.environ.get("REDACTYOURDOCS_RUN_ML") != "1":
    os.environ.setdefault("REDACTYOURDOCS_CACHE", str(_TEST_HOME / "cache"))

from fixtures.gen_pdf import make_all
from redactyourdocs import config as _config

# Never move the developer's real RedactLocal-era folders: the legacy-folder migration only runs where a test calls
# config.migrate_legacy_dirs(home=..., environ=...) explicitly with a temporary home.
_config._legacy_migration_done = True

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "out"


@pytest.fixture(scope="session")
def fixtures():
    planted = make_all(FIXTURE_DIR)
    return FIXTURE_DIR, planted


def pytest_collection_modifyitems(config, items):
    run_ml = os.environ.get("REDACTYOURDOCS_RUN_ML") == "1"
    for item in items:
        if "ml" in item.keywords and not run_ml:
            item.add_marker(pytest.mark.skip(reason="set REDACTYOURDOCS_RUN_ML=1"))
