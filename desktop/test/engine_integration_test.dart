import 'dart:io';
import 'package:flutter_test/flutter_test.dart';
import 'package:fluxsort/core/api.dart';
import 'package:fluxsort/core/connection.dart';

// Opt-in: FLUXSORT_CONFIG_DIR must point inside desktop/build to isolate preferences.
void main() {
  test(
    'real native sidecar: scan, revise, apply, history, undo, EOF shutdown',
    () async {
      final config = Platform.environment['FLUXSORT_CONFIG_DIR'];
      expect(
        config,
        isNotNull,
        reason: 'Use an isolated FLUXSORT_CONFIG_DIR for this test.',
      );
      expect(
        config,
        contains(
          '${Platform.pathSeparator}desktop${Platform.pathSeparator}build${Platform.pathSeparator}',
        ),
      );
      final directory = await Directory(
        '${Directory.current.path}/build',
      ).createTemp('engine-test-');
      final document = File('${directory.path}/notes.txt');
      await document.writeAsString('A local integration test document.');
      final connection = await connectEngine();
      final api = HttpDesktopApi(connection);
      try {
        expect(connection.token.length, 64);
        expect((await api.request('GET', '/health'))['version'], '3.0.0');
        final preferences = await api.request('GET', '/settings');
        expect(preferences['categories'], isA<List>());
        Future<Json> finish(Json job) async {
          for (
            var attempt = 0;
            attempt < 100 && job['status'] == 'running';
            attempt++
          ) {
            await Future<void>.delayed(const Duration(milliseconds: 100));
            job = await api.request('GET', '/jobs/${job['id']}');
          }
          expect(job['status'], 'completed', reason: '${job['error']}');
          return Map<String, dynamic>.from(job['result'] as Map);
        }

        var plan = await finish(
          await api.request('POST', '/scans', {
            'directory': directory.path,
            'preset': 'simple',
            'include_hidden': false,
            'recursive': false,
            'conflicts': 'rename',
          }),
        );
        expect(objects(plan['moves']), hasLength(1));
        final move = objects(plan['moves']).single;
        plan = await api.request('PATCH', '/plans/${plan['id']}', {
          'revision': plan['revision'],
          'changes': [
            {'id': move['id'], 'action': 'move', 'category': move['category']},
          ],
        });
        final batch = await finish(
          await api.request('POST', '/plans/${plan['id']}/execute', {
            'revision': plan['revision'],
            'idempotency_key': 'integration-apply-${plan['id']}',
          }),
        );
        expect(batch['successful_moves'], 1);
        expect(await document.exists(), isFalse);
        final history = await api.request(
          'GET',
          '/history?directory=${Uri.encodeQueryComponent(directory.path)}',
        );
        expect(objects(history['batches']), hasLength(1));
        final undo = await api.request(
          'POST',
          '/history/${batch['id']}/preview-undo',
          {'directory': directory.path},
        );
        expect(objects(undo['ready']), hasLength(1));
        expect(objects(undo['conflicts']), isEmpty);
        final result = await finish(
          await api.request('POST', '/history/${batch['id']}/undo', {
            'directory': directory.path,
            'idempotency_key': 'integration-undo-${batch['id']}',
          }),
        );
        expect(result['successful_undos'], 1);
        expect(
          await document.readAsString(),
          'A local integration test document.',
        );
      } finally {
        await api.close();
        await directory.delete(recursive: true);
      }
    },
    skip: !const bool.fromEnvironment('FLUXSORT_ENGINE_TEST'),
    timeout: const Timeout(Duration(seconds: 60)),
  );
}
