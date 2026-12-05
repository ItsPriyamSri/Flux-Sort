import copy
import hmac
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .classification import CATEGORIES, classify_file
from .config import ConfigManager
from .file_scanner import FileScanner, ScanCancelled
from .file_sorter import FileSorter
from .planner import SIMPLE_CATEGORIES, build_plan, canonical_root, revise_plan, snapshot, validate_folder
from .operation_store import JournalError


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Rule(Input):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    kind: Literal['extension', 'filename', 'signature']
    pattern: str = Field(min_length=1, max_length=128)
    category: str

    _folder = field_validator('category')(validate_folder)


class Settings(Input):
    preset: Literal['simple', 'detailed'] = 'simple'
    include_hidden: bool = False
    recursive: bool = False
    conflicts: Literal['rename', 'skip'] = 'rename'
    rules: list[Rule] = Field(default_factory=list, max_length=200)
    theme: Literal['system', 'light', 'dark'] = 'system'


class ScanInput(Input):
    directory: str = Field(min_length=1, max_length=32768)
    preset: Literal['simple', 'detailed'] = 'simple'
    include_hidden: bool = False
    recursive: bool = False
    conflicts: Literal['rename', 'skip'] = 'rename'


class Change(Input):
    id: str
    action: Literal['move', 'skip']
    category: str | None = None

    @field_validator('category')
    @classmethod
    def safe_category(cls, value):
        return validate_folder(value) if value is not None else None


class Revision(Input):
    revision: int = Field(ge=1)
    changes: list[Change] = Field(max_length=1000)


class Execute(Input):
    revision: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=100)


class HistoryInput(Input):
    directory: str = Field(min_length=1, max_length=32768)


class UndoInput(HistoryInput):
    idempotency_key: str = Field(min_length=1, max_length=100)


