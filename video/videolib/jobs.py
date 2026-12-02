import logging
import threading


LOG = logging.getLogger(__name__)


class Job:
    def __init__(self, run):
        self.run = run
        self.lock = threading.Lock()
        self.state = {'status': 'idle'}

    def update(self, **state):
        with self.lock:
            self.state.update(state)

    def get(self):
        with self.lock:
            return dict(self.state)

    def start(self):
        with self.lock:
            if self.state['status'] == 'running':
                return False
            self.state = {'status': 'running'}
        threading.Thread(target=self._work, daemon=True).start()
        return True

    def _work(self):
        try:
            self.run(self.update)
        except Exception:
            LOG.exception('Background job failed')
            self.update(status='failed', error='Background job failed; see the server log.')
        else:
            self.update(status='done')
