import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:fluxsort/core/api.dart';
import 'package:fluxsort/core/controller.dart';
import 'package:fluxsort/main.dart';

Json settings({String theme = 'light'}) => {
  'preset': 'simple',
  'include_hidden': false,
  'recursive': false,
  'conflicts': 'rename',
  'rules': <Json>[],
  'theme': theme,
  'categories': ['Documents', 'Images', 'Other'],
};
Json plan({int count = 2}) => {
  'id': 'plan-1',
  'revision': 1,
  'root': '/work/inbox',
  'preset': 'simple',
  'categories': ['Documents', 'Images', 'Other'],
  'errors': <String>[],
  'summary': {
    'total': count,
    'move': count - 1,
    'skip': 0,
    'review': 1,
    'conflicts': 0,
  },
  'moves': List.generate(
    count,
    (i) => {
      'id': 'file-$i',
      'source': '/work/inbox/file-$i.pdf',
      'destination': '/work/inbox/Documents/file-$i.pdf',
      'category': 'Documents',
      'action': i == 0 ? 'review' : 'move',
      'confidence': i == 0 ? 0.55 : 0.99,
      'reason': 'Matched document extension',
      'reason_codes': ['extension_match'],
      'evidence': {'extension': '.pdf', 'signature': 'PDF', 'size': 1234},
      'conflict': null,
      'snapshot': <String, dynamic>{},
    },
  ),
};
Json completedBatch() => {
  'id': 'batch-1',
  'operation_id': 'operation-1',
  'root': '/work/inbox',
  'status': 'completed',
  'created_at': '2026-01-01T12:00:00Z',
  'successful_moves': 1,
  'failed_moves': 0,
  'moves': <Json>[],
  'errors': <String>[],
  'undo_status': 'available',
};

class FakeApi implements DesktopApi {
  final calls = <({String method, String path, Json? body})>[];
  Future<Json> Function(String, String, Json?)? handler;
  bool closed = false;
  @override
  Future<Json> request(String method, String path, [Json? body]) async {
    calls.add((method: method, path: path, body: body));
    if (handler != null) return handler!(method, path, body);
    if (path == '/health') return {'status': 'ok', 'version': '3.0.0'};
    if (path == '/settings') {
      return body == null
          ? settings()
          : {
              ...body,
              'categories': ['Documents', 'Images', 'Other'],
            };
    }
    if (path.startsWith('/history?')) return {'batches': <Json>[]};
    if (method == 'PATCH') {
      final next = plan();
      final change = (body!['changes'] as List).first as Map;
      final moves = objects(next['moves']);
      final index = moves.indexWhere((m) => m['id'] == change['id']);
      moves[index].addAll(Map<String, dynamic>.from(change));
      next['moves'] = moves;
      next['revision'] = 2;
      next['summary'] = {
        'total': 2,
        'move': 1,
        'skip': 1,
        'review': 0,
        'conflicts': 0,
      };
      return next;
    }
    throw StateError('Unexpected request $method $path');
  }

  @override
  Future<void> close() async {
    closed = true;
  }
}

Future<WorkspaceController> mount(
  WidgetTester tester, {
  Json? preview,
  String theme = 'light',
  Size size = const Size(1200, 900),
  FakeApi? transport,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final controller = WorkspaceController(api: transport ?? FakeApi())
    ..settings = settings(theme: theme)
    ..plan = preview;
  addTearDown(controller.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [controllerProvider.overrideWithValue(controller)],
      child: const FluxSortApp(),
    ),
  );
  await tester.pumpAndSettle();
  return controller;
}

