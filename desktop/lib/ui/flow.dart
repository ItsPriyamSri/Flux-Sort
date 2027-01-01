import 'dart:math';
import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'text.dart';
import 'theme.dart';

enum FlowKind { move, review, stay }

/// One place files end up: a destination folder, or one of the two groups that
/// do not move.
@immutable
class FlowGroup {
  const FlowGroup(this.id, this.label, this.color, this.count, this.kind);
  final String id;
  final String label;
  final Color color;
  final int count;
  final FlowKind kind;
}

/// A group given a slot along the bottom. Small folders may share one slot.
class _Slot {
  _Slot(this.groups, this.left, this.width);
  final List<FlowGroup> groups;
  final double left, width;
  int get count => groups.fold(0, (sum, group) => sum + group.count);
  FlowGroup get first => groups.first;
  Set<String> get ids => {for (final group in groups) group.id};
}

/// The signature of the app: a folder's files along the top in the order they
/// really sit there, pouring down into the folders they belong to.
///
/// It is the preview, the legend, the filter and the progress bar at once.
class FlowField extends StatefulWidget {
  const FlowField({
    super.key,
    required this.groups,
    required this.order,
    this.progress,
    this.selected = const {},
    this.marked,
    this.onSelect,
    this.onDrop,
  });

  final List<FlowGroup> groups;

  /// For each file, in folder order, its index in [groups].
  final List<int> order;

  /// How much of the move is done, or null when nothing is moving.
  final double? progress;
  final Set<String> selected;

  /// The position in [order] of the file being looked at.
  final int? marked;
  final void Function(Set<String> ids)? onSelect;

  /// Called with a file ID dragged onto a folder.
  final void Function(String id, FlowGroup group)? onDrop;

  @override
  State<FlowField> createState() => _FlowFieldState();
}

