import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

/// FluxSort's look. The chrome is neutral with one copper accent, so any other
/// hue on screen always means a category. The values match the terminal app.
@immutable
class Flux extends ThemeExtension<Flux> {
  const Flux({
    required this.dark,
    required this.ground,
    required this.panel,
    required this.raised,
    required this.line,
    required this.faint,
    required this.muted,
    required this.text,
    required this.accent,
    required this.onAccent,
    required this.good,
    required this.warn,
    required this.bad,
    required this.hues,
  });

  final bool dark;

  /// The window, the surfaces on it, and hovered or selected things on those.
  final Color ground, panel, raised;
  final Color line, faint, muted, text;
  final Color accent, onAccent, good, warn, bad;

  /// Document, image, video, audio, archive, code.
  final List<Color> hues;

  static Flux of(BuildContext context) => Theme.of(context).extension<Flux>()!;

  static const _dark = Flux(
    dark: true,
    ground: Color(0xFF17191D),
    panel: Color(0xFF1D2025),
    raised: Color(0xFF282C33),
    line: Color(0xFF2E333B),
    faint: Color(0xFF7F8996),
    muted: Color(0xFFA3ABB6),
    text: Color(0xFFE6E9ED),
    accent: Color(0xFFE59A62),
    onAccent: Color(0xFF241206),
    good: Color(0xFF8FC08A),
    warn: Color(0xFFE3BD62),
    bad: Color(0xFFEC8279),
    hues: [
      Color(0xFF78A9DC),
      Color(0xFFDC8FB8),
      Color(0xFFE0796D),
      Color(0xFFDCC06A),
      Color(0xFFA990D8),
      Color(0xFF86BD84),
    ],
  );
  static const _light = Flux(
    dark: false,
    ground: Color(0xFFF1F3F5),
    panel: Color(0xFFFBFCFD),
    raised: Color(0xFFE6EAEE),
    line: Color(0xFFD8DDE3),
    faint: Color(0xFF66707C),
    muted: Color(0xFF4F5864),
    text: Color(0xFF191E24),
    accent: Color(0xFFA34A17),
    onAccent: Color(0xFFFFFFFF),
    good: Color(0xFF2F7D3B),
    warn: Color(0xFF7F5900),
    bad: Color(0xFFB0291F),
    hues: [
      Color(0xFF3F7FCB),
      Color(0xFFCB5A97),
      Color(0xFFD65B47),
      Color(0xFFC6991C),
      Color(0xFF8565CC),
      Color(0xFF4A9A5B),
    ],
  );

  static const _slots = {
    'Documents': 0,
    'Ebooks': 0,
    'Images': 1,
    'Fonts': 1,
    'Videos': 2,
    '3D Models': 2,
    'Audio': 3,
    'Archives': 4,
    'Mobile': 4,
    'Code': 5,
    'Web': 5,
    'Data': 5,
  };

  /// A folder the user named takes the accent: it is their choice, not a type.
  Color category(String name) {
    final slot = _slots[name];
    if (slot != null) return hues[slot];
    return const {'Other', 'Miscellaneous', 'System'}.contains(name)
        ? faint
        : accent;
  }

  /// A solid tint, because translucent rows would show through pinned headers.
  Color wash(Color color, [double amount = .12]) =>
      Color.alphaBlend(color.withValues(alpha: amount), panel);

  @override
  Flux copyWith() => this;
  @override
  Flux lerp(Flux? other, double t) => t < .5 ? this : other ?? this;
}

/// The bundled font is variable, so weight and width are set as axes.
TextStyle type(
  double size, {
  double weight = 420,
  double width = 100,
  double? height,
  Color? color,
  double spacing = 0,
}) => TextStyle(
  fontFamily: 'Mona Sans',
  fontFamilyFallback: switch (defaultTargetPlatform) {
    TargetPlatform.windows => const ['Segoe UI'],
    TargetPlatform.macOS => const ['.AppleSystemUIFont'],
    _ => const ['sans-serif'],
  },
  fontSize: size,
  height: height,
  letterSpacing: spacing,
  color: color,
  // Fallback fonts for other scripts follow the named weight.
  fontWeight: weight >= 550 ? FontWeight.w600 : FontWeight.w400,
  fontVariations: [FontVariation('wght', weight), FontVariation('wdth', width)],
);

/// The sizes the app uses, plus the small label on the flow.
abstract final class Type {
  static TextStyle display([Color? color]) => type(
    30,
    weight: 620,
    width: 112,
    height: 1.15,
    spacing: -.5,
    color: color,
  );
  static TextStyle heading([Color? color]) => type(
    22,
    weight: 620,
    width: 108,
    height: 1.25,
    spacing: -.3,
    color: color,
  );
  static TextStyle title([Color? color]) => type(
    17,
    weight: 620,
    width: 106,
    height: 1.3,
    spacing: -.1,
    color: color,
  );
  static TextStyle strong([Color? color]) =>
      type(13, weight: 600, height: 1.45, color: color);
  static TextStyle body([Color? color]) => type(13, height: 1.45, color: color);
  static TextStyle small([Color? color]) => type(12, height: 1.4, color: color);
}

