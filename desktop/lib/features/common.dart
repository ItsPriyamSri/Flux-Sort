import 'package:file_picker/file_picker.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import '../core/api.dart';
import '../ui/text.dart';
import '../ui/theme.dart';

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
            autofocus: true,
            onPressed: () => Navigator.pop(context, true),
            child: Text(action),
          ),
        ],
      ),
    ) ??
    false;

Future<void> showMessages(
  BuildContext context,
  String title,
  List<String> messages,
) => showDialog<void>(
  context: context,
  builder: (context) => AlertDialog(
    title: Text(title),
    content: SizedBox(
      width: 540,
      height: 300,
      child: ListView.separated(
        itemCount: messages.length,
        separatorBuilder: (_, _) => const Divider(height: 20),
        itemBuilder: (_, i) => SelectableText(shown(messages[i])),
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Close'),
      ),
    ],
  ),
);

/// A square that means the same everywhere: filled moves, hollow stays.
class Square extends StatelessWidget {
  const Square(this.color, {super.key, this.filled = true, this.size = 10});
  final Color color;
  final bool filled;
  final double size;
  @override
  Widget build(BuildContext context) => AnimatedContainer(
    duration: const Duration(milliseconds: 120),
    width: size,
    height: size,
    decoration: BoxDecoration(
      color: filled ? color : color.withValues(alpha: 0),
      border: Border.all(color: color, width: 1.5),
      borderRadius: const BorderRadius.all(Radius.circular(2)),
    ),
  );
}

/// Every page starts here: what it is on the left, what you can do on the
/// right, always in the same spot.
class PageHeader extends StatelessWidget {
  const PageHeader({
    super.key,
    required this.title,
    this.tooltip,
    this.detail,
    this.actions = const [],
  });
  final String title;
  final String? tooltip;
  final InlineSpan? detail;
  final List<Widget> actions;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final heading = Semantics(
      header: true,
      liveRegion: true,
      child: Text(
        title,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: Type.heading(flux.text),
      ),
    );
    return Padding(
      padding: EdgeInsets.fromLTRB(
        pageEdge(context),
        20,
        pageEdge(context),
        16,
      ),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 50),
        child: Row(
          children: [
            Expanded(
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  tooltip == null
                      ? heading
                      : Tooltip(message: tooltip, child: heading),
                  if (detail != null) ...[
                    const SizedBox(height: 2),
                    Text.rich(
                      detail!,
                      maxLines: pageWidth(context) < 620 ? 3 : 2,
                      overflow: TextOverflow.ellipsis,
                      style: Type.body(flux.muted),
                    ),
                  ],
                ],
              ),
            ),
            for (final action in actions) ...[const SizedBox(width: 8), action],
          ],
        ),
      ),
    );
  }
}

/// How much of the window the sidebar takes: all, icons only, or none.
double sidebarWidth(BuildContext context) =>
    switch (MediaQuery.sizeOf(context).width) {
      < 700 => 0,
      < 960 => 64,
      _ => 216,
    };
double pageWidth(BuildContext context) =>
    MediaQuery.sizeOf(context).width - sidebarWidth(context);
double pageEdge(BuildContext context) => pageWidth(context) < 620 ? 16 : 28;

/// A page of words and controls, kept to a measure the eye can cross.
class PageList extends StatelessWidget {
  const PageList({
    super.key,
    required this.title,
    required this.detail,
    this.actions = const [],
    required this.children,
  });
  final String title, detail;
  final List<Widget> actions;
  final List<Widget> children;
  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      PageHeader(
        title: title,
        detail: TextSpan(text: detail),
        actions: actions,
      ),
      const Divider(),
      Expanded(
        child: SingleChildScrollView(
          padding: EdgeInsets.fromLTRB(
            pageEdge(context),
            24,
            pageEdge(context),
            32,
          ),
          child: Align(
            alignment: Alignment.topLeft,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 980),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: children,
              ),
            ),
          ),
        ),
      ),
    ],
  );
}

