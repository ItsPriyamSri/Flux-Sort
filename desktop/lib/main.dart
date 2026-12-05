import 'dart:async';
import 'dart:ui' show AppExitResponse;
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'core/controller.dart';
import 'features/common.dart';
import 'features/history.dart';
import 'features/organize.dart';
import 'features/rules.dart';
import 'features/settings.dart';

SemanticsHandle? _browserSemantics;
void main() {
  WidgetsFlutterBinding.ensureInitialized();
  if (kIsWeb) _browserSemantics ??= SemanticsBinding.instance.ensureSemantics();
  runApp(const ProviderScope(child: FluxSortApp()));
}

ThemeData workspaceTheme(Brightness brightness) {
  final dark = brightness == Brightness.dark;
  final scheme = ColorScheme.fromSeed(
    seedColor: const Color(0xFF2864D7),
    brightness: brightness,
    primary: dark ? const Color(0xFFAEC8FF) : const Color(0xFF245EC7),
    surface: dark ? const Color(0xFF151719) : const Color(0xFFFAFBFC),
    surfaceContainerLowest: dark ? const Color(0xFF101214) : Colors.white,
    surfaceContainerLow: dark
        ? const Color(0xFF1B1D20)
        : const Color(0xFFF4F5F7),
    surfaceContainer: dark ? const Color(0xFF202327) : const Color(0xFFF0F2F5),
    surfaceContainerHigh: dark
        ? const Color(0xFF282B30)
        : const Color(0xFFE9ECF0),
    surfaceContainerHighest: dark
        ? const Color(0xFF30343A)
        : const Color(0xFFE1E5EA),
    secondaryContainer: dark
        ? const Color(0xFF283A56)
        : const Color(0xFFE5EDFC),
    onSecondaryContainer: dark
        ? const Color(0xFFC1D6FF)
        : const Color(0xFF163B76),
    primaryContainer: dark ? const Color(0xFF25416A) : const Color(0xFFDCE8FC),
    outlineVariant: dark ? const Color(0xFF3B4047) : const Color(0xFFDCE0E6),
  );
  return ThemeData(
    useMaterial3: true,
    fontFamily: switch (defaultTargetPlatform) {
      TargetPlatform.windows => 'Segoe UI',
      TargetPlatform.macOS || TargetPlatform.iOS => '.SF UI Text',
      TargetPlatform.linux => 'sans-serif',
      _ => null,
    },
    colorScheme: scheme,
    scaffoldBackgroundColor: scheme.surface,
    appBarTheme: AppBarTheme(
      backgroundColor: scheme.surface,
      surfaceTintColor: Colors.transparent,
      centerTitle: false,
    ),
    inputDecorationTheme: InputDecorationTheme(
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
    ),
    cardTheme: CardThemeData(
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
    ),
    dividerTheme: DividerThemeData(color: scheme.outlineVariant, thickness: 1),
    visualDensity: VisualDensity.standard,
  );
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
  WorkspaceController get c => widget.controller;
  static const labels = ['Organize', 'History', 'Rules', 'Settings'];
  static const icons = [
    Icons.folder_open_outlined,
    Icons.history,
    Icons.rule,
    Icons.tune,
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

  @override
  Widget build(BuildContext context) {
    final narrow = MediaQuery.sizeOf(context).width < 700;
    return Scaffold(
      appBar: AppBar(
        title: const Text(
          'FluxSort',
          style: TextStyle(fontSize: 19, fontWeight: FontWeight.w600),
        ),
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(1),
          child: Divider(
            height: 1,
            color: Theme.of(context).colorScheme.outlineVariant,
          ),
        ),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 20),
            child: Text(
              kIsWeb ? 'Developer preview' : 'Local workspace',
              style: Theme.of(context).textTheme.labelMedium,
            ),
          ),
        ],
      ),
      bottomNavigationBar: narrow && c.connected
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
      body: !c.connected
          ? startup(context)
          : Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (!narrow) ...[
                  NavigationRail(
                    extended: MediaQuery.sizeOf(context).width >= 1050,
                    minExtendedWidth: 190,
                    selectedIndex: tab,
                    onDestinationSelected: select,
                    labelType: MediaQuery.sizeOf(context).width >= 1050
                        ? NavigationRailLabelType.none
                        : NavigationRailLabelType.all,
                    destinations: List.generate(
                      4,
                      (i) => NavigationRailDestination(
                        icon: Icon(icons[i]),
                        label: Text(labels[i]),
                      ),
                    ),
                  ),
                  const VerticalDivider(width: 1),
                ],
                Expanded(
                  child: Padding(
                    padding: EdgeInsets.all(narrow ? 16 : 28),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        if (c.error != null)
                          statusMessage(context, c.error!, error: true),
                        if (c.notice != null && c.error == null)
                          statusMessage(context, c.notice!),
                        if (c.busy || c.job?['status'] == 'running')
                          progress(context),
                        Expanded(
                          child: IndexedStack(
                            index: tab,
                            children: [
                              OrganizePage(c),
                              HistoryPage(c),
                              RulesPage(c),
                              SettingsPage(c),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
    );
  }

  Widget startup(BuildContext context) => Center(
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 560),
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              c.error == null ? Icons.folder_open_outlined : Icons.link_off,
              size: 40,
              color: Theme.of(context).colorScheme.primary,
            ),
            const SizedBox(height: 20),
            Text(
              c.error == null
                  ? 'Starting your local workspace'
                  : 'Could not connect to the engine',
              style: Theme.of(context).textTheme.titleLarge,
            ),
            const SizedBox(height: 16),
            if (c.error != null)
              SelectableText(c.error!, textAlign: TextAlign.center),
            const SizedBox(height: 20),
            if (c.busy)
              const CircularProgressIndicator()
            else
              FilledButton.icon(
                onPressed: c.reconnect,
                icon: const Icon(Icons.refresh),
                label: const Text('Retry connection'),
              ),
          ],
        ),
      ),
    ),
  );
  Widget statusMessage(
    BuildContext context,
    String text, {
    bool error = false,
  }) => Padding(
    padding: const EdgeInsets.only(bottom: 16),
    child: Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: error
              ? Theme.of(context).colorScheme.errorContainer
              : Theme.of(context).colorScheme.surfaceContainerHigh,
          borderRadius: BorderRadius.circular(8),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(error ? Icons.error_outline : Icons.info_outline, size: 20),
            const SizedBox(width: 10),
            Expanded(child: Text(text)),
          ],
        ),
      ),
    ),
  );
  Widget progress(BuildContext context) {
    final job = c.job;
    final running = job?['status'] == 'running';
    final total = job?['total'] as num? ?? 0;
    final current = job?['current'] as num? ?? 0;
    return Padding(
      padding: const EdgeInsets.only(bottom: 16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  running
                      ? '${job?['kind']}: ${job?['message'] ?? ''}${total > 0 ? ' ($current / $total)' : ''}'
                      : 'Working…',
                ),
              ),
              if (running && job?['kind'] == 'scan')
                TextButton(
                  onPressed: c.cancel,
                  child: const Text('Cancel scan'),
                ),
              if (running && !c.busy)
                FilledButton.tonal(
                  onPressed: c.resume,
                  child: const Text('Resume progress'),
                ),
            ],
          ),
          const SizedBox(height: 8),
          LinearProgressIndicator(
            value: running && total > 0 ? (current / total).clamp(0, 1) : null,
            semanticsLabel: 'Operation progress',
          ),
        ],
      ),
    );
  }
}
