import 'package:flutter/material.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import '../core/api.dart';
import '../core/local.dart';
import '../ui/text.dart';
import '../ui/theme.dart';
import 'common.dart';

/// The engine writes this in front of its own reason once a person decides.
const _chosen = 'You selected this category. ';

/// One file: what it is, where it goes, why, and how to change that.
class Inspector extends StatefulWidget {
  const Inspector({
    super.key,
    required this.root,
    required this.move,
    required this.categories,
    required this.enabled,
    required this.onChange,
    this.fill = true,
  });

  /// Whether to take all the height there is, as the side panel does.
  final bool fill;
  final String root;
  final Json move;
  final List<String> categories;
  final bool enabled;
  final void Function(String action, String? category) onChange;
  @override
  State<Inspector> createState() => _InspectorState();
}

class _InspectorState extends State<Inspector> {
  final custom = TextEditingController();
  bool details = false;

  @override
  void dispose() {
    custom.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final move = widget.move;
    final category = '${move['category']}';
    final review = move['action'] == 'review';
    final moves = move['action'] == 'move';
    final snapshot = move['snapshot'] as Map? ?? const {};
    final size = snapshot['size'] as num?;
    final changed = snapshot['mtime_ns'] as num?;
    final facts = [
      if (size != null) bytes(size),
      if (changed != null)
        'changed ${date(DateTime.fromMillisecondsSinceEpoch(changed ~/ 1000000)).replaceFirst('T', 't').replaceFirst('Y', 'y')}',
    ].join(', ');
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: widget.fill ? MainAxisSize.max : MainAxisSize.min,
      children: [
        Flexible(
          fit: widget.fill ? FlexFit.tight : FlexFit.loose,
          child: ListView(
            shrinkWrap: !widget.fill,
            padding: const EdgeInsets.fromLTRB(20, 20, 20, 16),
            children: [
              _Plate(move: move, size: size ?? 0),
              const SizedBox(height: 16),
              SelectableText(
                fileName(move['source']),
                style: Type.title(flux.text),
              ),
              if (facts.isNotEmpty) Text(facts, style: Type.body(flux.faint)),
              const SizedBox(height: 14),
              _destination(flux, category, moves),
              if (move['conflict'] != null) ...[
                const SizedBox(height: 6),
                Text(shown(move['conflict']), style: Type.body(flux.warn)),
              ],
              const SizedBox(height: 18),
              ..._why(flux, review),
              const SizedBox(height: 22),
              Text(
                review ? 'Where should it go?' : 'Send it somewhere else',
                style: Type.strong(flux.text),
              ),
              const SizedBox(height: 10),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  for (final name in {...widget.categories, category})
                    _Folder(
                      name,
                      chosen: moves && name == category,
                      guess: review && name == category,
                      onTap: widget.enabled
                          ? () => widget.onChange('move', name)
                          : null,
                    ),
                ],
              ),
              const SizedBox(height: 10),
              TextField(
                controller: custom,
                enabled: widget.enabled,
                maxLength: 100,
                style: Type.body(),
                decoration: const InputDecoration(
                  hintText: 'Or name a new folder',
                  counterText: '',
                ),
                onSubmitted: (value) {
                  if (value.trim().isNotEmpty) {
                    widget.onChange('move', value.trim());
                  }
                },
              ),
              const SizedBox(height: 16),
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  style: const ButtonStyle(
                    padding: WidgetStatePropertyAll(
                      EdgeInsets.symmetric(horizontal: 8),
                    ),
                  ),
                  onPressed: () => setState(() => details = !details),
                  icon: Icon(
                    details
                        ? LucideIcons.chevronDown
                        : LucideIcons.chevronRight,
                  ),
                  label: const Text('What FluxSort looked at'),
                ),
              ),
              if (details) _evidence(flux),
            ],
          ),
        ),
        const Divider(),
        Padding(
          padding: const EdgeInsets.all(12),
          child: Row(
            children: [
              Expanded(
                child: OutlinedButton(
                  onPressed: widget.enabled
                      ? () => move['action'] == 'skip'
                            ? widget.onChange('move', category)
                            : widget.onChange('skip', null)
                      : null,
                  child: Text(
                    move['action'] == 'skip'
                        ? 'Move it after all'
                        : 'Leave it here',
                  ),
                ),
              ),
              if (review) ...[
                const SizedBox(width: 8),
                Expanded(
                  // Quieter than the one button that moves files.
                  child: FilledButton(
                    style: FilledButton.styleFrom(
                      backgroundColor: flux.raised,
                      foregroundColor: flux.text,
                    ),
                    onPressed: widget.enabled
                        ? () => widget.onChange('move', category)
                        : null,
                    child: Text(
                      'Use ${shown(category)}',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }

  Widget _destination(Flux flux, String category, bool moves) {
    if (!moves) {
      return Text('Stays where it is', style: Type.strong(flux.text));
    }
    return SelectableText.rich(
      TextSpan(
        children: [
          TextSpan(text: 'Goes to  ', style: Type.body(flux.faint)),
          TextSpan(
            text: shown(category),
            style: Type.strong(flux.category(category)),
          ),
          // A conflict already says what the new name is, and why.
          if (widget.move['conflict'] == null &&
              fileName(widget.move['destination']) !=
                  fileName(widget.move['source']))
            TextSpan(
              text: '  as ${fileName(widget.move['destination'])}',
              style: Type.body(flux.text),
            ),
        ],
      ),
    );
  }

  List<Widget> _why(Flux flux, bool review) {
    final reason = '${widget.move['reason']}';
    if (reason.startsWith(_chosen)) {
      return [
        Text('Your choice', style: Type.strong(flux.accent)),
        const SizedBox(height: 2),
        Text(
          shown(reason.substring(_chosen.length)),
          style: Type.body(flux.muted),
        ),
      ];
    }
    // Confidence is a rule of thumb, so a word is more honest than a percentage.
    final level = widget.move['confidence'] as num? ?? 0;
    final (word, filled, color) = level >= .85
        ? ('Strong match', 3, flux.good)
        : level >= .5
        ? ('Likely match', 2, flux.warn)
        : ('Unsure', 1, flux.bad);
    return [
      Row(
        children: [
          for (var i = 0; i < 3; i++)
            Padding(
              padding: const EdgeInsets.only(right: 3),
              child: Square(
                i < filled ? color : flux.faint,
                filled: i < filled,
                size: 9,
              ),
            ),
          const SizedBox(width: 6),
          Text(word, style: Type.strong(color)),
        ],
      ),
      const SizedBox(height: 4),
      Text(shown(reason), style: Type.body(flux.muted)),
    ];
  }

  Widget _evidence(Flux flux) {
    final evidence = Map<String, dynamic>.from(
      widget.move['evidence'] as Map? ?? {},
    );
    final lines = {
      'From': shown(widget.move['source']),
      if (widget.move['action'] == 'move')
        'To': shown(widget.move['destination']),
      for (final entry in evidence.entries)
        if (entry.value != null && '${entry.value}'.isNotEmpty)
          entry.key.replaceAll('_', ' '): shown(entry.value),
      if (strings(widget.move['reason_codes']).isNotEmpty)
        'rules matched': strings(widget.move['reason_codes']).join(', '),
    };
    return Padding(
      padding: const EdgeInsets.fromLTRB(8, 6, 0, 0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final MapEntry(:key, :value) in lines.entries)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: SelectableText.rich(
                TextSpan(
                  children: [
                    TextSpan(
                      text: '${key[0].toUpperCase()}${key.substring(1)}\n',
                      style: Type.small(flux.faint),
                    ),
                    TextSpan(text: value, style: Type.small(flux.muted)),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _Folder extends StatefulWidget {
  const _Folder(
    this.name, {
    required this.chosen,
    required this.guess,
    required this.onTap,
  });
  final String name;
  final bool chosen, guess;
  final VoidCallback? onTap;
  @override
  State<_Folder> createState() => _FolderState();
}

class _FolderState extends State<_Folder> {
  bool hovered = false, focused = false;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final color = flux.category(widget.name);
    return Semantics(
      button: true,
      selected: widget.chosen,
      enabled: widget.onTap != null,
      child: FocusableActionDetector(
        enabled: widget.onTap != null,
        mouseCursor: SystemMouseCursors.click,
        onShowHoverHighlight: (on) => setState(() => hovered = on),
        onShowFocusHighlight: (on) => setState(() => focused = on),
        actions: {
          ActivateIntent: CallbackAction<ActivateIntent>(
            onInvoke: (_) => widget.onTap?.call(),
          ),
        },
        child: GestureDetector(
          onTap: widget.onTap,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
            decoration: BoxDecoration(
              color: widget.chosen
                  ? flux.wash(color, .2)
                  : hovered
                  ? flux.raised
                  : null,
              border: Border.all(
                color: focused
                    ? flux.text
                    : widget.chosen || widget.guess
                    ? color
                    : flux.line,
              ),
              borderRadius: rounded,
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Square(color, filled: !widget.guess, size: 8),
                const SizedBox(width: 8),
                Flexible(
                  child: Text(
                    shown(widget.name),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: Type.body(flux.text),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// The picture itself when there is one, otherwise the type set large.
class _Plate extends StatelessWidget {
  const _Plate({required this.move, required this.size});
  final Json move;
  final num size;
  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    final color = move['action'] == 'review'
        ? flux.faint
        : flux.category('${move['category']}');
    final ext = extensionOf(move['source']);
    final plain = Container(
      color: flux.wash(color, flux.dark ? .13 : .12),
      alignment: Alignment.bottomLeft,
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
      child: ext.isEmpty
          ? Icon(LucideIcons.fileQuestionMark, size: 40, color: color)
          : Text(
              ext,
              style: type(36, weight: 700, width: 118, height: 1, color: color),
            ),
    );
    final picture = thumbnail('${move['source']}', size, plain);
    return ExcludeSemantics(
      child: ClipRRect(
        borderRadius: rounded,
        child: SizedBox(
          height: picture == null ? 72 : 176,
          child: picture == null
              ? plain
              : ColoredBox(color: flux.ground, child: picture),
        ),
      ),
    );
  }
}
