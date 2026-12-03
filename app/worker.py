"""`python -m app.worker`: the background worker, its own Compose service.

Row 00: it only starts, logs a heartbeat every 5 s, and stops cleanly on SIGTERM.
Row 01 adds the outbox loop (SELECT ... FOR UPDATE SKIP LOCKED).
"""

import signal
import time

HEARTBEAT_SECONDS = 5
running = True


def stop(signum, frame):
    global running
    running = False


def main() -> None:
    signal.signal(signal.SIGTERM, stop)  # docker compose stop
    signal.signal(signal.SIGINT, stop)   # Ctrl+C
    print("worker: started", flush=True)
    last = 0.0
    while running:
        now = time.monotonic()
        if now - last >= HEARTBEAT_SECONDS:
            print("worker: heartbeat (idle; the outbox loop arrives in row 01)", flush=True)
            last = now
        time.sleep(0.2)  # short sleeps so SIGTERM stops us at once
    print("worker: stopped", flush=True)


if __name__ == "__main__":
    main()
