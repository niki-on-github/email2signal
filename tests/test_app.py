"""End to end test: start the server, send mails via SMTP and check the requests to the Signal API."""

import json
import os
import smtplib
import socket
import subprocess
import sys
import threading
import time
import unittest
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer

SMTP_PORT = 8025


class SignalApi(BaseHTTPRequestHandler):
    requests = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.requests.append((self.path, json.loads(body)))
        self.send_response(201)
        self.end_headers()

    def log_message(self, *args):
        pass


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = HTTPServer(("127.0.0.1", 0), SignalApi)
        threading.Thread(target=cls.api.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.api.server_close)
        cls.addClassCleanup(cls.api.shutdown)

        env = os.environ | {
            "SIGNAL_REST_URL": f"http://127.0.0.1:{cls.api.server_port}/",
            "SIGNAL_REDIRECT_DOMAIN": "redirect.test",
            "SENDER_NUMBER": "+4900",
            "SMTP_HOST": "",
            "SMTP_USER": "",
            "SMTP_PASSWORD": "",
            "NO_PROXY": "127.0.0.1",
        }
        env.pop("SIGNAL_REDIRECT_CONTENT_FILTER", None)
        cls.app = subprocess.Popen([sys.executable, "-m", "email2signal.app"], env=env, stdout=subprocess.DEVNULL)
        cls.addClassCleanup(cls.app.wait)
        cls.addClassCleanup(cls.app.terminate)
        for _ in range(100):
            if cls.app.poll() is not None:
                raise RuntimeError("the server did not start")
            try:
                socket.create_connection(("127.0.0.1", SMTP_PORT), 1).close()
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("the server does not listen")

    def send(self, to="123@signal.localdomain", text="Hello *world*", html=None, headers=None):
        SignalApi.requests.clear()
        mail = EmailMessage()
        mail["Subject"] = "Tést"
        mail["From"] = "from@example.com"
        mail["To"] = to
        for name, value in (headers or {}).items():
            mail[name] = value
        mail.set_content(text)
        if html:
            mail.add_alternative(html, subtype="html")
        with smtplib.SMTP("127.0.0.1", SMTP_PORT, timeout=10) as smtp:
            smtp.send_message(mail)
        self.assertEqual(len(SignalApi.requests), 1)
        path, payload = SignalApi.requests[0]
        self.assertEqual(path, "/v2/send")
        self.assertEqual(payload["number"], "+4900")
        return payload

    def test_plain(self):
        payload = self.send()
        self.assertEqual(payload["recipients"], ["+123"])
        self.assertEqual(payload["text_mode"], "normal")
        self.assertEqual(payload["message"].split(), ["Tést", "Hello", "*world*"])

    def test_redirect_domain(self):
        self.assertEqual(self.send(to="any@redirect.test")["recipients"], ["+4900"])

    def test_html(self):
        payload = self.send(
            html='<h1>Alert</h1><p>a_b <b>bold</b> <i>it</i> 2*3 <a href="https://example.com/x_y">link</a></p>'
            "<ul><li>one</li><li>two</li></ul><table><tr><td>k</td><td>v</td></tr></table>"
        )
        self.assertEqual(payload["text_mode"], "styled")
        self.assertEqual(
            payload["message"],
            "Tést\r\n**Alert**\n\na_b **bold** *it* 2\\*3 link (https://example.com/x_y)\n\n  • one\n  • two\n\nk v",
        )

    def test_signal_header(self):
        payload = self.send(headers={"X-Signal-Message": "**short** text"})
        self.assertEqual(payload["message"], "**short** text")
        self.assertEqual(payload["text_mode"], "styled")


if __name__ == "__main__":
    unittest.main()
