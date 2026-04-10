import json
from pathlib import Path

import paramiko


LOCAL_DIR = Path(__file__).resolve().parent
SERVER_HOST = os.environ.get("METRICS_SERVER_HOST", "")
SERVER_USER = os.environ.get("METRICS_SERVER_USER", "")
SERVER_PASSWORD = os.environ.get("METRICS_SERVER_PASSWORD", "")
REMOTE_DIR = "/home/$USER/monitor-logger"


def run(client: paramiko.SSHClient, command: str, timeout: int = 120):
    stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
    out = stdout.read().decode(errors="ignore")
    err = stderr.read().decode(errors="ignore")
    code = stdout.channel.recv_exit_status()
    return code, out, err


def sudo(command: str, timeout: int = 120):
    escaped = command.replace("\\", "\\\\").replace('"', '\\"')
    wrapped = f"echo {SERVER_PASSWORD} | sudo -S -p '' bash -lc \"{escaped}\""
    return wrapped, timeout


def main():
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        SERVER_HOST,
        username=SERVER_USER,
        password=SERVER_PASSWORD,
        timeout=20,
        banner_timeout=20,
        auth_timeout=20,
    )

    try:
        code, out, err = run(client, f"mkdir -p {REMOTE_DIR}/data", timeout=30)
        if code != 0:
            raise RuntimeError(err or out)

        sftp = client.open_sftp()
        try:
            for name in ("collect_metrics.py", "README.md"):
                local_path = LOCAL_DIR / name
                remote_path = f"{REMOTE_DIR}/{name}"
                sftp.put(str(local_path), remote_path)
            for name in ("monitor-metrics-logger.service", "monitor-metrics-logger.timer"):
                local_path = LOCAL_DIR / name
                remote_path = f"/tmp/{name}"
                sftp.put(str(local_path), remote_path)
        finally:
            sftp.close()

        timer_status_command = sudo("systemctl status monitor-metrics-logger.timer --no-pager", 60)

        commands = [
            sudo(f"chmod 755 {REMOTE_DIR}/collect_metrics.py && chown -R $USER:$USER {REMOTE_DIR}", 60),
            sudo(
                "mv /tmp/monitor-metrics-logger.service /etc/systemd/system/monitor-metrics-logger.service && "
                "mv /tmp/monitor-metrics-logger.timer /etc/systemd/system/monitor-metrics-logger.timer && "
                "chmod 644 /etc/systemd/system/monitor-metrics-logger.service /etc/systemd/system/monitor-metrics-logger.timer && "
                "systemctl daemon-reload && systemctl enable --now monitor-metrics-logger.timer",
                120,
            ),
            sudo("systemctl start monitor-metrics-logger.service", 120),
            (
                f"python3 {REMOTE_DIR}/collect_metrics.py --prometheus-url http://127.0.0.1:9090 --db-path {REMOTE_DIR}/data/metrics.db",
                120,
            ),
            (
                "python3 - <<'PY'\n"
                "import sqlite3, json\n"
                f"conn = sqlite3.connect('{REMOTE_DIR}/data/metrics.db')\n"
                "rows = conn.execute(\n"
                "    'SELECT collected_at_utc, host, instance, up, cpu_busy_pct, memory_used_pct FROM host_metrics ORDER BY collected_at_utc DESC, host LIMIT 10'\n"
                ").fetchall()\n"
                "count = conn.execute('SELECT COUNT(*) FROM host_metrics').fetchone()[0]\n"
                "conn.close()\n"
                "print(json.dumps({'count': count, 'rows': rows}, ensure_ascii=False))\n"
                "PY",
                60,
            ),
            timer_status_command,
        ]

        results = []
        for command, timeout in commands:
            code, out, err = run(client, command, timeout=timeout)
            results.append({"command": command, "code": code, "stdout": out, "stderr": err})

        print(json.dumps(results, ensure_ascii=False, indent=2))
    finally:
        client.close()


if __name__ == "__main__":
    main()
