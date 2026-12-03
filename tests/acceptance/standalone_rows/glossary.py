"""Standalone test-file rows for the glossary ratchet stage and the weekly glossary pass.

Split out of `acceptance.standalone_dispatch` so that table stays clear of the structure
ratchet's near-limit band; same row shape (label, test_file, why-standalone),
appended to `_STANDALONE_UNIT_CHECKS` there.
"""
from __future__ import annotations

from typing import Tuple

_GLOSSARY_UNIT_CHECKS: Tuple[Tuple[str, str, str], ...] = (
    # test-value-exempt: wiring of a vendored ratchet; the detection rules are tested in the scaffold
    ("glossary_ratchet_gate", "acceptance/glossary/test_glossary_ratchet_gate.py",
     "the glossary ratchet stage's exit-code mapping -- 3 (could not read) fails "
     "as NOT CONFIRMED instead of landing in SKIP -- and the acceptance criteria on "
     "a throwaway git tree: a new avoided word fails by file and word, reverting "
     "passes, a missing fleet glossary is exit 3"),
    ("glossary_audit_pass", "audit/test_glossary_audit_pass.py",
     "the weekly glossary pass -- only an adopted, changed repo is read, an "
     "unadopted or unread one is never clean, proposals need their issue, and a "
     "glossary changed during the run is named -- against throwaway git repos"),
)
