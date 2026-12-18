from raven.core.ratelimit import RateLimiter


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_allows_up_to_the_limit():
    limiter = RateLimiter(clock=FakeClock())
    assert [limiter.allow("k", 3) for _ in range(4)] == [True, True, True, False]


def test_window_slides():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)
    assert limiter.allow("k", 1, per=60)
    clock.now += 59
    assert not limiter.allow("k", 1, per=60)
    clock.now += 1
    assert limiter.allow("k", 1, per=60)


def test_keys_are_independent():
    limiter = RateLimiter(clock=FakeClock())
    assert limiter.allow(("send", 1), 1)
    assert not limiter.allow(("send", 1), 1)
    assert limiter.allow(("send", 2), 1)
    assert limiter.allow(("read", 1), 1)


def test_refused_hits_are_not_counted():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)
    limiter.allow("k", 1, per=60)
    clock.now += 30
    limiter.allow("k", 1, per=60)  # refused
    clock.now += 30
    assert limiter.allow("k", 1, per=60)
