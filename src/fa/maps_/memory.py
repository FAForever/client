import sys
lazy import ctypes

MAX_HEAPS = 256
RELEASE_DELAY = 2000


def release_freed_memory() -> None:
    """Gives the system back memory that was freed, which the C runtime keeps for reuse."""
    try:
        if sys.platform == "linux":
            ctypes.CDLL(None).malloc_trim(0)
        elif sys.platform == "win32":
            kernel32 = ctypes.windll.kernel32
            heaps = (ctypes.c_void_p * MAX_HEAPS)()
            count = kernel32.GetProcessHeaps(MAX_HEAPS, heaps)
            for heap in heaps[:min(count, MAX_HEAPS)]:
                kernel32.HeapCompact(ctypes.c_void_p(heap), 0)
            ctypes.CDLL("ucrtbase")._heapmin()
    except (OSError, AttributeError):
        pass
