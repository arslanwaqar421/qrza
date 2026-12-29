"""While k6 runs, record what the stack is doing, to find the first bottleneck.

Every few seconds: container CPU and memory, the API's pool and queue gauges,
PgBouncer's waiting clients and PostgreSQL's active sessions. Runs on the host,
standard library only. Stop it with SIGTERM; it then prints the summary.

    python3 sample.py SKIP_SECONDS OUTPUT.jsonl -- docker compose -f compose.yml
"""

import json
import signal
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

INTERVAL = 5
_METRICS = (
    "import urllib.request;"
    "print(urllib.request.urlopen('http://127.0.0.1:9464/metrics', timeout=3).read().decode())"
)
_ACTIVITY = (
    "SELECT coalesce(wait_event_type, 'running'), count(*) FROM pg_stat_activity"
    " WHERE datname = 'qrza_loadtest' AND state = 'active' AND pid <> pg_backend_pid() GROUP BY 1"
)


def _run(command: list[str]) -> str:
    done = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)  # noqa: S603
    return done.stdout if done.returncode == 0 else ""


def _sample(compose: list[str]) -> dict[str, float]:
    found: dict[str, float] = {}

    for line in _run(["docker", "stats", "--no-stream", "--format", "{{json .}}"]).splitlines():
        row = json.loads(line)
        name = row["Name"]
        if not name.startswith("qrza-loadtest-"):
            continue
        service = name.removeprefix("qrza-loadtest-").split("-run-")[0].removesuffix("-1")
        found[f"cpu% {service}"] = float(row["CPUPerc"].rstrip("%"))
        used = row["MemUsage"].split("/")[0].strip()
        scale = {"GiB": 1024.0, "MiB": 1.0, "KiB": 1 / 1024}.get(used[-3:], 0.0)
        if scale:
            found[f"mem MiB {service}"] = float(used[:-3]) * scale

    for line in _run([*compose, "exec", "-T", "api", "python", "-c", _METRICS]).splitlines():
        if line.startswith(("qrza_db_pool_checked_out ", "qrza_celery_queue_length{")):
            name, value = line.rsplit(" ", 1)
            found[name] = float(value)

    pools = _run(
        [
            *compose, "exec", "-T", "-e", "PGPASSWORD=qrza-app-local", "postgres",
            "psql", "-h", "pgbouncer", "-p", "6432", "-U", "qrza_app", "-d", "pgbouncer",
            "-A", "-F", "|", "-P", "footer=off", "-c", "SHOW POOLS",
        ]
    ).splitlines()  # fmt: skip
    if pools:
        header = pools[0].split("|")
        for line in pools[1:]:
            row_values = dict(zip(header, line.split("|"), strict=False))
            if row_values.get("database") == "qrza_loadtest":
                for column in ("cl_active", "cl_waiting", "sv_active", "sv_idle", "maxwait"):
                    found[f"pgbouncer {column}"] = float(row_values[column])

    activity = _run(
        [
            *compose, "exec", "-T", "postgres", "psql", "-U", "qrza", "-d", "qrza_loadtest",
            "-At", "-F", "|", "-c", _ACTIVITY,
        ]
    )  # fmt: skip
    total = 0.0
    for line in activity.splitlines():
        kind, count = line.split("|")
        found[f"postgres active, {kind}"] = float(count)
        total += float(count)
    found["postgres active, all"] = total
    return found


def main() -> None:
    skip, output = float(sys.argv[1]), Path(sys.argv[2])
    compose = sys.argv[sys.argv.index("--") + 1 :]
    running = True

    def stop(*_: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    started = time.monotonic()
    steady: defaultdict[str, list[float]] = defaultdict(list)
    samples = 0
    with output.open("w") as log:
        while running:
            began = time.monotonic()
            found = _sample(compose)
            elapsed = began - started
            log.write(json.dumps({"elapsed": round(elapsed, 1), **found}) + "\n")
            log.flush()
            # Only samples at full load count, and only while k6 is still up.
            if running and elapsed > skip and "cpu% k6" in found:
                samples += 1
                for key, value in found.items():
                    steady[key].append(value)
            time.sleep(max(0.0, INTERVAL - (time.monotonic() - began)))

    print(f"\nresources at full load ({samples} samples; a missing gauge counts as 0)\n")
    print("| Measure | Mean | Max |\n| --- | --- | --- |")
    for key in sorted(steady):
        values = steady[key]
        print(f"| {key} | {sum(values) / max(samples, 1):.1f} | {max(values):.1f} |")


if __name__ == "__main__":
    main()
