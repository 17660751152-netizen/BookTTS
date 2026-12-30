# -*- coding: utf-8 -*-
"""极简 CDP 客户端：通过 9222 端口驱动无头 Edge（复用已登录配置）。"""
import json, time, urllib.request
import websocket


def _targets():
    return json.load(urllib.request.urlopen('http://127.0.0.1:9222/json', timeout=10))


class CDP:
    def __init__(self):
        self.ws = None
        self._id = 0
        self.connect()

    def connect(self):
        pages = [t for t in _targets() if t.get('type') == 'page']
        if not pages:
            raise RuntimeError('no page target')
        self.ws = websocket.create_connection(pages[0]['webSocketDebuggerUrl'], timeout=120)
        self._id = 0

    def send(self, method, **params):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({'id': mid, 'method': method, 'params': params}))
        deadline = time.time() + 120
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get('id') == mid:
                if 'error' in msg:
                    raise RuntimeError(msg['error'])
                return msg.get('result', {})
        raise TimeoutError(method)

    def ev(self, expr, awaitPromise=True):
        r = self.send('Runtime.evaluate', expression=expr, awaitPromise=awaitPromise, returnByValue=True)
        if 'exceptionDetails' in r:
            raise RuntimeError(json.dumps(r['exceptionDetails'], ensure_ascii=False)[:800])
        return r.get('result', {}).get('value')

    def goto(self, url, wait=3.0):
        try:
            self.send('Page.enable')
        except Exception:
            pass
        self.send('Page.navigate', url=url)
        time.sleep(wait)
