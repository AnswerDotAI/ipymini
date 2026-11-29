"""`ipykernel`-compatible synthetic filenames for compiled notebook cells during DAP debugging.

Computes deterministic Murmur2-hashed temporary paths (`<tmp>/kernmini_<pid>/<hash>.py`) matching `ipykernel`'s default seed (`DEBUG_HASH_SEED`) so debugpy and Jupyter frontends agree on cell paths.

```{python}
assert debug_cell_filename("x = 1").endswith(".py")
assert murmur2_x86("x = 1", DEBUG_HASH_SEED) == murmur2_x86("x = 1", DEBUG_HASH_SEED)
```
"""
# - order: 2
# - title: Debug cell filenames

import os, tempfile

__all__ = ["debug_cell_filename", "murmur2_x86", "debug_tmp_directory", "DEBUG_HASH_SEED"]

DEBUG_HASH_SEED = 0xC70F6907


def debug_cell_filename(
    code: str,        # Cell source text to hash
    ext: str = ".py", # File extension appended to the hashed filename
) -> str: # Full synthetic path (or `$KERNMINI_CELL_NAME` when set)
    "Compute an `ipykernel`-compatible debug cell filename, honoring `$KERNMINI_CELL_NAME`."
    cell_name = os.environ.get("KERNMINI_CELL_NAME")
    if cell_name is None:
        name = murmur2_x86(code, DEBUG_HASH_SEED)
        cell_name = os.path.join(debug_tmp_directory(), f"{name}{ext}")
    return cell_name


def murmur2_x86(
    data: str, # UTF-8 text to hash
    seed: int, # 32-bit unsigned hash seed
) -> int: # 32-bit unsigned Murmur2 x86 digest
    "Return the 32-bit Murmur2 x86 hash of UTF-8 `data` with `seed`."
    m = 0x5BD1E995
    data_bytes = data.encode("utf-8")
    length = len(data_bytes)
    h = seed ^ length
    rounded_end = length & 0xFFFFFFFC
    for i in range(0, rounded_end, 4):
        k = int.from_bytes(data_bytes[i : i + 4], "little")
        k = (k * m) & 0xFFFFFFFF
        k ^= k >> 24
        k = (k * m) & 0xFFFFFFFF
        h = (h * m) & 0xFFFFFFFF
        h ^= k

    val = length & 0x03
    k = 0
    if val >= 3: k = data_bytes[rounded_end + 2] << 16
    if val >= 2: k |= data_bytes[rounded_end + 1] << 8
    if val >= 1:
        k |= data_bytes[rounded_end]
        h ^= k
        h = (h * m) & 0xFFFFFFFF

    h ^= h >> 13
    h = (h * m) & 0xFFFFFFFF
    h ^= h >> 15
    return h


def debug_tmp_directory() -> str: # Per-process temporary directory `<tempdir>/kernmini_<pid>`
    "Return the per-process temporary directory used for dumped debug cells."
    return os.path.join(tempfile.gettempdir(), f"kernmini_{os.getpid()}")