const corner = Radius.circular(6);
const rounded = BorderRadius.all(corner);

ThemeData workspaceTheme(Brightness brightness) {
  final flux = brightness == Brightness.dark ? Flux._dark : Flux._light;
  final scheme =
      ColorScheme.fromSeed(
        seedColor: flux.accent,
        brightness: brightness,
      ).copyWith(
        primary: flux.accent,
        onPrimary: flux.onAccent,
        secondary: flux.text,
        secondaryContainer: flux.raised,
        onSecondaryContainer: flux.text,
        surface: flux.panel,
        onSurface: flux.text,
        onSurfaceVariant: flux.muted,
        surfaceTint: Colors.transparent,
        outline: flux.faint,
        outlineVariant: flux.line,
        error: flux.bad,
      );
  final plain = RoundedRectangleBorder(borderRadius: rounded);

  // Keyboard focus is always a visible ring, never only a tint.
  WidgetStateProperty<BorderSide?> ring(BorderSide rest) =>
      WidgetStateProperty.resolveWith(
        (states) => states.contains(WidgetState.focused)
            ? BorderSide(color: flux.text, width: 2)
            : rest,
      );
  ButtonStyle button({
    required Color? fill,
    required Color label,
    required Color hover,
    BorderSide side = BorderSide.none,
  }) => ButtonStyle(
    textStyle: WidgetStatePropertyAll(Type.strong()),
    minimumSize: const WidgetStatePropertyAll(Size(0, 36)),
    padding: const WidgetStatePropertyAll(
      EdgeInsets.symmetric(horizontal: 14, vertical: 8),
    ),
    shape: WidgetStatePropertyAll(plain),
    side: ring(side),
    elevation: const WidgetStatePropertyAll(0),
    splashFactory: NoSplash.splashFactory,
    overlayColor: const WidgetStatePropertyAll(Colors.transparent),
    iconSize: const WidgetStatePropertyAll(16),
    backgroundColor: WidgetStateProperty.resolveWith((states) {
      if (states.contains(WidgetState.disabled)) {
        return fill == null ? null : flux.raised;
      }
      return states.contains(WidgetState.hovered) ||
              states.contains(WidgetState.pressed)
          ? hover
          : fill;
    }),
    foregroundColor: WidgetStateProperty.resolveWith(
      (states) => states.contains(WidgetState.disabled) ? flux.faint : label,
    ),
  );

  OutlineInputBorder field(Color color, [double width = 1]) =>
      OutlineInputBorder(
        borderRadius: rounded,
        borderSide: BorderSide(color: color, width: width),
      );

  return ThemeData(
    useMaterial3: true,
    brightness: brightness,
    colorScheme: scheme,
    extensions: [flux],
    scaffoldBackgroundColor: flux.ground,
    canvasColor: flux.panel,
    splashFactory: NoSplash.splashFactory,
    highlightColor: Colors.transparent,
    hoverColor: flux.raised.withValues(alpha: .6),
    focusColor: flux.raised,
    visualDensity: VisualDensity.standard,
    textTheme: TextTheme(
      headlineSmall: Type.display(flux.text),
      titleLarge: Type.title(flux.text),
      titleMedium: Type.strong(flux.text),
      bodyLarge: Type.body(flux.text),
      bodyMedium: Type.body(flux.text),
      bodySmall: Type.small(flux.muted),
      labelLarge: Type.strong(flux.text),
      labelMedium: Type.small(flux.text),
    ),
    iconTheme: IconThemeData(color: flux.muted, size: 16),
    dividerTheme: DividerThemeData(color: flux.line, thickness: 1, space: 1),
    filledButtonTheme: FilledButtonThemeData(
      style: button(
        fill: flux.accent,
        label: flux.onAccent,
        hover: Color.alphaBlend(
          (flux.dark ? Colors.white : Colors.black).withValues(alpha: .14),
          flux.accent,
        ),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: button(
        fill: null,
        label: flux.text,
        hover: flux.raised,
        side: BorderSide(
          color: Color.lerp(flux.line, flux.faint, flux.dark ? .35 : .3)!,
        ),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: button(fill: null, label: flux.muted, hover: flux.raised),
    ),
    iconButtonTheme: IconButtonThemeData(
      style: button(fill: null, label: flux.muted, hover: flux.raised).copyWith(
        padding: const WidgetStatePropertyAll(EdgeInsets.zero),
        minimumSize: const WidgetStatePropertyAll(Size(32, 32)),
        tapTargetSize: MaterialTapTargetSize.shrinkWrap,
      ),
    ),
    segmentedButtonTheme: SegmentedButtonThemeData(
      style:
          button(
            fill: null,
            label: flux.muted,
            hover: flux.raised,
            side: BorderSide(
              color: Color.lerp(flux.line, flux.faint, flux.dark ? .35 : .3)!,
            ),
          ).copyWith(
            backgroundColor: WidgetStateProperty.resolveWith(
              (states) => states.contains(WidgetState.selected)
                  ? flux.raised
                  : states.contains(WidgetState.hovered)
                  ? flux.raised.withValues(alpha: .5)
                  : null,
            ),
            foregroundColor: WidgetStateProperty.resolveWith(
              (states) => states.contains(WidgetState.disabled)
                  ? flux.faint
                  : states.contains(WidgetState.selected)
                  ? flux.accent
                  : flux.muted,
            ),
          ),
    ),
    switchTheme: SwitchThemeData(
      trackOutlineColor: WidgetStateProperty.resolveWith(
        (states) => states.contains(WidgetState.focused)
            ? flux.text
            : states.contains(WidgetState.selected)
            ? Colors.transparent
            : flux.faint,
      ),
      trackOutlineWidth: WidgetStateProperty.resolveWith(
        (states) => states.contains(WidgetState.focused) ? 2 : 1,
      ),
      trackColor: WidgetStateProperty.resolveWith(
        (states) => states.contains(WidgetState.selected)
            ? flux.accent.withValues(
                alpha: states.contains(WidgetState.disabled) ? .4 : 1,
              )
            : flux.panel,
      ),
      thumbColor: WidgetStateProperty.resolveWith(
        (states) =>
            states.contains(WidgetState.selected) ? flux.onAccent : flux.faint,
      ),
      overlayColor: const WidgetStatePropertyAll(Colors.transparent),
    ),
    inputDecorationTheme: InputDecorationThemeData(
      isDense: true,
      filled: true,
      fillColor: flux.ground,
      contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
      hintStyle: Type.body(flux.faint),
      labelStyle: Type.body(flux.muted),
      floatingLabelStyle: Type.body(flux.muted),
      helperStyle: Type.small(flux.faint),
      errorStyle: Type.small(flux.bad),
      border: field(flux.line),
      enabledBorder: field(
        Color.lerp(flux.line, flux.faint, flux.dark ? .35 : .3)!,
      ),
      focusedBorder: field(flux.accent, 1.5),
      errorBorder: field(flux.bad),
      focusedErrorBorder: field(flux.bad, 1.5),
    ),
    textSelectionTheme: TextSelectionThemeData(
      cursorColor: flux.accent,
      selectionColor: flux.accent.withValues(alpha: .3),
    ),
    dialogTheme: DialogThemeData(
      backgroundColor: flux.panel,
      elevation: 24,
      shadowColor: Colors.black.withValues(alpha: .5),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(10),
        side: BorderSide(color: flux.line),
      ),
      titleTextStyle: Type.title(flux.text),
      contentTextStyle: Type.body(flux.muted),
      barrierColor: Colors.black.withValues(alpha: flux.dark ? .55 : .3),
    ),
    menuTheme: MenuThemeData(
      style: MenuStyle(
        backgroundColor: WidgetStatePropertyAll(flux.panel),
        elevation: const WidgetStatePropertyAll(8),
        padding: const WidgetStatePropertyAll(EdgeInsets.all(4)),
        shape: WidgetStatePropertyAll(
          RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(8),
            side: BorderSide(color: flux.line),
          ),
        ),
      ),
    ),
    menuButtonTheme: MenuButtonThemeData(
      style: button(fill: null, label: flux.text, hover: flux.raised).copyWith(
        textStyle: WidgetStatePropertyAll(Type.body()),
        shape: const WidgetStatePropertyAll(
          RoundedRectangleBorder(
            borderRadius: BorderRadius.all(Radius.circular(5)),
          ),
        ),
      ),
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: flux.panel,
      indicatorColor: flux.raised,
      indicatorShape: plain,
      height: 62,
      elevation: 0,
      labelTextStyle: WidgetStateProperty.resolveWith(
        (states) => Type.small(
          states.contains(WidgetState.selected) ? flux.accent : flux.muted,
        ),
      ),
      iconTheme: WidgetStateProperty.resolveWith(
        (states) => IconThemeData(
          size: 18,
          color: states.contains(WidgetState.selected)
              ? flux.accent
              : flux.muted,
        ),
      ),
    ),
    snackBarTheme: SnackBarThemeData(
      backgroundColor: flux.raised,
      contentTextStyle: Type.body(flux.text),
      behavior: SnackBarBehavior.floating,
      shape: plain,
      width: 420,
    ),
    tooltipTheme: TooltipThemeData(
      waitDuration: const Duration(milliseconds: 500),
      decoration: BoxDecoration(
        color: flux.text,
        borderRadius: const BorderRadius.all(Radius.circular(4)),
      ),
      textStyle: Type.small(flux.ground),
    ),
    scrollbarTheme: ScrollbarThemeData(
      thickness: const WidgetStatePropertyAll(6),
      radius: const Radius.circular(3),
      crossAxisMargin: 3,
      thumbColor: WidgetStateProperty.resolveWith(
        (states) => flux.faint.withValues(
          alpha: states.contains(WidgetState.hovered) ? .7 : .35,
        ),
      ),
    ),
    bottomSheetTheme: BottomSheetThemeData(
      backgroundColor: flux.panel,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(10)),
      ),
    ),
  );
}
