#!/usr/bin/env python3
import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlencode
from urllib.request import urlopen


NETWORK_DEVICE_FILTER = (
    "lo|docker.*|veth.*|br-.*|bond.*|tun.*|tap.*|utun.*|bridge.*|"
    "awdl0|llw0|anpi.*|ap1|gif0|stf0"
)
WINDOWS_NIC_FILTER = "isatap.*|Teredo.*|Loopback.*|Bluetooth.*|Wi-Fi Direct.*"


@dataclass
class Target:
    host: str
    instance: str
    job: str
    os_type: str
    health: str
    last_error: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect Prometheus host metrics into SQLite.")
    parser.add_argument(
        "--prometheus-url",
        default="http://127.0.0.1:9090",
        help="Base Prometheus URL",
    )
    parser.add_argument(
        "--db-path",
        default="/home/$USER/monitor-logger/data/metrics.db",
        help="SQLite database path",
    )
    return parser.parse_args()


def http_json(url: str) -> Dict:
    with urlopen(url, timeout=20) as response:
        return json.load(response)


def prom_query(prometheus_url: str, query: str) -> Optional[float]:
    url = f"{prometheus_url}/api/v1/query?{urlencode({'query': query})}"
    payload = http_json(url)
    results = payload.get("data", {}).get("result", [])
    if not results:
        return None
    try:
        return float(results[0]["value"][1])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def discover_targets(prometheus_url: str) -> List[Target]:
    payload = http_json(f"{prometheus_url}/api/v1/targets")
    targets: List[Target] = []
    for item in payload.get("data", {}).get("activeTargets", []):
        labels = item.get("labels", {})
        host = labels.get("host")
        job = labels.get("job")
        instance = labels.get("instance")
        if not host or not job or not instance:
            continue
        if job in {"local_linux_host", "linux_hosts"}:
            os_type = "linux"
        elif job == "macos_hosts":
            os_type = "macos"
        elif job == "windows_hosts":
            os_type = "windows"
        else:
            continue
        targets.append(
            Target(
                host=host,
                instance=instance,
                job=job,
                os_type=os_type,
                health=item.get("health", "unknown"),
                last_error=item.get("lastError", ""),
            )
        )
    return targets


