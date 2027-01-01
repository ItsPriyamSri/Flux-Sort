import 'package:flutter/material.dart';
import '../core/controller.dart';
import '../ui/theme.dart';
import 'common.dart';

class SettingsPage extends StatelessWidget {
  const SettingsPage(this.controller, {super.key});
  final WorkspaceController controller;

  @override
  Widget build(BuildContext context) {
    final c = controller;
    final s = c.settings!;
    void change(String key, dynamic value) =>
        c.saveSettings({...s, key: value});

    Widget choice(String key, Map<String, String> options) =>
        SegmentedButton<String>(
          showSelectedIcon: false,
          segments: [
            for (final MapEntry(key: value, value: label) in options.entries)
              ButtonSegment(value: value, label: Text(label)),
          ],
          selected: {'${s[key]}'},
          onSelectionChanged: c.canEdit ? (v) => change(key, v.single) : null,
        );
    Widget toggle(String key, String label) => Semantics(
      label: label,
      child: Switch(
        value: s[key] == true,
        onChanged: c.canEdit ? (v) => change(key, v) : null,
      ),
    );

    return PageList(
      title: 'Settings',
      detail:
          'Saved as you change them, for your next scan. The terminal app uses the same ones.',
      children: [
        Panel(
          title: 'Sorting',
          children: [
            _Setting(
              'Folders',
              s['preset'] == 'detailed'
                  ? 'Many specific ones, such as Ebooks, Fonts and Data.'
                  : 'A few broad ones, such as Documents and Images.',
              choice('preset', const {
                'simple': 'Simple',
                'detailed': 'Detailed',
              }),
            ),
            _Setting(
              'When a name is taken',
              s['conflicts'] == 'skip'
                  ? 'The file stays where it is. Nothing is ever overwritten.'
                  : 'The file gets a number after its name. Nothing is ever overwritten.',
              choice('conflicts', const {
                'rename': 'Keep both',
                'skip': 'Leave it',
              }),
            ),
          ],
        ),
        const SizedBox(height: 28),
        Panel(
          title: 'What gets scanned',
          children: [
            _Setting(
              'Look inside subfolders',
              'Files in subfolders are sorted too, out of the folders they are in now.',
              toggle('recursive', 'Look inside subfolders'),
            ),
            _Setting(
              'Include hidden files',
              'These often belong to other programs.',
              toggle('include_hidden', 'Include hidden files'),
            ),
          ],
        ),
        const SizedBox(height: 28),
        Panel(
          title: 'Appearance',
          children: [
            _Setting(
              'Theme',
              'Follows your computer unless you choose.',
              choice('theme', const {
                'system': 'Automatic',
                'light': 'Light',
                'dark': 'Dark',
              }),
            ),
          ],
        ),
      ],
    );
  }
}

class _Setting extends StatelessWidget {
  const _Setting(this.label, this.help, this.control);
  final String label, help;
  final Widget control;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final words = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: Type.strong(flux.text)),
        const SizedBox(height: 2),
        Text(help, style: Type.body(flux.muted)),
      ],
    );
    return pageWidth(context) < 620 && control is! Semantics
        ? Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [words, const SizedBox(height: 12), control],
          )
        : Row(
            children: [
              Expanded(child: words),
              const SizedBox(width: 24),
              control,
            ],
          );
  }
}
