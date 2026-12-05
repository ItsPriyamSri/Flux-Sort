import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:fluxsort/core/api.dart';
import 'package:fluxsort/core/connection.dart';

void main() {
  test(
    'structured validation errors are rendered as useful field messages',
    () async {
      final api = HttpDesktopApi(
        EngineConnection(
          'http://127.0.0.1:9000/api/desktop',
          'local-secret',
          () async {},
        ),
        client: MockClient(
          (_) async => http.Response(
            '{"detail":[{"loc":["body","rules",0,"pattern"],"msg":"String should have at most 128 characters"}]}',
            422,
          ),
        ),
      );
      await expectLater(
        api.request('PUT', '/settings', {}),
        throwsA(
          isA<ApiException>().having(
            (e) => e.message,
            'message',
            'rules.0.pattern: String should have at most 128 characters',
          ),
        ),
      );
      await api.close();
    },
  );
  test(
    'HTTP transport authenticates all requests and preserves JSON',
    () async {
      final api = HttpDesktopApi(
        EngineConnection(
          'http://127.0.0.1:9000/api/desktop',
          'local-secret',
          () async {},
        ),
        client: MockClient((request) async {
          expect(request.headers['Authorization'], 'Bearer local-secret');
          expect(request.url.path, '/api/desktop/plans/plan-1');
          expect(request.method, 'PATCH');
          expect(jsonDecode(request.body), {'revision': 3, 'changes': []});
          return http.Response('{"id":"plan-1","revision":4}', 200);
        }),
      );
      expect(
        (await api.request('PATCH', '/plans/plan-1', {
          'revision': 3,
          'changes': [],
        }))['revision'],
        4,
      );
      await api.close();
    },
  );
  test('HTTP error exposes backend detail without credentials', () async {
    final api = HttpDesktopApi(
      EngineConnection(
        'http://127.0.0.1:9000/api/desktop',
        'local-secret',
        () async {},
      ),
      client: MockClient(
        (_) async => http.Response(
          '{"detail":"Preview is out of date. Reload it before approving."}',
          409,
        ),
      ),
    );
    await expectLater(
      api.request('POST', '/plans/p/execute', {}),
      throwsA(
        isA<ApiException>()
            .having((e) => e.status, 'status', 409)
            .having((e) => e.message, 'detail', contains('out of date')),
      ),
    );
    await api.close();
  });
  test('non-JSON errors are actionable', () async {
    final api = HttpDesktopApi(
      EngineConnection(
        'http://127.0.0.1:9000/api/desktop',
        'local-secret',
        () async {},
      ),
      client: MockClient((_) async => http.Response('not JSON', 502)),
    );
    await expectLater(
      api.request('GET', '/health'),
      throwsA(
        isA<StateError>().having((e) => e.message, 'message', contains('502')),
      ),
    );
    await api.close();
  });
}
