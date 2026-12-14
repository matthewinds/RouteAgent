"""Apply matching regional diffs in small, restartable native transactions.

The committed sequence only advances after update_from_dir succeeds. A crash
leaves the downloaded batch and its source state for safe replay on restart.
"""
from datetime import datetime
import json
from pathlib import Path
import subprocess
import time
import urllib.request

DB = Path('/db')
DIFFS = DB / 'runtime-diffs'
SERVER = 'https://download.openstreetmap.fr/replication/asia/singapore/minute/'


def parse_state(text, expected):
    values = dict(line.split('=', 1) for line in text.splitlines()
                  if '=' in line and not line.startswith('#'))
    if int(values['sequenceNumber']) != expected:
        raise ValueError('Replication sequence mismatch')
    stamp = values['timestamp'].replace('\\:', ':')
    when = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    if when.tzinfo is None:
        raise ValueError('Replication timestamp missing timezone')
    return stamp


def state_url(sequence):
    parts = f'{sequence:09d}'
    if len(parts) != 9 or sequence < 0:
        raise ValueError('Invalid replication sequence')
    return SERVER + '/'.join((parts[:3], parts[3:6], parts[6:])) + '.state.txt'


def atomic_write(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(value)
    temp.replace(path)


def step():
    DIFFS.mkdir(exist_ok=True)
    apply_dir = DIFFS / 'apply'
    apply_dir.mkdir(exist_ok=True)
    committed = DB / 'replicate_id'
    start = int(committed.read_text().strip())
    ready = DIFFS / 'batch.json'
    final = apply_dir / 'changes.osc'
    if ready.exists():
        batch = json.loads(ready.read_text())
        if batch['end'] == start:
            # A process may have stopped after committing the checkpoint and
            # before removing its already-applied batch.
            ready.unlink()
            final.unlink(missing_ok=True)
            return True
        if batch['start'] != start or not final.is_file():
            raise ValueError('Pending replication batch/checkpoint mismatch')
    else:
        # A detached/uncommitted download never advances the real checkpoint.
        partial = DIFFS / 'changes.download'
        partial.unlink(missing_ok=True)
        next_id = DIFFS / 'next-id'
        next_id.write_text(str(start) + '\n')
        result = subprocess.run([
            '/app/venv/bin/pyosmium-get-changes', '--server', SERVER,
            '--socket-timeout', '20', '-s', '1', '--end-id', str(start + 30),
            '-f', str(next_id), '-o', str(partial), '--format', 'osc',
        ], timeout=180)
        if result.returncode not in (0, 3):
            raise RuntimeError('Regional diff download failed')
        end = int(next_id.read_text().strip())
        if end == start:
            return False
        if not start < end <= start + 30:
            raise ValueError('Unexpected replication interval')
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request = urllib.request.Request(state_url(end), headers={'User-Agent': 'FYP-RouteAgent/0.2'})
        with opener.open(request, timeout=20) as response:
            text = response.read(65536).decode()
        stamp = parse_state(text, end)
        batch = {'start': start, 'end': end, 'timestamp': stamp, 'server': SERVER}
        partial.replace(final)
        atomic_write(ready, json.dumps(batch))
    subprocess.run(['/app/bin/update_from_dir', '--osc-dir=' + str(apply_dir),
                    '--version=' + batch['timestamp'], '--flush-size=16'], check=True, timeout=180)
    # Version now means the actual source replication checkpoint that was
    # applied, including a legitimate empty regional batch.
    atomic_write(committed, str(batch['end']) + '\n')
    with (DB / 'runtime-updates.jsonl').open('a') as log:
        log.write(json.dumps(batch) + '\n')
    ready.unlink()
    final.unlink()
    print('Regional update committed: ' + json.dumps(batch), flush=True)
    return True


def main():
    while True:
        try:
            progressed = step()
        except Exception as error:
            print('Update paused; query database preserved: ' + type(error).__name__, flush=True)
            progressed = False
        if not progressed:
            time.sleep(300)


if __name__ == '__main__':
    main()
