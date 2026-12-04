import logging

log = logging.getLogger("notify")


class ProviderError(Exception):
    def __init__(self, msg: str, retryable: bool = True):
        super().__init__(msg)
        self.retryable = retryable


class Provider:
    def send(self, *, user_id: int, channel: str, text: str, dedupe_key: str) -> None:
        raise NotImplementedError


class ConsoleProvider(Provider):
    """Stand-in. Real ones (FCM push, WhatsApp Business, SMS/DLT) implement the same interface
    and pass dedupe_key to the vendor where supported so a retry can't double-send."""
    def send(self, *, user_id, channel, text, dedupe_key):
        log.info("[%s] user=%s key=%s :: %s", channel, user_id, dedupe_key, text)


def get_provider(channel: str) -> Provider:
    return ConsoleProvider()
