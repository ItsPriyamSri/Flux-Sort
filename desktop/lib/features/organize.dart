import 'package:desktop_drop/desktop_drop.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import '../core/api.dart';
import '../core/controller.dart';
import '../ui/flow.dart';
import '../ui/text.dart';
import '../ui/theme.dart';
import 'common.dart';
import 'history.dart';
import 'inspector.dart';

const _review = 'review', _stay = 'stay';
const _rowHeight = 34.0, _headHeight = 38.0;

/// Starts a scan, asking first only when that would discard choices.
Future<void> scanFolder(
  BuildContext context,
  WorkspaceController c, [
  String? directory,
]) async {
  final chosen = directory ?? await pickFolder(context);
  if (chosen == null || !context.mounted) return;
  if (c.plan != null &&
      c.edited &&
      !await confirm(
        context,
        title: 'Replace your changes?',
        body:
            'You have changed this plan by hand. A new scan starts over. Scanning never moves files.',
        action: 'Scan folder',
      )) {
    return;
  }
  await c.scan(chosen);
}

class _Section {
  const _Section(this.id, this.label, this.files);
  final String id;
  final String label;
  final List<Json> files;
}

/// A plan worked out for drawing, so that hovering does not regroup 10,000 files.
class _View {
  _View(this.plan, Flux flux) : moves = objects(plan['moves']) {
    final folders = <String, int>{};
    var waiting = 0, staying = 0;
    for (final move in moves) {
      switch (move['action']) {
        case 'move':
          folders.update(
            '${move['category']}',
            (n) => n + 1,
            ifAbsent: () => 1,
          );
          weight += (move['snapshot'] as Map?)?['size'] as num? ?? 0;
        case 'review':
          waiting++;
        default:
          staying++;
      }
    }
    final names = folders.keys.toList()
      ..sort((a, b) {
        final order = folders[b]!.compareTo(folders[a]!);
        return order != 0 ? order : a.compareTo(b);
      });
    groups = [
      for (final name in names)
        FlowGroup(
          'to:$name',
          name,
          flux.category(name),
          folders[name]!,
          FlowKind.move,
        ),
      if (waiting > 0)
        FlowGroup(_review, 'Your call', flux.text, waiting, FlowKind.review),
      if (staying > 0)
        FlowGroup(_stay, 'Staying', flux.faint, staying, FlowKind.stay),
    ];
    final index = {for (final (i, group) in groups.indexed) group.id: i};
    order = [for (final move in moves) index[groupOf(move)]!];
  }

  final Json plan;
  final List<Json> moves;
  late final List<FlowGroup> groups;
  late final List<int> order;
  num weight = 0;

  static String groupOf(Json move) => switch (move['action']) {
    'move' => 'to:${move['category']}',
    'review' => _review,
    _ => _stay,
  };

  /// Files left out of the plan keep their place under their folder, so
  /// nothing jumps when you change your mind.
  List<_Section> sections(Set<String> only, String search) {
    final needle = search.trim().toLowerCase();
    final waiting = <Json>[];
    final folders = <String, List<Json>>{};
    for (final move in moves) {
      if (only.isNotEmpty && !only.contains(groupOf(move))) continue;
      if (needle.isNotEmpty &&
          !'${below(plan['root'], move['source'])} ${move['category']} ${move['reason']}'
              .toLowerCase()
              .contains(needle)) {
        continue;
      }
      if (move['action'] == 'review') {
        waiting.add(move);
      } else {
        (folders['${move['category']}'] ??= []).add(move);
      }
    }
    final rank = {for (final (i, group) in groups.indexed) group.label: i};
    final names = folders.keys.toList()
      ..sort((a, b) => (rank[a] ?? 999).compareTo(rank[b] ?? 999));
    return [
      if (waiting.isNotEmpty) _Section(_review, 'Needs your call', waiting),
      for (final name in names) _Section('to:$name', name, folders[name]!),
    ];
  }
}

class OrganizePage extends StatefulWidget {
  const OrganizePage(this.controller, {super.key});
  final WorkspaceController controller;
  @override
  State<OrganizePage> createState() => _OrganizePageState();
}

