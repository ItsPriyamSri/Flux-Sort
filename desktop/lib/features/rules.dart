import 'dart:math';
import 'package:flutter/material.dart';
import '../core/api.dart';
import '../core/controller.dart';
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

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        PageHeading(
          'Rules',
          'Ordered overrides for your next scan.',
          action: FilledButton.icon(
            onPressed: c.canEdit ? () => edit(context) : null,
            icon: const Icon(Icons.add),
            label: const Text('Add rule'),
          ),
        ),
        const Text('Rules run in order. Move a rule up to give it priority.'),
        const SizedBox(height: 16),
        Expanded(
          child: rules.isEmpty
              ? const Center(
                  child: Text(
                    'No custom rules. Built-in classification is still active.',
                  ),
                )
              : ReorderableListView.builder(
                  buildDefaultDragHandles: false,
                  itemCount: rules.length,
                  onReorder: reorder,
                  itemBuilder: (context, index) {
                    final rule = rules[index];
                    return Card(
                      key: ValueKey(rule['id']),
                      elevation: 0,
                      margin: const EdgeInsets.only(bottom: 8),
                      child: Padding(
                        padding: const EdgeInsets.all(12),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              children: [
                                if (c.canEdit)
                                  ReorderableDragStartListener(
                                    index: index,
                                    child: const Tooltip(
                                      message: 'Drag to reorder',
                                      child: Padding(
                                        padding: EdgeInsets.all(8),
                                        child: Icon(Icons.drag_indicator),
                                      ),
                                    ),
                                  ),
                                Expanded(
                                  child: Text(
                                    '${index + 1}. ${rule['name']}',
                                    style: Theme.of(
                                      context,
                                    ).textTheme.titleMedium,
                                  ),
                                ),
                                Semantics(
                                  label: 'Enable ${rule['name']}',
                                  child: Switch(
                                    value: rule['enabled'] == true,
                                    onChanged: c.canEdit
                                        ? (value) {
                                            rules[index] = {
                                              ...rule,
                                              'enabled': value,
                                            };
                                            save(rules);
                                          }
                                        : null,
                                  ),
                                ),
                              ],
                            ),
                            Padding(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 8,
                              ),
                              child: Text(
                                '${rule['kind']}: ${rule['pattern']} → ${rule['category']}',
                              ),
                            ),
                            Wrap(
                              spacing: 4,
                              children: [
                                TextButton.icon(
                                  onPressed: c.canEdit
                                      ? () => edit(context, rule)
                                      : null,
                                  icon: const Icon(
                                    Icons.edit_outlined,
                                    size: 18,
                                  ),
                                  label: const Text('Edit'),
                                ),
                                IconButton(
                                  tooltip: 'Move ${rule['name']} up',
                                  onPressed: c.canEdit && index > 0
                                      ? () => reorder(index, index - 1)
                                      : null,
                                  icon: const Icon(
                                    Icons.arrow_upward,
                                    size: 18,
                                  ),
                                ),
                                IconButton(
                                  tooltip: 'Move ${rule['name']} down',
                                  onPressed:
                                      c.canEdit && index < rules.length - 1
                                      ? () => reorder(index, index + 2)
                                      : null,
                                  icon: const Icon(
                                    Icons.arrow_downward,
                                    size: 18,
                                  ),
                                ),
                                TextButton(
                                  onPressed: c.canEdit
                                      ? () async {
                                          if (await confirm(
                                            context,
                                            title: 'Remove rule?',
                                            body:
                                                'Remove “${rule['name']}”? Existing previews will not change.',
                                            action: 'Remove',
                                          )) {
                                            rules.removeAt(index);
                                            save(rules);
                                          }
                                        }
                                      : null,
                                  child: const Text('Remove'),
                                ),
                              ],
                            ),
                          ],
                        ),
                      ),
                    );
                  },
                ),
        ),
      ],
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
    title: Text(widget.rule == null ? 'Add rule' : 'Edit rule'),
    content: SizedBox(
      width: 440,
      child: SingleChildScrollView(
        child: Form(
          key: form,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextFormField(
                controller: name,
                autofocus: true,
                decoration: const InputDecoration(labelText: 'Rule name'),
                validator: requiredValue,
              ),
              const SizedBox(height: 16),
              DropdownButtonFormField<String>(
                initialValue: kind,
                decoration: const InputDecoration(labelText: 'Match using'),
                items: const [
                  DropdownMenuItem(
                    value: 'extension',
                    child: Text('Extension'),
                  ),
                  DropdownMenuItem(value: 'filename', child: Text('Filename')),
                  DropdownMenuItem(
                    value: 'signature',
                    child: Text('Signature'),
                  ),
                ],
                onChanged: (value) => setState(() => kind = value!),
              ),
              const SizedBox(height: 16),
              TextFormField(
                controller: pattern,
                decoration: InputDecoration(
                  labelText: 'Pattern',
                  helperText: kind == 'extension'
                      ? 'Example: .pdf'
                      : kind == 'filename'
                      ? 'Filename pattern, for example invoice*'
                      : 'Signature identifier recognized by the engine',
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
                      'Use a category or a custom name, such as Invoices.',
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
