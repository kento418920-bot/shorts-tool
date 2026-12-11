import os
import time

from pipeline.common import fingerprint, safe_name, up_to_date


def test_safe_name():
    assert safe_name('videoplayback (1)') == "videoplayback (1)"
    assert safe_name('a/b:c*?') == "a_b_c__"
    assert safe_name("  ") == "video"


def test_up_to_date(tmp_path):
    src = tmp_path / "in.txt"
    out = tmp_path / "out.txt"
    src.write_text("a")
    assert not up_to_date([out], [src])
    out.write_text("b")
    os.utime(out, (time.time() + 10, time.time() + 10))
    assert up_to_date([out], [src])
    os.utime(src, (time.time() + 20, time.time() + 20))
    assert not up_to_date([out], [src])


def test_fingerprint_changes_with_content(tmp_path):
    a = tmp_path / "a.bin"
    a.write_bytes(b"x" * 100)
    f1 = fingerprint(a)
    a.write_bytes(b"y" * 100)
    assert fingerprint(a) != f1
