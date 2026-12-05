import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import '../core/api.dart';

Future<String?> pickFolder(BuildContext context) async {
  if (!kIsWeb) {
    try {
      return await FilePicker.platform.getDirectoryPath(
        dialogTitle: 'Choose a folder to organize',
      );
    } catch (e) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not open folder picker: $e')),
        );
      }
      return null;
    }
  }
  final text = TextEditingController();
  final result = await showDialog<String>(
    context: context,
    builder: (context) => AlertDialog(
      title: const Text('Developer preview: folder path'),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Text(
              'Enter an absolute folder path on the local engine host. This dialog is only used by the web developer preview.',
            ),
            const SizedBox(height: 16),
            TextField(
              controller: text,
              autofocus: true,
              decoration: const InputDecoration(
                labelText: 'Absolute folder path',
              ),
              onSubmitted: (value) {
                if (value.trim().isNotEmpty) {
                  Navigator.pop(context, value.trim());
                }
              },
            ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Cancel'),
        ),
        FilledButton(
          onPressed: () {
            if (text.text.trim().isNotEmpty) {
              Navigator.pop(context, text.text.trim());
            }
          },
          child: const Text('Choose folder'),
        ),
      ],
    ),
  );
  // Dialog routes animate out after their returned future completes.
  await Future<void>.delayed(const Duration(milliseconds: 300));
  text.dispose();
  return result;
}

Future<bool> confirm(
  BuildContext context, {
  required String title,
  required String body,
  required String action,
}) async =>
    await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(title),
        content: SizedBox(
          width: 440,
          child: SingleChildScrollView(child: Text(body)),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(action),
          ),
        ],
      ),
    ) ??
    false;

class PageHeading extends StatelessWidget {
  const PageHeading(this.title, this.description, {super.key, this.action});
  final String title;
  final String description;
  final Widget? action;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 20),
    child: Wrap(
      alignment: WrapAlignment.spaceBetween,
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: 20,
      runSpacing: 12,
      children: [
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Semantics(
              header: true,
              child: Text(
                title,
                style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
            const SizedBox(height: 4),
            Text(description, style: Theme.of(context).textTheme.bodyMedium),
          ],
        ),
        ?action,
      ],
    ),
  );
}

class OperationResult extends StatelessWidget {
  const OperationResult(this.batch, {super.key});
  final Json batch;
  @override
  Widget build(BuildContext context) {
    final moves = objects(batch['moves']);
    final errors = {
      ...strings(batch['errors']),
      ...strings(batch['undo_errors']),
    }.toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('Operation result', style: Theme.of(context).textTheme.titleLarge),
        const SizedBox(height: 8),
        SelectableText(
          'Status: ${batch['status']} · ${batch['successful_moves'] ?? batch['undone_moves'] ?? 0} successful · ${batch['failed_moves'] ?? 0} failed\n${batch['root'] ?? ''}',
        ),
        if (batch['undo_status'] != null) Text('Undo: ${batch['undo_status']}'),
        if (batch['successful_undos'] != null)
          Text(
            '${batch['successful_undos']} restored · ${batch['failed_undos'] ?? 0} undo conflicts',
          ),
        if (errors.isNotEmpty)
          TextButton.icon(
            icon: const Icon(Icons.error_outline),
            label: Text('View ${errors.length} operation errors'),
            onPressed: () => showDialog<void>(
              context: context,
              builder: (context) => AlertDialog(
                title: const Text('Operation errors'),
                content: SizedBox(
                  width: 540,
                  height: 300,
                  child: ListView.builder(
                    itemCount: errors.length,
                    itemBuilder: (_, i) => Padding(
                      padding: const EdgeInsets.only(bottom: 12),
                      child: SelectableText(errors[i]),
                    ),
                  ),
                ),
                actions: [
                  TextButton(
                    onPressed: () => Navigator.pop(context),
                    child: const Text('Close'),
                  ),
                ],
              ),
            ),
          ),
        const Divider(height: 24),
        Expanded(
          child: ListView.builder(
            itemCount: moves.length,
            itemBuilder: (context, index) {
              final move = moves[index];
              return ListTile(
                isThreeLine: true,
                leading: Icon(
                  move['error'] == null && move['undo_error'] == null
                      ? Icons.task_alt
                      : Icons.error_outline,
                ),
                title: Text('${move['source']}'),
                subtitle: Text(
                  '→ ${move['destination']}\n${move['undo_error'] ?? move['error'] ?? move['undo_status'] ?? move['status']}',
                ),
              );
            },
          ),
        ),
      ],
    );
  }
}
