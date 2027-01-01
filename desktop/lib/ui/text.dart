import 'package:path/path.dart' as p;

final _unsafe = RegExp('[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]');

/// File names are untrusted: a bidi override can disguise an extension.
String shown(Object? value) => '$value'.replaceAll(_unsafe, '\uFFFD');

String bytes(num value) {
  var amount = value.toDouble();
  for (final unit in ['B', 'KB', 'MB', 'GB']) {
    if (amount < 1000) {
      return '${amount.toStringAsFixed(unit == 'B' || amount >= 100 ? 0 : 1)} $unit';
    }
    amount /= 1024;
  }
  return '${amount.toStringAsFixed(1)} TB';
}

String grouped(num value) =>
    '$value'.replaceAllMapped(RegExp(r'\B(?=(\d{3})+$)'), (_) => ',');

String count(num number, String noun, [String? plural]) =>
    '${grouped(number)} ${number == 1 ? noun : plural ?? '${noun}s'}';

const _months = [
  'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', //
  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
];

String date(DateTime value, {DateTime? now}) {
  final moment = value.toLocal();
  final today = now ?? DateTime.now();
  final days = DateTime.utc(
    today.year,
    today.month,
    today.day,
  ).difference(DateTime.utc(moment.year, moment.month, moment.day)).inDays;
  return switch (days) {
    0 => 'Today',
    1 => 'Yesterday',
    _ => '${moment.day} ${_months[moment.month - 1]} ${moment.year}',
  };
}

String when(Object? stamp, {DateTime? now}) {
  final moment = DateTime.tryParse('$stamp')?.toLocal();
  if (moment == null) return 'Unknown date';
  String two(int value) => '$value'.padLeft(2, '0');
  return '${date(moment, now: now)}, ${two(moment.hour)}:${two(moment.minute)}';
}

String fileName(Object? path) => shown(p.basename('$path'));

/// The path below [root], or the whole path when it is somewhere else.
String below(Object? root, Object? path) {
  final base = '$root', full = '$path';
  if (full.length > base.length + 1 && full.startsWith(base)) {
    final rest = full.substring(base.length);
    if (rest.startsWith('/') || rest.startsWith(r'\')) {
      return shown(rest.substring(1));
    }
    if (base.endsWith('/') || base.endsWith(r'\')) return shown(rest);
  }
  return shown(full);
}

/// The last two parts: the folder's own name matters more than its ancestors.
String shortPath(String path) {
  final parts = path.split(RegExp(r'[/\\]')).where((e) => e.isNotEmpty);
  if (parts.length <= 2) return shown(path);
  return shown(parts.skip(parts.length - 2).join(p.separator));
}

String extensionOf(Object? path) {
  final dot = p.extension('$path');
  final text = shown(dot.startsWith('.') ? dot.substring(1) : dot);
  return text.length > 5 ? '' : text.toUpperCase();
}
