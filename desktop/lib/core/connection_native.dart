import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'package:path/path.dart' as p;
import 'connection.dart';

Future<bool> isDirectory(String path) => Directory(path).exists();

String? _projectRoot() {
  final override = Platform.environment['FLUXSORT_ROOT'];
  if (override != null) {
    if (File(p.join(override, 'src', 'desktop_server.py')).existsSync()) {
      return override;
    }
    throw StateError('FLUXSORT_ROOT does not contain src/desktop_server.py.');
  }
  for (final start in [
    Directory.current.path,
    p.dirname(Platform.resolvedExecutable),
  ]) {
    var directory = start;
    while (true) {
      if (File(p.join(directory, 'src', 'desktop_server.py')).existsSync()) {
        return directory;
      }
      final parent = p.dirname(directory);
      if (parent == directory) break;
      directory = parent;
    }
  }
  return null;
}

Future<EngineConnection> connectEngine() async {
  final executableDirectory = p.dirname(Platform.resolvedExecutable);
  final bundled = Platform.isMacOS
      ? p.normalize(
          p.join(
            executableDirectory,
            '..',
            'Resources',
            'sidecar',
            'fluxsort-engine',
          ),
        )
      : p.join(
          executableDirectory,
          'sidecar',
          'fluxsort-engine${Platform.isWindows ? '.exe' : ''}',
        );
  String executable;
  List<String> args = [];
  String? root;
  if (File(bundled).existsSync()) {
    executable = bundled;
  } else {
    root = _projectRoot();
    if (root == null) {
      throw StateError(
        'The FluxSort engine is missing. Reinstall the desktop bundle, '
        'or set FLUXSORT_ROOT to your development checkout.',
      );
    }
    final venv = Platform.isWindows
        ? p.join(root, '.venv', 'Scripts', 'python.exe')
        : p.join(root, '.venv', 'bin', 'python');
    executable =
        Platform.environment['FLUXSORT_PYTHON'] ??
        (File(venv).existsSync()
            ? venv
            : (Platform.isWindows ? 'python' : 'python3'));
    args = ['-m', 'src.desktop_server'];
  }
  final random = Random.secure();
  final token = List.generate(
    32,
    (_) => random.nextInt(256).toRadixString(16).padLeft(2, '0'),
  ).join();
  Future<Process> launch(String command) => Process.start(
    command,
    args,
    workingDirectory: root,
    environment: {...Platform.environment, 'FLUXSORT_TOKEN': token},
  );
  late final Process process;
  try {
    process = await launch(executable);
  } on ProcessException {
    if (executable != 'python3') rethrow;
    process = await launch('python');
  }
  final ready = Completer<Map<String, dynamic>>();
  // Retain only a bounded, redacted diagnostic tail. Never log the token.
  var stderr = '';
  final errors = process.stderr.transform(utf8.decoder).listen((text) {
    stderr = (stderr + text).replaceAll(token, '[redacted]');
    if (stderr.length > 4096) stderr = stderr.substring(stderr.length - 4096);
  });
  final output = process.stdout
      .transform(utf8.decoder)
      .transform(const LineSplitter())
      .listen(
        (line) {
          if (ready.isCompleted) return;
          try {
            ready.complete(jsonDecode(line) as Map<String, dynamic>);
          } catch (_) {
            ready.completeError(
              StateError('Engine returned an invalid startup response.'),
            );
          }
        },
        onError: (Object error) {
          if (!ready.isCompleted) ready.completeError(error);
        },
        onDone: () {
          if (!ready.isCompleted) {
            ready.completeError(
              StateError('Engine stopped before it was ready. $stderr'),
            );
          }
        },
      );
  var closed = false;
  Future<void> close() async {
    if (closed) return;
    closed = true;
    await process.stdin.close();
    try {
      await process.exitCode.timeout(const Duration(seconds: 3));
    } on TimeoutException {
      process.kill(); // Only the child owned by this connection.
    }
    await output.cancel();
    await errors.cancel();
  }

  try {
    final response = await ready.future.timeout(const Duration(seconds: 20));
    final port = response['port'];
    if (port is! int ||
        port < 1 ||
        port > 65535 ||
        response['version'] != '3.0.0') {
      throw StateError(
        'Incompatible engine startup response. FluxSort requires version 3.0.0.',
      );
    }
    return EngineConnection('http://127.0.0.1:$port/api/desktop', token, close);
  } catch (_) {
    await close();
    rethrow;
  }
}