class _OrganizePageState extends State<OrganizePage> {
  bool dragging = false;
  Set<String> only = const {};
  String search = '';
  String? selected;
  final collapsed = <String>{};
  final searchController = TextEditingController();
  final searchFocus = FocusNode();
  final listFocus = FocusNode();
  final scroll = ScrollController();
  _View? _view;
  Flux? _viewFlux;
  List<_Section> sections = const [];

  WorkspaceController get c => widget.controller;

  @override
  void dispose() {
    searchController.dispose();
    searchFocus.dispose();
    listFocus.dispose();
    scroll.dispose();
    super.dispose();
  }

  List<Json> get visible => [
    for (final section in sections)
      if (!collapsed.contains(section.id)) ...section.files,
  ];

  Json? get current {
    for (final section in sections) {
      for (final move in section.files) {
        if (move['id'] == selected) return move;
      }
    }
    return null;
  }

  /// Recomputes what is on screen and keeps the selection on something real.
  void prepare(Json plan, Flux flux) {
    if (_view?.plan != plan || _viewFlux != flux) {
      final fresh = _view?.plan['id'] != plan['id'];
      _view = _View(plan, flux);
      _viewFlux = flux;
      if (fresh) {
        only = const {};
        search = '';
        searchController.clear();
        collapsed.clear();
        selected = null;
      }
      // The last file of a filter may just have left it.
      final ids = {for (final group in _view!.groups) group.id};
      only = only.intersection(ids);
    }
    final before = [
      for (final section in sections)
        for (final move in section.files) '${move['id']}',
    ];
    final wasWaiting =
        sections.isNotEmpty &&
        sections.first.id == _review &&
        sections.first.files.any((move) => move['id'] == selected);
    sections = _view!.sections(only, search);
    final files = visible;
    final now = files.where((move) => move['id'] == selected);
    final settled =
        wasWaiting && now.isNotEmpty && now.first['action'] != 'review';
    if (now.isEmpty || settled) {
      // After a decision, go on to the next file that needs one.
      final waiting = files.where((move) => move['action'] == 'review');
      final at = before.indexOf(selected ?? '');
      final next = waiting.where((m) => before.indexOf('${m['id']}') > at);
      selected = next.isNotEmpty
          ? '${next.first['id']}'
          : waiting.isNotEmpty
          ? '${waiting.first['id']}'
          : settled
          ? selected
          : files.isEmpty
          ? null
          : '${files.first['id']}';
    }
  }

  void step(int by) {
    final files = visible;
    if (files.isEmpty) return;
    final at = files.indexWhere((move) => move['id'] == selected);
    final next = (at + by).clamp(0, files.length - 1);
    setState(() => selected = '${files[next]['id']}');
    reveal();
  }

  void reveal() {
    if (!scroll.hasClients) return;
    var offset = 0.0;
    for (final section in sections) {
      if (!collapsed.contains(section.id)) {
        final at = section.files.indexWhere((move) => move['id'] == selected);
        if (at >= 0) {
          final top = offset + at * _rowHeight;
          final bottom = offset + _headHeight + (at + 1) * _rowHeight;
          final view = scroll.position;
          if (view.pixels > top) {
            scroll.jumpTo(top);
          } else if (view.pixels + view.viewportDimension < bottom) {
            scroll.jumpTo(
              (bottom - view.viewportDimension).clamp(0, view.maxScrollExtent),
            );
          }
          return;
        }
        offset += section.files.length * _rowHeight;
      }
      offset += _headHeight;
    }
  }

  void toggle(Json move) {
    if (!c.canEdit || move['action'] == 'review') return;
    final skipped = move['action'] == 'skip';
    c.updateMove(
      '${move['id']}',
      skipped ? 'move' : 'skip',
      skipped ? '${move['category']}' : null,
    );
  }

  void send(String id, String action, String? category) {
    if (c.canEdit) c.updateMove(id, action, category);
  }

  bool get canApply =>
      !c.busy &&
      c.pendingUndo == null &&
      !c.running &&
      (c.plan?['summary']?['move'] as num? ?? 0) > 0;

