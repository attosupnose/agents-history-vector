"""Cooperative cancellation shared by HTTP and SQL search stages."""
import threading
import time


class SearchCancelled(RuntimeError):
    pass


class SearchControl:
    def __init__(self, seconds=45):
        self.event = threading.Event()
        self.deadline = time.monotonic() + seconds

    def check(self):
        if self.event.is_set():
            raise SearchCancelled('Поиск отменён')
        if time.monotonic() >= self.deadline:
            raise TimeoutError('Поиск превысил 45 секунд. Уточни запрос или выбери поиск по словам.')

    def interrupted(self):
        return self.event.is_set() or time.monotonic() >= self.deadline


class SearchRequests:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = {}
        self.cancelled = {}

    def start(self, key):
        control = SearchControl()
        with self.lock:
            self.cancelled = {k: t for k, t in self.cancelled.items() if time.monotonic()-t < 60}
            if key in self.active:
                raise ValueError('Повторяющийся идентификатор поиска')
            if key in self.cancelled:
                control.event.set()
            self.active[key] = control
        return control

    def cancel(self, key):
        with self.lock:
            if key in self.active:
                self.active[key].event.set()
            else:
                self.cancelled[key] = time.monotonic()

    def finish(self, key):
        with self.lock:
            self.active.pop(key, None)


search_requests = SearchRequests()
