import os
import time


def cleanup_old_files(directory, ttl_seconds):
    now = time.time()
    if not os.path.isdir(directory):
        return
    for entry in os.scandir(directory):
        try:
            if entry.is_file() and (now - entry.stat().st_mtime) > ttl_seconds:
                os.remove(entry.path)
        except OSError:
            continue