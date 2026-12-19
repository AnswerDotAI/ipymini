import io, sys, threading, time
import pytest

from ipymini.term import MiniStream


def _timed(fn) -> float:
    t0 = time.monotonic()
    fn()
    return time.monotonic() - t0


def test_many_small_writes_without_newline_are_linear():
    "Progress-bar style output (no trailing newline) must not buffer quadratically, and stream errors clear the buffer."
    n = 500_000

    sink_chunks = []
    live = MiniStream("stdout", sink=lambda name, text: sink_chunks.append(text))

    def _write_live():
        for _ in range(n): live.write("x")
        live.flush()

    elapsed = _timed(_write_live)
    assert "".join(sink_chunks) == "x" * n
    assert elapsed < 1.0, f"live buffering took {elapsed:.2f}s for {n} writes; O(n^2) string concat"

    out = io.BytesIO()
    stream = MiniStream("stdout", sink=lambda name, text: out.write(text.encode("utf-8")))
    stream.write(b"alpha\nbeta\n")
    stream.writelines(["gamma", "delta"])
    assert out.getvalue() == b"alpha\nbeta\n"
    stream.flush()
    assert out.getvalue() == b"alpha\nbeta\ngammadelta"
    with pytest.raises(UnicodeEncodeError): stream.write("\udcff\n")
    stream.write("good\n")
    assert out.getvalue().endswith(b"good\n")


def test_concurrent_writes_never_drop_or_duplicate():
    old_iv = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        chunks = []
        stream = MiniStream("stdout", sink=lambda name, text: chunks.append(text))
        def _worker(tid):
            for i in range(500):
                stream.write(f"{tid}:{i}")
                stream.write("\n")
        threads = [threading.Thread(target=_worker, args=(k,)) for k in range(8)]
        for t in threads: t.start()
        for t in threads: t.join()
        stream.flush()
        assert len("".join(chunks).splitlines()) == 4000
    finally: sys.setswitchinterval(old_iv)
