import 'package:desktop_drop/desktop_drop.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:path/path.dart' as p;
import '../core/api.dart';
import '../core/controller.dart';
import 'common.dart';

class OrganizePage extends StatefulWidget {
  const OrganizePage(this.controller, {super.key});
  final WorkspaceController controller;
  @override
  State<OrganizePage> createState() => _OrganizePageState();
}

class _OrganizePageState extends State<OrganizePage> {
  bool dragging = false;
  bool review = false;
  String filter = 'All';
  String search = '';
  final searchController = TextEditingController();
  WorkspaceController get c => widget.controller;
  @override
  void dispose() {
    searchController.dispose();
    super.dispose();
  }

  Future<void> select([String? directory]) async {
    final chosen = directory ?? await pickFolder(context);
    if (chosen == null || !mounted) return;
    if (c.plan != null &&
        !await confirm(
          context,
          title: 'Replace this preview?',
          body:
              'Your current plan will be kept until the new scan finishes. No files will be moved by scanning.',
          action: 'Scan folder',
        )) {
      return;
    }
    await c.scan(chosen);
  }

  @override
  Widget build(BuildContext context) {
    final plan = c.plan;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        PageHeading(
          'Organize',
          'A clear plan before anything moves.',
          action: OutlinedButton.icon(
            onPressed: c.canEdit ? select : null,
            icon: const Icon(Icons.folder_open, size: 18),
            label: const Text('Choose folder'),
          ),
        ),
        if (plan == null && c.result == null)
          Expanded(child: empty(context))
        else if (plan != null)
          Expanded(child: preview(context, plan))
        else
          Expanded(child: OperationResult(c.result!)),
      ],
    );
  }

  Widget empty(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final panel = Container(
      decoration: BoxDecoration(
        color: dragging ? scheme.primaryContainer : scheme.surfaceContainerLow,
        border: Border.all(
          color: dragging ? scheme.primary : scheme.outlineVariant,
        ),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(28),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.folder_open_outlined, size: 44, color: scheme.primary),
              const SizedBox(height: 20),
              Text(
                'Start with a folder',
                style: Theme.of(context).textTheme.titleLarge,
              ),
              const SizedBox(height: 8),
              const Text(
                'Drop a folder here, or choose one to scan.\nYour files stay in place until you approve a plan.',
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 24),
              FilledButton.icon(
                onPressed: c.canEdit ? select : null,
                icon: const Icon(Icons.add, size: 18),
                label: const Text('Choose a folder'),
              ),
              const SizedBox(height: 16),
              Text(
                '${c.settings?['preset'] == 'detailed' ? 'Detailed' : 'Simple'} categories · ${c.settings?['recursive'] == true ? 'Includes subfolders' : 'Top-level files only'}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ],
          ),
        ),
      ),
    );
    if (kIsWeb) return panel;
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
          select(details.files.single.path);
        }
      },
      child: panel,
    );
  }

  Widget preview(BuildContext context, Json plan) {
    final effectiveFilter =
        ['All', 'Conflicts', ...strings(plan['categories'])].contains(filter)
        ? filter
        : 'All';
    final moves = objects(plan['moves']);
    final items = moves
        .where(
          (move) =>
              (!review || move['action'] == 'review') &&
              (effectiveFilter == 'All' ||
                  effectiveFilter == move['category'] ||
                  (effectiveFilter == 'Conflicts' &&
                      move['conflict'] != null)) &&
              '${move['source']} ${move['destination']} ${move['reason']}'
                  .toLowerCase()
                  .contains(search.toLowerCase()),
        )
        .toList();
    final summary = plan['summary'] as Map;
    final untouched = (summary['review'] as num) + (summary['skip'] as num);
    final categories = strings(plan['categories']);
    final filters = [
      'All',
      'Conflicts',
      ...categories.where((e) => e != 'All' && e != 'Conflicts'),
    ];
    final errors = strings(plan['errors']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Expanded(
          child: CustomScrollView(
            key: PageStorageKey('plan-${plan['id']}-$review'),
            slivers: [
              SliverToBoxAdapter(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    SelectableText(
                      '${plan['root']}',
                      key: const PageStorageKey('plan-root'),
                      style: Theme.of(context).textTheme.titleMedium,
                    ),
                    const SizedBox(height: 8),
                    Text(
                      '${summary['total']} files · ${summary['move']} to move · ${summary['skip']} left in place · ${summary['conflicts']} conflicts',
                    ),
                    if (errors.isNotEmpty)
                      TextButton.icon(
                        onPressed: () => showDialog<void>(
                          context: context,
                          builder: (context) => AlertDialog(
                            title: const Text('Scan warnings'),
                            content: SizedBox(
                              width: 500,
                              height: 280,
                              child: ListView.builder(
                                itemCount: errors.length,
                                itemBuilder: (_, i) => Text(errors[i]),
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
                        icon: const Icon(Icons.warning_amber, size: 18),
                        label: Text('${errors.length} scan warnings'),
                      ),
                    const SizedBox(height: 16),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        SizedBox(
                          width: 320,
                          child: DefaultTabController(
                            length: 2,
                            initialIndex: review ? 1 : 0,
                            child: TabBar(
                              key: const PageStorageKey('preview-tabs'),
                              isScrollable: true,
                              tabAlignment: TabAlignment.start,
                              onTap: (index) =>
                                  setState(() => review = index == 1),
                              tabs: [
                                const Tab(text: 'Preview'),
                                Tab(
                                  text: 'Needs review (${summary['review']})',
                                ),
                              ],
                            ),
                          ),
                        ),
                        SizedBox(
                          width: 200,
                          child: DropdownButtonFormField<String>(
                            isExpanded: true,
                            initialValue: filters.contains(filter)
                                ? filter
                                : 'All',
                            decoration: const InputDecoration(
                              labelText: 'Category filter',
                              isDense: true,
                            ),
                            items: filters
                                .map(
                                  (e) => DropdownMenuItem(
                                    value: e,
                                    child: Text(e),
                                  ),
                                )
                                .toList(),
                            onChanged: (value) =>
                                setState(() => filter = value ?? 'All'),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      key: const PageStorageKey('plan-search'),
                      controller: searchController,
                      decoration: InputDecoration(
                        labelText: 'Search files, destinations or reasons',
                        prefixIcon: const Icon(Icons.search),
                        suffixIcon: search.isEmpty
                            ? null
                            : IconButton(
                                tooltip: 'Clear search',
                                onPressed: () {
                                  searchController.clear();
                                  setState(() => search = '');
                                },
                                icon: const Icon(Icons.close),
                              ),
                      ),
                      onChanged: (value) => setState(() => search = value),
                    ),
                    const SizedBox(height: 12),
                  ],
                ),
              ),
              if (items.isEmpty)
                SliverFillRemaining(
                  hasScrollBody: false,
                  child: Center(
                    child: Text(
                      review
                          ? 'No files need review in this view.'
                          : 'No files match this view.',
                    ),
                  ),
                )
              else
                SliverList.builder(
                  itemCount: items.length,
                  itemBuilder: (context, index) => MoveRow(
                    key: ValueKey(items[index]['id']),
                    move: items[index],
                    categories: categories,
                    enabled: c.canEdit,
                    onChange: (action, category) =>
                        c.updateMove('${items[index]['id']}', action, category),
                  ),
                ),
            ],
          ),
        ),
        const Divider(height: 24),
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 16,
          runSpacing: 12,
          children: [
            Text(
              '$untouched files will stay untouched (${summary['review']} need review, ${summary['skip']} skipped). Nothing moves without your approval.',
            ),
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                IconButton(
                  tooltip: 'Refresh plan',
                  onPressed: c.canEdit ? c.refreshPlan : null,
                  icon: const Icon(Icons.refresh),
                ),
                const SizedBox(width: 8),
                FilledButton.icon(
                  onPressed:
                      !c.busy &&
                          c.pendingUndo == null &&
                          c.job?['status'] != 'running' &&
                          (summary['move'] as num) > 0
                      ? () async {
                          if (await confirm(
                            context,
                            title: c.pendingApply != null
                                ? 'Retry this operation?'
                                : 'Apply this plan?',
                            body:
                                'Move ${summary['move']} files under:\n${plan['root']}\n\n$untouched files will stay untouched (${summary['review']} need review, ${summary['skip']} skipped). Destinations shown in the preview are exact. Existing files will not be overwritten. You can review this batch in History afterward.',
                            action: c.pendingApply != null
                                ? 'Retry apply'
                                : 'Approve and apply',
                          )) {
                            await c.execute();
                          }
                        }
                      : null,
                  icon: const Icon(Icons.check, size: 18),
                  label: Text(
                    c.pendingApply != null ? 'Retry apply' : 'Apply plan',
                  ),
                ),
              ],
            ),
          ],
        ),
      ],
    );
  }
}

