from raven.core import keys


def test_generated_key_format():
    key = keys.generate()
    assert key.plaintext.startswith("raven_")
    assert keys.looks_like_key(key.plaintext)
    assert key.hint == key.plaintext[-4:]


def test_hash_is_sha256_of_plaintext():
    key = keys.generate()
    assert key.hash == keys.hash_key(key.plaintext)
    assert len(key.hash) == 64
    assert key.plaintext not in key.hash


def test_keys_are_unique():
    assert len({keys.generate().plaintext for _ in range(1000)}) == 1000


def test_looks_like_key_rejects_garbage():
    valid = keys.generate().plaintext
    for value in ["", "raven_", "raven_short", "other_" + valid[6:], valid + "x", valid[:-1] + "!"]:
        assert not keys.looks_like_key(value), value