  Future<void> apply() async {
    final plan = c.plan;
    if (plan == null || !canApply) return;
    final summary = plan['summary'] as Map;
    final retry = c.pendingApply != null;
    if (await confirm(
      context,
      title: retry
          ? 'Try again?'
          : 'Move ${count(summary['move'] as num, 'file')}?',
      body: retry
          ? 'The engine did not answer last time. Trying again never moves a file twice.'
          : 'Inside ${shown(plan['root'])}\n\n${staying(summary)} Nothing is ever overwritten, and you can put everything back afterwards.',
      action: retry ? 'Try again' : 'Move files',
    )) {
      await c.execute();
    }
  }

  static String staying(Map<dynamic, dynamic> summary) {
    final review = summary['review'] as num, skip = summary['skip'] as num;
    if (review == 0 && skip == 0) return 'Every file has a place.';
    final skipped = skip == 0
        ? ''
        : ', ${grouped(skip)} ${review > 0 ? '' : '${skip == 1 ? 'file' : 'files'} '}staying put';
    if (review == 0) return '${skipped.substring(2)}.';
    return '${grouped(review)} ${review == 1 ? 'needs' : 'need'} your call$skipped. '
        '${review + skip == 1 ? 'It stays where it is.' : 'They stay where they are.'}';
  }

