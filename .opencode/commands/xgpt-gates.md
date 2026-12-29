---
description: Live smart stream of XGPT verification gates
---

Show the live verification gates without manual log tailing. The command below
streams structured state, progress and final exit codes automatically and
exits when the current run is terminal:

!`python3 Core/scripts/xgpt_gates.py --follow --interval 1`

Machine-readable snapshot (if the stream is unavailable):

!`python3 Core/scripts/xgpt_gates.py --json`

Report in Persian using only the observed gate states. Never claim a gate
passed from an older revision; if a gate is `STALLED` or `UNKNOWN`, say so.
