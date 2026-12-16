"""Sleeps for N seconds (default 30). Plain SIGTERM behavior: exits on TERM."""
import sys
import time

time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 30.0)
