"""RateLimiter concurrency + the strict master-TOTP global budget (#1)."""

import threading

from drop import config, server
from drop.auth import RateLimiter


def test_rate_limiter_is_thread_safe():
    # waitress runs 8 threads; the read-modify-write must be locked or
    # concurrent attempts slip past the cap.
    rl = RateLimiter(max_attempts=50, window_sec=60)
    results = []

    def worker():
        for _ in range(20):
            results.append(rl.check_and_record("ip", "k"))

    threads = [threading.Thread(target=worker) for _ in range(10)]  # 200 attempts
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(results) == 50  # exactly the cap — never more


def test_otp_global_budget_caps_across_ips():
    # The master-TOTP bucket must cap the TOTAL guess rate across all source
    # IPs (a distributed attacker), not just per-IP. Each IP here is fresh, so
    # only the global OTP cap can stop them.
    server._otp_limiter._attempts.clear()
    server._ip_limiter._attempts.clear()
    oks = [server._otp_rate_ok(f"10.0.0.{i}")
           for i in range(config.RL_OTP_GLOBAL_MAX + 5)]
    assert sum(oks) == config.RL_OTP_GLOBAL_MAX
    assert config.RL_OTP_GLOBAL_MAX < config.RL_GLOBAL_MAX  # stricter than pages
