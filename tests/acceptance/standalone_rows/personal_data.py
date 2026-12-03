"""Standalone test-file row for the personal-data ratchet stage.

Split out of `acceptance.standalone_dispatch` so that table stays clear of the structure
ratchet's near-limit band; same row shape (label, test_file, why-standalone),
appended to `_STANDALONE_UNIT_CHECKS` there.
"""
from __future__ import annotations

from typing import Tuple

_PERSONAL_DATA_UNIT_CHECKS: Tuple[Tuple[str, str, str], ...] = (
    # test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold
    ("personal_data_ratchet_gate", "acceptance/personal_data/test_personal_data_ratchet_gate.py",
     "the personal-data ratchet stage's exit-code mapping -- 3 (no term list) fails "
     "as NOT CONFIRMED instead of landing in SKIP -- and the acceptance criteria on "
     "a throwaway git tree: a new finding fails by file, line and rule, reverting "
     "passes, a missing term list is exit 3"),
)
