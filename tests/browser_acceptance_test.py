import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ACCEPTANCE = Path(__file__).resolve().parents[1] / "scripts" / "acceptance"
sys.path.insert(0, str(ACCEPTANCE))
import ci


class BrowserAcceptanceTest(unittest.TestCase):
    def test_timeout_stops_uncooperative_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            child_pid = Path(directory) / "worker"
            worker = ("import os, signal, time; from pathlib import Path; "
                      "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                      f"Path({str(child_pid)!r}).write_text(str(os.getpid())); time.sleep(60)")
            launcher = ("import subprocess, sys; "
                        f"subprocess.run([sys.executable, '-c', {worker!r}])")
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    ci.run_check([sys.executable, "-c", launcher], directory, os.environ, timeout=1)
                pid = int(child_pid.read_text())
                state = Path(f"/proc/{pid}/stat")
                for _ in range(20):
                    if not state.exists() or state.read_text().split()[2] == "Z":
                        break
                    time.sleep(0.05)
                else:
                    self.fail("The timed-out launcher's worker is still running")
            finally:
                if child_pid.exists():
                    try:
                        os.kill(int(child_pid.read_text()), signal.SIGKILL)
                    except ProcessLookupError:
                        pass
