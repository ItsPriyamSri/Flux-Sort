import 'package:flutter/foundation.dart';
import 'connection.dart';

Future<EngineConnection> connectEngine() async {
  const url = String.fromEnvironment('FLUXSORT_API_URL');
  const token = String.fromEnvironment('FLUXSORT_API_TOKEN');
  final uri = Uri.tryParse(url);
  if (!kDebugMode ||
      uri == null ||
      uri.scheme != 'http' ||
      !['127.0.0.1', 'localhost', '[::1]', '::1'].contains(uri.host) ||
      uri.path != '/api/desktop' ||
      token.isEmpty) {
    throw StateError(
      'Web is a developer preview only. Run in debug mode with '
      'FLUXSORT_API_URL pointing to a local /api/desktop server and FLUXSORT_API_TOKEN.',
    );
  }
  return EngineConnection(url, token, () async {});
}

Future<bool> isDirectory(String path) async => path.trim().isNotEmpty;
