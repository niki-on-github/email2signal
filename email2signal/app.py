import asyncio
import re
import requests
import json
import logging
import os
import sys
import email
import html2text
import smtplib
import ssl

from typing import Dict
from urllib.parse import urljoin
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import Envelope, Session, SMTP
from email import message_from_bytes
from email.policy import default
from socket import gaierror
from aiosmtpd.smtp import Envelope

from email2signal.filters import ConfigError, Filters

DEFAULT_CONFIG_FILE = "/config/config.yaml"


def send_mail(host: str, port: int, user: str, password: str, e: Envelope) -> str:
    if host is None or host == "":
        print("send email is disabled because host is not configured")
        return "250 OK"

    context = ssl.create_default_context()

    try:
        server = smtplib.SMTP(host, port)
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()
        server.login(user, password)
        server.sendmail(user, e.rcpt_tos, e.content, e.mail_options, e.rcpt_options)

    except (gaierror, ConnectionRefusedError):
        return "421 Failed to connect to the server. Bad connection settings?"
    except smtplib.SMTPAuthenticationError:
        return "530 Failed to connect to the server. Wrong user/password?"
    except smtplib.SMTPException as e:
        return "554 SMTP error occurred: " + str(e)
    finally:
        server.quit()

    return "250 OK"


def header_decode(header):
    hdr = ""
    for text, encoding in email.header.decode_header(header):
        if isinstance(text, bytes):
            text = text.decode(encoding or "us-ascii")
        hdr += text
    return hdr

class SignalHTML2Text(html2text.HTML2Text):
    """Convert HTML to the text styles of signal-cli-rest-api (text_mode "styled").

    Signal only knows bold, italic, strikethrough and monospace, so headings become bold and links
    become "text (url)". The API's parser does not handle nested styles reliably (e.g. "**a *b***"),
    therefore only the outermost style is applied.

    While converting, literal special characters and style markers are kept as private use
    characters, so that neither html2text nor the final escaping can mix them up.
    """

    STYLE_TAGS = {
        **dict.fromkeys(("b", "strong", "h1", "h2", "h3", "h4", "h5", "h6"), "**"),
        **dict.fromkeys(("i", "em"), "*"),
        **dict.fromkeys(("s", "strike", "del"), "~"),
        **dict.fromkeys(("code", "kbd", "tt"), "`"),
    }
    # html2text would escape some of these itself, but Signal shows such a backslash literally
    LITERALS = "\\*~`|[]()+-._#!{}"
    PROTECT = {ord(c): chr(0xE000 + i) for i, c in enumerate(LITERALS)}
    UNPROTECT = {ord(v): chr(k) for k, v in PROTECT.items()}
    OPEN = {"**": "\ue100", "*": "\ue101", "~": "\ue102", "`": "\ue103"}
    CLOSE = {"**": "\ue110", "*": "\ue111", "~": "\ue112", "`": "\ue113"}

    def __init__(self):
        super().__init__(bodywidth=0)
        self.unicode_snob = True
        self.ignore_images = True
        self.ignore_tables = True
        self.ul_item_mark = "•"
        self.tag_callback = self.handle_signal_tag
        self.active_style = None
        self.style_depth = 0
        self.links = []

    def handle_data(self, data, entity_char=False):
        for link in self.links:
            link["text"] += data
        super().handle_data(data.translate(self.PROTECT), entity_char)

    @staticmethod
    def handle_signal_tag(self, tag, attrs, start):
        """Return True if the tag is done, False to let html2text handle it."""
        if tag == "a":
            self.handle_link(attrs, start)
            return True
        if tag == "hr":
            self.p()
            self.o("———")
            self.p()
            return True
        if tag in ("td", "th") and not start:
            # keep the cells of a row apart
            self.o(" ")
            return False
        if tag in self.STYLE_TAGS:
            heading = tag[0] == "h"
            if heading and start:
                self.p()
            if not self.pre:
                self.handle_style(self.STYLE_TAGS[tag], start)
            if heading and not start:
                self.p()
            return True
        return False

    def handle_style(self, style, start):
        if start:
            if self.active_style is None:
                self.active_style = style
                self.o(self.OPEN[style])
            if self.active_style == style:
                self.style_depth += 1
        elif self.active_style == style:
            self.style_depth -= 1
            if self.style_depth == 0:
                self.active_style = None
                self.o(self.CLOSE[style])

    def handle_link(self, attrs, start):
        if start:
            self.links.append({"href": (attrs.get("href") or "").strip(), "text": ""})
        elif self.links:
            link = self.links.pop()
            href, text = link["href"], link["text"].strip()
            if href.lower().startswith(("http://", "https://")) and href != text:
                url = href.translate(self.PROTECT)
                self.o(f" ({url})" if text else url)

    def convert(self, html):
        """Return the message as (styled text, plain text without any markup)."""
        text = self.handle(html)
        for style, begin in self.OPEN.items():
            end = self.CLOSE[style]
            text = re.sub(f"{begin}(\\s*){end}", r"\1", text)
            text = re.sub(f"{end}(\\s*){begin}", r"\1", text)
        text = re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

        plain = re.sub("[\ue100-\ue113]", "", text).translate(self.UNPROTECT)

        # A marker directly after another asterisk or a backslash would be misread by the parser,
        # separate them with a zero width space.
        star, backslash = self.PROTECT[ord("*")], self.PROTECT[ord("\\")]
        text = re.sub(f"([{star}\ue110\ue111])(?=[\ue100\ue101\ue110\ue111])", "\\1\u200b", text)
        text = re.sub(f"({backslash})(?=[\ue100-\ue113])", "\\1\u200b", text)
        for markers in (self.OPEN, self.CLOSE):
            for style, char in markers.items():
                text = text.replace(char, style)
        for char in "*~`|":
            text = text.replace(self.PROTECT[ord(char)], "\\" + char)
        return text.translate(self.UNPROTECT), plain


