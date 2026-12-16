"""Ignores SIGTERM and sleeps, so only SIGKILL stops it. argv[1] is a marker used to
find the process by name. Used to test TERM-then-KILL escalation."""
import signal
import time

signal.signal(signal.SIGTERM, signal.SIG_IGN)
time.sleep(60)
