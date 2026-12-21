import base64

from conftest import keypair

from stockticker_updater.sign import verify


def test_verify_rejects_tampered():
    pub, sign = keypair()
    d = b"abc"
    s = sign(d)
    assert verify(pub, d, s) and not verify(pub, d + b"x", s)


def test_verify_rejects_other_key():
    pub, sign = keypair()
    other, _ = keypair()
    assert not verify(other, b"abc", sign(b"abc"))


def test_verify_never_raises_on_garbage():
    pub, sign = keypair()
    s = sign(b"abc")
    assert not verify("", b"abc", s)
    assert not verify("not base64!!", b"abc", s)
    assert not verify(base64.b64encode(b"short").decode(), b"abc", s)
    assert not verify(pub, b"abc", s[:63])
    assert not verify(pub, b"abc", b"")
    assert not verify(pub, b"abc", base64.b64encode(s))  # the .sig asset is raw bytes, not base64


def test_verify_tolerates_whitespace_around_key_file_content():
    pub, sign = keypair()
    assert verify(f"  {pub}\n", b"abc", sign(b"abc"))
