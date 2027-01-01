import 'package:flutter/material.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import '../core/api.dart';
import '../core/controller.dart';
import '../ui/flow.dart';
import '../ui/text.dart';
import '../ui/theme.dart';
import 'common.dart';

/// Checks what can be restored, shows it, and only then undoes the batch.
Future<void> reviewUndo(
  BuildContext context,
  WorkspaceController c,
  Json batch,
) async {
  if (c.pendingUndo == '${batch['id']}') {
    await c.undo(batch);
    return;
  }
  final preview = await c.previewUndo(batch);
  if (preview == null || !context.mounted) return;
  final ready = objects(preview['ready']);
  final conflicts = objects(preview['conflicts']);
  final approved = await showDialog<bool>(
    context: context,
    builder: (context) {
      final flux = Flux.of(context);
      return AlertDialog(
        title: Text(
          ready.isEmpty
              ? 'These files cannot be put back'
              : 'Put ${count(ready.length, 'file')} back?',
        ),
        content: SizedBox(
          width: 560,
          height: 340,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                conflicts.isEmpty
                    ? 'Each one returns to where it was. Folders FluxSort created are kept.'
                    : '${count(conflicts.length, 'file')} changed or lost ${conflicts.length == 1 ? 'its' : 'their'} old spot, and will be left alone.',
              ),
              const SizedBox(height: 16),
              const Divider(),
              Expanded(
                child: ListView.builder(
                  padding: const EdgeInsets.symmetric(vertical: 8),
                  itemCount: ready.length + conflicts.length,
                  itemBuilder: (_, index) {
                    final conflict = index < conflicts.length;
                    final move = conflict
                        ? conflicts[index]
                        : ready[index - conflicts.length];
                    return Padding(
                      padding: const EdgeInsets.symmetric(vertical: 5),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Padding(
                            padding: const EdgeInsets.only(top: 2, right: 12),
                            child: Icon(
                              conflict
                                  ? LucideIcons.triangleAlert
                                  : LucideIcons.undo2,
                              size: 14,
                              color: conflict ? flux.warn : flux.faint,
                            ),
                          ),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  below(batch['root'], move['source']),
                                  style: Type.body(flux.text),
                                ),
                                Text(
                                  conflict
                                      ? shown(move['error'])
                                      : 'from ${below(batch['root'], move['destination'])}',
                                  style: Type.small(
                                    conflict ? flux.warn : flux.faint,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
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
            autofocus: true,
            onPressed: ready.isEmpty
                ? null
                : () => Navigator.pop(context, true),
            child: const Text('Put them back'),
          ),
        ],
      );
    },
  );
  if (approved == true) await c.undo(batch);
}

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

  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    if (c.batches.isEmpty) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const PageHeader(
            title: 'History',
            detail: TextSpan(text: 'What was moved, and the way back.'),
          ),
          const Divider(),
          Expanded(child: empty(flux)),
        ],
      );
    }
    final wide = pageWidth(context) >= 740;
    final matches = c.batches.where((b) => b['id'] == selected);
    final batch = matches.isNotEmpty
        ? matches.first
        : wide
        ? c.batches.first
        : null;
    if (!wide && batch != null) return detail(flux, batch, back: true);
    final list = ListView.builder(
      padding: const EdgeInsets.symmetric(vertical: 12),
      itemCount: c.batches.length,
      itemBuilder: (_, index) {
        final item = c.batches[index];
        return _BatchRow(
          item,
          selected: wide && item == batch,
          onTap: () => setState(() => selected = '${item['id']}'),
        );
      },
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        PageHeader(
          title: 'History',
          tooltip: shown(c.root),
          detail: TextSpan(
            text:
                '${count(c.batches.length, 'batch', 'batches')} in ${fileName(c.root)}',
          ),
          actions: [
            if (sidebarWidth(context) == 0)
              OutlinedButton(
                onPressed: c.canEdit ? chooseRoot : null,
                child: const Text('Open folder'),
              ),
          ],
        ),
        const Divider(),
        Expanded(
          child: !wide
              ? list
              : Row(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    SizedBox(width: 272, child: list),
                    const VerticalDivider(width: 1),
                    Expanded(child: detail(flux, batch!)),
                  ],
                ),
        ),
      ],
    );
  }

  bool get moving => c.running && !c.scanning;

  Widget empty(Flux flux) => Center(
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 420),
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(
              width: 200,
              height: 84,
              child: FlowArt(neutral: true),
            ),
            const SizedBox(height: 28),
            Text(
              c.root == null
                  ? 'Every move is remembered'
                  : moving
                  ? 'Moving files now'
                  : 'Nothing moved here yet',
              textAlign: TextAlign.center,
              style: Type.title(flux.text),
            ),
            const SizedBox(height: 6),
            Text(
              c.root == null
                  ? 'The record is kept in the folder itself. Choose one to see what moved and put it back.'
                  : moving
                  ? 'This batch shows up here as soon as it is done.'
                  : 'Once you sort ${fileName(c.root)}, each batch shows up here and can be undone.',
              textAlign: TextAlign.center,
              style: Type.body(flux.muted),
            ),
            const SizedBox(height: 20),
            OutlinedButton.icon(
              onPressed: c.canEdit ? chooseRoot : null,
              icon: const Icon(LucideIcons.folderOpen),
              label: Text(
                c.root == null ? 'Choose a folder' : 'Choose another folder',
              ),
            ),
          ],
        ),
      ),
    ),
  );

  Widget detail(Flux flux, Json batch, {bool back = false}) {
    final pending = c.pendingUndo == '${batch['id']}';
    final (state, color) = batchState(batch, flux);
    final edge = pageEdge(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: EdgeInsets.fromLTRB(edge, back ? 12 : 20, edge, 16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (back)
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton.icon(
                    onPressed: () => setState(() => selected = null),
                    icon: const Icon(LucideIcons.arrowLeft),
                    label: const Text('All batches'),
                  ),
                ),
              Wrap(
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                spacing: 20,
                runSpacing: 14,
                children: [
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Semantics(
                        header: true,
                        liveRegion: true,
                        child: Text(
                          headline(batch),
                          style: back
                              ? Type.heading(flux.text)
                              : Type.title(flux.text),
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text.rich(
                        TextSpan(
                          children: [
                            TextSpan(text: when(batch['created_at'])),
                            // The headline already says it when all went well.
                            if (batch['status'] != 'completed' ||
                                const [
                                  'partial',
                                  'conflict',
                                ].contains(batch['undo_status']))
                              TextSpan(
                                text: '   $state',
                                style: Type.body(color),
                              ),
                          ],
                        ),
                        style: Type.body(flux.muted),
                      ),
                    ],
                  ),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      if (canUndo(batch) || pending)
                        FilledButton.icon(
                          onPressed: !c.busy && (c.canEdit || pending)
                              ? () => reviewUndo(context, c, batch)
                              : null,
                          icon: const Icon(LucideIcons.undo2),
                          label: Text(pending ? 'Try again' : 'Put them back'),
                        ),
                    ],
                  ),
                ],
              ),
            ],
          ),
        ),
        const Divider(),
        Expanded(child: BatchFiles(batch)),
      ],
    );
  }
}