def escape_styled(text: str) -> str:
    return re.sub(r"([*~`|])", r"\\\1", text)


def is_html(content_type: str, body: str) -> bool:
    # some senders put a HTML document into a text/plain mail
    return content_type == "text/html" or "<!doctype html" in body.lower()


def get_sender(mail, envelope: Envelope) -> str:
    """Return the address of the From header, a relay may have changed the one of the envelope."""
    for address in getattr(mail.get("From"), "addresses", ()):
        if address.username and address.domain:
            return address.addr_spec
    return envelope.mail_from or ""


def load_filters() -> Filters:
    if os.getenv("SIGNAL_REDIRECT_CONTENT_FILTER"):
        print("WARNING: SIGNAL_REDIRECT_CONTENT_FILTER is no longer supported and ignored, use the config file")

    path = os.getenv("CONFIG_FILE")
    if not path:
        path = DEFAULT_CONFIG_FILE
        if not os.path.exists(path):
            print(f"No config file {path}, all messages are sent to signal")
            return Filters([])

    filters = Filters.load(path)
    print(f"Loaded {len(filters.rules)} filters from {path}")
    return filters


class EmailHandler:
    def __init__(self, config: Dict[str, str], filters: Filters):
        self.filters = filters
        self.receiver_regex = re.compile(r"(\+?\d+)@signal.localdomain")
        self.subject_regex = re.compile(r"Subject: (.*)\n")
        self.image_regex = re.compile(
            r'Content-Type: image/png; name=".*"\n+((?:[A-Za-z\d+/]{4}|\n)*(?:[A-Za-z\d+/]{2}==|[A-Za-z\d+/]{3}=)?)'
        )
        self.config = config

    async def handle_RCPT(
        self, server: SMTP, session: Session, envelope: Envelope, address, rcpt_options: list[str]
    ) -> str:
        print("check address", address)
        if "self@signal.localdomain" in address:
            envelope.rcpt_tos.append(self.config["sender_number"].replace("\\", ""))
        elif address.endswith("@" + str(self.config["signal_redirect_domain"])):
            envelope.rcpt_tos.append(self.config["sender_number"].replace("\\", ""))
        # match and process signal number
        elif match := re.search(self.receiver_regex, address):
            try:
                number = match.group(1)
            except TypeError:
                return "500 Malformed receiver address"

            if not address.startswith("+"):
                number = "+" + number

            envelope.rcpt_tos.append(number)
        # simply append normal mail address
        else:
            envelope.rcpt_tos.append(address)

        return "250 OK"

    async def handle_DATA(self, server: SMTP, session: Session, envelope: Envelope) -> str:
        signal_numbers = []
        mail_addresses = []
        for addr in envelope.rcpt_tos:
            # a real email address cannot start with a special char
            if addr.startswith("+"):
                signal_numbers.append(addr)
            else:
                mail_addresses.append(addr)

        # send signal message if required
        if len(signal_numbers) > 0:
            print("Forwarding message to signal: {}".format(signal_numbers))
            success = await self.send_signal(envelope, signal_numbers)

            if not success:
                return "554 Sending signal message has failed"

        # send email if required
        if len(mail_addresses) == 0:
            return "250 Message accepted for delivery"
        else:
            envelope.rcpt_tos = mail_addresses

            print(f"Sending email via MTA. From: {envelope.mail_from} To: {envelope.rcpt_tos}")
            return send_mail(
                self.config["smtp_host"],
                int(self.config["smtp_port"]),
                self.config["smtp_user"],
                self.config["smtp_passwd"],
                envelope,
            )

    async def send_signal(self, envelope: Envelope, signal_receivers: list[str]) -> bool:
        mail = message_from_bytes(envelope.content, policy=default)
        part = mail.get_body(('html', 'plain'))
        body = part.get_content() if part else ""
        print("body", body)

        subject = header_decode(mail.get('Subject') or "")
        html = part is not None and is_html(part.get_content_type(), body)
        styled, plain = SignalHTML2Text().convert(body) if html else (body, body)

        sender = get_sender(mail, envelope)
        if rule := self.filters.match(sender, subject, plain):
            print(f"Message from {sender} matches the filter '{rule.name}', do not send it to signal")
            return True

        payload = {}

        if short := str(mail.get("X-Signal-Message") or "").strip():
            # the sender provides its own (styled) text for Signal, the mail body has the details
            msg = short
            payload["text_mode"] = "styled"
        elif html:
            msg = escape_styled(subject) + "\r\n" + styled
            payload["text_mode"] = "styled"
        else:
            msg = subject + "\r\n" + body
            payload["text_mode"] = "normal"

        payload["message"] = msg
        payload["number"] = self.config["sender_number"].replace("\\", "")
        payload["recipients"] = signal_receivers

        headers = {"Content-Type": "application/json"}

        url = urljoin(self.config["signal_rest_url"], "v2/send")

        print("url:", url)
        print("header:", headers)
        print("payload:", payload)

        response = requests.request("POST", url, headers=headers, data=json.dumps(payload))

        print("response:", response.status_code)

        if response.status_code == 201:
            return True
        else:
            return False