  @override
  Widget build(BuildContext context) {
    final plan = c.plan;
    final Widget body;
    if (c.scanning) {
      body = _Scanning(c);
    } else if (plan != null && (plan['moves'] as List).isEmpty) {
      body = _Nothing(c);
    } else if (plan != null) {
      prepare(plan, Flux.of(context));
      body = preview(context, plan);
    } else if (c.result != null) {
      body = _Done(c);
    } else {
      body = _Start(c, dragging: dragging);
    }
    if (kIsWeb) return body;
    // The whole page is the target, whatever it is showing.
    return DropTarget(
      enable: c.canEdit,
      onDragEntered: (_) => setState(() => dragging = true),
      onDragExited: (_) => setState(() => dragging = false),
      onDragDone: (details) {
        setState(() => dragging = false);
        if (details.files.length != 1) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Drop one folder at a time.')),
          );
        } else {
          scanFolder(context, c, details.files.single.path);
        }
      },
      child: Stack(
        fit: StackFit.expand,
        children: [
          body,
          if (dragging)
            IgnorePointer(
              child: Container(
                margin: const EdgeInsets.all(8),
                decoration: BoxDecoration(
                  color: plan == null
                      ? null
                      : Flux.of(context).panel.withValues(alpha: .88),
                  border: Border.all(color: Flux.of(context).accent, width: 2),
                  borderRadius: rounded,
                ),
                alignment: Alignment.center,
                child: plan == null
                    ? null
                    : Text('Let go to scan this folder', style: Type.title()),
              ),
            ),
        ],
      ),
    );
  }

  Widget preview(BuildContext context, Json plan) {
    final flux = Flux.of(context);
    final view = _view!;
    final size = MediaQuery.sizeOf(context);
    final wide = pageWidth(context) >= 820;
    final edge = pageEdge(context);
    final move = current;
    final applying = c.running && c.job?['kind'] != 'undo';
    final marked = move == null
        ? -1
        : view.moves.indexWhere((m) => m['id'] == selected);

    Widget inspector(Json move, {VoidCallback? close}) => Inspector(
      key: ValueKey('inspect-${move['id']}'),
      root: '${plan['root']}',
      move: move,
      categories: strings(plan['categories']),
      enabled: c.canEdit,
      fill: close == null,
      onChange: (action, category) {
        close?.call();
        send('${move['id']}', action, category);
      },
    );

    void open(Json move) {
      setState(() => selected = '${move['id']}');
      listFocus.requestFocus();
      if (wide) return;
      showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        constraints: BoxConstraints(
          maxWidth: 560,
          maxHeight: size.height * .88,
        ),
        builder: (sheet) => inspector(move, close: () => Navigator.pop(sheet)),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        planHeader(context, plan, applying),
        Padding(
          padding: EdgeInsets.fromLTRB(edge, 0, edge, 12),
          child: SizedBox(
            height: (size.height * .25).clamp(124, 240),
            child: FlowField(
              key: ValueKey('flow-${plan['id']}'),
              groups: view.groups,
              order: view.order,
              selected: only,
              marked: marked < 0 ? null : marked,
              progress: applying ? c.fraction ?? 0 : null,
              onSelect: (ids) => setState(() {
                only = only.containsAll(ids) ? const {} : ids;
                if (scroll.hasClients) scroll.jumpTo(0);
              }),
              onDrop: c.canEdit
                  ? (id, group) => group.kind == FlowKind.stay
                        ? send(id, 'skip', null)
                        : send(id, 'move', group.label)
                  : null,
            ),
          ),
        ),
        const Divider(),
        Expanded(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    toolbar(context, plan, edge),
                    Expanded(child: list(context, plan, edge, open)),
                  ],
                ),
              ),
              if (wide) ...[
                const VerticalDivider(width: 1),
                Container(
                  width: 320,
                  color: flux.ground,
                  child: move == null ? const SizedBox() : inspector(move),
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }

  Widget toolbar(BuildContext context, Json plan, double edge) {
    final flux = Flux.of(context);
    final errors = strings(plan['errors']);
    final label = only.isEmpty
        ? null
        : only.length > 1
        ? '${only.length} folders'
        : _view!.groups.firstWhere((group) => group.id == only.first).label;
    return Padding(
      padding: EdgeInsets.fromLTRB(edge - 4, 10, edge - 8, 6),
      child: Row(
        children: [
          Expanded(
            child: CallbackShortcuts(
              bindings: {
                const SingleActivator(LogicalKeyboardKey.escape): () {
                  clearSearch();
                  listFocus.requestFocus();
                },
              },
              child: TextField(
                key: const PageStorageKey('plan-search'),
                controller: searchController,
                focusNode: searchFocus,
                style: Type.body(),
                onTapOutside: (_) => searchFocus.unfocus(),
                onSubmitted: (_) => listFocus.requestFocus(),
                decoration: InputDecoration(
                  hintText: 'Find a file',
                  filled: false,
                  border: InputBorder.none,
                  enabledBorder: InputBorder.none,
                  focusedBorder: InputBorder.none,
                  contentPadding: const EdgeInsets.symmetric(vertical: 8),
                  prefixIcon: const Padding(
                    padding: EdgeInsets.only(left: 4, right: 12),
                    child: Icon(LucideIcons.search, size: 15),
                  ),
                  prefixIconConstraints: const BoxConstraints(),
                  suffixIcon: search.isEmpty
                      ? null
                      : IconButton(
                          tooltip: 'Clear',
                          onPressed: clearSearch,
                          icon: const Icon(LucideIcons.x),
                        ),
                  suffixIconConstraints: const BoxConstraints(),
                ),
                onChanged: (value) => setState(() => search = value),
              ),
            ),
          ),
          if (errors.isNotEmpty)
            TextButton.icon(
              onPressed: () =>
                  showMessages(context, 'Files that could not be read', errors),
              icon: Icon(LucideIcons.triangleAlert, color: flux.warn),
              label: Text('${grouped(errors.length)} unreadable'),
            ),
          if (label != null)
            OutlinedButton.icon(
              onPressed: () => setState(() => only = const {}),
              iconAlignment: IconAlignment.end,
              icon: const Icon(LucideIcons.x, size: 14),
              label: Text('Only ${shown(label)}'),
            ),
        ],
      ),
    );
  }

  void clearSearch() {
    searchController.clear();
    setState(() => search = '');
  }

  Widget list(
    BuildContext context,
    Json plan,
    double edge,
    void Function(Json) open,
  ) {
    final flux = Flux.of(context);
    if (sections.isEmpty) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text('No file matches.', style: Type.body(flux.muted)),
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: OutlinedButton(
                onPressed: () {
                  only = const {};
                  clearSearch();
                },
                child: const Text('Show every file'),
              ),
            ),
          ],
        ),
      );
    }
    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.arrowDown): () => step(1),
        const SingleActivator(LogicalKeyboardKey.arrowUp): () => step(-1),
        const SingleActivator(LogicalKeyboardKey.keyJ): () => step(1),
        const SingleActivator(LogicalKeyboardKey.keyK): () => step(-1),
        const SingleActivator(LogicalKeyboardKey.pageDown): () => step(12),
        const SingleActivator(LogicalKeyboardKey.pageUp): () => step(-12),
        const SingleActivator(LogicalKeyboardKey.space): () {
          if (current case final move?) toggle(move);
        },
        const SingleActivator(LogicalKeyboardKey.enter): () {
          if (current case final move?) open(move);
        },
        const SingleActivator(LogicalKeyboardKey.keyA): apply,
        const SingleActivator(LogicalKeyboardKey.slash):
            searchFocus.requestFocus,
        const SingleActivator(LogicalKeyboardKey.escape): () {
          only = const {};
          clearSearch();
        },
      },
      child: Focus(
        focusNode: listFocus,
        autofocus: true,
        child: Scrollbar(
          controller: scroll,
          child: CustomScrollView(
            controller: scroll,
            slivers: [
              for (final section in sections)
                SliverMainAxisGroup(
                  slivers: [
                    PinnedHeaderSliver(
                      child: _SectionHead(
                        section,
                        edge: edge,
                        open: !collapsed.contains(section.id),
                        onTap: () => setState(() {
                          if (!collapsed.remove(section.id)) {
                            collapsed.add(section.id);
                          }
                        }),
                      ),
                    ),
                    if (!collapsed.contains(section.id))
                      SliverFixedExtentList.builder(
                        itemExtent: _rowHeight,
                        itemCount: section.files.length,
                        itemBuilder: (_, index) {
                          final move = section.files[index];
                          return MoveRow(
                            key: ValueKey(move['id']),
                            root: '${plan['root']}',
                            move: move,
                            edge: edge,
                            selected: move['id'] == selected,
                            enabled: c.canEdit,
                            onOpen: () => open(move),
                            onToggle: () => toggle(move),
                          );
                        },
                      ),
                  ],
                ),
              const SliverToBoxAdapter(child: SizedBox(height: 16)),
            ],
          ),
        ),
      ),
    );
  }

  /// What will happen and the one button that makes it happen.
  Widget planHeader(BuildContext context, Json plan, bool applying) {
    final flux = Flux.of(context);
    final summary = plan['summary'] as Map;
    final moving = summary['move'] as num;
    final folders = _view!.groups.where((g) => g.kind == FlowKind.move).length;
    final done = c.job?['current'] as num? ?? 0;
    final weight = _view!.weight;
    const wide = ButtonStyle(
      minimumSize: WidgetStatePropertyAll(Size(132, 40)),
    );
    return PageHeader(
      title: applying
          ? 'Moving ${grouped(done)} of ${count(moving, 'file')}'
          : fileName(plan['root']),
      tooltip: shown(plan['root']),
      detail: applying
          ? const TextSpan(
              text: 'Each file is checked again just before it moves.',
            )
          : TextSpan(
              children: [
                if (moving > 0)
                  TextSpan(
                    text:
                        '${count(moving, 'file')} into ${count(folders, 'folder')}${weight > 0 ? ', ${bytes(weight)}' : ''}.  ',
                    style: Type.strong(flux.text),
                  ),
                TextSpan(text: staying(summary)),
              ],
            ),
      actions: [
        if (applying)
          OutlinedButton(
            style: wide,
            onPressed: c.cancelling ? null : c.cancel,
            child: Text(c.cancelling ? 'Stopping…' : 'Stop'),
          )
        else ...[
          if (sidebarWidth(context) == 0)
            IconButton(
              tooltip: 'Open another folder',
              onPressed: c.canEdit ? () => scanFolder(context, c) : null,
              icon: const Icon(LucideIcons.folderOpen),
            ),
          IconButton(
            tooltip: 'Scan again',
            onPressed: c.canEdit
                ? () => scanFolder(context, c, '${plan['root']}')
                : null,
            icon: const Icon(LucideIcons.refreshCw),
          ),
          FilledButton(
            style: wide,
            onPressed: canApply ? apply : null,
            child: Text(
              c.pendingApply != null
                  ? 'Try again'
                  : moving == 0
                  ? 'Move files'
                  : 'Move ${count(moving, 'file')}',
            ),
          ),
        ],
      ],
    );
  }
}

