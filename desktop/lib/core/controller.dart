import 'dart:async';
import 'dart:math';
import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'api.dart';
import 'connection.dart';

final controllerProvider = Provider<WorkspaceController>((ref) {
  final controller = WorkspaceController();
  ref.onDispose(controller.dispose);
  return controller;
});

class WorkspaceController extends ChangeNotifier {
  WorkspaceController({DesktopApi? api}) : _api = api;
  DesktopApi? _api;
  Json? settings;
  Json? plan;
  Json? job;
  Json? result;
  List<Json> batches = [];
  String? root;
  String? error;
  String? notice;
  bool busy = false;
  bool _disposed = false;
  Future<void>? _closing;
  Timer? _timer;
  Completer<void>? _waiter;
  final Map<String, String> _keys = {};
  String? pendingApply;
  String? pendingUndo;
  bool get unresolved =>
      pendingApply != null ||
      pendingUndo != null ||
      job?['status'] == 'running';
  bool get canEdit => !busy && !unresolved;
  bool get running => job?['status'] == 'running';
  Object? _cancelled;

  /// The running job has been asked to stop and is finishing its current file.
  bool get cancelling => running && job!['id'] == _cancelled;
  bool get scanning => running && job?['kind'] == 'scan';

  /// How much of the running job is done, or null when that is not known.
  double? get fraction {
    final total = job?['total'] as num? ?? 0;
    if (!running || total <= 0) return null;
    return ((job?['current'] as num? ?? 0) / total).clamp(0, 1).toDouble();
  }

  /// The plan has choices in it that a new scan would throw away.
  bool get edited => (plan?['revision'] as num? ?? 1) > 1;
  bool get connected => settings != null;
  String get theme => settings?['theme'] as String? ?? 'system';
  List<String> get categories =>
      strings(plan?['categories'] ?? settings?['categories']);
  void _emit() {
    if (!_disposed) notifyListeners();
  }

  String _key(String operation) => _keys.putIfAbsent(operation, () {
    final random = Random.secure();
    return List.generate(
      32,
      (_) => random.nextInt(256).toRadixString(16).padLeft(2, '0'),
    ).join();
  });
  Future<void> _guard(Future<void> Function() action) async {
    if (busy || _disposed) return;
    busy = true;
    error = null;
    notice = null;
    _emit();
    try {
      await action();
    } catch (e) {
      error = e.toString().replaceFirst('Bad state: ', '');
    } finally {
      busy = false;
      _emit();
    }
  }

  Future<void> initialize() => _guard(() async {
    _api ??= HttpDesktopApi(await connectEngine());
    if (_disposed) {
      await _api!.close();
      return;
    }
    final health = await _api!.request('GET', '/health');
    if (health['status'] != 'ok' || health['version'] != '3.0.0') {
      throw StateError('The engine is incompatible. Expected FluxSort 3.0.0.');
    }
    settings = await _api!.request('GET', '/settings');
  });
  Future<void> reconnect() async {
    if (busy) return;
    await _api?.close();
    _api = null;
    await initialize();
  }

  Future<void> saveSettings(Json next) => _guard(() async {
    if (unresolved) {
      throw StateError(
        'Finish the current operation before changing settings.',
      );
    }
    final body = Map<String, dynamic>.from(next)..remove('categories');
    final before = settings;
    settings = await _api!.request('PUT', '/settings', body);
    // A new theme is its own confirmation; scan defaults are not visible yet.
    if (before?['theme'] == settings!['theme']) {
      notice = 'Saved. This applies to your next scan.';
    }
  });
  Future<void> scan(String directory) => _guard(() async {
    if (unresolved) {
      throw StateError('Resolve the current operation before scanning again.');
    }
    if (!await isDirectory(directory)) {
      throw StateError('Choose an existing folder, not a file.');
    }
    root = directory;
    result = null;
    final s = settings!;
    job = await _api!.request('POST', '/scans', {
      'directory': directory,
      for (final key in ['preset', 'include_hidden', 'recursive', 'conflicts'])
        key: s[key],
    });
    await _poll();
  });
  Future<void> updateMove(String id, String action, [String? category]) =>
      _guard(() async {
        if (unresolved) {
          throw StateError('This plan has an operation in progress.');
        }
        plan = await _api!.request('PATCH', '/plans/${plan!['id']}', {
          'revision': plan!['revision'],
          'changes': [
            {'id': id, 'action': action, 'category': ?category},
          ],
        });
      });
  Future<void> refreshPlan() => _guard(() async {
    plan = await _api!.request('GET', '/plans/${plan!['id']}');
  });
  Future<void> execute() => _guard(() async {
    if (pendingUndo != null || job?['status'] == 'running') {
      throw StateError('Resume the active operation first.');
    }
    final p = plan!;
    if (!objects(p['moves']).any((move) => move['action'] == 'move')) {
      throw StateError('This plan has no files to move.');
    }
    final operation = '${p['id']}:${p['revision']}';
    pendingApply = operation;
    try {
      job = await _api!.request('POST', '/plans/${p['id']}/execute', {
        'revision': p['revision'],
        'idempotency_key': _key('apply:$operation'),
      });
    } on ApiException catch (e) {
      // A definite rejection is safe to edit; ambiguous transport failures are not.
      if (e.status >= 400 && e.status < 500) pendingApply = null;
      rethrow;
    }
    await _poll();
  });
  Future<void> cancel() async {
    if (!running || cancelling || job!['kind'] == 'undo') return;
    final scan = scanning;
    _cancelled = job!['id'];
    _emit();
    try {
      // Polling remains the single owner of the job state.
      await _api!.request('POST', '/jobs/${job!['id']}/cancel');
      if (scan) notice = 'Stopping the scan…';
    } catch (e) {
      _cancelled = null;
      error = 'Could not stop: $e';
    }
    _emit();
  }

