"""The page on a pretend keyboard, to look at or to film. No keyboard needed, and one that is plugged in is left alone.

  python tests/show.py [port]          then open http://127.0.0.1:8790/
"""
import sys
import time

import pretend

p = pretend.Program(int(sys.argv[1]) if len(sys.argv) > 1 else 8790)
print("Ctrl+C stops.", flush=True)
while p.thread.is_alive():
    time.sleep(0.5)