void main() {
  testWidgets(
    'history preflights undo before confirmation and shows undo result',
    (tester) async {
      var undone = false;
      final batch = completedBatch();
      batch['moves'] = [
        {
          'id': 'move-1',
          'source': '/work/inbox/notes.txt',
          'destination': '/work/inbox/Documents/notes.txt',
          'category': 'Documents',
          'status': 'completed',
        },
      ];
      final api = FakeApi()
        ..handler = (method, path, body) async {
          if (path.startsWith('/history?')) {
            return {
              'batches': [batch],
            };
          }
          if (path.endsWith('/preview-undo')) {
            return {
              'operation_id': 'batch-1',
              'ready': batch['moves'],
              'conflicts': <Json>[],
            };
          }
          if (path.endsWith('/undo')) {
            undone = true;
            batch.addAll({
              'successful_undos': 1,
              'failed_undos': 0,
              'undo_status': 'undone',
            });
            return {
              'id': 'undo-job',
              'kind': 'undo',
              'status': 'completed',
              'result': batch,
            };
          }
          throw StateError(path);
        };
      final c = await mount(tester, transport: api);
      c.root = '/work/inbox';
      await tester.tap(find.text('History').first);
      await tester.pumpAndSettle();
      await tester.tap(find.text('2026-01-01T12:00:00Z'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Review undo'));
      await tester.pumpAndSettle();
      expect(undone, false);
      expect(find.text('Restore to: /work/inbox/notes.txt'), findsOneWidget);
      await tester.tap(find.text('Confirm undo'));
      await tester.pumpAndSettle();
      expect(undone, true);
      expect(find.text('1 restored · 0 undo conflicts'), findsOneWidget);
    },
  );
  testWidgets('poll failure keeps active job for a safe resume', (
    tester,
  ) async {
    var requests = 0;
    final api = FakeApi()
      ..handler = (_, _, _) async {
        if (++requests == 1) {
          throw TimeoutException('Engine response interrupted');
        }
        return {
          'id': 'job-1',
          'kind': 'scan',
          'status': 'completed',
          'result': plan(),
        };
      };
    final c = WorkspaceController(api: api)
      ..settings = settings()
      ..job = {'id': 'job-1', 'kind': 'scan', 'status': 'running'};
    final first = c.resume();
    await tester.pump(const Duration(milliseconds: 310));
    await first;
    expect(c.busy, false);
    expect(c.unresolved, true);
    expect(c.canEdit, false);
    final retry = c.resume();
    await tester.pump(const Duration(milliseconds: 310));
    await retry;
    expect(c.plan!['id'], 'plan-1');
    expect(c.unresolved, false);
    c.dispose();
  });
  test(
    'undo retry retains idempotency and busy guard prevents overlap',
    () async {
      var attempt = 0;
      final api = FakeApi()
        ..handler = (_, path, _) async {
          if (path.startsWith('/history?')) {
            return {
              'batches': [completedBatch()],
            };
          }
          if (++attempt == 1) throw TimeoutException('Lost undo response');
          return {
            'id': 'undo-job',
            'kind': 'undo',
            'status': 'completed',
            'result': completedBatch(),
          };
        };
      final c = WorkspaceController(api: api)..settings = settings();
      await c.undo(completedBatch());
      expect(c.pendingUndo, 'batch-1');
      await c.saveSettings(settings(theme: 'dark'));
      expect(api.calls, hasLength(1));
      await c.undo(completedBatch());
      expect(
        api.calls[0].body!['idempotency_key'],
        api.calls[1].body!['idempotency_key'],
      );
      expect(c.pendingUndo, isNull);
      c.dispose();
    },
  );
  testWidgets('startup failure offers useful retry feedback', (tester) async {
    final api = FakeApi()
      ..handler = (_, _, _) async =>
          throw StateError('Engine unavailable. Check local installation.');
    final c = WorkspaceController(api: api);
    addTearDown(c.dispose);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [controllerProvider.overrideWithValue(c)],
        child: const FluxSortApp(),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Could not connect to the engine'), findsOneWidget);
    expect(
      find.text('Engine unavailable. Check local installation.'),
      findsOneWidget,
    );
    expect(find.text('Retry connection'), findsOneWidget);
  });
  testWidgets('rules create and persist all ordered fields', (tester) async {
    final api = FakeApi();
    final c = await mount(tester, transport: api);
    await tester.tap(find.text('Rules').first);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Add rule'));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Rule name'),
      'PDF documents',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Pattern'),
      '.pdf',
    );
    await tester.enterText(
      find.widgetWithText(TextFormField, 'Destination folder'),
      'Invoices',
    );
    await tester.tap(find.text('Save rule'));
    await tester.pumpAndSettle();
    final rules = objects(c.settings!['rules']);
    expect(rules.single['category'], 'Invoices');
    expect(rules.single['pattern'], '.pdf');
    expect(rules.single['kind'], 'extension');
    expect(rules.single['enabled'], true);
    expect(find.text('1. PDF documents'), findsOneWidget);
    await tester.tap(find.byType(Switch).first);
    await tester.pumpAndSettle();
    expect(objects(c.settings!['rules']).single['enabled'], false);
  });
  testWidgets('scan cancellation preserves the previous plan', (tester) async {
    final api = FakeApi()
      ..handler = (m, p, b) async => {
        'id': 'job-scan',
        'kind': 'scan',
        'status': p.endsWith('/cancel') ? 'running' : 'cancelled',
      };
    final c = WorkspaceController(api: api)
      ..settings = settings()
      ..plan = plan()
      ..job = {'id': 'job-scan', 'kind': 'scan', 'status': 'running'};
    final polling = c.resume();
    await c.cancel();
    await tester.pump(const Duration(milliseconds: 310));
    await polling;
    expect(c.plan!['id'], 'plan-1');
    expect(c.notice, contains('cancelled'));
    expect(api.calls.map((e) => e.path), [
      '/jobs/job-scan/cancel',
      '/jobs/job-scan',
    ]);
    c.dispose();
  });
  test(
    'review-only plan cannot execute and definite rejection unlocks refresh',
    () async {
      final api = FakeApi()
        ..handler = (_, _, _) async =>
            throw const ApiException(409, 'Reload this preview.');
      final c = WorkspaceController(api: api)
        ..settings = settings()
        ..plan = plan(count: 1);
      await c.execute();
      expect(api.calls, isEmpty);
      expect(c.error, 'This plan has no files to move.');
      expect(c.pendingApply, isNull);
      c.plan = plan();
      await c.execute();
      expect(api.calls.single.path, '/plans/plan-1/execute');
      expect((c.plan!['moves'] as List).first['action'], 'review');
      expect(c.pendingApply, isNull);
      expect(c.canEdit, isTrue);
      expect(c.error, 'Reload this preview.');
      c.dispose();
    },
  );
  testWidgets('empty workspace has folder action and no sample data', (
    tester,
  ) async {
    await mount(tester);
    expect(find.text('Start with a folder'), findsOneWidget);
    expect(find.text('Choose a folder'), findsOneWidget);
    expect(find.textContaining('file-0'), findsNothing);
    expect(find.byType(NavigationRail), findsOneWidget);
  });
  testWidgets('preview virtualizes files and preserves the plan across tabs', (
    tester,
  ) async {
    final c = await mount(tester, preview: plan(count: 10000));
    expect(find.text('file-1.pdf'), findsOneWidget);
    expect(find.text('file-9999.pdf'), findsNothing);
    await tester.tap(find.text('Settings').first);
    await tester.pumpAndSettle();
    expect(find.text('Category preset'), findsOneWidget);
    await tester.tap(find.text('Organize').first);
    await tester.pumpAndSettle();
    expect(c.plan!['moves'], hasLength(10000));
    expect(find.text('file-0.pdf'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
  testWidgets('review shows evidence and can leave an item in place', (
    tester,
  ) async {
    final api = FakeApi();
    final c = await mount(tester, preview: plan(), transport: api);
    await tester.tap(find.text('Needs review (1)'));
    await tester.pumpAndSettle();
    expect(find.text('file-1.pdf'), findsNothing);
    await tester.tap(find.text('file-0.pdf'));
    await tester.pumpAndSettle();
    expect(find.text('Matched document extension'), findsOneWidget);
    expect(
      find.textContaining(
        'Exact destination: /work/inbox/Documents/file-0.pdf',
      ),
      findsOneWidget,
    );
    expect(find.textContaining('signature: PDF'), findsOneWidget);
    await tester.tap(find.text('Leave in place'));
    await tester.pumpAndSettle();
    expect(c.plan!['revision'], 2);
    expect(api.calls.single.body!['revision'], 1);
    expect(find.text('No files need review in this view.'), findsOneWidget);
  });
  testWidgets('review-only plan disables apply', (tester) async {
    final api = FakeApi();
    await mount(tester, preview: plan(count: 1), transport: api);
    expect(
      tester
          .widget<FilledButton>(find.widgetWithText(FilledButton, 'Apply plan'))
          .onPressed,
      isNull,
    );
    expect(
      find.textContaining(
        '1 files will stay untouched (1 need review, 0 skipped)',
      ),
      findsOneWidget,
    );
    expect(api.calls, isEmpty);
  });
  testWidgets('mixed plan requires approval without editing review items', (
    tester,
  ) async {
    final preview = plan(count: 3);
    (preview['moves'] as List).last['action'] = 'skip';
    preview['summary'] = {
      'total': 3,
      'move': 1,
      'skip': 1,
      'review': 1,
      'conflicts': 0,
    };
    final originalMoves = objects(
      preview['moves'],
    ).map((move) => Map<String, dynamic>.from(move)).toList();
    final api = FakeApi()
      ..handler = (method, path, body) async {
        if (method == 'POST' && path == '/plans/plan-1/execute') {
          return {
            'id': 'job-1',
            'kind': 'execute',
            'status': 'completed',
            'result': completedBatch(),
          };
        }
        throw StateError('Unexpected request $method $path');
      };
    final c = await mount(tester, preview: preview, transport: api);
    const untouched = '2 files will stay untouched (1 need review, 1 skipped)';
    expect(find.textContaining(untouched), findsOneWidget);
    await tester.enterText(find.byType(TextField).first, 'file-1');
    await tester.pumpAndSettle();
    expect(find.text('file-0.pdf'), findsNothing);
    expect(find.text('file-1.pdf'), findsOneWidget);
    await tester.tap(find.text('Apply plan'));
    await tester.pumpAndSettle();
    expect(find.text('Apply this plan?'), findsOneWidget);
    expect(find.textContaining('Move 1 files under:'), findsOneWidget);
    expect(find.textContaining(untouched), findsNWidgets(2));
    expect(api.calls, isEmpty);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(api.calls, isEmpty);
    expect(preview['moves'], originalMoves);
    await tester.tap(find.text('Apply plan'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Approve and apply'));
    await tester.pumpAndSettle();
    expect(api.calls.single.method, 'POST');
    expect(api.calls.single.path, '/plans/plan-1/execute');
    expect(api.calls.single.body!['revision'], 1);
    expect(
      api.calls.single.body!.keys,
      unorderedEquals(['revision', 'idempotency_key']),
    );
    expect(preview['moves'], originalMoves);
    expect(c.result!['successful_moves'], 1);
    expect(c.plan, isNull);
    expect(tester.takeException(), isNull);
  });
  for (final theme in ['light', 'dark']) {
    testWidgets('$theme theme adapts below 700 pixels', (tester) async {
      await mount(tester, theme: theme, size: const Size(600, 850));
      expect(find.byType(NavigationBar), findsOneWidget);
      expect(find.byType(NavigationRail), findsNothing);
      final context = tester.element(find.text('Start with a folder'));
      expect(
        Theme.of(context).brightness,
        theme == 'dark' ? Brightness.dark : Brightness.light,
      );
      await tester.tap(find.text('Rules').last);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Add rule'));
      await tester.pumpAndSettle();
      expect(find.text('Rule name'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }
  testWidgets('narrow review layout stays within viewport', (tester) async {
    await mount(tester, preview: plan(), size: const Size(600, 950));
    await tester.tap(find.text('file-0.pdf'));
    await tester.pumpAndSettle();
    expect(find.text('Accept category'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
  test(
    'apply retry reuses the same idempotency key after a lost response',
    () async {
      final api = FakeApi();
      var attempt = 0;
      api.handler = (method, path, body) async {
        if (path.endsWith('/execute')) {
          if (++attempt == 1) throw TimeoutException('Response lost');
          return {
            'id': 'job-1',
            'kind': 'execute',
            'status': 'completed',
            'result': completedBatch(),
          };
        }
        throw StateError(path);
      };
      final c = WorkspaceController(api: api)
        ..settings = settings()
        ..plan = plan();
      (c.plan!['moves'] as List).first['action'] = 'move';
      await c.execute();
      expect(c.pendingApply, isNotNull);
      expect(c.canEdit, isFalse);
      await c.execute();
      expect(
        api.calls[0].body!['idempotency_key'],
        api.calls[1].body!['idempotency_key'],
      );
      expect(c.result!['id'], 'batch-1');
      expect(c.plan, isNull);
      c.dispose();
    },
  );
  test('settings never send response-only categories', () async {
    final api = FakeApi();
    final c = WorkspaceController(api: api)..settings = settings();
    await c.saveSettings({...settings(), 'recursive': true});
    expect(api.calls.single.body!.containsKey('categories'), isFalse);
    expect(c.settings!['recursive'], isTrue);
    c.dispose();
  });
  testWidgets(
    'polling can be disposed without outstanding timers or requests',
    (tester) async {
      final api = FakeApi();
      final c = WorkspaceController(api: api)
        ..settings = settings()
        ..job = {'id': 'j', 'kind': 'scan', 'status': 'running'};
      final operation = c.resume();
      c.dispose();
      await operation;
      await tester.pump(const Duration(seconds: 2));
      expect(api.calls, isEmpty);
      expect(api.closed, isTrue);
    },
  );
  test(
    'undo preflight uses the batch root, not the selected scan root',
    () async {
      final api = FakeApi()
        ..handler = (m, p, b) async => {
          'operation_id': 'undo-1',
          'ready': <Json>[],
          'conflicts': <Json>[],
        };
      final c = WorkspaceController(api: api)..root = '/different';
      await c.previewUndo(completedBatch());
      expect(api.calls.single.path, '/history/batch-1/preview-undo');
      expect(api.calls.single.body, {'directory': '/work/inbox'});
      c.dispose();
    },
  );
}
