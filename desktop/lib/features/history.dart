import 'package:flutter/material.dart';
import '../core/api.dart';
import '../core/controller.dart';
import 'common.dart';

class HistoryPage extends StatefulWidget {
  const HistoryPage(this.controller, {super.key});
  final WorkspaceController controller;
  @override
  State<HistoryPage> createState() => _HistoryPageState();
}

class _HistoryPageState extends State<HistoryPage> {
  String? selected;
  WorkspaceController get c => widget.controller;
  Future<void> chooseRoot() async {
    final directory = await pickFolder(context);
    if (directory != null) {
      setState(() => selected = null);
      await c.loadHistory(directory);
    }
  }

  Future<void> undo(Json batch) async {
    if (c.pendingUndo == '${batch['id']}') {
      await c.undo(batch);
      return;
    }
    final preview = await c.previewUndo(batch);
    if (preview == null || !mounted) return;
    final ready = objects(preview['ready']);
    final conflicts = objects(preview['conflicts']);
    final approved = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Review undo'),
        content: SizedBox(
          width: 560,
          height: 320,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                '${ready.length} files can return to their original location. ${conflicts.length} conflicts will be left untouched.',
              ),
              const SizedBox(height: 16),
              Expanded(
                child: ListView.builder(
                  itemCount: ready.length + conflicts.length,
                  itemBuilder: (_, index) {
                    final conflict = index >= ready.length;
                    final move = conflict
                        ? conflicts[index - ready.length]
                        : ready[index];
                    return ListTile(
                      contentPadding: EdgeInsets.zero,
                      leading: Icon(
                        conflict ? Icons.warning_amber : Icons.undo,
                      ),
                      title: Text('Current: ${move['destination']}'),
                      subtitle: Text(
                        'Restore to: ${move['source']}${conflict ? '\n${move['error']}' : ''}',
                      ),
                    );
                  },
                ),
              ),
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: ready.isEmpty
                ? null
                : () => Navigator.pop(context, true),
            child: const Text('Confirm undo'),
          ),
        ],
      ),
    );
    if (approved == true) await c.undo(batch);
  }

  @override
  Widget build(BuildContext context) {
    final matches = c.batches.where((b) => b['id'] == selected);
    final batch = matches.isEmpty ? null : matches.first;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        PageHeading(
          'History',
          'Review past batches and safely undo moves.',
          action: OutlinedButton.icon(
            onPressed: c.canEdit ? chooseRoot : null,
            icon: const Icon(Icons.folder_open, size: 18),
            label: const Text('Choose folder'),
          ),
        ),
        if (c.root != null)
          Row(
            children: [
              Expanded(child: SelectableText(c.root!)),
              IconButton(
                tooltip: 'Refresh history',
                onPressed: c.canEdit ? () => c.loadHistory(c.root!) : null,
                icon: const Icon(Icons.refresh),
              ),
            ],
          ),
        if (batch != null) ...[
          Wrap(
            spacing: 12,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              TextButton.icon(
                onPressed: () => setState(() => selected = null),
                icon: const Icon(Icons.arrow_back),
                label: const Text('All batches'),
              ),
              FilledButton.tonalIcon(
                onPressed:
                    !c.busy &&
                        (c.canEdit || c.pendingUndo == '${batch['id']}') &&
                        !['completed', 'undone'].contains(batch['undo_status'])
                    ? () => undo(batch)
                    : null,
                icon: const Icon(Icons.undo),
                label: Text(
                  c.pendingUndo == '${batch['id']}'
                      ? 'Retry undo'
                      : 'Review undo',
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          Expanded(child: OperationResult(batch)),
        ] else if (c.batches.isEmpty)
          Expanded(
            child: Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.history, size: 40),
                  const SizedBox(height: 16),
                  Text(
                    c.root == null
                        ? 'Choose a folder to see its history.'
                        : 'No batches loaded for this folder.',
                  ),
                  const SizedBox(height: 16),
                  FilledButton(
                    onPressed: c.canEdit
                        ? () {
                            if (c.root == null) {
                              chooseRoot();
                            } else {
                              c.loadHistory(c.root!);
                            }
                          }
                        : null,
                    child: Text(
                      c.root == null ? 'Choose a folder' : 'Load history',
                    ),
                  ),
                ],
              ),
            ),
          )
        else
          Expanded(
            child: ListView.builder(
              itemCount: c.batches.length,
              itemBuilder: (context, index) {
                final item = c.batches[index];
                return Card(
                  elevation: 0,
                  child: ListTile(
                    leading: const Icon(Icons.folder_copy_outlined),
                    title: Text('${item['created_at']}'),
                    subtitle: Text(
                      '${item['successful_moves'] ?? 0} moved · ${item['failed_moves'] ?? 0} failed · ${item['status']}\nUndo: ${item['undo_status'] ?? 'available'}',
                    ),
                    trailing: const Icon(Icons.chevron_right),
                    onTap: () => setState(() => selected = '${item['id']}'),
                  ),
                );
              },
            ),
          ),
      ],
    );
  }
}
