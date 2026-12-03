@echo off
REM Weekly unattended distill of the chief handover log into a current-state file plus a dated archive.
REM Wired as an app-launcher Job (the schedule is owned by app-launcher's Jobs registry, not this file).
REM The only model use is tool-less local-hub completions, so there is no agent session for the model
REM adapter to judge and this calls distill.py directly. Exit code: 0 done or nothing to do, 1 failed,
REM 3 skipped (chief busy, or not established). Map 3 to "deferred" on the Job.
cd /d E:\automation\fleet-config
E:\automation\fleet-config\.venv\Scripts\python.exe E:\automation\fleet-config\.claude\skills\handover-distill\distill.py