class MoveRow extends StatelessWidget {
  const MoveRow({
    super.key,
    required this.move,
    required this.categories,
    required this.enabled,
    required this.onChange,
  });
  final Json move;
  final List<String> categories;
  final bool enabled;
  final void Function(String action, String? category) onChange;
  @override
  Widget build(BuildContext context) {
    final evidence = Map<String, dynamic>.from(move['evidence'] as Map? ?? {});
    final category = '${move['category']}';
    final choices = {...categories, category}.toList();
    final skipped = move['action'] == 'skip';
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      elevation: 0,
      color: Theme.of(context).colorScheme.surfaceContainerLow,
      child: ExpansionTile(
        key: PageStorageKey('move-${move['id']}'),
        leading: Icon(
          move['action'] == 'review'
              ? Icons.help_outline
              : skipped
              ? Icons.pause_circle_outline
              : Icons.insert_drive_file_outlined,
          size: 22,
        ),
        title: Text(
          p.basename('${move['source']}'),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
        ),
        subtitle: Text(
          skipped ? 'Leave in place · $category' : '→ ${move['destination']}',
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
        ),
        childrenPadding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
        expandedCrossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Divider(),
          SelectableText(
            'Source: ${move['source']}\nExact destination: ${move['destination']}',
            key: PageStorageKey('paths-${move['id']}'),
          ),
          const SizedBox(height: 12),
          Text('${move['reason']}'),
          const SizedBox(height: 4),
          Text(
            'Confidence: ${((move['confidence'] as num? ?? 0) * 100).round()}% · ${strings(move['reason_codes']).join(', ')}',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          if (move['conflict'] != null)
            Text(
              'Conflict: ${move['conflict']}',
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
          const SizedBox(height: 8),
          SelectableText(
            evidence.entries.map((e) => '${e.key}: ${e.value}').join('\n'),
            key: PageStorageKey('evidence-${move['id']}'),
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 16),
          Wrap(
            spacing: 12,
            runSpacing: 12,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              SizedBox(
                width: 230,
                child: DropdownButtonFormField<String>(
                  isExpanded: true,
                  key: ValueKey('${move['id']}-$category-$enabled'),
                  initialValue: category,
                  decoration: const InputDecoration(
                    labelText: 'Destination category',
                    isDense: true,
                  ),
                  items: choices
                      .map(
                        (e) => DropdownMenuItem(
                          value: e,
                          child: Text(e, overflow: TextOverflow.ellipsis),
                        ),
                      )
                      .toList(),
                  onChanged: enabled
                      ? (value) {
                          if (value != null) onChange('move', value);
                        }
                      : null,
                ),
              ),
              OutlinedButton(
                onPressed: enabled
                    ? () => onChange(
                        skipped ? 'move' : 'skip',
                        skipped ? category : null,
                      )
                    : null,
                child: Text(skipped ? 'Include in plan' : 'Leave in place'),
              ),
              if (move['action'] == 'review')
                FilledButton.tonal(
                  onPressed: enabled ? () => onChange('move', category) : null,
                  child: const Text('Accept category'),
                ),
            ],
          ),
        ],
      ),
    );
  }
}
