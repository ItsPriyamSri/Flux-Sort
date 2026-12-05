import 'package:flutter/material.dart';
import '../core/controller.dart';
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
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const PageHeading(
          'Settings',
          'Defaults for your next scan. Saved automatically.',
        ),
        Expanded(
          child: ListView(
            children: [
              Text(
                'Organization',
                style: Theme.of(context).textTheme.titleMedium,
              ),
              const SizedBox(height: 16),
              DropdownButtonFormField<String>(
                isExpanded: true,
                key: ValueKey('preset-${s['preset']}-${c.busy}'),
                initialValue: s['preset'],
                decoration: const InputDecoration(labelText: 'Category preset'),
                items: const [
                  DropdownMenuItem(value: 'simple', child: Text('Simple')),
                  DropdownMenuItem(value: 'detailed', child: Text('Detailed')),
                ],
                onChanged: c.canEdit ? (v) => change('preset', v) : null,
              ),
              const SizedBox(height: 12),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Include hidden files'),
                subtitle: const Text('Hidden files are excluded by default.'),
                value: s['include_hidden'] == true,
                onChanged: c.canEdit
                    ? (v) => change('include_hidden', v)
                    : null,
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Scan subfolders'),
                subtitle: const Text(
                  'Opt in to recursive scanning. Review destinations carefully.',
                ),
                value: s['recursive'] == true,
                onChanged: c.canEdit ? (v) => change('recursive', v) : null,
              ),
              const SizedBox(height: 12),
              DropdownButtonFormField<String>(
                isExpanded: true,
                key: ValueKey('conflicts-${s['conflicts']}-${c.busy}'),
                initialValue: s['conflicts'],
                decoration: const InputDecoration(
                  labelText: 'When a destination already exists',
                ),
                items: const [
                  DropdownMenuItem(
                    value: 'rename',
                    child: Text('Rename incoming file'),
                  ),
                  DropdownMenuItem(
                    value: 'skip',
                    child: Text('Skip and leave in place'),
                  ),
                ],
                onChanged: c.canEdit ? (v) => change('conflicts', v) : null,
              ),
              const SizedBox(height: 32),
              const Divider(),
              const SizedBox(height: 20),
              Text(
                'Appearance',
                style: Theme.of(context).textTheme.titleMedium,
              ),
              const SizedBox(height: 16),
              DropdownButtonFormField<String>(
                isExpanded: true,
                key: ValueKey('theme-${s['theme']}-${c.busy}'),
                initialValue: s['theme'],
                decoration: const InputDecoration(labelText: 'Theme'),
                items: const [
                  DropdownMenuItem(
                    value: 'system',
                    child: Text('Use system setting'),
                  ),
                  DropdownMenuItem(value: 'light', child: Text('Light')),
                  DropdownMenuItem(value: 'dark', child: Text('Dark')),
                ],
                onChanged: c.canEdit ? (v) => change('theme', v) : null,
              ),
              const SizedBox(height: 24),
              const Text(
                'Existing previews keep their scan settings. Scan again to use changed defaults.',
              ),
            ],
          ),
        ),
      ],
    );
  }
}
