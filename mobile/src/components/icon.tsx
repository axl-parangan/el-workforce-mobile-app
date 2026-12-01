/**
 * Simple line icons drawn with Views, in the spirit of the design reference.
 * No icon or SVG dependency is needed for this small set.
 */
import { StyleSheet, Text, View } from 'react-native';

import { colors, gradients, palette, radii } from '@/theme/tokens';

export type IconName =
  | 'clock'
  | 'dollar'
  | 'invoice'
  | 'chart'
  | 'team'
  | 'briefcase'
  | 'building'
  | 'attendance'
  | 'user'
  | 'history'
  | 'chevron-right'
  | 'chevron-left';

export function Icon({
  name,
  size = 24,
  color = palette.white,
}: {
  name: IconName;
  size?: number;
  color?: string;
}) {
  const s = size / 24; // all shapes are drawn on a 24-point grid
  const stroke = Math.max(1.5, 2 * s);
  const line = { backgroundColor: color, position: 'absolute' as const, borderRadius: stroke };
  const outline = { borderColor: color, borderWidth: stroke, position: 'absolute' as const };

  let content: React.ReactNode = null;
  switch (name) {
    case 'clock':
      content = (
        <>
          <View
            style={[
              outline,
              { left: 3 * s, top: 3 * s, width: 18 * s, height: 18 * s, borderRadius: 9 * s },
            ]}
          />
          <View style={[line, { left: 11 * s, top: 7 * s, width: stroke, height: 5.5 * s }]} />
          <View style={[line, { left: 11 * s, top: 11.5 * s, width: 4.5 * s, height: stroke }]} />
        </>
      );
      break;
    case 'dollar':
      content = (
        <Text
          style={{
            color,
            fontSize: 19 * s,
            fontWeight: '700',
            lineHeight: 24 * s,
            textAlign: 'center',
            width: 24 * s,
          }}
        >
          $
        </Text>
      );
      break;
    case 'invoice':
      content = (
        <>
          <View
            style={[
              outline,
              { left: 5 * s, top: 3 * s, width: 14 * s, height: 18 * s, borderRadius: 2.5 * s },
            ]}
          />
          <View style={[line, { left: 8.5 * s, top: 11 * s, width: 7 * s, height: stroke }]} />
          <View style={[line, { left: 8.5 * s, top: 15 * s, width: 7 * s, height: stroke }]} />
          <View style={[line, { left: 8.5 * s, top: 7 * s, width: 4 * s, height: stroke }]} />
        </>
      );
      break;
    case 'chart':
      content = [6, 15, 9, 13].map((h, i) => (
        <View
          key={i}
          style={[
            line,
            { left: (4 + i * 5) * s, bottom: 4 * s, width: stroke + 0.4, height: h * s },
          ]}
        />
      ));
      break;
    case 'team':
      content = (
        <>
          <View
            style={[
              outline,
              { left: 5.5 * s, top: 4.5 * s, width: 7 * s, height: 7 * s, borderRadius: 3.5 * s },
            ]}
          />
          <View
            style={[
              outline,
              {
                left: 3 * s,
                top: 14 * s,
                width: 12 * s,
                height: 8 * s,
                borderTopLeftRadius: 6 * s,
                borderTopRightRadius: 6 * s,
                borderBottomWidth: 0,
              },
            ]}
          />
          <View
            style={[
              outline,
              {
                left: 14 * s,
                top: 5 * s,
                width: 5 * s,
                height: 6 * s,
                borderTopRightRadius: 3 * s,
                borderBottomRightRadius: 3 * s,
                borderLeftWidth: 0,
              },
            ]}
          />
          <View
            style={[
              outline,
              {
                left: 17 * s,
                top: 15 * s,
                width: 4 * s,
                height: 7 * s,
                borderTopRightRadius: 4 * s,
                borderLeftWidth: 0,
                borderBottomWidth: 0,
              },
            ]}
          />
        </>
      );
      break;
    case 'briefcase':
      content = (
        <>
          <View
            style={[
              outline,
              { left: 3 * s, top: 7.5 * s, width: 18 * s, height: 13 * s, borderRadius: 2.5 * s },
            ]}
          />
          <View
            style={[
              outline,
              {
                left: 8.5 * s,
                top: 3.5 * s,
                width: 7 * s,
                height: 5 * s,
                borderTopLeftRadius: 2 * s,
                borderTopRightRadius: 2 * s,
                borderBottomWidth: 0,
              },
            ]}
          />
          <View style={[line, { left: 3 * s, top: 13 * s, width: 18 * s, height: stroke }]} />
        </>
      );
      break;
    case 'building':
      content = (
        <>
          <View
            style={[
              outline,
              { left: 5 * s, top: 3 * s, width: 14 * s, height: 18 * s, borderRadius: 1.5 * s },
            ]}
          />
          {[7, 11, 15].map((top) => (
            <View
              key={top}
              style={[line, { left: 8 * s, top: top * s, width: 8 * s, height: stroke }]}
            />
          ))}
          <View style={[line, { left: 11 * s, top: 17 * s, width: 2 * s, height: 4 * s }]} />
        </>
      );
      break;
    case 'attendance':
      content = (
        <>
          <View
            style={[
              outline,
              { left: 4 * s, top: 3.5 * s, width: 16 * s, height: 17 * s, borderRadius: 2.5 * s },
            ]}
          />
          <View
            style={[
              line,
              {
                left: 8 * s,
                top: 12.5 * s,
                width: 3.5 * s,
                height: stroke,
                transform: [{ rotate: '45deg' }],
              },
            ]}
          />
          <View
            style={[
              line,
              {
                left: 10 * s,
                top: 11 * s,
                width: 7 * s,
                height: stroke,
                transform: [{ rotate: '-50deg' }],
              },
            ]}
          />
        </>
      );
      break;
    case 'user':
      content = (
        <>
          <View
            style={[
              outline,
              { left: 8 * s, top: 3.5 * s, width: 8 * s, height: 8 * s, borderRadius: 4 * s },
            ]}
          />
          <View
            style={[
              outline,
              {
                left: 4.5 * s,
                top: 14 * s,
                width: 15 * s,
                height: 8 * s,
                borderTopLeftRadius: 7.5 * s,
                borderTopRightRadius: 7.5 * s,
                borderBottomWidth: 0,
              },
            ]}
          />
        </>
      );
      break;
    case 'history':
      content = [6, 11, 16].map((top) => (
        <View key={top}>
          <View
            style={[line, { left: 4 * s, top: top * s, width: stroke + 0.5, height: stroke + 0.5 }]}
          />
          <View style={[line, { left: 8 * s, top: top * s, width: 12 * s, height: stroke }]} />
        </View>
      ));
      break;
    case 'chevron-right':
    case 'chevron-left':
      content = (
        <View
          style={{
            position: 'absolute',
            left: (name === 'chevron-right' ? 6 : 9) * s,
            top: 7.5 * s,
            width: 9 * s,
            height: 9 * s,
            borderColor: color,
            borderTopWidth: stroke + 0.4,
            borderRightWidth: stroke + 0.4,
            transform: [{ rotate: name === 'chevron-right' ? '45deg' : '-135deg' }],
          }}
        />
      );
      break;
  }
  return (
    <View accessible={false} style={{ width: size, height: size }}>
      {content}
    </View>
  );
}

/** A rounded blue gradient tile holding a white icon (dashboard menu). */
export function IconTile({ name, size = 48 }: { name: IconName; size?: number }) {
  return (
    <View style={[styles.tile, gradients.tile, { width: size, height: size }]}>
      <Icon name={name} size={size / 2} />
    </View>
  );
}

const styles = StyleSheet.create({
  tile: {
    borderRadius: radii.md,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.primary,
  },
});