/// Rows that belong together, on one quiet surface.
class Panel extends StatelessWidget {
  const Panel({super.key, this.title, required this.children});
  final String? title;
  final List<Widget> children;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (title != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Semantics(
              header: true,
              child: Text(title!, style: Type.strong(flux.muted)),
            ),
          ),
        DecoratedBox(
          decoration: BoxDecoration(
            color: flux.ground,
            border: Border.all(color: flux.line),
            borderRadius: const BorderRadius.all(Radius.circular(8)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final (index, child) in children.indexed) ...[
                if (index > 0) const Divider(),
                Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 18,
                    vertical: 14,
                  ),
                  child: child,
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }
}

/// What is wrong and, when there is one, the button that fixes it.
class ErrorBanner extends StatelessWidget {
  const ErrorBanner(this.message, {super.key, this.action, this.onDismiss});
  final String message;
  final Widget? action;
  final VoidCallback? onDismiss;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    return Semantics(
      liveRegion: true,
      child: Container(
        color: Color.alphaBlend(flux.bad.withValues(alpha: .14), flux.ground),
        padding: const EdgeInsets.fromLTRB(20, 8, 12, 8),
        child: Row(
          children: [
            Icon(LucideIcons.circleAlert, color: flux.bad),
            const SizedBox(width: 12),
            Expanded(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 96),
                child: SingleChildScrollView(
                  child: SelectableText(
                    shown(message),
                    style: Type.body(flux.text),
                  ),
                ),
              ),
            ),
            const SizedBox(width: 12),
            ?action,
            if (onDismiss != null)
              IconButton(
                tooltip: 'Dismiss',
                onPressed: onDismiss,
                icon: const Icon(LucideIcons.x),
              ),
          ],
        ),
      ),
    );
  }
}

/// A plain word for what happened to a batch, and the colour for it.
(String, Color) batchState(Json batch, Flux flux) => switch (batch) {
  {'undo_status': 'undone'} => ('Put back', flux.faint),
  {'undo_status': 'partial' || 'conflict'} => ('Partly put back', flux.warn),
  {'status': 'completed'} => ('Moved', flux.good),
  {'status': 'partial'} => ('Partly moved', flux.warn),
  {'status': 'cancelled'} => ('Stopped early', flux.warn),
  {'status': 'failed'} => ('Nothing moved', flux.bad),
  {'status': 'legacy'} => ('Older version', flux.faint),
  _ => ('Needs attention', flux.bad),
};

bool wasMoved(Json move) =>
    const ['completed', 'legacy'].contains(move['status']);

/// Left alone because the person stopped the batch: not a failure.
bool wasStopped(Json move) => move['status'] == 'cancelled';

/// Batches from older versions only carry their count in the moves.
num movedCount(Json batch) {
  final moves = objects(batch['moves']);
  return moves.isEmpty
      ? batch['successful_moves'] as num? ?? 0
      : moves.where(wasMoved).length;
}

bool canUndo(Json batch) {
  if (batch['undo_status'] == 'undone') return false;
  return movedCount(batch) > 0 ||
      // Interrupted halfway, so the engine has to look before it knows.
      objects(batch['moves']).any((m) => m['status'] == 'recovery_conflict');
}

String headline(Json batch) {
  final moved = movedCount(batch);
  if (const ['undone', 'partial', 'conflict'].contains(batch['undo_status'])) {
    final back = batch['successful_undos'] as num? ?? moved;
    return '${count(back, 'file')} put back';
  }
  return moved == 0 ? 'Nothing was moved' : '${count(moved, 'file')} moved';
}

/// Files by folder, fullest folder first, as the flow shows them.
Map<String, List<Json>> byFolder(List<Json> moves) {
  final folders = <String, List<Json>>{};
  for (final move in moves) {
    (folders['${move['category']}'] ??= []).add(move);
  }
  final names = folders.keys.toList()
    ..sort((a, b) {
      final order = folders[b]!.length.compareTo(folders[a]!.length);
      return order != 0 ? order : a.compareTo(b);
    });
  return {for (final name in names) name: folders[name]!};
}

