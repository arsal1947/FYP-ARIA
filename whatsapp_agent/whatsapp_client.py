"""
Pure-Python WhatsApp connection via neonize (whatsmeow protocol binding).
No Node.js, no WPPConnect server, no per-user server spin-up.

Incoming messages are pushed onto a queue so concurrent messages from
multiple contacts are handled one at a time, in arrival order, instead
of racing or overwriting each other.
"""

import logging
import queue
import threading
import time
from dataclasses import dataclass

from neonize.client import NewClient
from neonize.events import MessageEv, ConnectedEv
from neonize.proto.Neonize_pb2 import JID

logger = logging.getLogger("aria.whatsapp.client")


@dataclass
class IncomingMessage:
    sender_jid: JID       # pass straight to client.send_message(to=...)
    sender_name: str
    text: str
    raw_event: MessageEv


class WhatsAppAgentClient:
    """
    Thin wrapper around neonize's NewClient that:
      - maintains a single local session (SQLite, managed by neonize itself)
      - queues incoming messages for sequential processing
      - exposes a simple send() method
    """

    def __init__(self, session_name: str = "aria-whatsapp"):
        # In neonize 0.4.x, NewClient no longer takes an explicit db path --
        # the session store is managed internally, keyed by `name`.
        self.client = NewClient(name=session_name)
        self.message_queue: "queue.Queue[IncomingMessage]" = queue.Queue()
        # Anything with a WhatsApp timestamp before this moment is either
        # old history-sync backfill or something already handled in a
        # previous run -- we only want to react to messages sent after
        # THIS process started, not the account's full message history.
        self._startup_time = int(time.time())
        self._register_handlers()

    def _register_handlers(self):
        @self.client.event(ConnectedEv)
        def on_connected(client: NewClient, ev: ConnectedEv):
            logger.info("WhatsApp session connected.")

        @self.client.event(MessageEv)
        def on_message(client: NewClient, ev: MessageEv):
            # Ignore messages we sent ourselves
            if ev.Info.MessageSource.IsFromMe:
                return

            # Ignore WhatsApp Status/Story updates. These are delivered
            # through the exact same MessageEv as real direct messages, but
            # they're broadcast posts (e.g. someone posting a reel/link to
            # their Status), not something sent TO you personally -- and
            # announcing them as "X sent you a message" is actively
            # misleading, since no such message was ever sent.
            chat = ev.Info.MessageSource.Chat
            if chat.User == "status" and chat.Server == "broadcast":
                logger.info(f"Ignoring Status broadcast from {ev.Info.Pushname}")
                return
            # NOTE: BroadcastListOwner/BroadcastRecipients turned out to be
            # unreliable signals in practice -- HasField(BroadcastListOwner)
            # was True even for a confirmed normal 1-on-1 message (from a
            # contact using WhatsApp's newer 'lid' addressing scheme), so
            # this check was dropped entirely rather than kept as a broken
            # "safety net." The status@broadcast check above is the real,
            # verified filter for Status/Story posts.

            # Ignore anything from before this run started -- history-sync
            # backfill on (re)connect fires through this same event, and
            # without this check every restart re-queues old, already
            # handled conversations as if they were brand new.
            msg_timestamp = ev.Info.Timestamp
            if msg_timestamp and msg_timestamp < self._startup_time:
                return

            # Plain text messages use .conversation; messages sent as a
            # "reply" or with link-preview formatting use extendedTextMessage.
            # Media messages (photo/video) have no .conversation text at all --
            # previously these were silently dropped entirely. Now they're
            # announced with their caption (if any) so nothing goes unreported.
            text = ev.Message.conversation or ev.Message.extendedTextMessage.text
            media_kind = None
            if not text:
                if ev.Message.HasField("imageMessage"):
                    media_kind = "photo"
                    text = ev.Message.imageMessage.caption or ""
                elif ev.Message.HasField("videoMessage"):
                    media_kind = "video"
                    text = ev.Message.videoMessage.caption or ""

            if not text and not media_kind:
                return  # some other non-text, non-media type -- still not handled

            sender_jid = ev.Info.MessageSource.Chat  # JID object, usable directly in send_message
            sender_name = ev.Info.Pushname or sender_jid.User

            if media_kind:
                display_text = f"[sent a {media_kind}" + (f": {text}" if text else "") + "]"
            else:
                display_text = text

            incoming = IncomingMessage(
                sender_jid=sender_jid,
                sender_name=sender_name,
                text=display_text,
                raw_event=ev,
            )
            logger.info(f"Queued message from {sender_name}")
            self.message_queue.put(incoming)

    def connect(self):
        """
        Connects and blocks. Scan the QR code on first run; session persists
        in the local SQLite db afterward (no re-scan needed on restart).
        """
        self.client.connect()

    def connect_in_background(self):
        """
        Runs the connection loop in a daemon thread so the main thread
        stays free to run the consumer loop (agent flow) against the queue.
        """
        t = threading.Thread(target=self.connect, daemon=True)
        t.start()
        return t

    def send(self, jid: JID, text: str):
        self.client.send_message(jid, text)  # positional: (to, message)
        logger.info(f"Sent message to {jid.User}")

    def next_message(self, block: bool = True, timeout: float | None = None) -> IncomingMessage:
        """
        Pulls the next queued message. Multiple messages arriving concurrently
        are handled strictly in the order they were received.
        """
        return self.message_queue.get(block=block, timeout=timeout)







