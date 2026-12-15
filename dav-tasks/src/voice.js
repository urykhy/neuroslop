import { registerPlugin } from '@capacitor/core';

const bridge = registerPlugin('VoiceInput');

export const voice = {
  listen: () => bridge.listen(),
  cancel: () => bridge.cancel(),
};
