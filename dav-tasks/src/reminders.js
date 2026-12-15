import { registerPlugin } from '@capacitor/core';

const bridge = registerPlugin('Reminders');

export const reminderPresets = [
  { minutes: 10, label: '10 minutes' }, { minutes: 20, label: '20 minutes' },
  { minutes: 60, label: '1 hour' }, { minutes: 180, label: '3 hours' },
  { minutes: 360, label: '6 hours' }, { minutes: 1440, label: '1 day' },
];

export const reminders = {
  status: (provider, id) => bridge.status({ provider, id }),
  pending: (provider) => bridge.pending({ provider }),
  schedule: (provider, id, minutes) => bridge.schedule({ provider, id, minutes }),
  cancel: (provider, id) => bridge.cancel({ provider, id }),
  exactSettings: () => bridge.exactSettings(),
};
