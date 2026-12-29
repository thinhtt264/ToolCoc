import gc
from threading import current_thread, main_thread

import pytest


@pytest.fixture
def collect_tk_cycles():
    """Release Tk callback cycles after test locals and patched references go away."""
    yield
    # Tcl interpreters must be finalized on the thread that created them. Deferring
    # this to automatic GC can run Tkapp_Dealloc on an unrelated background worker.
    assert current_thread() is main_thread()
    gc.collect()