class _FlowFieldState extends State<FlowField> with TickerProviderStateMixin {
  late final pour = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 1100),
  );
  late final eased = CurvedAnimation(
    parent: pour,
    curve: Curves.easeInOutCubic,
  );
  late final advance = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 350),
    value: widget.progress ?? 0,
  );
  Set<String> hovered = const {};

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (MediaQuery.disableAnimationsOf(context)) {
      pour.value = 1;
    } else if (pour.status == AnimationStatus.dismissed) {
      pour.forward();
    }
  }

  @override
  void didUpdateWidget(FlowField old) {
    super.didUpdateWidget(old);
    final progress = widget.progress;
    if (progress != null && progress != advance.value) {
      if (MediaQuery.disableAnimationsOf(context)) {
        advance.value = progress;
      } else {
        advance.animateTo(progress, curve: Curves.easeOut);
      }
    }
  }

  @override
  void dispose() {
    eased.dispose();
    pour.dispose();
    advance.dispose();
    super.dispose();
  }

  static const _gap = 4.0;

  double _wanted(_Slot slot) =>
      (slot.first.kind == FlowKind.move ? 62 : 74) +
      min(slot.groups.length > 1 ? 9 : slot.first.label.length, 15) * 4.6;

  /// Slots are proportional, but never too narrow for their own label. When
  /// that cannot fit, the smallest folders share the last slot.
  List<_Slot> _layout(double width) {
    final groups = widget.groups.where((group) => group.count > 0).toList();
    var slots = [
      for (final group in groups) _Slot([group], 0, 0),
    ];
    double needed() =>
        slots.fold(0.0, (sum, slot) => sum + _wanted(slot)) +
        _gap * max(0, slots.length - 1);
    while (slots.length > 2 && needed() > width) {
      final folders =
          slots.where((slot) => slot.first.kind == FlowKind.move).toList()
            ..sort((a, b) => a.count.compareTo(b.count));
      if (folders.length < 2) break;
      final merged = _Slot([...folders[1].groups, ...folders[0].groups], 0, 0);
      final at = slots.indexOf(
        slots.lastWhere((slot) => slot == folders[0] || slot == folders[1]),
      );
      slots = [
        for (var i = 0; i < slots.length; i++)
          if (i == at)
            merged
          else if (slots[i] != folders[0] && slots[i] != folders[1])
            slots[i],
      ];
    }
    if (slots.isEmpty) return slots;
    final usable = width - _gap * (slots.length - 1);
    final total = slots.fold(0, (sum, slot) => sum + slot.count);
    final minimums = [for (final slot in slots) _wanted(slot)];
    final floor = minimums.fold(0.0, (sum, value) => sum + value);
    final widths = List<double>.filled(slots.length, 0);
    if (floor >= usable) {
      for (var i = 0; i < slots.length; i++) {
        widths[i] = usable * minimums[i] / floor;
      }
    } else {
      // Slots that are too small take their minimum; the rest share the remainder.
      final fixed = <int>{};
      for (var changed = true; changed;) {
        changed = false;
        final free = [
          for (var i = 0; i < slots.length; i++)
            if (!fixed.contains(i)) i,
        ];
        final space = usable - fixed.fold(0.0, (sum, i) => sum + minimums[i]);
        final files = free.fold(0, (sum, i) => sum + slots[i].count);
        for (final i in free) {
          widths[i] = space * slots[i].count / max(files, 1);
          if (widths[i] < minimums[i]) {
            fixed.add(i);
            widths[i] = minimums[i];
            changed = true;
          }
        }
      }
    }
    assert(total >= 0);
    var left = 0.0;
    return [
      for (var i = 0; i < slots.length; i++)
        _Slot(
          slots[i].groups,
          (left += i == 0 ? 0 : widths[i - 1] + _gap),
          widths[i],
        ),
    ];
  }

  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    return LayoutBuilder(
      builder: (context, constraints) {
        final slots = _layout(constraints.maxWidth);
        final focus = hovered.isNotEmpty ? hovered : widget.selected;
        return Stack(
          children: [
            Positioned.fill(
              bottom: 30,
              child: RepaintBoundary(
                child: CustomPaint(
                  painter: _FlowPainter(
                    groups: widget.groups,
                    slots: slots,
                    order: widget.order,
                    focus: focus,
                    marked: widget.marked,
                    flux: flux,
                    pour: eased,
                    advance: widget.progress == null ? null : advance,
                  ),
                ),
              ),
            ),
            for (final slot in slots)
              Positioned(
                left: slot.left,
                width: slot.width,
                // Overlaps the bar, so the bar itself is part of the button.
                height: 46,
                bottom: 0,
                child: _label(flux, slot, focus),
              ),
          ],
        );
      },
    );
  }

  Widget _label(Flux flux, _Slot slot, Set<String> focus) {
    final many = slot.groups.length > 1;
    final name = many ? '${slot.groups.length} folders' : slot.first.label;
    final active = focus.isEmpty || focus.intersection(slot.ids).isNotEmpty;
    final chosen = widget.selected.intersection(slot.ids).isNotEmpty;
    Widget label(bool dropping) => Semantics(
      button: widget.onSelect != null,
      selected: chosen,
      label: '$name, ${count(slot.count, 'file')}',
      excludeSemantics: true,
      child: FocusableActionDetector(
        enabled: widget.onSelect != null,
        mouseCursor: widget.onSelect == null
            ? MouseCursor.defer
            : SystemMouseCursors.click,
        onShowHoverHighlight: (on) =>
            setState(() => hovered = on ? slot.ids : const {}),
        onShowFocusHighlight: (on) =>
            setState(() => hovered = on ? slot.ids : const {}),
        actions: {
          ActivateIntent: CallbackAction<ActivateIntent>(
            onInvoke: (_) => widget.onSelect?.call(slot.ids),
          ),
        },
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: widget.onSelect == null
              ? null
              : () => widget.onSelect!(slot.ids),
          child: Tooltip(
            message: many
                ? slot.groups
                      .map((group) => '${group.label} ${group.count}')
                      .join('\n')
                : '',
            child: Container(
              alignment: Alignment.bottomLeft,
              padding: const EdgeInsets.fromLTRB(1, 0, 4, 4),
              decoration: dropping
                  ? BoxDecoration(
                      color: slot.first.color.withValues(alpha: .25),
                      borderRadius: const BorderRadius.all(Radius.circular(3)),
                    )
                  : null,
              child: AnimatedOpacity(
                duration: const Duration(milliseconds: 120),
                opacity: active ? 1 : .45,
                child: Row(
                  children: [
                    Flexible(
                      child: Text(
                        shown(name),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: type(
                          12.5,
                          weight: 600,
                          height: 1.4,
                          color: chosen ? flux.accent : flux.text,
                        ),
                      ),
                    ),
                    const SizedBox(width: 6),
                    Text(
                      grouped(slot.count),
                      style: type(12.5, height: 1.4, color: flux.faint),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
    if (widget.onDrop == null || many || slot.first.kind == FlowKind.review) {
      return label(false);
    }
    return DragTarget<String>(
      onAcceptWithDetails: (details) =>
          widget.onDrop!(details.data, slot.first),
      builder: (_, candidates, _) => label(candidates.isNotEmpty),
    );
  }
}

class _FlowPainter extends CustomPainter {
  _FlowPainter({
    required this.groups,
    required this.slots,
    required this.order,
    required this.focus,
    required this.marked,
    required this.flux,
    required this.pour,
    required this.advance,
  }) : super(repaint: Listenable.merge([pour, advance]));

  final List<FlowGroup> groups;
  final List<_Slot> slots;
  final List<int> order;
  final Set<String> focus;
  final int? marked;
  final Flux flux;
  final Animation<double> pour;
  final Animation<double>? advance;

  static const bar = 10.0;

  @override
  void paint(Canvas canvas, Size size) {
    if (order.isEmpty || slots.isEmpty) return;
    final slotOf = <int, int>{};
    for (var s = 0; s < slots.length; s++) {
      for (final group in slots[s].groups) {
        slotOf[groups.indexOf(group)] = s;
      }
    }
    // Thousands of files would be sub-pixel threads, so draw an even sample.
    final most = max(1, size.width ~/ 4);
    final sampled = order.length <= most
        ? [for (var i = 0; i < order.length; i++) i]
        : [for (var i = 0; i < most; i++) i * order.length ~/ most];
    final inSlot = List<int>.filled(slots.length, 0);
    for (final i in sampled) {
      inSlot[slotOf[order[i]]!]++;
    }
    // Inside a shared slot, files still sit together by folder.
    final ranks = <int, int>{};
    final placed = List<int>.filled(slots.length, 0);
    for (var g = 0; g < groups.length; g++) {
      for (final i in sampled) {
        if (order[i] == g) ranks[i] = placed[slotOf[g]!]++;
      }
    }

    final tick = size.width / sampled.length;
    final space = tick > 5 ? 1.5 : 0.0;
    final top = bar + 3, bottom = size.height - bar - 3;
    final moving = [
      for (final i in sampled)
        if (groups[order[i]].kind == FlowKind.move) i,
    ];
    final finished = (advance?.value ?? 1) * moving.length;
    var turn = 0;

    final shaders = <Color, ui.Shader>{};
    for (var n = 0; n < sampled.length; n++) {
      final i = sampled[n];
      final group = groups[order[i]];
      final slot = slots[slotOf[order[i]]!];
      final moves = group.kind == FlowKind.move;
      var done = 1.0;
      if (advance != null && moves) done = (finished - turn).clamp(0.0, 1.0);
      if (moves) turn++;

      final active = focus.isEmpty || focus.contains(group.id);
      final strength =
          (active ? 1.0 : .16) *
          (moves ? 1.0 : .5) *
          (advance == null ? 1.0 : .22 + .78 * done);
      final color = moves ? group.color : flux.faint;

      final x0 = n * tick, x1 = x0 + tick - space;
      final each = slot.width / max(1, inSlot[slotOf[order[i]]!]);
      final y0 = slot.left + ranks[i]! * each;
      final y1 = y0 + each - (each > 5 ? 1.0 : 0);

      final solid = Paint()
        ..color = color.withValues(alpha: moves ? strength : strength * .9);
      _block(canvas, Rect.fromLTRB(x0, 0, x1, bar), solid, moves);

      // Each ribbon starts a little after the one before it.
      final reach = (pour.value * 1.5 - .5 * n / sampled.length).clamp(
        0.0,
        1.0,
      );
      if (reach > 0) {
        final middle = (top + bottom) / 2;
        final path = Path()
          ..moveTo(x0, top)
          ..cubicTo(x0, middle, y0, middle, y0, bottom)
          ..lineTo(y1, bottom)
          ..cubicTo(y1, middle, x1, middle, x1, top)
          ..close();
        final shader = shaders[color] ??= ui.Gradient.linear(
          Offset(0, top),
          Offset(0, bottom),
          [
            color.withValues(alpha: flux.dark ? .62 : .55),
            color.withValues(alpha: flux.dark ? .17 : .2),
            color.withValues(alpha: flux.dark ? .42 : .42),
          ],
          const [0, .55, 1],
        );
        canvas.save();
        if (reach < 1) {
          canvas.clipRect(
            Rect.fromLTRB(0, 0, size.width, top + (bottom - top) * reach),
          );
        }
        canvas.drawPath(
          path,
          Paint()
            ..shader = shader
            ..color = Colors.white.withValues(
              alpha: i == marked ? 1 : strength,
            ),
        );
        if (i == marked) {
          canvas.drawPath(
            path,
            Paint()..color = flux.text.withValues(alpha: .55),
          );
        }
        canvas.restore();
      }
    }

    // The folders the files land in.
    final landed = ((pour.value - .55) / .45).clamp(0.0, 1.0);
    for (var s = 0; s < slots.length; s++) {
      final slot = slots[s];
      var left = slot.left;
      for (final group in slot.groups) {
        final width = slot.width * group.count / slot.count;
        final active = focus.isEmpty || focus.contains(group.id);
        final moves = group.kind == FlowKind.move;
        final color = moves ? group.color : flux.faint;
        final rect = Rect.fromLTWH(left, size.height - bar, width, bar);
        final shade = (active ? 1.0 : .25) * landed;
        if (advance != null && moves) {
          final mine = [
            for (var k = 0; k < moving.length; k++)
              if (groups[order[moving[k]]] == group) k,
          ];
          final full = mine.isEmpty
              ? advance!.value
              : mine.fold(0.0, (sum, k) => sum + (finished - k).clamp(0, 1)) /
                    mine.length;
          _block(
            canvas,
            rect,
            Paint()..color = color.withValues(alpha: .2 * shade),
            true,
          );
          _block(
            canvas,
            Rect.fromLTWH(rect.left, rect.top, rect.width * full, bar),
            Paint()..color = color.withValues(alpha: shade),
            true,
          );
        } else {
          _block(
            canvas,
            rect,
            Paint()..color = color.withValues(alpha: shade * (moves ? 1 : .8)),
            moves,
          );
        }
        left += width;
      }
    }
  }

  /// Solid when files move; hatched when they stay, so that is never only a hue.
  void _block(Canvas canvas, Rect rect, Paint paint, bool solid) {
    if (rect.width <= 0) return;
    final shape = RRect.fromRectAndRadius(
      rect,
      Radius.circular(min(2, rect.width / 3)),
    );
    if (solid) {
      canvas.drawRRect(shape, paint);
      return;
    }
    canvas.save();
    canvas.clipRRect(shape);
    final hatch = Paint()
      ..color = paint.color
      ..strokeWidth = 1.6;
    // Anchored to the window so neighbouring blocks line up.
    final start = (rect.left / 5).floor() * 5.0 - rect.height;
    for (var x = start; x < rect.right + rect.height; x += 5) {
      canvas.drawLine(
        Offset(x, rect.bottom),
        Offset(x + rect.height, rect.top),
        hatch,
      );
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(_FlowPainter old) =>
      old.groups != groups ||
      old.order != order ||
      old.focus != focus ||
      old.marked != marked ||
      old.flux != flux ||
      old.slots.length != slots.length ||
      (slots.isNotEmpty && old.slots.last.width != slots.last.width) ||
      old.advance != advance;
}

/// The same picture without labels or data, for the screens that have none.
class FlowArt extends StatelessWidget {
  const FlowArt({super.key, this.lit = 1, this.neutral = false});

  /// How much of it has colour, from 0 to 1.
  final double lit;
  final bool neutral;

  @override
  Widget build(BuildContext context) {
    final flux = Flux.of(context);
    return ExcludeSemantics(
      child: TweenAnimationBuilder<double>(
        tween: Tween(begin: lit, end: lit),
        duration: MediaQuery.disableAnimationsOf(context)
            ? Duration.zero
            : const Duration(milliseconds: 500),
        curve: Curves.easeOutCubic,
        builder: (_, value, _) => RepaintBoundary(
          child: CustomPaint(
            size: Size.infinite,
            painter: _ArtPainter(flux, value, neutral),
          ),
        ),
      ),
    );
  }
}

class _ArtPainter extends CustomPainter {
  _ArtPainter(this.flux, this.lit, this.neutral);
  final Flux flux;
  final double lit;
  final bool neutral;

  @override
  void paint(Canvas canvas, Size size) {
    // Fewer, broader streams in a small space, so they never turn to noise.
    final shares = size.width < 420
        ? const [7, 6, 4, 3, 3, 2]
        : size.width < 800
        ? const [14, 12, 8, 7, 6, 5]
        : const [26, 22, 15, 13, 11, 9];
    final random = Random(11);
    final order = [
      for (var g = 0; g < shares.length; g++)
        for (var i = 0; i < shares[g]; i++) g,
    ]..shuffle(random);
    final total = order.length;
    const gap = 6.0;
    final usable = size.width - gap * (shares.length - 1);
    final starts = <double>[];
    var left = 0.0;
    for (final share in shares) {
      starts.add(left);
      left += usable * share / total + gap;
    }
    final used = List<int>.filled(shares.length, 0);
    final tick = size.width / total;
    for (var n = 0; n < total; n++) {
      final g = order[n];
      final x0 = n * tick, x1 = x0 + tick - 1.5;
      final each = usable / total;
      final y0 = starts[g] + used[g]++ * each, y1 = y0 + each - 1;
      final on = (lit * 1.3 - .3 * n / total).clamp(0.0, 1.0);
      final color = neutral
          ? flux.faint
          : Color.lerp(flux.faint, flux.hues[g], on)!;
      final strength = .35 + .65 * on;
      final middle = size.height / 2;
      canvas.drawPath(
        Path()
          ..moveTo(x0, 0)
          ..cubicTo(x0, middle, y0, middle, y0, size.height)
          ..lineTo(y1, size.height)
          ..cubicTo(y1, middle, x1, middle, x1, 0)
          ..close(),
        Paint()
          ..shader = ui.Gradient.linear(
            Offset.zero,
            Offset(0, size.height),
            [
              color.withValues(alpha: .75 * strength),
              color.withValues(alpha: .2 * strength),
              color.withValues(alpha: .6 * strength),
            ],
            const [0, .55, 1],
          ),
      );
    }
  }

  @override
  bool shouldRepaint(_ArtPainter old) =>
      old.lit != lit || old.flux != flux || old.neutral != neutral;
}

/// A batch's make-up in one line, for lists.
class FlowStrip extends StatelessWidget {
  const FlowStrip(
    this.parts, {
    super.key,
    this.height = 6,
    this.dimmed = false,
  });
  final List<(Color, int)> parts;
  final double height;
  final bool dimmed;
  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: Opacity(
      opacity: dimmed ? .35 : 1,
      child: ClipRRect(
        borderRadius: const BorderRadius.all(Radius.circular(2)),
        child: SizedBox(
          height: height,
          child: Row(
            children: [
              for (final (index, (color, files)) in parts.indexed)
                Expanded(
                  flex: max(1, files),
                  child: Container(
                    margin: EdgeInsets.only(left: index == 0 ? 0 : 1.5),
                    color: color,
                  ),
                ),
            ],
          ),
        ),
      ),
    ),
  );
}

/// Three streams crossing into order: the app's mark.
class Mark extends StatelessWidget {
  const Mark({super.key, this.size = 20});
  final double size;
  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: CustomPaint(
      size: Size.square(size),
      painter: _MarkPainter(Flux.of(context)),
    ),
  );
}

class _MarkPainter extends CustomPainter {
  _MarkPainter(this.flux);
  final Flux flux;
  @override
  void paint(Canvas canvas, Size size) {
    final band = size.width * .26, step = (size.width - band) / 2;
    final h = size.height;
    void stream(int from, int to, Color color) {
      final a = from * step, b = to * step;
      canvas.drawPath(
        Path()
          ..moveTo(a, 0)
          ..cubicTo(a, h * .5, b, h * .5, b, h)
          ..lineTo(b + band, h)
          ..cubicTo(b + band, h * .5, a + band, h * .5, a + band, 0)
          ..close(),
        Paint()..color = color,
      );
    }

    stream(1, 0, flux.hues[0]);
    stream(2, 1, flux.hues[1]);
    stream(0, 2, flux.accent);
  }

  @override
  bool shouldRepaint(_MarkPainter old) => old.flux != flux;
}
