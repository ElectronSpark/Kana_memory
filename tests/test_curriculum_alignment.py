"""Run the bank audit in the full regression, never in the quick fixture gate."""
import json

import pytest

from check_question_alignment import inspect_alignment
from kanamemory import content_pack
from validate_learning_curriculum import can_compose


@pytest.mark.slow
def test_active_curriculum_alignment(tmp_path):
    path = content_pack.pack_path()
    if not path.is_file() or (path.parent / 'public-content-manifest.json').is_file():
        pytest.skip('Requires the assembled teaching database')
    report = inspect_alignment(can_compose)
    (tmp_path / 'alignment.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf8')
    assert report['passed'], report['failures'][:12]
    # A flagged phrase calls for review, separately from runtime failures.
    assert not report['review'], report['review'][:12]
