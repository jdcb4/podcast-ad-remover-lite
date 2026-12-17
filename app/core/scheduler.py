"""Supervise the heartbeat and private scheduler event loop."""
import asyncio
import logging
import os
from concurrent.futures import Future
from threading import Thread
from uuid import uuid4

from app.core.config import settings
from app.core.processor import Processor

logger = logging.getLogger(__name__)

def setup_background_logging():
    """Configure logging for the background process."""
    import logging
    from logging.handlers import RotatingFileHandler

    log_file = os.path.join(settings.DATA_DIR, "app.log")
    log_formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    fh = RotatingFileHandler(
        log_file,
        maxBytes=settings.LOG_MAX_BYTES,
        backupCount=settings.LOG_BACKUP_COUNT
    )
    fh.setFormatter(log_formatter)

    sh = logging.StreamHandler()
    sh.setFormatter(log_formatter)

    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL)
    root.addHandler(fh)
    root.addHandler(sh)

async def run_worker(stop):
    """Run one scheduler and heartbeat on the worker's private event loop."""
    from app.core.worker_health import record_heartbeat

    processor = Processor()
    processor._is_background_worker = True

    async def heartbeat():
        worker_id = f'{os.getpid()}:{uuid4().hex}'
        while True:
            await asyncio.to_thread(record_heartbeat, worker_id)
            await asyncio.sleep(10)

    tasks = [asyncio.create_task(heartbeat()), asyncio.create_task(processor.run_loop())]
    try:
        done, _ = await asyncio.wait([*tasks, stop], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task is not stop:
                task.result()
    finally:
        # asyncio.run also cancels in-flight episode tasks. Their finally blocks
        # release fenced claims and must not start more work during shutdown.
        processor._stopping = True
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class ProcessorThread(Thread):
    """Keep blocking SQLite and feed work off Uvicorn's event loop."""

    def __init__(self):
        super().__init__(name="PodcastProcessor", daemon=True)
        self.stop_requested = Future()

    def run(self):
        async def start():
            if not self.stop_requested.done():
                await run_worker(asyncio.wrap_future(self.stop_requested))

        try:
            asyncio.run(start())
        except Exception:
            logger.exception("In-process scheduler failed")

    def request_stop(self):
        self.stop_requested.cancel()


def start_processor_process():
    """Standalone worker for the standard image and the isolation option."""
    import signal

    # 0. Setup logging for the new process
    setup_background_logging()

    # 1. Lower priority for only this process
    try:
        os.nice(10)
    except Exception as e:
        print(f"Failed to set background priority: {e}")

    async def start():
        loop = asyncio.get_running_loop()
        stop = loop.create_future()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stop.cancel)
            except NotImplementedError:
                pass  # Windows uses process termination instead.
        await run_worker(stop)

    asyncio.run(start())
