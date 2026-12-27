"""Deep: a voice-controlled assistant for Windows (Chrome-first MVP)."""
import os as _os

# 0.52.0 low-memory: numpy's bundled OpenBLAS reserves ~350 MB of private memory for per-thread buffers when it is
# imported on a many-core CPU (measured 371 MB vs 17 MB on this 12-thread laptop). Deep only does light linear
# algebra, so cap BLAS at one thread BEFORE numpy is imported anywhere by the app.
_os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

__version__ = "0.52.0"