class _SectionHead extends StatelessWidget {
  const _SectionHead(
    this.section, {
    required this.edge,
    required this.open,
    required this.onTap,
  });
  final _Section section;
  final double edge;
  final bool open;
  final VoidCallback onTap;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final review = section.id == _review;
    final weight = section.files.fold<num>(
      0,
      (sum, move) => sum + ((move['snapshot'] as Map?)?['size'] as num? ?? 0),
    );
    return Semantics(
      header: true,
      expanded: open,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: MouseRegion(
          cursor: SystemMouseCursors.click,
          child: Container(
            height: _headHeight,
            color: flux.panel,
            padding: EdgeInsets.fromLTRB(edge, 6, edge, 0),
            child: Row(
              children: [
                AnimatedRotation(
                  duration: const Duration(milliseconds: 120),
                  turns: open ? .25 : 0,
                  child: Icon(
                    LucideIcons.chevronRight,
                    size: 14,
                    color: flux.faint,
                  ),
                ),
                const SizedBox(width: 8),
                ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 220),
                  child: Text(
                    shown(section.label),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: Type.strong(
                      review ? flux.text : flux.category(section.label),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Text(
                  grouped(section.files.length),
                  style: Type.body(flux.faint),
                ),
                const SizedBox(width: 14),
                Expanded(child: Container(height: 1, color: flux.line)),
                if (weight > 0) ...[
                  const SizedBox(width: 14),
                  Text(bytes(weight), style: Type.body(flux.faint)),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class MoveRow extends StatefulWidget {
  const MoveRow({
    super.key,
    required this.root,
    required this.move,
    required this.edge,
    required this.selected,
    required this.enabled,
    required this.onOpen,
    required this.onToggle,
  });
  final String root;
  final Json move;
  final double edge;
  final bool selected, enabled;
  final VoidCallback onOpen, onToggle;
  @override
  State<MoveRow> createState() => _MoveRowState();
}

class _MoveRowState extends State<MoveRow> {
  bool hovered = false;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final move = widget.move;
    final review = move['action'] == 'review';
    final moves = move['action'] == 'move';
    final name = fileName(move['source']);
    final inside = below(widget.root, move['source']);
    final folder = inside.length > name.length
        ? inside.substring(0, inside.length - name.length - 1)
        : '';
    final size = (move['snapshot'] as Map?)?['size'] as num?;
    final changed = (move['snapshot'] as Map?)?['mtime_ns'] as num?;
    final renamed = fileName(move['destination']) != name;
    final tag = review
        ? '${move['category']}?'
        : !moves
        ? 'stays'
        : renamed
        ? 'renamed'
        : '';
    final row = Container(
      color: widget.selected
          ? flux.raised
          : hovered
          ? Color.alphaBlend(flux.raised.withValues(alpha: .5), flux.panel)
          : null,
      padding: EdgeInsets.only(left: widget.edge - 8, right: widget.edge),
      child: Row(
        children: [
          if (review)
            SizedBox(
              width: 30,
              child: Center(child: Text('?', style: Type.strong(flux.warn))),
            )
          else
            Semantics(
              checked: moves,
              enabled: widget.enabled,
              label: 'Move $name',
              child: MouseRegion(
                cursor: SystemMouseCursors.click,
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: widget.enabled ? widget.onToggle : null,
                  child: SizedBox(
                    width: 30,
                    height: _rowHeight,
                    child: Center(
                      child: Square(
                        moves
                            ? flux.category('${move['category']}')
                            : flux.faint,
                        filled: moves,
                      ),
                    ),
                  ),
                ),
              ),
            ),
          const SizedBox(width: 4),
          Expanded(
            child: Row(
              children: [
                Flexible(
                  flex: 3,
                  child: Text(
                    name,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: Type.body(moves || review ? flux.text : flux.faint),
                  ),
                ),
                if (folder.isNotEmpty) ...[
                  const SizedBox(width: 10),
                  Flexible(
                    flex: 2,
                    child: Text(
                      folder,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: Type.small(flux.faint),
                    ),
                  ),
                ],
              ],
            ),
          ),
          if (tag.isNotEmpty) ...[
            const SizedBox(width: 12),
            Text(shown(tag), style: Type.small(moves ? flux.warn : flux.faint)),
          ],
          if (pageWidth(context) >= 620)
            SizedBox(
              width: 104,
              child: Text(
                changed == null
                    ? ''
                    : date(
                        DateTime.fromMillisecondsSinceEpoch(changed ~/ 1000000),
                      ),
                textAlign: TextAlign.right,
                maxLines: 1,
                style: Type.body(flux.faint),
              ),
            ),
          SizedBox(
            width: 84,
            child: Text(
              size == null ? '' : bytes(size),
              textAlign: TextAlign.right,
              style: Type.body(flux.faint),
            ),
          ),
        ],
      ),
    );
    final tappable = Semantics(
      button: true,
      selected: widget.selected,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: widget.onOpen,
        child: MouseRegion(
          onEnter: (_) => setState(() => hovered = true),
          onExit: (_) => setState(() => hovered = false),
          child: row,
        ),
      ),
    );
    return Draggable<String>(
      data: '${move['id']}',
      maxSimultaneousDrags: widget.enabled ? 1 : 0,
      dragAnchorStrategy: pointerDragAnchorStrategy,
      feedback: Transform.translate(
        offset: const Offset(12, 8),
        child: Material(
          color: flux.raised,
          elevation: 6,
          borderRadius: rounded,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 320),
              child: Text(
                name,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: Type.body(flux.text),
              ),
            ),
          ),
        ),
      ),
      childWhenDragging: Opacity(opacity: .4, child: tappable),
      child: tappable,
    );
  }
}

/// Words under a tall picture, used by every state that has no plan.
class _Hero extends StatelessWidget {
  const _Hero({
    required this.art,
    required this.title,
    required this.body,
    required this.actions,
  });
  final Widget art;
  final String title, body;
  final List<Widget> actions;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final size = MediaQuery.sizeOf(context);
    final edge = pageEdge(context);
    final words = Padding(
      padding: EdgeInsets.fromLTRB(edge, 32, edge, 28),
      child: Wrap(
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.end,
        spacing: 32,
        runSpacing: 20,
        children: [
          ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 520),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Semantics(
                  header: true,
                  liveRegion: true,
                  child: Text(title, style: Type.display(flux.text)),
                ),
                const SizedBox(height: 8),
                Text(body, style: type(15, height: 1.5, color: flux.muted)),
              ],
            ),
          ),
          Wrap(spacing: 10, runSpacing: 10, children: actions),
        ],
      ),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Expanded(
          child: Padding(
            padding: EdgeInsets.symmetric(horizontal: edge),
            child: art,
          ),
        ),
        words,
        SizedBox(height: size.height < 560 ? 0 : 20),
      ],
    );
  }
}

