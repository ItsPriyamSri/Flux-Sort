import 'connection_web.dart'
    if (dart.library.io) 'connection_native.dart'
    as platform;

class EngineConnection {
  EngineConnection(this.baseUrl, this.token, this.close);
  final String baseUrl;
  final String token;
  final Future<void> Function() close;
}

Future<EngineConnection> connectEngine() => platform.connectEngine();
Future<bool> isDirectory(String path) => platform.isDirectory(path);
