"""在唯一 Compose 项目中演练 PostgreSQL 备份/恢复；应用及健康接口为替身。"""
import argparse
from datetime import datetime, timezone
import gzip
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]


def run(cmd, cwd, env, *, check=True, timeout=120):
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, encoding='utf-8', errors='replace', capture_output=True, check=check, timeout=timeout)


class Health(BaseHTTPRequestHandler):
    healthy = True
    def do_GET(self):
        self.send_response(200 if self.healthy else 503)
        self.end_headers()
    def log_message(self, *_args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--execute', action='store_true', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    mem = int(run(['docker', 'exec', 'askdata-local-pg-1', 'awk', '/MemAvailable/ {print $2}', '/proc/meminfo'], ROOT, os.environ).stdout.strip()) // 1024
    if mem < 1536:
        raise SystemExit(f'Docker 可用内存不足: {mem} MiB')
    server = HTTPServer(('127.0.0.1', 0), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = 'askdata-restore-test-' + uuid.uuid4().hex[:10]
    env = dict(os.environ, COMPOSE_PROJECT_NAME=project)
    out = {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'scope': '本机临时 Docker Compose；真实 PostgreSQL 16，应用容器与健康接口为替身；不代表现场部署', 'docker_available_before_mib': mem, 'checks': {}}
    try:
        with tempfile.TemporaryDirectory(prefix='askdata-restore-') as tmp:
            path = Path(tmp)
            (path / 'bin').mkdir()
            shutil.copy2(ROOT / 'tools/deploy/server/bin/smartdata.sh', path / 'bin/smartdata.sh')
            (path / '.env').write_text(f'WEB_PORT={server.server_port}\n')
            (path / 'docker-compose.yml').write_text('''services:
  pg:
    image: pgvector/pgvector:pg16
    mem_limit: 512m
    cpus: 1
    environment:
      POSTGRES_PASSWORD: disposable_test_password
  core:
    image: alpine:latest
    mem_limit: 32m
    command: ["sh", "-c", "sleep 3600"]
  ai:
    image: alpine:latest
    mem_limit: 32m
    command: ["sh", "-c", "sleep 3600"]
''')
            dc = ['docker-compose']
            script = [str(path / 'bin/smartdata.sh')]
            def psql(sql, database='postgres'):
                return run(dc + ['exec', '-T', 'pg', 'psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'postgres', '-d', database, '-Atqc', sql], path, env).stdout.strip()
            try:
                run(dc + ['up', '-d', '--pull', 'never'], path, env)
                deadline = time.monotonic() + 90
                while True:
                    probe = run(dc + ['exec', '-T', 'pg', 'pg_isready', '-U', 'postgres'], path, env, check=False)
                    if probe.returncode == 0:
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError('PostgreSQL 未就绪')
                    time.sleep(1)
                psql('CREATE ROLE askdata LOGIN')
                psql('CREATE DATABASE askdata OWNER askdata')
                psql('CREATE SCHEMA askdata; CREATE TABLE askdata.tenant(id int); CREATE TABLE askdata.datasource(id int); CREATE TABLE askdata.model_release(id int); INSERT INTO askdata.tenant VALUES (1)', 'askdata')
                run(script + ['backup'], path, env)
                backup = next((path / 'backups').glob('askdata-*.sql.gz'))
                psql('UPDATE askdata.tenant SET id=2', 'askdata')
                bad = path / 'bad.sql.gz'; bad.write_bytes(b'not gzip')
                incomplete = path / 'incomplete.sql.gz'
                with gzip.open(incomplete, 'wt') as f: f.write('SELECT 1;\n')
                invalid = path / 'invalid.sql.gz'
                with gzip.open(invalid, 'wt') as f: f.write('THIS IS NOT SQL;\n')
                forced = dict(env, FORCE='1', SMARTDATA_HEALTH_ATTEMPTS='1')
                for key, source in [('invalid_gzip_preserves_original', bad), ('invalid_sql_preserves_original', invalid), ('missing_schema_preserves_original', incomplete)]:
                    attempt = run(script + ['restore', str(source)], path, forced, check=False)
                    out['checks'][key] = attempt.returncode != 0 and psql('SELECT id FROM askdata.tenant', 'askdata') == '2'
                restored = run(script + ['restore', str(backup)], path, forced, check=False)
                previous = psql("SELECT datname FROM pg_database WHERE datname LIKE 'askdata_previous_%' ORDER BY datname") .splitlines()
                out['checks']['valid_restore_and_health'] = restored.returncode == 0 and psql('SELECT id FROM askdata.tenant', 'askdata') == '1'
                out['checks']['pre_restore_database_retained'] = len(previous) == 1 and psql("SELECT datallowconn FROM pg_database WHERE datname='" + previous[0] + "'") == 'f'
                psql('UPDATE askdata.tenant SET id=3', 'askdata')
                Health.healthy = False
                unhealthy = run(script + ['restore', str(backup)], path, forced, check=False)
                previous = psql("SELECT datname FROM pg_database WHERE datname LIKE 'askdata_previous_%'").splitlines()
                out['checks']['health_failure_is_failure_and_keeps_previous'] = unhealthy.returncode != 0 and '健康检查失败' in unhealthy.stderr and len(previous) == 2
                out['checks']['separate_backups_created'] = len(list((path / 'backups').glob('askdata-*.sql.gz'))) >= 3
                out['ok'] = all(out['checks'].values())
                if not out['ok']:
                    out['restore_exit_code'] = restored.returncode
                    out['restore_error'] = restored.stderr[-1000:]
                    out['unhealthy_exit_code'] = unhealthy.returncode
            finally:
                # Only our random project, containing no persistent user volumes.
                run(dc + ['down', '--volumes', '--remove-orphans'], path, env, check=False)
    except Exception as exc:
        out.update(ok=False, error_type=type(exc).__name__, error=str(exc)[:400])
        if isinstance(exc, subprocess.CalledProcessError):
            out['stderr'] = (exc.stderr or '')[-1200:]
    finally:
        server.shutdown(); server.server_close()
        dest = Path(args.out); dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get('ok') else 1


if __name__ == '__main__':
    raise SystemExit(main())