class _Start extends StatelessWidget {
  const _Start(this.c, {required this.dragging});
  final WorkspaceController c;
  final bool dragging;
  @override
  Widget build(BuildContext context) {
    final s = c.settings;
    return _Hero(
      art: const FlowArt(),
      title: dragging ? 'Let go to scan it' : 'Drop a messy folder here',
      body: s?['recursive'] == true
          ? 'You’ll see where every file would go, subfolders included, before anything moves.'
          : 'You’ll see where every file would go before anything moves.',
      actions: [
        FilledButton.icon(
          style: const ButtonStyle(
            minimumSize: WidgetStatePropertyAll(Size(160, 44)),
          ),
          onPressed: c.canEdit ? () => scanFolder(context, c) : null,
          icon: const Icon(LucideIcons.folderOpen),
          label: const Text('Choose a folder'),
        ),
      ],
    );
  }
}

/// The folder has no loose files, which is good news more than an error.
class _Nothing extends StatelessWidget {
  const _Nothing(this.c);
  final WorkspaceController c;
  @override
  Widget build(BuildContext context) {
    final errors = strings(c.plan!['errors']);
    return _Hero(
      art: const FlowArt(neutral: true),
      title: 'Nothing to sort in ${fileName(c.plan!['root'])}',
      body: errors.isNotEmpty
          ? 'Some of it could not be read.'
          : c.settings?['recursive'] == true
          ? 'There are no files here.'
          : 'There are no loose files here. To sort what is in its subfolders too, turn on “Look inside subfolders” in Settings.',
      actions: [
        if (errors.isNotEmpty)
          OutlinedButton(
            onPressed: () =>
                showMessages(context, 'Files that could not be read', errors),
            child: const Text('See why'),
          ),
        FilledButton(
          onPressed: c.canEdit ? () => scanFolder(context, c) : null,
          child: const Text('Choose another folder'),
        ),
      ],
    );
  }
}