def linux_or_macos_queries(target: Target) -> Dict[str, str]:
    if target.os_type == "linux":
        return {
            "cpu_busy_pct": (
                f'100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{{mode="idle",'
                f'job="{target.job}",instance="{target.instance}"}}[5m])))'
            ),
            "memory_used_pct": (
                f'100 * (1 - (node_memory_MemAvailable_bytes{{job="{target.job}",instance="{target.instance}"}} '
                f'/ node_memory_MemTotal_bytes{{job="{target.job}",instance="{target.instance}"}}))'
            ),
            "memory_used_gib": (
                f'(node_memory_MemTotal_bytes{{job="{target.job}",instance="{target.instance}"}} '
                f'- node_memory_MemAvailable_bytes{{job="{target.job}",instance="{target.instance}"}}) / 1073741824'
            ),
            "memory_total_gib": (
                f'node_memory_MemTotal_bytes{{job="{target.job}",instance="{target.instance}"}} / 1073741824'
            ),
            "root_disk_used_pct": (
                f'100 * (1 - (node_filesystem_avail_bytes{{mountpoint="/",'
                f'fstype!~"tmpfs|overlay|squashfs|nsfs",job="{target.job}",instance="{target.instance}"}} '
                f'/ node_filesystem_size_bytes{{mountpoint="/",fstype!~"tmpfs|overlay|squashfs|nsfs",'
                f'job="{target.job}",instance="{target.instance}"}}))'
            ),
            "load_or_queue": f'node_load1{{job="{target.job}",instance="{target.instance}"}}',
            "network_rx_bps": (
                f'sum(rate(node_network_receive_bytes_total{{device!~"{NETWORK_DEVICE_FILTER}",'
                f'job="{target.job}",instance="{target.instance}"}}[5m]))'
            ),
            "network_tx_bps": (
                f'sum(rate(node_network_transmit_bytes_total{{device!~"{NETWORK_DEVICE_FILTER}",'
                f'job="{target.job}",instance="{target.instance}"}}[5m]))'
            ),
        }

    return {
        "cpu_busy_pct": (
            f'100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{{mode="idle",'
            f'job="{target.job}",instance="{target.instance}"}}[5m])))'
        ),
        "memory_used_pct": (
            f'100 * ((node_memory_total_bytes{{job="{target.job}",instance="{target.instance}"}} '
            f'- node_memory_purgeable_bytes{{job="{target.job}",instance="{target.instance}"}} '
            f'- node_memory_inactive_bytes{{job="{target.job}",instance="{target.instance}"}} '
            f'- node_memory_free_bytes{{job="{target.job}",instance="{target.instance}"}}) '
            f'/ node_memory_total_bytes{{job="{target.job}",instance="{target.instance}"}})'
        ),
        "memory_used_gib": (
            f'(node_memory_total_bytes{{job="{target.job}",instance="{target.instance}"}} '
            f'- node_memory_purgeable_bytes{{job="{target.job}",instance="{target.instance}"}} '
            f'- node_memory_inactive_bytes{{job="{target.job}",instance="{target.instance}"}} '
            f'- node_memory_free_bytes{{job="{target.job}",instance="{target.instance}"}}) / 1073741824'
        ),
        "memory_total_gib": (
            f'node_memory_total_bytes{{job="{target.job}",instance="{target.instance}"}} / 1073741824'
        ),
        "root_disk_used_pct": (
            f'100 * (1 - (node_filesystem_avail_bytes{{mountpoint="/",'
            f'fstype!~"tmpfs|overlay|squashfs|nsfs",job="{target.job}",instance="{target.instance}"}} '
            f'/ node_filesystem_size_bytes{{mountpoint="/",fstype!~"tmpfs|overlay|squashfs|nsfs",'
            f'job="{target.job}",instance="{target.instance}"}}))'
        ),
        "load_or_queue": f'node_load1{{job="{target.job}",instance="{target.instance}"}}',
        "network_rx_bps": (
            f'sum(rate(node_network_receive_bytes_total{{device!~"{NETWORK_DEVICE_FILTER}",'
            f'job="{target.job}",instance="{target.instance}"}}[5m]))'
        ),
        "network_tx_bps": (
            f'sum(rate(node_network_transmit_bytes_total{{device!~"{NETWORK_DEVICE_FILTER}",'
            f'job="{target.job}",instance="{target.instance}"}}[5m]))'
        ),
    }


def windows_queries(target: Target) -> Dict[str, str]:
    selector = f'job="{target.job}",instance="{target.instance}",host="{target.host}"'
    utility = (
        f'sum by (instance) (clamp_max((rate(windows_cpu_processor_utility_total{{{selector}}}[5m]) '
        f'/ rate(windows_cpu_processor_rtc_total{{{selector}}}[5m])), 100)) '
        f'/ count by (instance) (windows_cpu_processor_utility_total{{{selector}}})'
    )
    return {
        "cpu_busy_pct": utility,
        "memory_used_pct": (
            f'100 * (1 - (windows_memory_available_bytes{{{selector}}} '
            f'/ windows_memory_physical_total_bytes{{{selector}}}))'
        ),
        "memory_used_gib": (
            f'(windows_memory_physical_total_bytes{{{selector}}} '
            f'- windows_memory_available_bytes{{{selector}}}) / 1073741824'
        ),
        "memory_total_gib": f'windows_memory_physical_total_bytes{{{selector}}} / 1073741824',
        "root_disk_used_pct": (
            f'100 * (1 - (windows_logical_disk_free_bytes{{{selector},volume="C:"}} '
            f'/ windows_logical_disk_size_bytes{{{selector},volume="C:"}}))'
        ),
        "load_or_queue": f'windows_system_processor_queue_length{{{selector}}}',
        "network_rx_bps": (
            f'sum(rate(windows_net_bytes_received_total{{{selector},nic!~"{WINDOWS_NIC_FILTER}"}}[5m]))'
        ),
        "network_tx_bps": (
            f'sum(rate(windows_net_bytes_sent_total{{{selector},nic!~"{WINDOWS_NIC_FILTER}"}}[5m]))'
        ),
    }


