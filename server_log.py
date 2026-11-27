"""The server's log: time-stamped lines on stdout/stderr (the packaged app sends both to
~/Library/Logs/PhraseDJ-server.log), stack dumps for hangs, and uncaught exceptions with their thread."""
import faulthandler
import signal
import sys
import threading
import time
import traceback


def stamp():
    t = time.time()
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) + f".{int(t % 1 * 1000):03d} "


class Stamped:
    """A text stream whose lines start with the local time. Each thread's partial line waits for its newline (or a
    flush), so lines from different threads don't run into each other."""

    def __init__(self, stream):
        self._s = stream
        self._lock = threading.Lock()
        self._local = threading.local()

    def write(self, text):
        loc = self._local
        head, nl, tail = (getattr(loc, "buf", "") + text).rpartition("\n")
        loc.buf = tail
        if nl:
            self._emit(head + nl)
        return len(text)

    def flush(self):
        buf = getattr(self._local, "buf", "")
        if buf:
            self._local.buf = ""
            self._emit(buf)
        with self._lock:
            self._s.flush()

    def _emit(self, text):
        loc = self._local
        parts = text.split("\n")
        out = []
        for i, p in enumerate(parts):
            last = i == len(parts) - 1
            if last and not p:
                break
            if not getattr(loc, "mid", False):
                out.append(stamp())
            out.append(p if last else p + "\n")
            loc.mid = last   # (a flushed partial line: what follows continues it, unstamped)
        with self._lock:   # (flushed at once: what was logged just before a hang or crash is in the file)
            self._s.write("".join(out))
            self._s.flush()

    def __getattr__(self, name):   # (fileno, encoding, isatty...: the real stream's)
        return getattr(self._s, name)


def _thread_exception(args):
    if issubclass(args.exc_type, SystemExit):
        return
    name = args.thread.name if args.thread else "?"
    tb = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
    print(f"uncaught exception in thread {name}:\n{tb}", end="", file=sys.stderr, flush=True)


def setup():
    """Time stamps on every line, faulthandler, and the thread exception hook. Called once, first thing in main()."""
    sys.stdout = Stamped(sys.stdout)
    sys.stderr = Stamped(sys.stderr)
    # A crash (segfault, abort) dumps every thread's stack to the log. And for a hang: `kill -USR1 <pid>` dumps every
    # thread's stack there too, without stopping the server (faulthandler writes straight to the fd, unstamped).
    faulthandler.enable(file=sys.__stderr__, all_threads=True)
    faulthandler.register(signal.SIGUSR1, file=sys.__stderr__, all_threads=True)
    threading.excepthook = _thread_exception


def request_error(server_name, client_address):
    """An exception out of a request's handler (ThreadingHTTPServer.handle_error): with the thread's name. A browser
    that hung up (a seek, a closed page) is one line, not a traceback."""
    exc = sys.exc_info()[1]
    name = threading.current_thread().name
    if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
        print(f"{server_name}: client went away ({type(exc).__name__}) in thread {name}", file=sys.stderr, flush=True)
        return
    print(f"{server_name}: uncaught exception in request thread {name}:\n{traceback.format_exc()}", end="",
          file=sys.stderr, flush=True)


def write_pid(port):
    """~/Library/Logs/PhraseDJ/server-<port>.pid: the app finds this server there to ask it for a thread dump
    (SIGUSR1, set up above; a server without it would stop on that signal, so the file is the go-ahead)."""
    import os
    d = os.path.expanduser("~/Library/Logs/PhraseDJ")
    try:
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"server-{port}.pid"), "w") as f:
            f.write(f"{os.getpid()}\n")
    except OSError as e:
        print(f"couldn't write the pid file: {e}", file=sys.stderr, flush=True)
