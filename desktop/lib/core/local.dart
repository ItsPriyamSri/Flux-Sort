import 'local_web.dart' if (dart.library.io) 'local_native.dart' as impl;
import 'package:flutter/widgets.dart';

/// A picture of the file itself, or null when there is nothing safe to show.
Widget? thumbnail(String path, num size, Widget fallback) =>
    impl.thumbnail(path, size, fallback);

/// The folders that tend to fill up, where this computer has them.
List<String> homeFolders() => impl.homeFolders();