class _BatchRow extends StatefulWidget {
  const _BatchRow(this.batch, {required this.selected, required this.onTap});
  final Json batch;
  final bool selected;
  final VoidCallback onTap;
  @override
  State<_BatchRow> createState() => _BatchRowState();
}

class _BatchRowState extends State<_BatchRow> {
  bool hovered = false, focused = false;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final batch = widget.batch;
    final (state, color) = batchState(batch, flux);
    final folders = byFolder(objects(batch['moves']).where(wasMoved).toList());
    final undone = batch['undo_status'] == 'undone';
    return Semantics(
      button: true,
      selected: widget.selected,
      child: FocusableActionDetector(
        mouseCursor: SystemMouseCursors.click,
        onShowHoverHighlight: (on) => setState(() => hovered = on),
        onShowFocusHighlight: (on) => setState(() => focused = on),
        actions: {
          ActivateIntent: CallbackAction<ActivateIntent>(
            onInvoke: (_) => widget.onTap(),
          ),
        },
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: widget.onTap,
          child: Container(
            margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 2),
            padding: const EdgeInsets.fromLTRB(12, 10, 12, 13),
            decoration: BoxDecoration(
              color: widget.selected
                  ? flux.raised
                  : hovered
                  ? flux.raised.withValues(alpha: .5)
                  : null,
              border: Border.all(
                color: focused ? flux.text : Colors.transparent,
              ),
              borderRadius: rounded,
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        when(batch['created_at']),
                        style: Type.strong(flux.text),
                      ),
                    ),
                    Text(state, style: Type.small(color)),
                  ],
                ),
                Text(
                  count(movedCount(batch), 'file'),
                  style: Type.body(flux.muted),
                ),
                if (folders.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  FlowStrip([
                    for (final MapEntry(:key, :value) in folders.entries)
                      (flux.category(key), value.length),
                  ], dimmed: undone),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}
