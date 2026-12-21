from types import SimpleNamespace

from iss_display.app import main


def test_watchdog_pings_only_while_main_loop_and_renderer_are_fresh(monkeypatch):
    sent = []
    monkeypatch.setattr(main, "sd_notify", sent.append)
    status = {"ages": (0.1, 0.1)}
    pinger = main.WatchdogPinger(lambda: status["ages"])

    def tick_once():
        ticks = iter([False, True])  # one pass, then stop
        pinger._stop_evt = SimpleNamespace(wait=lambda _s: next(ticks))
        pinger.run()

    tick_once()
    assert sent == ["WATCHDOG=1"]

    status["ages"] = (0.1, pinger.STALE_THRESHOLD_SEC + 1)  # renderer stuck
    tick_once()
    status["ages"] = (pinger.STALE_THRESHOLD_SEC + 1, 0.1)  # main loop stuck
    tick_once()
    assert sent == ["WATCHDOG=1"]
