import 'package:flutter/material.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import '../ui/flow.dart';
import '../ui/text.dart';
import '../ui/theme.dart';
import 'common.dart';

/// Where you are and which folder you are in. Shrinks to icons when the window
/// is small.
class Sidebar extends StatelessWidget {
  const Sidebar({
    super.key,
    required this.pages,
    required this.page,
    required this.onPage,
    required this.folders,
    required this.folder,
    required this.onFolder,
    required this.onChoose,
  });
  final List<(String, IconData)> pages;
  final int page;
  final ValueChanged<int> onPage;
  final List<String> folders;
  final String? folder;

  /// Null while something is running that must finish first.
  final ValueChanged<String>? onFolder;
  final VoidCallback? onChoose;

  static IconData _icon(String path) =>
      switch (path.split(RegExp(r'[/\\]')).last) {
        'Downloads' => LucideIcons.download,
        'Desktop' => LucideIcons.monitor,
        'Documents' => LucideIcons.fileText,
        _ => LucideIcons.folder,
      };

  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final width = sidebarWidth(context);
    final small = width < 100;
    return Container(
      width: width,
      color: flux.ground,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: EdgeInsets.fromLTRB(small ? 21 : 22, 24, 12, 22),
            child: Row(
              children: [
                const Mark(size: 22),
                if (!small) ...[
                  const SizedBox(width: 10),
                  Text(
                    'FluxSort',
                    style: type(
                      16,
                      weight: 680,
                      width: 112,
                      spacing: -.2,
                      color: flux.text,
                    ),
                  ),
                ],
              ],
            ),
          ),
          for (final (index, (label, icon)) in pages.indexed)
            _Item(
              label,
              icon,
              small: small,
              selected: index == page,
              onTap: () => onPage(index),
            ),
          const SizedBox(height: 24),
          if (small)
            const Padding(
              padding: EdgeInsets.fromLTRB(16, 0, 16, 12),
              child: Divider(),
            )
          else
            Padding(
              padding: const EdgeInsets.fromLTRB(22, 0, 22, 6),
              child: Text('Folders', style: Type.small(flux.faint)),
            ),
          Expanded(
            child: ListView(
              children: [
                for (final path in folders)
                  _Item(
                    fileName(path),
                    _icon(path),
                    small: small,
                    tooltip: shown(path),
                    current: path == folder,
                    onTap: onFolder == null ? null : () => onFolder!(path),
                  ),
                _Item(
                  'Open folder…',
                  LucideIcons.folderOpen,
                  small: small,
                  onTap: onChoose,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _Item extends StatefulWidget {
  const _Item(
    this.label,
    this.icon, {
    required this.small,
    this.tooltip,
    this.selected = false,
    this.current = false,
    required this.onTap,
  });
  final String label;
  final IconData icon;
  final String? tooltip;
  final bool small;

  /// The page on screen, or the folder in use.
  final bool selected, current;
  final VoidCallback? onTap;
  @override
  State<_Item> createState() => _ItemState();
}

class _ItemState extends State<_Item> {
  bool hovered = false, focused = false;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final on = widget.onTap != null;
    final strong = widget.selected || widget.current;
    final color = strong || (hovered && on)
        ? flux.text
        : on
        ? flux.muted
        : flux.faint;
    final item = Semantics(
      button: true,
      selected: strong,
      enabled: on,
      label: widget.small ? widget.label : null,
      child: FocusableActionDetector(
        enabled: on,
        mouseCursor: SystemMouseCursors.click,
        onShowHoverHighlight: (on) => setState(() => hovered = on),
        onShowFocusHighlight: (on) => setState(() => focused = on),
        actions: {
          ActivateIntent: CallbackAction<ActivateIntent>(
            onInvoke: (_) => widget.onTap?.call(),
          ),
        },
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: widget.onTap,
          child: Container(
            height: 34,
            margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 1),
            padding: const EdgeInsets.symmetric(horizontal: 10),
            decoration: BoxDecoration(
              color: widget.selected
                  ? flux.raised
                  : hovered && on
                  ? flux.raised.withValues(alpha: .5)
                  : null,
              border: Border.all(
                color: focused ? flux.text : Colors.transparent,
              ),
              borderRadius: rounded,
            ),
            child: Row(
              mainAxisAlignment: widget.small
                  ? MainAxisAlignment.center
                  : MainAxisAlignment.start,
              children: [
                Icon(
                  widget.icon,
                  size: 16,
                  color: strong ? flux.accent : color,
                ),
                if (!widget.small) ...[
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      widget.label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: strong ? Type.strong(color) : Type.body(color),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
    final hint = widget.tooltip ?? (widget.small ? widget.label : null);
    return hint == null ? item : Tooltip(message: hint, child: item);
  }
}
