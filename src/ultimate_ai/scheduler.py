
import time
from datetime import datetime, timezone

def tick():
    return datetime.now(timezone.utc).isoformat()

def run_forever(interval_seconds=3600):
    while True:
        print(f"UTAI local heartbeat: {tick()}", flush=True)
        time.sleep(interval_seconds)
