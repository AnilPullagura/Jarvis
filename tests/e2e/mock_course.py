"""Local deterministic mock course server for Phase 8 browser/course testing."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse


class _MockCourseHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return

    def _html(self, body: str, status: int = 200) -> None:
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/course":
            self._html(
                """
                <html><head><title>Mock Python Course</title></head><body>
                  <h1>Mock Python Course</h1>
                  <nav>
                    <a href="/lesson/1" data-lesson="true">Lesson 1: Intro</a>
                    <a href="/lesson/2" data-lesson="true">Lesson 2: Popup Test</a>
                    <a href="/lesson/3" data-lesson="true" data-locked="true" class="locked">Lesson 3: Locked Pro Lesson</a>
                    <a href="/lesson/4" data-lesson="true">Lesson 4: Quiz</a>
                  </nav>
                </body></html>
                """
            )
            return

        if path == "/lesson/1":
            self._html(
                """
                <html><head><title>Lesson 1: Intro</title></head><body>
                  <h1>Lesson 1: Intro</h1>
                  <iframe id="player-frame" src="/embed/player" width="400" height="220"></iframe>
                  <div id="shadow-host"></div>
                  <input type="password" aria-label="Password" placeholder="Secret" />
                  <script>
                    const host = document.getElementById('shadow-host');
                    const sr = host.attachShadow({mode: 'open'});
                    const btn = document.createElement('button');
                    btn.textContent = 'Shadow Action';
                    btn.onclick = () => { document.title = 'Shadow Clicked'; };
                    sr.appendChild(btn);
                  </script>
                  <div id="overlay-banner" style="position:fixed;bottom:0;left:0;background:#222;color:#fff;padding:12px;">
                    <span>Cookie notice</span>
                    <button id="cookie-btn" data-testid="cookie-accept" onclick="this.parentElement.remove()">Accept all</button>
                  </div>
                </body></html>
                """
            )
            return

        if path == "/lesson/2":
            self._html(
                """
                <html><head><title>Lesson 2: Popup Test</title></head><body>
                  <h1>Lesson 2</h1>
                  <div id="still-watching" role="dialog" style="background:#eee;padding:12px;">
                    <p>Are you still watching?</p>
                    <button id="still-watching-continue" onclick="this.parentElement.remove()">Continue watching</button>
                  </div>
                </body></html>
                """
            )
            return

        if path == "/embed/player":
            self._html(
                """
                <html><head><title>Embedded Player</title></head><body>
                  <button id="frame-btn" onclick="this.textContent='Frame Clicked'">Play Inside Frame</button>
                </body></html>
                """
            )
            return

        if path == "/login":
            self._html("<html><head><title>Sign In</title></head><body><h1>Sign in</h1><input type='password'/></body></html>")
            return

        self._html("<html><body>Not found</body></html>", status=404)


class MockCourseServer:
    def __init__(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockCourseHandler)
        self.port = self.server.server_port
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> str:
        self._thread.start()
        return self.base_url

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
