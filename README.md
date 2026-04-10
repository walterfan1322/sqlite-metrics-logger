# SQLite Metrics Logger

Prometheus metrics collector that stores host metrics in SQLite, with automated remote deployment via SSH. Designed to run on a metrics server as a systemd service collecting snapshots every minute.

## Features

- **Remote Deployment**: Automated SSH+SFTP setup with Paramiko
- **systemd Integration**: Timer-based collection (every minute)
- **Multi-OS Support**: Adapts queries for Linux/macOS and Windows targets
- **Automatic Discovery**: Discovers monitored hosts from Prometheus configuration
- **Post-Deploy Validation**: Health checks and sample data display after setup

## Metrics Collected

- CPU utilization %
- Memory usage %
- Disk usage %
- Network I/O (bytes sent/received)
- Load average (Linux/macOS)
- Host health status (up/down)

## Quick Start

### Remote Deployment

```bash
export METRICS_SERVER_HOST="your_server_ip"
export METRICS_SERVER_USER="your_username"
python3 deploy_logger.py
```

The deployment script:
1. Uploads `collect_metrics.py` via SFTP
2. Creates systemd service and timer
3. Enables and starts the timer
4. Runs validation checks

### Manual Collection

```bash
python3 collect_metrics.py \
  --prometheus-url http://127.0.0.1:9090 \
  --db-path /home/$USER/monitor-logger/data/metrics.db
```

## Requirements

- Python 3 (standard library only for collector)
- Python 3 + Paramiko (for remote deployment)
- Access to a running Prometheus instance
- Linux with systemd (for automated scheduling)

## Database

Main table: `host_metrics`

Primary key: `(collected_at_utc, instance)`

Default path: `/home/$USER/monitor-logger/data/metrics.db`
