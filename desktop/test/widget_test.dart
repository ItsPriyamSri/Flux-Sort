import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:fluxsort/core/api.dart';
import 'package:fluxsort/core/controller.dart';
import 'package:fluxsort/features/common.dart';
import 'package:fluxsort/features/inspector.dart';
import 'package:fluxsort/main.dart';
import 'package:fluxsort/ui/flow.dart';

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
      expect(find.text('1 file moved'), findsOneWidget);
      await tester.tap(find.text('Put them back'));
      await tester.pumpAndSettle();
      expect(undone, false);
      final dialog = find.byType(AlertDialog);
      Finder inDialog(String text) =>
          find.descendant(of: dialog, matching: find.text(text));
      expect(inDialog('Put 1 file back?'), findsOneWidget);
      expect(inDialog('notes.txt'), findsOneWidget);
      expect(inDialog('from Documents/notes.txt'), findsOneWidget);
      await tester.tap(inDialog('Cancel'));
      await tester.pumpAndSettle();
      expect(undone, false);
      await tester.tap(find.text('Put them back'));
      await tester.pumpAndSettle();
      await tester.tap(inDialog('Put them back'));
      await tester.pumpAndSettle();
      expect(undone, true);
      expect(find.text('1 file put back'), findsOneWidget);
      expect(find.text('Put them back'), findsNothing);
      await tester.pump(const Duration(seconds: 5));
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
    expect(find.text('FluxSort could not start'), findsOneWidget);
    expect(
      find.text('Engine unavailable. Check local installation.'),
      findsOneWidget,
    );
    expect(find.text('Try again'), findsOneWidget);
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
    expect(find.text('PDF documents'), findsOneWidget);
    expect(
      find.text('Files ending in .pdf go to Invoices', findRichText: true),
      findsOneWidget,
    );
    await tester.tap(find.byType(Switch).first);
    await tester.pumpAndSettle();
    expect(objects(c.settings!['rules']).single['enabled'], false);
    await tester.pump(const Duration(seconds: 5));
    expect(find.textContaining('Saved.'), findsNothing);
  });
  testWidgets('a starter rule is only saved after it is confirmed', (
    tester,
  ) async {
    final api = FakeApi();
    final c = await mount(tester, transport: api);
    await tester.tap(find.text('Rules').first);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Use').first);
    await tester.pumpAndSettle();
    expect(find.widgetWithText(AlertDialog, 'Add rule'), findsOneWidget);
    expect(api.calls, isEmpty);
    await tester.tap(find.text('Save rule'));
    await tester.pumpAndSettle();
    final rule = objects(c.settings!['rules']).single;
    expect(rule['pattern'], 'invoice*');
    expect(rule['kind'], 'filename');
    expect(rule['id'], isNotEmpty);
    await tester.pump(const Duration(seconds: 5));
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
    expect(find.text('Drop a messy folder here'), findsOneWidget);
    expect(find.text('Choose a folder'), findsOneWidget);
    expect(find.textContaining('file-0'), findsNothing);
    expect(find.byType(NavigationBar), findsNothing);
    expect(find.text('History'), findsOneWidget);
  });
  testWidgets('the sidebar shrinks to icons and opens folders', (tester) async {
    final api = FakeApi();
    final c = await mount(tester, preview: plan(), transport: api);
    expect(find.text('FluxSort'), findsOneWidget);
    await tester.tap(find.text('Settings'));
    await tester.pumpAndSettle();
    // The folder in use leads back to its plan without scanning it again.
    await tester.tap(find.byTooltip('/work/inbox').first);
    await tester.pumpAndSettle();
    expect(find.text('Find a file'), findsOneWidget);
    expect(c.plan, isNotNull);
    expect(api.calls, isEmpty);
    tester.view.physicalSize = const Size(800, 700);
    await tester.pumpAndSettle();
    expect(find.text('FluxSort'), findsNothing);
    expect(find.byTooltip('History'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
  testWidgets('preview virtualizes files and preserves the plan across tabs', (
    tester,
  ) async {
    final c = await mount(tester, preview: plan(count: 10000));
    expect(find.text('file-1.pdf'), findsOneWidget);
    expect(find.text('file-9999.pdf'), findsNothing);
    await tester.tap(find.text('Settings').first);
    await tester.pumpAndSettle();
    expect(find.text('When a name is taken'), findsOneWidget);
    await tester.tap(find.text('Organize').first);
    await tester.pumpAndSettle();
    expect(c.plan!['moves'], hasLength(10000));
    expect(find.text('file-0.pdf'), findsWidgets);
    expect(tester.takeException(), isNull);
  });
  testWidgets('review shows evidence and can leave an item in place', (
    tester,
  ) async {
    final api = FakeApi();
    final c = await mount(tester, preview: plan(), transport: api);
    // On the flow, this shows only the files that are waiting.
    await tester.tap(find.text('Your call'));
    await tester.pumpAndSettle();
    expect(find.text('file-1.pdf'), findsNothing);
    expect(find.text('Matched document extension'), findsOneWidget);
    final details = find.byType(Inspector);
    await tester.scrollUntilVisible(
      find.text('What FluxSort looked at'),
      120,
      scrollable: find
          .descendant(of: details, matching: find.byType(Scrollable))
          .first,
    );
    await tester.tap(find.text('What FluxSort looked at'));
    await tester.pumpAndSettle();
    expect(
      find.textContaining('/work/inbox/file-0.pdf', findRichText: true),
      findsOneWidget,
    );
    expect(
      find.textContaining('Signature\nPDF', findRichText: true),
      findsOneWidget,
    );
    await tester.tap(find.text('Leave it here'));
    await tester.pumpAndSettle();
    expect(c.plan!['revision'], 2);
    expect(api.calls.single.body!['revision'], 1);
    expect(find.text('Needs your call'), findsNothing);
    // With nothing left to decide, the whole plan is back.
    expect(find.text('file-1.pdf'), findsOneWidget);
  });
  testWidgets('a file can be dragged onto a folder in the flow', (
    tester,
  ) async {
    final api = FakeApi();
    await mount(tester, preview: plan(), transport: api);
    final folder = find.descendant(
      of: find.byType(FlowField),
      matching: find.text('Documents'),
    );
    await tester.timedDragFrom(
      tester.getCenter(find.text('file-0.pdf').first),
      tester.getCenter(folder) -
          tester.getCenter(find.text('file-0.pdf').first),
      const Duration(milliseconds: 300),
    );
    await tester.pumpAndSettle();
    final change = (api.calls.single.body!['changes'] as List).single as Map;
    expect(change['id'], 'file-0');
    expect(change['action'], 'move');
    expect(change['category'], 'Documents');
  });
  testWidgets('the keyboard moves through files and leaves one out', (
    tester,
  ) async {
    final api = FakeApi();
    await mount(tester, preview: plan(), transport: api);
    await tester.sendKeyEvent(LogicalKeyboardKey.slash);
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).first, 'file-1');
    await tester.pumpAndSettle();
    expect(find.text('file-0.pdf'), findsNothing);
    await tester.sendKeyEvent(LogicalKeyboardKey.escape);
    await tester.pumpAndSettle();
    expect(find.text('file-0.pdf'), findsWidgets);
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await tester.sendKeyEvent(LogicalKeyboardKey.space);
    await tester.pumpAndSettle();
    final change = (api.calls.single.body!['changes'] as List).single as Map;
    expect(change['id'], 'file-1');
    expect(change['action'], 'skip');
  });
  testWidgets('review-only plan disables apply', (tester) async {
    final api = FakeApi();
    await mount(tester, preview: plan(count: 1), transport: api);
    expect(
      tester
          .widget<FilledButton>(find.widgetWithText(FilledButton, 'Move files'))
          .onPressed,
      isNull,
    );
    expect(
      find.text('1 needs your call. It stays where it is.'),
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
    const untouched =
        '1 needs your call, 1 staying put. They stay where they are.';
    expect(find.textContaining(untouched), findsOneWidget);
    await tester.enterText(find.byType(TextField).first, 'file-1');
    await tester.pumpAndSettle();
    expect(find.text('file-0.pdf'), findsNothing);
    expect(find.text('file-1.pdf'), findsWidgets);
    await tester.tap(find.text('Move 1 file'));
    await tester.pumpAndSettle();
    expect(find.text('Move 1 file?'), findsOneWidget);
    expect(find.textContaining('Inside /work/inbox'), findsOneWidget);
    expect(find.textContaining(untouched), findsNWidgets(2));
    expect(api.calls, isEmpty);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(api.calls, isEmpty);
    expect(preview['moves'], originalMoves);
    await tester.tap(find.text('Move 1 file'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Move files'));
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
  testWidgets('a folder with nothing to sort offers the next step', (
    tester,
  ) async {
    await mount(
      tester,
      preview: {
        ...plan(),
        'moves': <Json>[],
        'summary': {
          'total': 0,
          'move': 0,
          'skip': 0,
          'review': 0,
          'conflicts': 0,
        },
      },
    );
    expect(find.text('Nothing to sort in inbox'), findsOneWidget);
    expect(find.text('Choose another folder'), findsOneWidget);
  });
  testWidgets('a move can be stopped and reports what it did not reach', (
    tester,
  ) async {
    final api = FakeApi()
      ..handler = (method, path, body) async => {
        'id': 'job-1',
        'kind': 'apply',
        'status': 'running',
        'current': 1,
        'total': 3,
      };
    final c = await mount(tester, preview: plan(count: 4), transport: api);
    final operation = c.execute();
    await tester.pump(const Duration(milliseconds: 50));
    await tester.pump(const Duration(milliseconds: 50));
    expect(find.text('Moving 1 of 3 files'), findsOneWidget);
    await tester.tap(find.text('Stop'));
    await tester.pump();
    expect(api.calls.map((e) => e.path), contains('/jobs/job-1/cancel'));
    expect(find.text('Stopping…'), findsOneWidget);
    Json move(int i, String status) => {
      'source': '/work/inbox/file-$i.pdf',
      'destination': '/work/inbox/Documents/file-$i.pdf',
      'category': 'Documents',
      'status': status,
      if (status == 'cancelled') 'error': 'Cancelled before move',
    };
    api.handler = (method, path, body) async => {
      'id': 'job-1',
      'kind': 'apply',
      'status': 'completed',
      'result': {
        ...completedBatch(),
        'status': 'cancelled',
        'undo_status': 'not_started',
        'moves': [
          move(1, 'completed'),
          move(2, 'cancelled'),
          move(3, 'cancelled'),
        ],
      },
    };
    await tester.pump(const Duration(seconds: 2));
    await operation;
    await tester.pumpAndSettle();
    expect(find.text('1 file moved'), findsOneWidget);
    expect(find.textContaining('2 files stayed'), findsOneWidget);
    expect(find.text('Needs attention'), findsNothing);
    expect(find.text('Put them back'), findsOneWidget);
  });
  test('batches from older versions and interrupted ones can be undone', () {
    Json batch(String status) => {
      ...completedBatch(),
      'successful_moves': 0,
      'undo_status': 'not_started',
      'moves': [
        {'status': status},
      ],
    };
    expect(canUndo(batch('legacy')), isTrue);
    expect(headline(batch('legacy')), '1 file moved');
    expect(canUndo(batch('recovery_conflict')), isTrue);
    expect(canUndo(batch('failed')), isFalse);
  });
  for (final theme in ['light', 'dark']) {
    testWidgets('$theme theme adapts below 700 pixels', (tester) async {
      await mount(tester, theme: theme, size: const Size(600, 850));
      expect(find.byType(NavigationBar), findsOneWidget);
      final context = tester.element(find.text('Drop a messy folder here'));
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
    expect(find.text('Use Documents'), findsOneWidget);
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
