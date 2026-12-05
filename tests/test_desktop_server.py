import json
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import httpx


def test_engine_handshake_auth_and_parent_shutdown(tmp_path):
    token = '0123456789abcdef' * 4
    root = Path(__file__).resolve().parents[1]
    process = subprocess.Popen([sys.executable, '-m', 'src.desktop_server'], cwd=root,
                               env={**os.environ, 'FLUXSORT_TOKEN': token,
                                    'FLUXSORT_CONFIG_DIR': str(tmp_path)},
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            handshake = pool.submit(process.stdout.readline).result(timeout=15)
        endpoint = json.loads(handshake)
        assert endpoint['version'] == '3.0.0'
        assert token not in handshake
        base = f"http://127.0.0.1:{endpoint['port']}/api/desktop"
        with httpx.Client(trust_env=False, timeout=5) as client:
            assert client.get(base + '/health').status_code == 401
            response = client.get(base + '/health', headers={'Authorization': f'Bearer {token}'})
            assert response.json()['status'] == 'ok'
        process.stdin.close()
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        process.stdout.close()
        process.stderr.close()


def test_engine_requires_strong_token(tmp_path):
    result = subprocess.run([sys.executable, '-m', 'src.desktop_server'],
                            env={**os.environ, 'FLUXSORT_TOKEN': 'short', 'FLUXSORT_CONFIG_DIR': str(tmp_path)},
                            input='', text=True, capture_output=True, timeout=15)
    assert result.returncode != 0
    assert not result.stdout
