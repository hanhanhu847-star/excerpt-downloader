"""Independent media sessions for bounded parallel photo transfers."""
import threading
import requests


def clone_session(source):
    session = requests.Session()
    session.headers.update(source.headers)
    session.cookies.update(source.cookies)
    session.proxies.update(source.proxies)
    session.verify = source.verify
    session.cert = source.cert
    session.trust_env = source.trust_env
    return session


class PhotoConnections:
    """One isolated connection pool per transfer thread, only for this post."""
    def __init__(self, source):
        self.source = source
        self.local = threading.local()
        self.sessions = []
        self.lock = threading.Lock()

    def get(self):
        if not hasattr(self.local, 'session'):
            session = clone_session(self.source)
            with self.lock:
                self.sessions.append(session)
            self.local.session = session
        return self.local.session

    def close(self):
        for session in self.sessions:
            session.close()
        self.sessions.clear()
