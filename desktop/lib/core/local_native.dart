import 'dart:io';
import 'package:flutter/widgets.dart';
import 'package:path/path.dart' as p;

const _formats = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'};

Widget? thumbnail(String path, num size, Widget fallback) {
  if (!_formats.contains(p.extension(path).toLowerCase())) return null;
  // Reading is cheap to skip and slow to undo, so leave huge files alone.
  if (size > 40 * 1024 * 1024) return null;
  return Image.file(
    File(path),
    key: ValueKey(path),
    cacheWidth: 640,
    fit: BoxFit.contain,
    filterQuality: FilterQuality.medium,
    excludeFromSemantics: true,
    errorBuilder: (_, _, _) => fallback,
  );
}

List<String> homeFolders() {
  final env = Platform.environment;
  final home = env[Platform.isWindows ? 'USERPROFILE' : 'HOME'];
  if (home == null || home.isEmpty) return const [];
  final named = <String, String>{};
  if (Platform.isLinux) {
    // Linux translates these folder names, and says so here.
    try {
      final config = env['XDG_CONFIG_HOME'] ?? p.join(home, '.config');
      final lines = File(p.join(config, 'user-dirs.dirs')).readAsLinesSync();
      for (final line in lines) {
        final match = RegExp(r'^XDG_(\w+)_DIR="(.+)"').firstMatch(line.trim());
        if (match != null) {
          named[match[1]!] = match[2]!.replaceFirst(r'$HOME', home);
        }
      }
    } on FileSystemException {
      // Then the usual English names are right.
    }
  }
  final found = <String>{};
  for (final name in const ['Downloads', 'Desktop', 'Documents']) {
    final key = name == 'Downloads' ? 'DOWNLOAD' : name.toUpperCase();
    for (final path in [
      ?named[key],
      p.join(home, name),
      // OneDrive can take these over on Windows.
      if (env['OneDrive'] case final drive?) p.join(drive, name),
    ]) {
      // An unset XDG folder points at the home folder itself.
      if (!p.equals(path, home) && Directory(path).existsSync()) {
        found.add(p.normalize(path));
        break;
      }
    }
  }
  return found.toList();
}
