from pathlib import Path
from time import monotonic

from fastapi import APIRouter, HTTPException
from starlette.concurrency import run_in_threadpool

from ...file_sorter import FileSorter
from ...planner import validate_folder
from ..models import MoveOperation, SortExecuteRequest, SortExecuteResponse, SortPreviewResponse
from .scan import _scan_results, _scan_status

router = APIRouter(tags=['sort'])


def _result(scan_id):
    if _scan_status.get(scan_id) != 'completed' or scan_id not in _scan_results:
        raise HTTPException(status_code=404, detail='Completed scan not found. Scan again.')
    return _scan_results[scan_id]


@router.get('/sort/preview/{scan_id}', response_model=SortPreviewResponse)
def preview_sort(scan_id: str):
    result = _result(scan_id)
    preview = FileSorter(result.scanned_path).preview_sort_operation(result)
    groups = {category.value: [MoveOperation(source=str(src), destination=str(dst), category=category.value)
                               for src, dst in pairs] for category, pairs in preview.items() if pairs}
    return SortPreviewResponse(scan_id=scan_id, total_moves=sum(map(len, groups.values())),
                               moves_by_category=groups)


@router.post('/sort/execute', response_model=SortExecuteResponse)
async def execute_sort(request: SortExecuteRequest):
    scan = _result(request.scan_id)
    root = scan.scanned_path.resolve()
    allowed = {str(f.path): f for files in scan.files_by_category.values() for f in files}
    moves = []
    seen = set()
    try:
        for move in request.moves:
            source = Path(move.source)
            destination = Path(move.destination)
            if str(source) not in allowed or str(source) in seen:
                raise ValueError('A source is not in this scan or was submitted twice.')
            seen.add(str(source))
            relative = destination.relative_to(root)
            if len(relative.parts) != 2:
                raise ValueError('Destinations must be inside one category folder under the scanned root.')
            validate_folder(relative.parts[0])
            if relative.name in {'.', '..'} or destination.name.startswith('.fluxsort'):
                raise ValueError('Invalid destination file name.')
            moves.append(dict(id=str(source), source=str(source), destination=str(destination),
                              category=move.category, snapshot=allowed[str(source)].snapshot))
        start = monotonic()
        batch = await run_in_threadpool(FileSorter(root).execute_moves, moves,
                                        operation_id=request.scan_id, idempotency_key=request.scan_id)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    sizes = {str(f.path): f.size for f in allowed.values()}
    moved_size = sum(sizes.get(m['source'], 0) for m in batch['moves'] if m['status'] == 'completed')
    return SortExecuteResponse(operation_id=batch['id'], successful_moves=batch['successful_moves'],
                               failed_moves=batch['failed_moves'], total_size_moved_mb=round(moved_size / 1048576, 2),
                               duration_s=round(monotonic() - start, 3), errors=batch['errors'])
