import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.graph.importer import build  # noqa: E402
from src.service import Service  # noqa: E402

SAM, JORDAN, LILY = "p-sam", "p-jordan", "p-lily"
HOTPOT = "m-1124-dinner"
HOTPOT_RASH = "e-1124-2330-sam"
IBUPROFEN_HEADACHE = "e-1121-1600-sam"
HEAVY_HEADACHE = "e-1126-1000-sam"


@pytest.fixture(scope="session")
def seed_rl(tmp_path_factory) -> Path:
    p = tmp_path_factory.mktemp("seed") / "seed.rl"
    build(p)
    return p


@pytest.fixture
def svc(seed_rl, tmp_path):
    """A fresh writable copy of the seed diary for each test."""
    p = tmp_path / "mysick.rl"
    shutil.copyfile(seed_rl, p)
    s = Service(p)
    yield s
    s.close()
