import 'dart:convert';
import 'package:http/http.dart' as http;
import 'connection.dart';

typedef Json = Map<String, dynamic>;
List<Json> objects(dynamic value) => (value as List? ?? [])
    .map((e) => Map<String, dynamic>.from(e as Map))
    .toList();
List<String> strings(dynamic value) =>
    (value as List? ?? []).map((e) => '$e').toList();

String _errorDetail(dynamic response, int status) {
  final detail = response is Map ? response['detail'] : null;
  if (detail is String) return detail;
  // FastAPI may use structured field errors for validation failures.
  if (detail is List) {
    return detail
        .map((item) {
          if (item is! Map) return '$item';
          final field = strings(
            item['loc'],
          ).where((part) => part != 'body').join('.');
          return '${field.isEmpty ? 'Input' : field}: ${item['msg'] ?? 'Invalid value'}';
        })
        .join('\n');
  }
  return 'Request failed ($status). Try again or check the local engine.';
}

class ApiException implements Exception {
  const ApiException(this.status, this.message);
  final int status;
  final String message;
  @override
  String toString() => message;
}

abstract class DesktopApi {
  Future<Json> request(String method, String path, [Json? body]);
  Future<void> close();
}

class HttpDesktopApi implements DesktopApi {
  HttpDesktopApi(this.connection, {http.Client? client})
    : client = client ?? http.Client();
  final EngineConnection connection;
  final http.Client client;
  @override
  Future<Json> request(String method, String path, [Json? body]) async {
    final request = http.Request(
      method,
      Uri.parse('${connection.baseUrl}$path'),
    );
    request.headers.addAll({
      'Authorization': 'Bearer ${connection.token}',
      'Content-Type': 'application/json',
    });
    if (body != null) request.body = jsonEncode(body);
    final response = await (() async {
      return http.Response.fromStream(await client.send(request));
    })().timeout(const Duration(seconds: 30));
    dynamic decoded;
    try {
      decoded = jsonDecode(response.body);
    } catch (_) {
      throw StateError(
        'Engine returned an unreadable response (${response.statusCode}).',
      );
    }
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw ApiException(
        response.statusCode,
        _errorDetail(decoded, response.statusCode),
      );
    }
    if (decoded is! Map) {
      throw StateError('Engine returned an unexpected response.');
    }
    return Map<String, dynamic>.from(decoded);
  }

  @override
  Future<void> close() async {
    client.close();
    await connection.close();
  }
}