class _Scanning extends StatelessWidget {
  const _Scanning(this.c);
  final WorkspaceController c;
  @override
  Widget build(BuildContext context) {
    final total = c.job?['total'] as num? ?? 0;
    final current = c.job?['current'] as num? ?? 0;
    return _Hero(
      // Streams gain their colour as the files in them are read.
      art: FlowArt(lit: c.fraction ?? 0),
      title: 'Reading ${c.root == null ? 'the folder' : fileName(c.root)}',
      body: total > 0
          ? '${grouped(current)} of ${count(total, 'file')}. Nothing is being moved.'
          : 'Looking for files. Nothing is being moved.',
      actions: [
        if (!c.busy)
          FilledButton(onPressed: c.resume, child: const Text('Resume')),
        OutlinedButton(onPressed: c.cancel, child: const Text('Cancel scan')),
      ],
    );
  }
}

class _Done extends StatelessWidget {
  const _Done(this.c);
  final WorkspaceController c;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final batch = c.result!;
    final moves = objects(batch['moves']);
    final settled = moves
        .where((m) => wasMoved(m) && moveProblem(m) == null)
        .toList();
    final folders = byFolder(settled);
    final names = folders.keys.toList();
    final undone = batch['undo_status'] == 'undone';
    final groups = [
      for (final name in names)
        FlowGroup(
          'to:$name',
          name,
          undone ? flux.faint : flux.category(name),
          folders[name]!.length,
          FlowKind.move,
        ),
    ];
    final failed = moves.where((m) => moveProblem(m) != null).length;
    final stopped = moves.where(wasStopped).length;
    final pending = c.pendingUndo == '${batch['id']}';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        PageHeader(
          title: headline(batch),
          tooltip: shown(batch['root']),
          detail: TextSpan(
            text: failed > 0
                ? '${count(failed, 'file')} could not be ${const ['partial', 'conflict'].contains(batch['undo_status']) ? 'put back' : 'moved'}. The reasons are below.'
                : stopped > 0 && !undone
                ? 'You stopped here. ${count(stopped, 'file')} stayed where ${stopped == 1 ? 'it was' : 'they were'}.'
                : undone
                ? 'These files are where they started in ${fileName(batch['root'])}.'
                : 'Sorted inside ${fileName(batch['root'])}. You can put them back at any time.',
          ),
          actions: [
            if (canUndo(batch) || pending)
              OutlinedButton.icon(
                style: const ButtonStyle(
                  minimumSize: WidgetStatePropertyAll(Size(132, 40)),
                ),
                onPressed: !c.busy && (c.canEdit || pending)
                    ? () => reviewUndo(context, c, batch)
                    : null,
                icon: const Icon(LucideIcons.undo2),
                label: const Text('Put them back'),
              ),
            if (sidebarWidth(context) == 0)
              IconButton(
                tooltip: 'Open another folder',
                onPressed: c.canEdit ? () => scanFolder(context, c) : null,
                icon: const Icon(LucideIcons.folderOpen),
              ),
          ],
        ),
        Padding(
          padding: EdgeInsets.fromLTRB(
            pageEdge(context),
            0,
            pageEdge(context),
            12,
          ),
          child: SizedBox(
            height: (MediaQuery.sizeOf(context).height * .25).clamp(124, 240),
            child: groups.isEmpty
                ? const FlowArt(neutral: true)
                : FlowField(
                    key: ValueKey('done-${batch['id']}-$undone'),
                    groups: groups,
                    order: [
                      for (final move in settled)
                        names.indexOf('${move['category']}'),
                    ],
                  ),
          ),
        ),
        const Divider(),
        Expanded(child: BatchFiles(batch)),
      ],
    );
  }
}
