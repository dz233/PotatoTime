"""异步一言获取；本地缓存和备用句子不依赖网络。"""

from datetime import date
import json
import time

from PySide6.QtCore import QObject, QUrl, QUrlQuery, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

ENDPOINT = "https://uapis.cn/api/v1/saying/random"
FALLBACK = (
    dict(content="不积跬步，无以至千里。", author="荀子", source="劝学"),
    dict(content="纸上得来终觉浅，绝知此事要躬行。", author="陆游", source="冬夜读书示子聿"),
    dict(content="苟日新，日日新，又日新。", author="", source="大学"),
)


def quote_item(payload):
    if not isinstance(payload, dict):
        raise ValueError("一言返回格式无效")
    item = payload.get("item", payload)
    if not isinstance(item, dict) or not isinstance(item.get("content"), str) or not item["content"].strip():
        raise ValueError("一言没有正文")
    return {key: str(item.get(key) or "").strip()[:limit] for key, limit in (("content", 2000), ("author", 160), ("source", 160))}


class QuoteClient(QObject):
    refreshed = Signal(dict)

    def __init__(self, store, parent=None, network=True, endpoint=ENDPOINT):
        super().__init__(parent)
        self.store, self.network, self.endpoint = store, network, endpoint
        self.manager = QNetworkAccessManager(self)
        self.reply = None
        self.last_request = -10.0

    def cached(self):
        cache = self.store.get("quote_cache", {})
        if isinstance(cache, dict):
            try:
                return quote_item(cache)
            except ValueError:
                pass
        return FALLBACK[date.today().toordinal() % len(FALLBACK)].copy()

    def refresh(self, force=False):
        self.refreshed.emit(self.cached())
        if not self.network or not self.store.get("quotes_enabled", True) or self.reply:
            return
        cache = self.store.get("quote_cache", {})
        mode = self.store.get("quote_mode", "daily")
        if not force and mode == "daily" and isinstance(cache, dict) and cache.get("date") == date.today().isoformat() and cache.get("provider") == self.endpoint:
            return
        if time.monotonic() - self.last_request < 2:
            return
        url = QUrl(self.endpoint)
        query = QUrlQuery(url)
        query.addQueryItem("mode", "random" if force else mode)
        query.addQueryItem("source", "sentences bundle,caoxingyu sentence")
        query.addQueryItem("category", "文学,诗词,古诗文")
        url.setQuery(query)
        request = QNetworkRequest(url)
        request.setTransferTimeout(5000)
        self.last_request = time.monotonic()
        reply = self.manager.get(request)
        self.reply = reply
        def finished():
            self.reply = None
            try:
                if reply.error() != QNetworkReply.NetworkError.NoError:
                    return
                raw = bytes(reply.readAll())
                if len(raw) > 65536:
                    return
                item = quote_item(json.loads(raw))
                if self.store.get("quotes_enabled", True):
                    self.store.set("quote_cache", {**item, "date": date.today().isoformat(), "provider": self.endpoint})
                    self.refreshed.emit(item)
            except (ValueError, UnicodeError):
                pass
            finally:
                reply.deleteLater()
        reply.finished.connect(finished)

    def close(self):
        if self.reply:
            self.reply.abort()