class DesktopService:
    def __init__(self, config_dir=None):
        self.config = ConfigManager(config_dir)
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='fluxsort')
        self.jobs = {}
        self.plans = {}
        self.executions = {}

    def close(self):
        for job in self.jobs.values():
            job['_cancel'].set()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def settings(self):
        with self.lock:
            self.config._config = None
            saved = Settings.model_validate(self.config.get_config().desktop).model_dump()
        saved['categories'] = list(dict.fromkeys(SIMPLE_CATEGORIES + CATEGORIES +
                                                 [r['category'] for r in saved['rules']]))
        return saved

    def save_settings(self, settings):
        if len({r.id for r in settings.rules}) != len(settings.rules):
            raise ValueError('Rule IDs must be unique.')
        with self.lock:
            self.config._config = None
            config = self.config.get_config()
            config.desktop = settings.model_dump()
            if not self.config.save_config(config):
                raise OSError('Could not save preferences; check permissions.')
        return self.settings()

    def public_job(self, job):
        return copy.deepcopy({key: value for key, value in job.items() if not key.startswith('_')})

    def job(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError('Job not found. Scan again after restarting the app.')
            return self.public_job(self.jobs[job_id])

    def start_job(self, kind, work):
        with self.lock:
            now = time.monotonic()
            retained = {job_id for _, job_id in self.executions.values()}
            removable = sorted((key for key, job in self.jobs.items()
                                if job['status'] != 'running' and key not in retained),
                               key=lambda key: self.jobs[key]['_created'])
            for key in removable:
                if now - self.jobs[key]['_created'] > 3600 or len(self.jobs) >= 100:
                    del self.jobs[key]
            if sum(j['status'] == 'running' for j in self.jobs.values()) >= 2:
                raise ValueError('Another operation is running. Wait for it to finish.')
            if kind == 'scan' and len(self.plans) >= 50:
                raise ValueError('Preview limit reached. Restart to scan again; apply and undo remain available.')
            job = dict(id=str(uuid.uuid4()), kind=kind, status='running', current=0, total=0,
                       message='Starting…', result=None, error=None,
                       _cancel=threading.Event(), _created=now)
            self.jobs[job['id']] = job

        def progress(current, total, message=None):
            with self.lock:
                job.update(current=current, total=total)
                if message:
                    job['message'] = message

        def run():
            try:
                result = work(job['_cancel'], progress)
                with self.lock:
                    job.update(result=result, status='completed', message='Finished')
            except ScanCancelled as exc:
                with self.lock:
                    job.update(status='cancelled', message=str(exc))
            except Exception as exc:
                with self.lock:
                    job.update(status='failed', error=str(exc), message='Operation stopped safely')

        self.pool.submit(run)
        return self.job(job['id'])

    def scan(self, request):
        root = canonical_root(request.directory)
        rules = self.settings()['rules']

        def work(cancel, progress):
            scanner = FileScanner()
            scanner.set_progress_callback(lambda c, t: progress(c, t, 'Reading folder contents'))
            result = scanner.scan_directory(root, include_hidden=request.include_hidden,
                                            max_depth=None if request.recursive else 0,
                                            cancel_event=cancel)
            plan = build_plan(result, request.preset, rules, request.conflicts,
                              lambda c, t: progress(c, t, 'Analyzing local file evidence'), cancel)
            with self.lock:
                self.plans[plan['id']] = plan
            return plan

        return self.start_job('scan', work)

    def get_plan(self, plan_id):
        with self.lock:
            if plan_id not in self.plans:
                raise KeyError('Preview not found. Scan this folder again.')
            return copy.deepcopy(self.plans[plan_id])

    def revise(self, plan_id, request):
        with self.lock:
            plan = self.get_plan(plan_id)
            if plan_id in self.executions:
                raise ValueError('This preview was already submitted. Scan again for a new preview.')
            updated = revise_plan(plan, request.revision,
                                  [c.model_dump(exclude_none=True) for c in request.changes])
            self.plans[plan_id] = updated
            return copy.deepcopy(updated)

    def execute(self, plan_id, request):
        with self.lock:
            if plan_id in self.executions:
                key, job_id = self.executions[plan_id]
                if key != request.idempotency_key:
                    raise ValueError('This preview was already submitted. Open History or scan again.')
                return self.job(job_id)
            plan = self.get_plan(plan_id)
            if plan['revision'] != request.revision:
                raise ValueError('Preview is out of date. Reload it before approving.')
            moves = [m for m in plan['moves'] if m['action'] == 'move']
            if not moves:
                raise ValueError('No files are ready to move. Resolve review items first.')

            def work(cancel, progress):
                for move in moves:
                    if cancel.is_set():
                        raise ScanCancelled('Apply cancelled before any moves.')
                    path = Path(move['source'])
                    try:
                        current = snapshot(path)
                    except (OSError, ValueError):
                        continue
                    if current == move['snapshot']:
                        evidence = classify_file(path)['evidence']
                        if (path.stat().st_ctime_ns != move['change_ns'] or
                                evidence.get('header_sha256') != move['evidence'].get('header_sha256')):
                            raise ValueError(f'{path.name} changed since the preview. Scan again before applying.')
                return FileSorter(Path(plan['root'])).execute_moves(
                    moves, operation_id=plan_id, idempotency_key=request.idempotency_key,
                    progress_callback=progress, cancel_event=cancel)

            job = self.start_job('apply', work)
            self.executions[plan_id] = (request.idempotency_key, job['id'])
            return job


def create_app(token: str, config_dir=None, preview_origin: str | None = None):
    if len(token) < 32:
        raise ValueError('Desktop authorization token must contain at least 32 characters.')
    service = DesktopService(config_dir)

    @asynccontextmanager
    async def lifespan(app):
        yield
        service.close()

    app = FastAPI(title='FluxSort local engine', version='3.0.0', lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.service = service

    @app.middleware('http')
    async def authenticate(request, call_next):
        expected = f'Bearer {token}'
        supplied = request.headers.get('authorization', '')
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            return JSONResponse({'detail': 'Unauthorized local engine request.'}, status_code=401)
        try:
            length = int(request.headers.get('content-length', '0'))
        except ValueError:
            return JSONResponse({'detail': 'Invalid request length.'}, status_code=400)
        if length < 0 or length > 2_000_000:
            return JSONResponse({'detail': 'Request is too large.'}, status_code=413)
        return await call_next(request)

    if preview_origin:
        parsed = urlparse(preview_origin)
        if parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', 'localhost'} or parsed.path:
            raise ValueError('Developer preview origin must be a loopback HTTP origin.')
        app.add_middleware(CORSMiddleware, allow_origins=[preview_origin],
                           allow_methods=['GET', 'POST', 'PATCH', 'PUT'],
                           allow_headers=['Authorization', 'Content-Type'])

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({'detail': str(exc.args[0])}, status_code=404)

    @app.exception_handler(JournalError)
    async def journal_error(request, exc):
        return JSONResponse({'detail': f'History needs attention; no further files were moved. {exc}'}, status_code=409)

    @app.exception_handler(OSError)
    async def io_error(request, exc):
        return JSONResponse({'detail': f'Filesystem operation failed: {exc}'}, status_code=409)

    prefix = '/api/desktop'

    @app.get(prefix + '/health')
    def health():
        return {'status': 'ok', 'version': '3.0.0'}

    @app.get(prefix + '/settings')
    def settings():
        return service.settings()

    @app.put(prefix + '/settings')
    def save_settings(request: Settings):
        return service.save_settings(request)

    @app.post(prefix + '/scans')
    def scan(request: ScanInput):
        return service.scan(request)

    @app.get(prefix + '/jobs/{job_id}')
    def job(job_id: str):
        return service.job(job_id)

    @app.post(prefix + '/jobs/{job_id}/cancel')
    def cancel(job_id: str):
        with service.lock:
            service.job(job_id)
            job = service.jobs[job_id]
            if job['kind'] == 'undo':
                raise ValueError('Undo finishes the current batch and cannot be cancelled.')
            job['_cancel'].set()
            return service.public_job(job)

    @app.get(prefix + '/plans/{plan_id}')
    def get_plan(plan_id: str):
        return service.get_plan(plan_id)

    @app.patch(prefix + '/plans/{plan_id}')
    def revise(plan_id: str, request: Revision):
        return service.revise(plan_id, request)

    @app.post(prefix + '/plans/{plan_id}/execute')
    def execute(plan_id: str, request: Execute):
        return service.execute(plan_id, request)

    @app.get(prefix + '/history')
    def history(directory: str = Query(min_length=1, max_length=32768)):
        root = canonical_root(directory)
        return {'batches': FileSorter(root).list_batches()}

    @app.post(prefix + '/history/{batch_id}/preview-undo')
    def preview_undo(batch_id: str, request: HistoryInput):
        return FileSorter(canonical_root(request.directory)).preview_undo(batch_id)

    @app.post(prefix + '/history/{batch_id}/undo')
    def undo(batch_id: str, request: UndoInput):
        root = canonical_root(request.directory)
        return service.start_job('undo', lambda cancel, progress: FileSorter(root).undo_batch(
            batch_id, idempotency_key=request.idempotency_key))

    return app
