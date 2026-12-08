from collections.abc import Iterator
from pathlib import Path

import pytest

from trustworthy_ai_final.config import Config
from trustworthy_ai_final.persistence import Run, database


@pytest.fixture
def run(tmp_path: Path) -> Iterator[Run]:
    with database(tmp_path / "research.sqlite3") as db:
        run = Run.create(
            db,
            Config(
                width=12,
                height=8,
                population_per_village=2,
                societal_focus=False,
                household_economy=False,
                civic_economy=False,
            ),
        )
        with run.transaction():
            run.sql("UPDATE agents SET x=4,y=4 WHERE run=:run")
        yield run