def collect_metrics(prometheus_url: str, target: Target) -> Dict[str, Optional[float]]:
    queries = windows_queries(target) if target.os_type == "windows" else linux_or_macos_queries(target)
    return {name: prom_query(prometheus_url, query) for name, query in queries.items()}


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS host_metrics (
            collected_at_utc TEXT NOT NULL,
            host TEXT NOT NULL,
            instance TEXT NOT NULL,
            job TEXT NOT NULL,
            os_type TEXT NOT NULL,
            health TEXT NOT NULL,
            last_error TEXT NOT NULL DEFAULT '',
            up INTEGER NOT NULL,
            cpu_busy_pct REAL,
            memory_used_pct REAL,
            memory_used_gib REAL,
            memory_total_gib REAL,
            root_disk_used_pct REAL,
            load_or_queue REAL,
            network_rx_bps REAL,
            network_tx_bps REAL,
            PRIMARY KEY (collected_at_utc, instance)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_host_metrics_host_time ON host_metrics(host, collected_at_utc)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_host_metrics_instance_time ON host_metrics(instance, collected_at_utc)"
    )


def insert_rows(conn: sqlite3.Connection, rows: Iterable[Dict]) -> None:
    conn.executemany(
        """
        INSERT OR REPLACE INTO host_metrics (
            collected_at_utc,
            host,
            instance,
            job,
            os_type,
            health,
            last_error,
            up,
            cpu_busy_pct,
            memory_used_pct,
            memory_used_gib,
            memory_total_gib,
            root_disk_used_pct,
            load_or_queue,
            network_rx_bps,
            network_tx_bps
        ) VALUES (
            :collected_at_utc,
            :host,
            :instance,
            :job,
            :os_type,
            :health,
            :last_error,
            :up,
            :cpu_busy_pct,
            :memory_used_pct,
            :memory_used_gib,
            :memory_total_gib,
            :root_disk_used_pct,
            :load_or_queue,
            :network_rx_bps,
            :network_tx_bps
        )
        """,
        list(rows),
    )


def main() -> int:
    args = parse_args()
    db_path = Path(args.db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    collected_at_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    targets = discover_targets(args.prometheus_url)
    rows = []

    for target in targets:
        metrics = collect_metrics(args.prometheus_url, target) if target.health == "up" else {}
        rows.append(
            {
                "collected_at_utc": collected_at_utc,
                "host": target.host,
                "instance": target.instance,
                "job": target.job,
                "os_type": target.os_type,
                "health": target.health,
                "last_error": target.last_error,
                "up": 1 if target.health == "up" else 0,
                "cpu_busy_pct": metrics.get("cpu_busy_pct"),
                "memory_used_pct": metrics.get("memory_used_pct"),
                "memory_used_gib": metrics.get("memory_used_gib"),
                "memory_total_gib": metrics.get("memory_total_gib"),
                "root_disk_used_pct": metrics.get("root_disk_used_pct"),
                "load_or_queue": metrics.get("load_or_queue"),
                "network_rx_bps": metrics.get("network_rx_bps"),
                "network_tx_bps": metrics.get("network_tx_bps"),
            }
        )

    conn = sqlite3.connect(db_path)
    try:
        ensure_schema(conn)
        insert_rows(conn, rows)
        conn.commit()
    finally:
        conn.close()

    summary = {
        "collected_at_utc": collected_at_utc,
        "db_path": str(db_path),
        "rows_written": len(rows),
        "hosts": [row["host"] for row in rows],
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
