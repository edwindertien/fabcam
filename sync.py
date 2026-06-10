#!/usr/bin/env python3
"""
FabLab Camera — photo sync module.
Supports two backends configured in settings.json:

  rsync:  { "sync": { "method": "rsync", "host": "pi@192.168.1.x",
                      "remote_path": "/home/pi/photos" } }
  HTTP:   { "sync": { "method": "http",  "url": "http://192.168.1.x:5000/upload" } }

sync_photo()        — sync a single photo (non-blocking, background thread)
sync_all_pending()  — sync all unsynced photos on boot (max 3 concurrent)
"""

import subprocess
import threading
import os
import json

SETTINGS   = '/home/pi/settings.json'
PHOTO_DIR  = '/home/pi/photos'
SYNCED_LOG = '/home/pi/.synced_photos'

def load_settings():
    if os.path.exists(SETTINGS):
        with open(SETTINGS) as f:
            return json.load(f)
    return {}

# ── Single photo sync ────────────────────────────────────
def sync_photo(photo_path, on_success=None, on_error=None):
    """
    Sync one photo to the server. Non-blocking — runs in background thread.
    on_success(path) and on_error(path, reason) are optional callbacks.
    """
    def _run():
        settings = load_settings()
        cfg      = settings.get('sync', {})
        method   = cfg.get('method', 'rsync')

        if method == 'rsync':
            _sync_rsync(photo_path, cfg, on_success, on_error)
        elif method == 'http':
            _sync_http(photo_path, cfg, on_success, on_error)
        else:
            msg = f'Unknown sync method: {method}'
            print(f'[sync] {msg}')
            if on_error: on_error(photo_path, msg)

    threading.Thread(target=_run, daemon=True).start()


def _sync_rsync(path, cfg, on_success, on_error):
    host        = cfg.get('host', '').strip()
    remote_path = cfg.get('remote_path', '/home/pi/photos')

    if not host:
        msg = 'rsync host not set in settings.json'
        print(f'[sync] {msg}')
        if on_error: on_error(path, msg)
        return

    cmd = ['rsync', '-avz', '--timeout=10',
           path, f'{host}:{remote_path}/']
    print(f'[sync] rsync → {host}:{remote_path}/')

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            print(f'[sync] OK: {os.path.basename(path)}')
            if on_success: on_success(path)
        else:
            msg = (result.stderr.strip() or 'rsync failed')[:80]
            print(f'[sync] rsync error: {msg}')
            if on_error: on_error(path, msg)
    except subprocess.TimeoutExpired:
        msg = 'rsync timed out'
        print(f'[sync] {msg}')
        if on_error: on_error(path, msg)
    except Exception as e:
        msg = str(e)[:80]
        print(f'[sync] rsync exception: {msg}')
        if on_error: on_error(path, msg)


def _sync_http(path, cfg, on_success, on_error):
    url = cfg.get('url', '').strip()

    if not url:
        msg = 'HTTP url not set in settings.json'
        print(f'[sync] {msg}')
        if on_error: on_error(path, msg)
        return

    print(f'[sync] HTTP POST → {url}')
    try:
        import requests
        with open(path, 'rb') as f:
            filename = os.path.basename(path)
            response = requests.post(
                url,
                files={'photo': (filename, f, 'image/jpeg')},
                timeout=15)
        if response.status_code == 200:
            print(f'[sync] HTTP OK: {os.path.basename(path)}')
            if on_success: on_success(path)
        else:
            msg = f'HTTP {response.status_code}'
            print(f'[sync] {msg}')
            if on_error: on_error(path, msg)
    except Exception as e:
        msg = str(e)[:80]
        print(f'[sync] HTTP error: {msg}')
        if on_error: on_error(path, msg)

# ── Boot sync ────────────────────────────────────────────
def sync_all_pending(on_done=None):
    """
    Sync all photos not yet uploaded. Max 3 concurrent.
    Skips silently if no sync target is configured.
    Runs entirely in background — never blocks the caller.
    """
    def _run():
        settings = load_settings()
        cfg      = settings.get('sync', {})

        # Skip if no target configured
        if not cfg.get('host', '').strip() and \
           not cfg.get('url', '').strip():
            print('[sync] No target configured, skipping boot sync')
            if on_done: on_done(0)
            return

        # Build pending list
        synced = set()
        if os.path.exists(SYNCED_LOG):
            with open(SYNCED_LOG) as f:
                synced = set(f.read().splitlines())

        if not os.path.exists(PHOTO_DIR):
            if on_done: on_done(0)
            return

        pending = [
            os.path.join(PHOTO_DIR, fname)
            for fname in sorted(os.listdir(PHOTO_DIR))
            if fname.endswith('.jpg')
            and fname not in synced
        ]

        if not pending:
            print('[sync] No pending photos')
            if on_done: on_done(0)
            return

        print(f'[sync] {len(pending)} pending photo(s) to sync')

        semaphore = threading.Semaphore(3)
        results   = {'ok': 0, 'fail': 0, 'total': len(pending)}
        lock      = threading.Lock()

        def _done_check():
            with lock:
                total_done = results['ok'] + results['fail']
            if total_done == results['total']:
                print(f"[sync] Boot sync complete: "
                      f"{results['ok']} ok, {results['fail']} failed")
                if on_done: on_done(results['ok'])

        def _mark_ok(path):
            with open(SYNCED_LOG, 'a') as f:
                f.write(os.path.basename(path) + '\n')
            with lock:
                results['ok'] += 1
            semaphore.release()
            _done_check()

        def _mark_fail(path, reason):
            with lock:
                results['fail'] += 1
            semaphore.release()
            _done_check()

        for photo in pending:
            semaphore.acquire()
            sync_photo(photo, on_success=_mark_ok, on_error=_mark_fail)

    threading.Thread(target=_run, daemon=True).start()


# ── Standalone test ──────────────────────────────────────
if __name__ == '__main__':
    import sys, time
    if len(sys.argv) < 2:
        print('Usage: python3 sync.py <photo.jpg>')
        print('       python3 sync.py --all')
        sys.exit(1)

    if sys.argv[1] == '--all':
        sync_all_pending(on_done=lambda n: print(f'Done: {n} synced'))
    else:
        sync_photo(
            sys.argv[1],
            on_success=lambda p: print(f'OK: {p}'),
            on_error=lambda p, r: print(f'FAIL: {r}'))

    time.sleep(10)