/// Why a file is not where it should be, or null when all is well.
String? moveProblem(Json move) {
  final reason =
      move['undo_error'] ??
      (wasMoved(move) || wasStopped(move)
          ? null
          : move['error'] ?? 'This move did not finish.');
  if (reason == null) return null;
  // "[Errno 2] No such file or directory: 'a.pdf'" repeats the name above it.
  final system = RegExp(
    r'^\[(?:Errno|WinError) \d+\] ([^:]+)',
  ).firstMatch('$reason');
  return system == null ? '$reason' : '${system[1]}.';
}

/// What a batch did, file by file, with anything that failed first.
class BatchFiles extends StatelessWidget {
  const BatchFiles(this.batch, {super.key});
  final Json batch;
  static const _grid = SliverGridDelegateWithMaxCrossAxisExtent(
    maxCrossAxisExtent: 300,
    mainAxisExtent: 30,
    crossAxisSpacing: 24,
  );
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final moves = objects(batch['moves']);
    final failed = moves.where((m) => moveProblem(m) != null).toList();
    final folders = byFolder(
      moves.where((m) => wasMoved(m) && moveProblem(m) == null).toList(),
    );
    final stopped = moves.where(wasStopped).toList();
    final edge = EdgeInsets.symmetric(horizontal: pageEdge(context));
    Widget heading(String label, int files, Color color) => PinnedHeaderSliver(
      child: Container(
        color: flux.panel,
        height: 38,
        padding: edge,
        child: Row(
          children: [
            Text(shown(label), style: Type.strong(color)),
            const SizedBox(width: 8),
            Text(grouped(files), style: Type.body(flux.faint)),
          ],
        ),
      ),
    );
    return CustomScrollView(
      slivers: [
        if (failed.isNotEmpty)
          SliverMainAxisGroup(
            slivers: [
              heading('Needs attention', failed.length, flux.bad),
              SliverList.builder(
                itemCount: failed.length,
                itemBuilder: (_, i) => Padding(
                  padding: edge + const EdgeInsets.only(bottom: 10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        fileName(failed[i]['source']),
                        style: Type.body(flux.text),
                      ),
                      Text(
                        shown(moveProblem(failed[i])),
                        style: Type.small(flux.muted),
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        for (final MapEntry(:key, :value) in folders.entries)
          SliverMainAxisGroup(
            slivers: [
              heading(key, value.length, flux.category(key)),
              SliverPadding(
                padding: edge,
                sliver: SliverGrid.builder(
                  gridDelegate: _grid,
                  itemCount: value.length,
                  itemBuilder: (_, i) {
                    final move = value[i];
                    final back = move['undo_status'] == 'undone';
                    final before = below(batch['root'], move['source']);
                    final name = back ? before : fileName(move['destination']);
                    return Tooltip(
                      message: before == name ? name : '$name, was $before',
                      child: Row(
                        children: [
                          Square(flux.category(key), filled: !back),
                          const SizedBox(width: 12),
                          Flexible(
                            child: Text(
                              name,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: Type.body(flux.text),
                            ),
                          ),
                          if (before != name) ...[
                            const SizedBox(width: 12),
                            Flexible(
                              child: Text(
                                'was $before',
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: Type.small(flux.faint),
                              ),
                            ),
                          ],
                        ],
                      ),
                    );
                  },
                ),
              ),
              const SliverToBoxAdapter(child: SizedBox(height: 14)),
            ],
          ),
        if (stopped.isNotEmpty)
          SliverMainAxisGroup(
            slivers: [
              heading(
                'Not reached before you stopped',
                stopped.length,
                flux.muted,
              ),
              SliverPadding(
                padding: edge,
                sliver: SliverGrid.builder(
                  gridDelegate: _grid,
                  itemCount: stopped.length,
                  itemBuilder: (_, i) => Row(
                    children: [
                      Square(flux.faint, filled: false),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Text(
                          below(batch['root'], stopped[i]['source']),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: Type.body(flux.muted),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        const SliverToBoxAdapter(child: SizedBox(height: 24)),
      ],
    );
  }
}
