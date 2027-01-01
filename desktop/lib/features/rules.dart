import 'dart:math';
import 'package:flutter/material.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import '../core/api.dart';
import '../core/controller.dart';
import '../ui/text.dart';
import '../ui/theme.dart';
import 'common.dart';

class RulesPage extends StatelessWidget {
  const RulesPage(this.controller, {super.key});
  final WorkspaceController controller;
  Future<void> edit(BuildContext context, [Json? rule]) async {
    final result = await showDialog<Json>(
      context: context,
      builder: (_) => RuleEditor(
        rule: rule,
        categories: strings(controller.settings!['categories']),
      ),
    );
    if (result == null || !controller.canEdit) return;
    final rules = objects(controller.settings!['rules']);
    final index = rules.indexWhere((r) => r['id'] == result['id']);
    if (index < 0) {
      rules.add(result);
    } else {
      rules[index] = result;
    }
    await controller.saveSettings({...controller.settings!, 'rules': rules});
  }

  @override
  Widget build(BuildContext context) {
    final c = controller;
    final rules = objects(c.settings!['rules']);
    void save(List<Json> next) =>
        c.saveSettings({...c.settings!, 'rules': next});
    void reorder(int oldIndex, int newIndex) {
      if (!c.canEdit) return;
      if (newIndex > oldIndex) newIndex--;
      final item = rules.removeAt(oldIndex);
      rules.insert(newIndex, item);
      save(rules);
    }

    return PageList(
      title: 'Rules',
      detail: rules.isEmpty
          ? 'FluxSort already knows common file types. Add a rule when you want something more specific.'
          : 'The first rule that fits a file decides where it goes.',
      actions: [
        FilledButton.icon(
          onPressed: c.canEdit ? () => edit(context) : null,
          icon: const Icon(LucideIcons.plus),
          label: const Text('Add rule'),
        ),
      ],
      children: [
        if (rules.isEmpty)
          _Starters(enabled: c.canEdit, onPick: (rule) => edit(context, rule))
        else
          Panel(
            children: [
              ReorderableListView.builder(
                shrinkWrap: true,
                physics: const NeverScrollableScrollPhysics(),
                buildDefaultDragHandles: false,
                itemCount: rules.length,
                onReorder: reorder,
                proxyDecorator: (child, _, _) => Material(
                  color: Flux.of(context).raised,
                  borderRadius: rounded,
                  child: child,
                ),
                itemBuilder: (context, index) {
                  final rule = rules[index];
                  return _RuleRow(
                    key: ValueKey(rule['id']),
                    rule: rule,
                    index: index,
                    last: index == rules.length - 1,
                    enabled: c.canEdit,
                    onToggle: (value) {
                      rules[index] = {...rule, 'enabled': value};
                      save(rules);
                    },
                    onEdit: () => edit(context, rule),
                    onUp: () => reorder(index, index - 1),
                    onDown: () => reorder(index, index + 2),
                    onRemove: () async {
                      if (await confirm(
                        context,
                        title: 'Remove this rule?',
                        body:
                            '“${shown(rule['name'])}” will no longer apply to new scans. Files it already sorted stay where they are.',
                        action: 'Remove rule',
                      )) {
                        rules.removeAt(index);
                        save(rules);
                      }
                    },
                  );
                },
              ),
            ],
          ),
      ],
    );
  }
}

/// Nothing here yet, so show what a rule is by offering a few.
class _Starters extends StatelessWidget {
  const _Starters({required this.enabled, required this.onPick});
  final bool enabled;
  final ValueChanged<Json> onPick;
  static const examples = <Json>[
    {
      'name': 'Invoices',
      'kind': 'filename',
      'pattern': 'invoice*',
      'category': 'Invoices',
    },
    {
      'name': 'Screenshots',
      'kind': 'filename',
      'pattern': 'screenshot*',
      'category': 'Screenshots',
    },
    {
      'name': 'Installers',
      'kind': 'extension',
      'pattern': '.exe',
      'category': 'Installers',
    },
  ];
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    return Panel(
      title: 'Ideas to start from',
      children: [
        for (final rule in examples)
          Row(
            children: [
              Square(flux.category('${rule['category']}'), filled: false),
              const SizedBox(width: 14),
              Expanded(child: _Sentence(rule)),
              const SizedBox(width: 12),
              Semantics(
                label: '${rule['name']}',
                child: OutlinedButton(
                  onPressed: enabled ? () => onPick(rule) : null,
                  child: const Text('Use'),
                ),
              ),
            ],
          ),
      ],
    );
  }
}

/// A rule read aloud: what it looks for and where those files go.
class _Sentence extends StatelessWidget {
  const _Sentence(this.rule, {this.on = true});
  final Json rule;
  final bool on;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    return Text.rich(
      TextSpan(
        children: [
          TextSpan(
            text: switch (rule['kind']) {
              'extension' => 'Files ending in ',
              'filename' => 'Files named ',
              _ => 'Files with the signature ',
            },
          ),
          TextSpan(
            text: shown(rule['pattern']),
            style: Type.strong(on ? flux.text : flux.faint),
          ),
          const TextSpan(text: ' go to '),
          TextSpan(
            text: shown(rule['category']),
            style: Type.strong(
              on ? flux.category('${rule['category']}') : flux.faint,
            ),
          ),
        ],
      ),
      style: Type.body(on ? flux.muted : flux.faint),
    );
  }
}

