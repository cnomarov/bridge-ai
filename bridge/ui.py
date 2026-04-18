import sys
import threading
import time

COLORS = {
    "cyan": "\033[36m",
    "magenta": "\033[35m",
    "dim": "\033[2m",
    "bold": "\033[1m",
    "reset": "\033[0m",
    "green": "\033[32m",
    "red": "\033[31m",
    "yellow": "\033[33m",
}

SPINNER_FRAMES = list("\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f")


def c(text, style):
    return f"{COLORS.get(style, '')}{text}{COLORS['reset']}"


class Spinner:
    def __init__(self, label, color_name="dim"):
        self._label = label
        self._color = color_name
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._stopped = False

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        sys.stdout.write("\r\033[2K")
        sys.stdout.flush()

    def _run(self):
        start = time.time()
        i = 0
        while not self._stop.is_set():
            elapsed = time.time() - start
            frame = SPINNER_FRAMES[i % len(SPINNER_FRAMES)]
            line = f"\r  {c(frame, self._color)} {self._label} {c(f'{elapsed:.0f}s', 'dim')}"
            sys.stdout.write(line)
            sys.stdout.flush()
            i += 1
            self._stop.wait(0.08)
