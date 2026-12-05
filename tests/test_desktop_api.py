import time
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.desktop_api import create_app

TOKEN = 'test-token-that-is-long-enough-for-local-tests'
BASE = '/api/desktop'


@pytest.fixture
def client(tmp_path):
    app = create_app(TOKEN, tmp_path / 'config')
    with TestClient(app, headers={'Authorization': f'Bearer {TOKEN}'}) as client:
        yield client


def completed(client, response):
    assert response.status_code == 200, response.text
    job = response.json()
    deadline = time.monotonic() + 10
    while job['status'] == 'running' and time.monotonic() < deadline:
        time.sleep(0.01)
        job = client.get(f"{BASE}/jobs/{job['id']}").json()
    assert job['status'] == 'completed', job
    return job['result']


def scan(client, root):
    return completed(client, client.post(BASE + '/scans', json={'directory': str(root)}))


def test_auth_required_even_health(tmp_path):
    with TestClient(create_app(TOKEN, tmp_path / 'config')) as client:
        assert client.get(BASE + '/health').status_code == 401
        assert client.get(BASE + '/settings').status_code == 401


def test_full_local_flow(client, tmp_path):
    root = tmp_path / 'files'
    root.mkdir()
    (root / 'hello.txt').write_text('hello')
    (root / 'mystery.weird').write_text('unknown')
    plan = scan(client, root)
    assert plan['summary']['review'] == 1
    assert not (root / 'Documents').exists()
    body = {'revision': plan['revision'], 'idempotency_key': 'approved-test'}
    endpoint = BASE + f"/plans/{plan['id']}/execute"
    batch = completed(client, client.post(endpoint, json=body))
    assert batch['successful_moves'] == 1
    assert (root / 'Documents' / 'hello.txt').read_text() == 'hello'
    assert (root / 'mystery.weird').exists()
    repeated = completed(client, client.post(endpoint, json=body))
    assert repeated['id'] == batch['id']
    assert client.post(endpoint, json={**body, 'idempotency_key': 'second'}).status_code == 409
    history = client.get(BASE + '/history', params={'directory': str(root)}).json()
    assert len(history['batches']) == 1
    undo_url = BASE + f"/history/{batch['id']}"
    preview = client.post(undo_url + '/preview-undo', json={'directory': str(root)}).json()
    assert len(preview['ready']) == 1
    completed(client, client.post(undo_url + '/undo', json={
        'directory': str(root), 'idempotency_key': 'undo-test'}))
    assert (root / 'hello.txt').read_text() == 'hello'
    assert not (root / 'Documents' / 'hello.txt').exists()


def test_review_override_and_stale_revision(client, tmp_path):
    (tmp_path / 'mystery.blob').write_text('unknown')
    plan = scan(client, tmp_path)
    endpoint = BASE + f"/plans/{plan['id']}"
    patch = dict(revision=1, changes=[{'id': plan['moves'][0]['id'], 'category': 'Projects', 'action': 'move'}])
    response = client.patch(endpoint, json=patch)
    assert response.status_code == 200
    assert response.json()['moves'][0]['category'] == 'Projects'
    assert client.patch(endpoint, json=patch).status_code == 409
    assert client.post(endpoint + '/execute', json=dict(revision=1, idempotency_key='old')).status_code == 409


def test_external_paths_and_malicious_rules_rejected(client, tmp_path):
    (tmp_path / 'a.txt').touch()
    plan = scan(client, tmp_path)
    response = client.patch(BASE + f"/plans/{plan['id']}", json={
        'revision': 1, 'changes': [{'id': plan['moves'][0]['id'], 'action': 'move', 'category': '../escape'}]})
    assert response.status_code == 422
    response = client.put(BASE + '/settings', json={'rules': [dict(id='1', name='Unsafe', kind='extension',
                                                                 pattern='txt', category='/tmp')]})
    assert response.status_code == 422
    assert client.post(BASE + '/scans', json={'directory': 'relative'}).status_code == 409
    assert client.post(BASE + '/scans', json={'directory': str(tmp_path), 'command': 'execute'}).status_code == 422


def test_settings_persistence(client):
    body = dict(preset='detailed', include_hidden=True, conflicts='skip', theme='dark', recursive=False,
                rules=[dict(id='1', name='Invoices', enabled=True, kind='filename', pattern='invoice*', category='Finance')])
    assert client.put(BASE + '/settings', json=body).status_code == 200
    saved = client.get(BASE + '/settings').json()
    assert saved['rules'] == body['rules']
    assert saved['theme'] == 'dark'
    assert 'Finance' in saved['categories']


