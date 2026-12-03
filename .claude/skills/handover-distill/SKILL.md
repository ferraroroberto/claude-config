---
name: handover-distill
description: Distill the chief's append-only handover log into a short current-state file plus a dated archive, so a chief session starts on the current picture. E.g. "/handover-distill". Runs weekly unattended.
---

# handover-distill

Run `E:/automation/fleet-config/.venv/Scripts/python.exe .claude/skills/handover-distill/distill.py` from the repo root, in the foreground, and report its `HANDOVER_DISTILL=` line. The first pass over a long log makes about a dozen hub calls, which can outlast a shell tool's ten minutes: start that one from the launcher Job instead.

Exit `0` done or nothing to do, `1` failed (nothing published), `3` skipped: the chief is busy, or that could not be established. Never force a skip and never edit the files it writes. `--full` rebuilds from the whole log; `--model <hub id>` picks the model. Files, limits and timing: [docs/skills/handover-distill.md](E:/automation/fleet-config/docs/skills/handover-distill.md).