  void dismissError() {
    error = null;
    _emit();
  }

  Future<void> resume() => _guard(_poll);
  Future<void> _poll() async {
    var delay = 300;
    while (!_disposed && job?['status'] == 'running') {
      _emit();
      _waiter = Completer<void>();
      _timer = Timer(Duration(milliseconds: delay), () => _waiter?.complete());
      await _waiter!.future;
      _waiter = null;
      if (_disposed) return;
      job = await _api!.request('GET', '/jobs/${job!['id']}');
      delay = min(1500, delay + 100);
    }
    if (_disposed || job == null) return;
    final status = job!['status'];
    if (status == 'failed') {
      if (pendingUndo != null) _keys.remove('undo:$pendingUndo');
      pendingApply = null;
      pendingUndo = null;
      throw StateError(
        '${job!['error'] ?? job!['message'] ?? 'Operation failed.'}',
      );
    }
    if (status == 'cancelled') {
      notice = plan == null
          ? 'Scan cancelled. Nothing was moved.'
          : 'Scan cancelled. Your previous plan is unchanged.';
      return;
    }
    if (status == 'completed') {
      final payload = Map<String, dynamic>.from(job!['result'] as Map);
      if (job!['kind'] == 'scan') {
        plan = payload;
      } else {
        result = payload;
        if (job!['kind'] == 'undo') {
          batches = batches
              .map((batch) => batch['id'] == payload['id'] ? payload : batch)
              .toList();
        }
        if (job!['kind'] != 'undo' && payload['root'] == root) {
          batches = [
            payload,
            ...batches.where((b) => b['id'] != payload['id']),
          ];
        }
        if (pendingApply != null) plan = null;
        if (pendingUndo != null) _keys.remove('undo:$pendingUndo');
        pendingApply = null;
        pendingUndo = null;
      }
    }
  }

  Future<void> loadHistory(String directory) => _guard(() async {
    if (unresolved) {
      throw StateError('Finish or resume the active operation first.');
    }
    root = directory;
    final response = await _api!.request(
      'GET',
      '/history?directory=${Uri.encodeQueryComponent(directory)}',
    );
    batches = objects(response['batches']);
  });
  Future<Json?> previewUndo(Json batch) async {
    Json? preview;
    await _guard(() async {
      if (unresolved) throw StateError('Finish the current operation first.');
      preview = await _api!.request(
        'POST',
        '/history/${batch['id']}/preview-undo',
        {'directory': batch['root']},
      );
    });
    return preview;
  }

  Future<void> undo(Json batch) => _guard(() async {
    if (pendingApply != null || job?['status'] == 'running') {
      throw StateError('Resume the active operation first.');
    }
    if (pendingUndo != null && pendingUndo != '${batch['id']}') {
      throw StateError('Retry the pending undo before starting another.');
    }
    pendingUndo = '${batch['id']}';
    try {
      job = await _api!.request('POST', '/history/${batch['id']}/undo', {
        'directory': batch['root'],
        'idempotency_key': _key('undo:${batch['id']}'),
      });
    } on ApiException catch (e) {
      if (e.status >= 400 && e.status < 500) pendingUndo = null;
      rethrow;
    }
    await _poll();
    if (!_disposed && job?['status'] == 'completed') {
      final response = await _api!.request(
        'GET',
        '/history?directory=${Uri.encodeQueryComponent('${batch['root']}')}',
      );
      batches = objects(response['batches']);
    }
  });
  Future<void> shutdown() {
    dispose();
    return _closing ?? Future<void>.value();
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _timer?.cancel();
    if (_waiter != null && !_waiter!.isCompleted) _waiter!.complete();
    _closing = _api?.close();
    unawaited(_closing);
    super.dispose();
  }
}