def test_changed_source_never_moved(client, tmp_path):
    file = tmp_path / 'a.txt'
    file.write_text('initial')
    plan = scan(client, tmp_path)
    file.write_text('changed after preview')
    batch = completed(client, client.post(BASE + f"/plans/{plan['id']}/execute", json={
        'revision': 1, 'idempotency_key': 'changed'}))
    assert batch['successful_moves'] == 0
    assert file.read_text() == 'changed after preview'


def test_restored_mtime_cannot_hide_changed_evidence(client, tmp_path):
    file = tmp_path / 'notes.txt'
    file.write_text('original')
    plan = scan(client, tmp_path)
    original = file.stat()
    file.write_text('replaced')
    os.utime(file, ns=(original.st_atime_ns, original.st_mtime_ns))
    response = client.post(BASE + f"/plans/{plan['id']}/execute", json={
        'revision': 1, 'idempotency_key': 'restored-time'})
    job = response.json()
    deadline = time.monotonic() + 5
    while job['status'] == 'running' and time.monotonic() < deadline:
        time.sleep(0.01)
        job = client.get(BASE + f"/jobs/{job['id']}").json()
    assert job['status'] == 'failed'
    assert 'changed since the preview' in job['error']
    assert file.read_text() == 'replaced'


def test_plan_limit_does_not_block_apply_or_undo(client, tmp_path):
    (tmp_path / 'a.txt').touch()
    plan = scan(client, tmp_path)
    service = client.app.state.service
    service.plans.update({f'old-{i}': {} for i in range(49)})
    assert client.post(BASE + '/scans', json={'directory': str(tmp_path)}).status_code == 409
    batch = completed(client, client.post(BASE + f"/plans/{plan['id']}/execute", json={
        'revision': 1, 'idempotency_key': 'at-limit'}))
    completed(client, client.post(BASE + f"/history/{batch['id']}/undo", json={
        'directory': str(tmp_path), 'idempotency_key': 'undo-at-limit'}))
    assert (tmp_path / 'a.txt').exists()


def test_apply_replay_survives_job_cleanup(client, tmp_path):
    (tmp_path / 'a.txt').touch()
    plan = scan(client, tmp_path)
    endpoint = BASE + f"/plans/{plan['id']}/execute"
    request = dict(revision=1, idempotency_key='retained')
    result = completed(client, client.post(endpoint, json=request))
    service = client.app.state.service
    for job in service.jobs.values():
        job['_created'] -= 7200
    scan(client, tmp_path)
    assert completed(client, client.post(endpoint, json=request))['id'] == result['id']


def test_no_network_feature_registered(client):
    assert client.post('/api/classify', json={}).status_code == 404
    assert client.get('/docs').status_code == 404


def test_preview_origin_requires_explicit_loopback(tmp_path):
    with pytest.raises(ValueError):
        create_app(TOKEN, tmp_path / 'config', preview_origin='https://example.org')


def test_corrupt_history_returns_actionable_error(client, tmp_path):
    (tmp_path / '.fluxsort_operations.json').write_text('{broken')
    response = client.get(BASE + '/history', params={'directory': str(tmp_path)})
    assert response.status_code == 409
    assert 'History needs attention' in response.json()['detail']


def test_scan_cancel_has_no_mutations(client, tmp_path, monkeypatch):
    from src.file_scanner import FileScanner, ScanCancelled

    def wait_for_cancel(self, directory, **kwargs):
        kwargs['cancel_event'].wait(3)
        raise ScanCancelled('Cancelled without changes')

    monkeypatch.setattr(FileScanner, 'scan_directory', wait_for_cancel)
    started = client.post(BASE + '/scans', json={'directory': str(tmp_path)}).json()
    client.post(BASE + f"/jobs/{started['id']}/cancel")
    deadline = time.monotonic() + 5
    job = started
    while job['status'] == 'running' and time.monotonic() < deadline:
        time.sleep(0.01)
        job = client.get(BASE + f"/jobs/{started['id']}").json()
    assert job['status'] == 'cancelled'
    assert not (tmp_path / '.fluxsort_operations.json').exists()


def test_empty_folder_plan(client, tmp_path):
    root = tmp_path / 'empty'
    root.mkdir()
    plan = scan(client, root)
    assert plan['summary']['total'] == 0
    assert client.post(BASE + f"/plans/{plan['id']}/execute", json={
        'revision': 1, 'idempotency_key': 'empty'}).status_code == 409