class _RuleRow extends StatelessWidget {
  const _RuleRow({
    super.key,
    required this.rule,
    required this.index,
    required this.last,
    required this.enabled,
    required this.onToggle,
    required this.onEdit,
    required this.onUp,
    required this.onDown,
    required this.onRemove,
  });
  final Json rule;
  final int index;
  final bool last, enabled;
  final ValueChanged<bool> onToggle;
  final VoidCallback onEdit, onUp, onDown, onRemove;

  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final name = shown(rule['name']);
    final on = rule['enabled'] == true;
    return Container(
      decoration: BoxDecoration(
        border: index == 0 ? null : Border(top: BorderSide(color: flux.line)),
      ),
      padding: const EdgeInsets.symmetric(vertical: 12),
      child: Row(
        children: [
          ReorderableDragStartListener(
            index: index,
            enabled: enabled,
            child: Tooltip(
              message: 'Drag to reorder',
              child: MouseRegion(
                cursor: SystemMouseCursors.grab,
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(0, 8, 12, 8),
                  child: Icon(LucideIcons.gripVertical, color: flux.faint),
                ),
              ),
            ),
          ),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(name, style: Type.strong(on ? flux.text : flux.faint)),
                const SizedBox(height: 2),
                _Sentence(rule, on: on),
              ],
            ),
          ),
          const SizedBox(width: 12),
          Semantics(
            label: 'Use $name',
            child: Switch(value: on, onChanged: enabled ? onToggle : null),
          ),
          const SizedBox(width: 4),
          MenuAnchor(
            alignmentOffset: const Offset(-120, 4),
            builder: (_, menu, _) => IconButton(
              tooltip: 'More for $name',
              onPressed: enabled
                  ? () => menu.isOpen ? menu.close() : menu.open()
                  : null,
              icon: const Icon(LucideIcons.ellipsis),
            ),
            menuChildren: [
              MenuItemButton(
                leadingIcon: const Icon(LucideIcons.pencil),
                onPressed: onEdit,
                child: const Text('Edit'),
              ),
              MenuItemButton(
                leadingIcon: const Icon(LucideIcons.arrowUp),
                onPressed: index > 0 ? onUp : null,
                child: const Text('Move up'),
              ),
              MenuItemButton(
                leadingIcon: const Icon(LucideIcons.arrowDown),
                onPressed: last ? null : onDown,
                child: const Text('Move down'),
              ),
              MenuItemButton(
                leadingIcon: const Icon(LucideIcons.trash2),
                onPressed: onRemove,
                child: const Text('Remove'),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class RuleEditor extends StatefulWidget {
  const RuleEditor({super.key, this.rule, required this.categories});
  final Json? rule;
  final List<String> categories;
  @override
  State<RuleEditor> createState() => _RuleEditorState();
}

class _RuleEditorState extends State<RuleEditor> {
  final form = GlobalKey<FormState>();
  late final name = TextEditingController(text: widget.rule?['name'] ?? '');
  late final pattern = TextEditingController(
    text: widget.rule?['pattern'] ?? '',
  );
  late String kind = widget.rule?['kind'] ?? 'extension';
  late String? category =
      widget.rule?['category'] ??
      (widget.categories.isEmpty ? null : widget.categories.first);
  @override
  void dispose() {
    name.dispose();
    pattern.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text(widget.rule?['id'] == null ? 'Add rule' : 'Edit rule'),
    content: SizedBox(
      width: 440,
      child: SingleChildScrollView(
        child: Form(
          key: form,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const SizedBox(height: 8), // Room for the floating label.
              TextFormField(
                controller: name,
                autofocus: true,
                decoration: const InputDecoration(labelText: 'Rule name'),
                validator: requiredValue,
              ),
              const SizedBox(height: 16),
              SegmentedButton<String>(
                showSelectedIcon: false,
                segments: const [
                  ButtonSegment(value: 'extension', label: Text('Extension')),
                  ButtonSegment(value: 'filename', label: Text('File name')),
                  ButtonSegment(value: 'signature', label: Text('Signature')),
                ],
                selected: {kind},
                onSelectionChanged: (value) =>
                    setState(() => kind = value.single),
              ),
              const SizedBox(height: 16),
              TextFormField(
                controller: pattern,
                decoration: InputDecoration(
                  labelText: 'Pattern',
                  helperText: kind == 'extension'
                      ? 'For example .pdf'
                      : kind == 'filename'
                      ? 'For example invoice*, where * stands for anything'
                      : 'A format name found inside the file, for example PDF',
                ),
                validator: requiredValue,
              ),
              const SizedBox(height: 16),
              TextFormField(
                initialValue: category,
                maxLength: 100,
                decoration: const InputDecoration(
                  labelText: 'Destination folder',
                  helperText:
                      'An existing folder or a new one, such as Invoices.',
                  helperMaxLines: 2,
                ),
                onChanged: (value) => category = value.trim(),
                validator: requiredValue,
              ),
            ],
          ),
        ),
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Cancel'),
      ),
      FilledButton(
        onPressed: () {
          if (!form.currentState!.validate()) return;
          final id =
              widget.rule?['id'] ??
              List.generate(
                16,
                (_) => Random.secure()
                    .nextInt(256)
                    .toRadixString(16)
                    .padLeft(2, '0'),
              ).join();
          Navigator.pop(context, <String, dynamic>{
            'id': id,
            'name': name.text.trim(),
            'enabled': widget.rule?['enabled'] ?? true,
            'kind': kind,
            'pattern': pattern.text.trim(),
            'category': category,
          });
        },
        child: const Text('Save rule'),
      ),
    ],
  );
  String? requiredValue(String? value) =>
      value == null || value.trim().isEmpty ? 'This field is required.' : null;
}
