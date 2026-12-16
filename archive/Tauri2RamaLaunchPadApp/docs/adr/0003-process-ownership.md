# ADR 0003: Process ownership

Status: Accepted.

1. Launchpad signals only processes it started. Each start is recorded in `owned.json`
   with the process's start time (`ps -o lstart=`).
2. Every signal first checks identity: the start time must still match. A reused PID is
   never signalled.
3. Stopping an external process (one Launchpad did not start) needs both permission
   (`external_stop` on the app, or `allow_external_stop` in Settings) and, when
   `confirm_external_stop` is on, the user's confirmation. The backend enforces this.
4. Stopping never blocks: TERM is sent to the process group, and `tick()` escalates to KILL
   after the grace period.
5. Apps run in their own process group, so they survive the Launchpad window closing.
