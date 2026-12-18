"""Cross-process advisory lock in a pre-provisioned, protected directory."""
from contextlib import contextmanager
import os


@contextmanager
def process_lock(path):
    # O_EXCL creation is not used: a crashed process must not leave a stale lock.
    fd = os.open(path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)
