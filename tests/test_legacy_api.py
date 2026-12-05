import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routes import history, scan, sort


def test_legacy_scan_preview_execute_history_undo(tmp_path):
    source = tmp_path / 'notes.txt'
    source.write_text('legacy API remains local and safe')
    app = FastAPI()
    for router in [scan.router, sort.router, history.router]:
        app.include_router(router, prefix='/api')
    with TestClient(app) as client:
        response = client.post('/api/scan', json={'directory': str(tmp_path)})
        assert response.status_code == 200, response.text
        scan_id = response.json()['scan_id']
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            response = client.get('/api/scan/' + scan_id)
            if response.status_code != 202:
                break
            time.sleep(0.01)
        assert response.status_code == 200, response.text
        preview = client.get('/api/sort/preview/' + scan_id).json()
        moves = [move for group in preview['moves_by_category'].values() for move in group]
        response = client.post('/api/sort/execute', json={'scan_id': scan_id, 'moves': moves})
        assert response.status_code == 200, response.text
        assert response.json()['successful_moves'] == 1
        operation_id = response.json()['operation_id']
        records = client.get('/api/history', params={'directory': str(tmp_path)}).json()
        assert len(records['operations']) == 1
        response = client.post('/api/history/undo/' + operation_id, params={'directory': str(tmp_path)})
        assert response.status_code == 200, response.text
        assert response.json()['successful_undos'] == 1
        assert source.exists()


def test_legacy_execute_rejects_source_outside_scan(tmp_path):
    root = tmp_path / 'root'
    root.mkdir()
    outside = tmp_path / 'secret.txt'
    outside.write_text('keep')
    app = FastAPI()
    app.include_router(sort.router, prefix='/api')
    scan._scan_results['fixture'] = scan.FileScanner().scan_directory(root, max_depth=0)
    scan._scan_status['fixture'] = 'completed'
    try:
        with TestClient(app) as client:
            response = client.post('/api/sort/execute', json={'scan_id': 'fixture', 'moves': [
                {'source': str(outside), 'destination': str(root / 'Documents' / outside.name), 'category': 'Documents'}]})
            assert response.status_code == 409
            assert outside.read_text() == 'keep'
    finally:
        scan._scan_results.pop('fixture', None)
        scan._scan_status.pop('fixture', None)
