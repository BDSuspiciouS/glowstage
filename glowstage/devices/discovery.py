"""Finds network lights: over mDNS for brands that announce themselves (WLED, Nanoleaf, Hue,
Elgato, Home Assistant), and with each brand's own broadcast scan once a minute for the rest
(Govee, LIFX, Yeelight, Twinkly, Magic Home, Art-Net nodes)."""

from __future__ import annotations

import logging
import socket
import threading
import time

from .registry import Driver, Found, drivers

log = logging.getLogger(__name__)

SCAN_EVERY = 60.0
MDNS_RETRY = 30.0      # (seconds between tries to start mDNS, and between looks at the PC's addresses)


def _local_addresses() -> frozenset:
    """The PC's own IPv4 addresses (empty when it can't tell)."""
    try:
        return frozenset(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        return frozenset()


class Discovery:
    def __init__(self, on_found):
        self.on_found = on_found  # (Found) -> None
        self._zc = None           # the zeroconf.Zeroconf, once the mDNS thread has made it
        self._addresses: frozenset = frozenset()    # the PC's addresses when it was made (a change makes a new one)
        self._browsers: list = []
        self._by_service: dict[str, list[Driver]] = {}
        self._stop = threading.Event()
        self._zc_lock = threading.Lock()
        self.last_scan = 0.0      # when the last round of broadcast scans ended (time.time(); 0 = none yet)
        self._now: threading.Thread | None = None   # the search started by hand (scan_now), while it runs
        self.scanning = 0         # rounds running now ("Check my setup" says so instead of "a while ago")

    def start(self) -> None:
        for d in drivers().values():
            for service in d.mdns:
                self._by_service.setdefault(service, []).append(d)
        # zeroconf is slow to import and to start, and the tray icon and the lights don't wait for
        # it: it starts on its own thread.
        threading.Thread(target=self._mdns_loop, name="mdns", daemon=True).start()
        threading.Thread(target=self._scan_loop, name="scan", daemon=True).start()

    def _mdns_loop(self) -> None:
        """Start mDNS, and again every half minute while that fails (at logon there may be no address
        yet: Zeroconf then says "No interfaces to listen on"). Once it runs, a change in the PC's
        addresses (Wi-Fi came up, another network) makes a new Zeroconf, which listens on the new ones."""
        while not self._stop.is_set():
            if self._start_mdns():
                self._stop.wait(MDNS_RETRY)
                while not self._stop.is_set():
                    now = _local_addresses()
                    if now and now != self._addresses:      # (empty = couldn't tell: keep what runs)
                        self._close_mdns()
                        break           # (and the loop above makes it anew)
                    self._stop.wait(MDNS_RETRY)
            else:
                self._stop.wait(MDNS_RETRY)

    def _start_mdns(self) -> bool:
        """One try; True when mDNS runs now."""
        zc = None
        try:
            from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

            discovery = self

            class Listener(ServiceListener):     # (zeroconf wants its own base class; this one hands over)
                def add_service(self, zc, type_, name):
                    discovery.add_service(zc, type_, name)

                def update_service(self, zc, type_, name):
                    discovery.update_service(zc, type_, name)

                def remove_service(self, zc, type_, name):
                    discovery.remove_service(zc, type_, name)

            with self._zc_lock:
                if self._stop.is_set():
                    return False
                addresses = _local_addresses()
                zc = Zeroconf()
                listener = Listener()
                self._browsers = [ServiceBrowser(zc, t, listener) for t in self._by_service]
                self._zc, self._addresses = zc, addresses
            return True
        except Exception as e:      # (OSError, or RuntimeError when no adapter has an address yet)
            log.warning("mDNS discovery unavailable, trying again later: %s", e)
            if zc is not None:
                try:
                    zc.close()
                except Exception:
                    pass
            return False

    def _close_mdns(self) -> None:
        with self._zc_lock:
            zc, self._zc, self._browsers = self._zc, None, []
        if zc:
            try:
                zc.close()
            except Exception:
                log.debug("mDNS: closing Zeroconf failed", exc_info=True)

    def stop(self) -> None:
        self._stop.set()
        with self._zc_lock:
            zc, self._zc = self._zc, None
        if zc:
            zc.close()

    def scan_now(self) -> None:
        """Run every brand's broadcast scan once, right away (the setup wizard's "Search")."""
        if self._now is not None and self._now.is_alive():
            return      # (a double click: the search that is running finds them)
        self._now = threading.Thread(target=self._scan_once, name="scan-now", daemon=True)
        self._now.start()

    # ---- mDNS ----------------------------------------------------------------------------

    def add_service(self, zc, type_: str, name: str) -> None:
        self._resolve(zc, type_, name)

    def update_service(self, zc, type_: str, name: str) -> None:
        self._resolve(zc, type_, name)

    def remove_service(self, zc, type_: str, name: str) -> None:
        pass

    def _resolve(self, zc, type_: str, name: str) -> None:
        label = name[: -len(type_) - 1] if name.endswith(type_) else name
        wanted = [d for d in self._by_service.get(type_, []) if d.wants(type_, label)]
        if not wanted:
            return      # (a printer's web page on "_http._tcp": no lookup, no waiting)
        info = zc.get_service_info(type_, name, timeout=3000)
        if not info or not info.addresses:
            return
        host = socket.inet_ntoa(info.addresses[0])
        props = {k.decode(): (v.decode(errors="replace") if v else "") for k, v in info.properties.items()}
        for d in wanted:
            try:
                found = d.from_mdns(type_, label, host, info.port, props)
                if found:
                    self.on_found(found)
            except Exception:
                log.exception("handling discovered %s %s failed", d.kind, name)

    # ---- broadcast scans ---------------------------------------------------------------------

    def _scan_loop(self) -> None:
        while not self._stop.is_set():
            self._scan_once()
            self._stop.wait(SCAN_EVERY)

    def _scan_once(self) -> None:
        self.scanning += 1
        try:
            self._scan_round()
        finally:
            self.scanning -= 1
            self.last_scan = time.time()

    def _scan_round(self) -> None:
        threads = [threading.Thread(target=self._scan_driver, args=(d,), name=f"scan:{d.kind}", daemon=True)
                   for d in drivers().values() if type(d).scan is not Driver.scan]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)

    def _scan_driver(self, d: Driver) -> None:
        try:
            found: list[Found] = d.scan(2.0)
        except Exception:
            log.exception("%s scan failed", d.kind)
            return
        for f in found:
            try:
                self.on_found(f)
            except Exception:
                log.exception("handling discovered %s %s failed", f.kind, f.dev_id)
