"""Registra cada apertura de archivo y cada conexión de socket del proceso (prueba de aislamiento)."""
import os, sys, threading
_LOG = os.environ["CB_AUDIT_LOG"]
_lock = threading.Lock()
_fh = open(_LOG, "a", buffering=1)
def _hook(event, args):
    if event == "open":
        path = args[0]
        if isinstance(path, (str, bytes, os.PathLike)):
            with _lock:
                _fh.write(f"open\t{os.fsdecode(path)}\n")
    elif event in ("socket.connect", "socket.bind"):
        with _lock:
            _fh.write(f"{event}\t{args[1]!r}\n")
    elif event == "os.chdir":
        with _lock:
            _fh.write(f"chdir\t{args[0]}\n")
sys.addaudithook(_hook)
