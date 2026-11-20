/**
 * EL WorkForce design tokens, taken from the design reference
 * (docs/design-reference/el-workforce-app-home-screen.html).
 *
 * Use these instead of literal colours, spacing, radii or font sizes.
 */
import type { ViewStyle } from 'react-native';

export const palette = {
  blue: '#0B63E5',
  blueDeep: '#084BB5',
  blueTile: '#1270EE',
  navy: '#1B2A4A',
  inkSoft: '#5B6B8C',
  inkFaint: '#8B99B5',
  chevron: '#C3CCD9',
  pageBg: '#ECEEF1',
  surface: '#FFFFFF',
  line: '#E7ECF4',
  tint: '#F2F6FD',
  green: '#1A9E54',
  greenBg: '#E5F6EC',
  greenDot: '#22B573',
  amber: '#B97A0C',
  amberBg: '#FDF1DC',
  red: '#D64545',
  redBg: '#FDECEC',
  offDot: '#CBD5E4',
  white: '#FFFFFF',
  whiteSoft: 'rgba(255,255,255,0.82)',
} as const;

/** Semantic colours used by components. */
export const colors = {
  text: palette.navy,
  muted: palette.inkSoft,
  faint: palette.inkFaint,
  border: palette.line,
  background: palette.pageBg,
  card: palette.surface,
  primary: palette.blue,
  primaryDeep: palette.blueDeep,
  danger: palette.red,
  dangerBg: palette.redBg,
  warning: palette.amber,
  warningBg: palette.amberBg,
  success: palette.green,
  successBg: palette.greenBg,
  info: palette.blue,
  infoBg: palette.tint,
  onPrimary: palette.white,
} as const;

export const spacing = { xxs: 2, xs: 4, sm: 8, md: 12, lg: 16, xl: 20, xxl: 24, xxxl: 32 } as const;

export const radii = { sm: 8, md: 12, lg: 14, xl: 18, xxl: 24, pill: 999 } as const;

export const typography = {
  brand: { fontSize: 64, fontWeight: '800', letterSpacing: 1, lineHeight: 64 },
  brandSub: { fontSize: 18, fontWeight: '600', letterSpacing: 7 },
  title: { fontSize: 24, fontWeight: '700', letterSpacing: -0.2 },
  heading: { fontSize: 15, fontWeight: '700' },
  menu: { fontSize: 17, fontWeight: '600', letterSpacing: -0.1 },
  body: { fontSize: 15, fontWeight: '400' },
  rowTitle: { fontSize: 14.5, fontWeight: '600' },
  small: { fontSize: 13, fontWeight: '500' },
  caption: { fontSize: 12.5, fontWeight: '400' },
  label: { fontSize: 12, fontWeight: '700', letterSpacing: 1.4, textTransform: 'uppercase' },
  value: { fontSize: 14.5, fontWeight: '700', fontVariant: ['tabular-nums'] },
  stat: { fontSize: 21, fontWeight: '800', fontVariant: ['tabular-nums'] },
} as const;

/**
 * The brand gradient. React Native renders CSS gradients natively (New
 * Architecture); ``backgroundColor`` is the fallback.
 */
export const gradients = {
  header: {
    backgroundColor: palette.blueDeep,
    experimental_backgroundImage: `linear-gradient(180deg, ${palette.blue} 0%, ${palette.blueDeep} 100%)`,
  } satisfies ViewStyle,
  tile: {
    backgroundColor: palette.blue,
    experimental_backgroundImage: `linear-gradient(160deg, ${palette.blueTile} 0%, ${palette.blueDeep} 130%)`,
  } satisfies ViewStyle,
};

export const shadows = {
  card: { boxShadow: '0px 4px 14px rgba(13, 42, 99, 0.05)' } satisfies ViewStyle,
  menu: {
    boxShadow: '0px 14px 34px rgba(13, 42, 99, 0.14), 0px 2px 6px rgba(13, 42, 99, 0.06)',
  } satisfies ViewStyle,
  button: { boxShadow: '0px 6px 14px rgba(11, 99, 229, 0.3)' } satisfies ViewStyle,
  dangerButton: { boxShadow: '0px 6px 14px rgba(214, 69, 69, 0.28)' } satisfies ViewStyle,
};

/** Avatar colours from the reference, picked by a stable hash of the name. */
export const avatarColors = ['#0B63E5', '#0E8A6D', '#7A5AF8', '#D97706', '#C2417A', '#0F766E'];
