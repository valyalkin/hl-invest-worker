"""SIGTERM/SIGINT cancel the running job, so it can record "Stopped by the platform" and exit
143 within Kubernetes' 30 s grace period (contracts/worker-cli.md)."""

import asyncio
import logging
import signal
from collections.abc import Iterator
from contextlib import contextmanager

log = logging.getLogger(__name__)

STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)


@contextmanager
def cancel_on_stop_signal(task: asyncio.Task[object]) -> Iterator[None]:
    loop = asyncio.get_running_loop()

    def stop(signum: signal.Signals) -> None:
        log.warning("stop_signal_received", extra={"fields": {"signal": signum.name}})
        task.cancel()

    for signum in STOP_SIGNALS:
        loop.add_signal_handler(signum, stop, signum)
    try:
        yield
    finally:
        for signum in STOP_SIGNALS:
            loop.remove_signal_handler(signum)