async def amain(loop: asyncio.AbstractEventLoop):
    try:
        config = {
            "signal_rest_url": os.environ["SIGNAL_REST_URL"],
            "signal_redirect_domain": os.environ["SIGNAL_REDIRECT_DOMAIN"],
            "sender_number": os.environ["SENDER_NUMBER"],
            "smtp_host": os.environ["SMTP_HOST"],
            "smtp_user": os.environ["SMTP_USER"],
            "smtp_passwd": os.environ["SMTP_PASSWORD"],
            "smtp_port": os.getenv("SMTP_PORT", "587"),
        }
    except KeyError:
        sys.exit("Please set the required environment variables.")

    try:
        filters = load_filters()
    except ConfigError as e:
        sys.exit(f"Invalid config file: {e}")

    print("Starting email2signal server")
    email_handler = EmailHandler(config, filters)
    controller = Controller(email_handler, hostname="")
    controller.start()


if __name__ == "__main__":
    logging.basicConfig(stream=sys.stdout, level=logging.WARNING)
    requests_log = logging.getLogger("requests.packages.urllib3")
    requests_log.setLevel(logging.DEBUG)
    requests_log.propagate = True
    loop = asyncio.new_event_loop()
    loop.create_task(amain(loop=loop))
    try:
        loop.run_forever()
    except KeyboardInterrupt:
        pass
