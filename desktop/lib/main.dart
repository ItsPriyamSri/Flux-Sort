import 'dart:async';
import 'dart:ui' show AppExitResponse;
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'core/controller.dart';
import 'core/local.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import 'features/common.dart';
import 'features/history.dart';
import 'features/organize.dart';
import 'features/rules.dart';
import 'features/settings.dart';
import 'features/sidebar.dart';
import 'ui/flow.dart';
import 'ui/theme.dart';

SemanticsHandle? _browserSemantics;
void main() {
  WidgetsFlutterBinding.ensureInitialized();
  if (kIsWeb) _browserSemantics ??= SemanticsBinding.instance.ensureSemantics();
  runApp(const ProviderScope(child: FluxSortApp()));
}

class FluxSortApp extends ConsumerWidget {
  const FluxSortApp({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final controller = ref.watch(controllerProvider);
    return ListenableBuilder(
      listenable: controller,
      builder: (context, _) => MaterialApp(
        title: 'FluxSort',
        debugShowCheckedModeBanner: false,
        theme: workspaceTheme(Brightness.light),
        darkTheme: workspaceTheme(Brightness.dark),
        themeMode: switch (controller.theme) {
          'light' => ThemeMode.light,
          'dark' => ThemeMode.dark,
          _ => ThemeMode.system,
        },
        home: Workspace(controller),
      ),
    );
  }
}

class Workspace extends StatefulWidget {
  const Workspace(this.controller, {super.key});
  final WorkspaceController controller;
  @override
  State<Workspace> createState() => _WorkspaceState();
}

class _WorkspaceState extends State<Workspace> with WidgetsBindingObserver {
  int tab = 0;

  /// The usual places, then any other folder opened since.
  final folders = homeFolders();
  WorkspaceController get c => widget.controller;
  static const labels = ['Organize', 'History', 'Rules', 'Settings'];
  static const icons = [
    LucideIcons.folderInput,
    LucideIcons.history,
    LucideIcons.route,
    LucideIcons.slidersHorizontal,
  ];
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && !c.connected) unawaited(c.initialize());
    });
  }

  @override
  Future<AppExitResponse> didRequestAppExit() async {
    // Closing this connection signals EOF only to our own sidecar.
    if ((c.busy || c.unresolved) && mounted) {
      final approved = await confirm(
        context,
        title: 'Close while an operation is pending?',
        body:
            'Waiting for the result is recommended. If you close now, reopen this folder in History to check which files moved. The current preview will not be retained.',
        action: 'Close workspace',
      );
      if (!approved) return AppExitResponse.cancel;
    }
    await c.shutdown();
    return AppExitResponse.exit;
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  void select(int index) {
    setState(() => tab = index);
    if (index == 1 && c.root != null && c.canEdit) {
      unawaited(c.loadHistory(c.root!));
    }
  }

  /// Shows a folder on the page you are on, if that page is about one.
  Future<void> openFolder([String? directory]) async {
    final chosen = directory ?? await pickFolder(context);
    if (chosen == null || !mounted) return;
    if (tab == 1) {
      await c.loadHistory(chosen);
      return;
    }
    select(0);
    // Going back to the plan on screen must not throw it away.
    if (chosen == directory && c.plan?['root'] == chosen) return;
    await scanFolder(context, c, chosen);
  }

  @override
  Widget build(BuildContext context) {
    final narrow = MediaQuery.sizeOf(context).width < 700;
    if (!c.connected) return Scaffold(body: startup(context));
    return Scaffold(
      bottomNavigationBar: narrow
          ? NavigationBar(
              selectedIndex: tab,
              onDestinationSelected: select,
              destinations: List.generate(
                4,
                (i) => NavigationDestination(
                  icon: Icon(icons[i]),
                  label: labels[i],
                ),
              ),
            )
          : null,
      backgroundColor: Flux.of(context).panel,
      body: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (!narrow) ...[sidebar(), const VerticalDivider(width: 1)],
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (c.error != null)
                  ErrorBanner(
                    c.error!,
                    action: !c.busy && c.running
                        ? TextButton(
                            onPressed: c.resume,
                            child: const Text('Resume'),
                          )
                        : c.canEdit && c.plan != null
                        ? TextButton(
                            onPressed: c.refreshPlan,
                            child: const Text('Reload plan'),
                          )
                        : null,
                    onDismiss: c.dismissError,
                  ),
                Expanded(
                  child: Stack(
                    fit: StackFit.expand,
                    children: [
                      IndexedStack(
                        index: tab,
                        sizing: StackFit.expand,
                        children: [
                          for (final (index, page) in [
                            OrganizePage(c),
                            HistoryPage(c),
                            RulesPage(c),
                            SettingsPage(c),
                          ].indexed)
                            // Hidden pages must not hold the keyboard focus.
                            ExcludeFocus(excluding: index != tab, child: page),
                        ],
                      ),
                      Align(
                        alignment: Alignment.bottomCenter,
                        child: _Notice(c.error == null ? c.notice : null),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget sidebar() {
    final folder = '${(tab == 0 ? (c.plan?['root']) : null) ?? c.root ?? ''}';
    if (folder.isNotEmpty && !folders.contains(folder)) folders.add(folder);
    return Sidebar(
      pages: [for (final (i, label) in labels.indexed) (label, icons[i])],
      page: tab,
      onPage: select,
      folders: folders,
      folder: folder,
      onFolder: c.canEdit ? openFolder : null,
      onChoose: c.canEdit ? openFolder : null,
    );
  }

  Widget startup(BuildContext context) {
    final flux = Flux.of(context);
    final failed = c.error != null;
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 460),
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              SizedBox(
                width: 260,
                height: 110,
                child: FlowArt(neutral: failed),
              ),
              const SizedBox(height: 32),
              Semantics(
                header: true,
                liveRegion: true,
                child: Text(
                  failed ? 'FluxSort could not start' : 'Starting FluxSort',
                  textAlign: TextAlign.center,
                  style: Type.display(flux.text),
                ),
              ),
              if (failed) ...[
                const SizedBox(height: 10),
                SelectableText(
                  c.error!,
                  textAlign: TextAlign.center,
                  style: Type.body(flux.muted),
                ),
                const SizedBox(height: 24),
                FilledButton(
                  onPressed: c.busy ? null : c.reconnect,
                  child: const Text('Try again'),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

/// A short confirmation that leaves by itself. Errors never use this.
class _Notice extends StatefulWidget {
  const _Notice(this.text);
  final String? text;
  @override
  State<_Notice> createState() => _NoticeState();
}

class _NoticeState extends State<_Notice> {
  Timer? timer;
  bool visible = false;

  @override
  void didUpdateWidget(_Notice old) {
    super.didUpdateWidget(old);
    if (old.text == widget.text) return;
    timer?.cancel();
    visible = widget.text != null;
    if (visible) {
      timer = Timer(const Duration(seconds: 4), () {
        if (mounted) setState(() => visible = false);
      });
    }
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    return AnimatedSwitcher(
      duration: const Duration(milliseconds: 160),
      child: !visible || widget.text == null
          ? const SizedBox()
          : Semantics(
              liveRegion: true,
              child: Container(
                margin: const EdgeInsets.all(20),
                padding: const EdgeInsets.symmetric(
                  horizontal: 16,
                  vertical: 10,
                ),
                decoration: BoxDecoration(
                  color: flux.text,
                  borderRadius: rounded,
                ),
                child: Text(widget.text!, style: Type.body(flux.ground)),
              ),
            ),
    );
  }
}
