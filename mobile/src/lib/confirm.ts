import { Alert } from 'react-native';

/** A native confirmation dialog. Resolves true when the user presses the action. */
export function confirmAction(title: string, message: string, action: string): Promise<boolean> {
  return new Promise((resolve) =>
    Alert.alert(title, message, [
      { text: 'Cancel', style: 'cancel', onPress: () => resolve(false) },
      { text: action, onPress: () => resolve(true) },
    ]),
  );
}
