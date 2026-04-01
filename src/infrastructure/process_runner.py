"""
ProcessRunner — robust subprocess management for FFmpeg and ffprobe.

Design:
  - subprocess.Popen with threads for async stderr/stdout reading
  - No pipes blocked on Qt event loop
  - Signals emitted via callback (callers connect Qt signals)
  - Proper cleanup: terminate → wait → kill if needed
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

TERMINATE_TIMEOUT = 3.0   # seconds before escalating to SIGKILL
KILL_TIMEOUT = 2.0


class ProcessRunner:
    """
    Wraps a single subprocess with non-blocking stdout/stderr readers.

    Usage:
        runner = ProcessRunner()
        runner.on_line = lambda line: print(line)
        runner.on_exit = lambda code: print(f"exit {code}")
        runner.start(["ffmpeg", "-i", "file.mp4", ...])
        ...
        runner.stop()
    """

    def __init__(self) -> None:
        self._process: Optional[subprocess.Popen] = None
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()

        # Callbacks — set before calling start()
        self.on_stdout_line: Optional[Callable[[str], None]] = None
        self.on_stderr_line: Optional[Callable[[str], None]] = None
        self.on_exit: Optional[Callable[[int], None]] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start(self, cmd: list[str], env: Optional[dict] = None) -> bool:
        """Start the process. Returns False if already running."""
        with self._lock:
            if self._process and self._process.poll() is None:
                logger.warning("ProcessRunner: process already running, stop first")
                return False
            try:
                logger.debug("ProcessRunner: launching %s", cmd[0])
                self._process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    env=env,
                    preexec_fn=os.setsid,   # own process group → clean kill
                )
            except FileNotFoundError:
                logger.error("ProcessRunner: executable not found: %s", cmd[0])
                return False
            except Exception as exc:
                logger.error("ProcessRunner: failed to start: %s", exc)
                return False

        self._threads = []
        t_out = threading.Thread(
            target=self._reader,
            args=(self._process.stdout, self.on_stdout_line, "stdout"),
            daemon=True,
        )
        t_err = threading.Thread(
            target=self._reader,
            args=(self._process.stderr, self.on_stderr_line, "stderr"),
            daemon=True,
        )
        t_wait = threading.Thread(target=self._waiter, daemon=True)
        for t in (t_out, t_err, t_wait):
            t.start()
            self._threads.append(t)
        return True

    def stop(self) -> None:
        """Gracefully stop the process (SIGTERM → SIGKILL). Blocks until exit."""
        with self._lock:
            proc = self._process
        if proc is None or proc.poll() is not None:
            return
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGTERM)
            logger.debug("ProcessRunner: SIGTERM sent to pgid %d", pgid)
        except ProcessLookupError:
            return  # Already gone
        except Exception as exc:
            logger.warning("ProcessRunner: error on SIGTERM: %s", exc)
            return

        try:
            proc.wait(timeout=TERMINATE_TIMEOUT)
            logger.debug("ProcessRunner: process exited cleanly")
        except subprocess.TimeoutExpired:
            logger.warning("ProcessRunner: SIGTERM timeout, escalating to SIGKILL")
            try:
                pgid = os.getpgid(proc.pid)
                os.killpg(pgid, signal.SIGKILL)
                proc.wait(timeout=KILL_TIMEOUT)
            except Exception as exc:
                logger.error("ProcessRunner: SIGKILL failed: %s", exc)

    def stop_async(self) -> None:
        """Send SIGTERM without waiting. Process cleans up via _waiter thread."""
        with self._lock:
            proc = self._process
        if proc is None or proc.poll() is not None:
            return
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGTERM)
            logger.debug("ProcessRunner: SIGTERM (async) sent to pgid %d", pgid)
        except ProcessLookupError:
            pass
        except Exception as exc:
            logger.warning("ProcessRunner: stop_async error: %s", exc)

    def is_running(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None

    def pid(self) -> Optional[int]:
        with self._lock:
            return self._process.pid if self._process else None

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _reader(self, pipe, callback: Optional[Callable[[str], None]], name: str) -> None:
        """Read lines from pipe and invoke callback on each."""
        try:
            for raw in pipe:
                line = raw.decode("utf-8", errors="replace").rstrip("\n")
                if callback:
                    try:
                        callback(line)
                    except Exception as exc:
                        logger.debug("ProcessRunner: callback error (%s): %s", name, exc)
        except Exception as exc:
            logger.debug("ProcessRunner: reader thread error (%s): %s", name, exc)
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    def _waiter(self) -> None:
        """Wait for process exit and invoke on_exit callback.

        on_exit is captured at thread-start time so that updating the attribute
        for a subsequent process does not affect this waiter's callback.
        """
        proc = self._process
        on_exit = self.on_exit   # snapshot — immune to later reassignment
        if proc is None:
            return
        try:
            code = proc.wait()
            logger.debug("ProcessRunner: process exited with code %d", code)
            if on_exit:
                try:
                    on_exit(code)
                except Exception as exc:
                    logger.debug("ProcessRunner: on_exit callback error: %s", exc)
        except Exception as exc:
            logger.error("ProcessRunner: waiter error: %s", exc)
