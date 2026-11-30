"""The one parser for the address someone types in "Add a light" (net.parse_address), and that every
driver's manual-add path uses it. Only 127.0.0.1 and ::1 fakes in this process: never the network."""

import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from glowstage.devices import (dmx, elgato, govee, hue, lifx, magichome, nanoleaf, registry, shelly,
                               twinkly, wiz, wled, yeelight)
from glowstage.devices.net import parse_address, parse_port, url_host

SHAPE = "That doesn't look like an address: type it like 192.168.1.40"

GOOD = [
    # (what is typed, default port, (host, port))
    ("192.168.1.40", 80, ("192.168.1.40", 80)),
    ("192.168.1.40:9123", 80, ("192.168.1.40", 9123)),
    ("  192.168.1.40  ", 80, ("192.168.1.40", 80)),
    ("\t192.168.1.40:81\n", 80, ("192.168.1.40", 81)),
    ("my-strip.local", 80, ("my-strip.local", 80)),
    ("wled-kitchen", 80, ("wled-kitchen", 80)),
    ("wled-kitchen:8080", 80, ("wled-kitchen", 8080)),
    ("My-Strip.Local", 80, ("My-Strip.Local", 80)),                 # (the case is kept: ids stay as they were)
    ("my_strip.lan", 80, ("my_strip.lan", 80)),
    ("my-strip.local.", 80, ("my-strip.local", 80)),                # a trailing dot goes
    ("192.168.1.40.", 80, ("192.168.1.40", 80)),
    ("http://192.168.1.40", 80, ("192.168.1.40", 80)),
    ("HTTP://192.168.1.40", 80, ("192.168.1.40", 80)),
    ("Https://192.168.1.40:8443/", 80, ("192.168.1.40", 8443)),
    ("https://my-strip.local", 80, ("my-strip.local", 80)),
    ("192.168.1.40/", 80, ("192.168.1.40", 80)),
    ("192.168.1.40/json", 80, ("192.168.1.40", 80)),
    ("192.168.1.40:8080/json/info?x=1", 80, ("192.168.1.40", 8080)),
    ("http://192.168.1.40:8080/a/b#top", 80, ("192.168.1.40", 8080)),
    ("fe80::1", 80, ("fe80::1", 80)),
    ("::1", 9123, ("::1", 9123)),
    ("2001:db8::10", 80, ("2001:db8::10", 80)),
    ("[fe80::1]", 80, ("fe80::1", 80)),
    ("[fe80::1]:81", 80, ("fe80::1", 81)),
    ("http://[2001:db8::10]:8080/json", 80, ("2001:db8::10", 8080)),
    ("HTTPS://[::1]/", 80, ("::1", 80)),
    ("fe80::1%eth0", 80, ("fe80::1%eth0", 80)),                     # (a zone id stays with the address)
    ("[fe80::1%12]:80", 9123, ("fe80::1%12", 80)),
    ("1.1.1.1:1", 80, ("1.1.1.1", 1)),
    ("1.1.1.1:65535", 80, ("1.1.1.1", 65535)),
]

BAD = [
    # (what is typed, the start of the message)
    ("", "Enter the address"),
    ("   ", "Enter the address"),
    (None, "Enter the address"),
    ("192.168.1. 40", "An address has no spaces in it"),
    ("my strip.local", "An address has no spaces in it"),
    ("192.168.1.40 :80", "An address has no spaces in it"),
    ("192.168.1.40:0", "The port must be a number from 1 to 65535"),
    ("192.168.1.40:70000", "The port must be a number from 1 to 65535"),
    ("192.168.1.40:65536", "The port must be a number from 1 to 65535"),
    ("192.168.1.40:80a", "The port must be a number from 1 to 65535"),
    ("[fe80::1]:0", "The port must be a number from 1 to 65535"),
    ("[fe80::1]:99999", "The port must be a number from 1 to 65535"),
    ("my-strip.local:-1", "The port must be a number from 1 to 65535"),
    ("192.168.1.40:", SHAPE),
    ("[fe80::1]:", SHAPE),
    ("ftp://192.168.1.40", "Only http:// or https:// can start an address"),
    ("ws://192.168.1.40", "Only http:// or https:// can start an address"),
    ("file://x", "Only http:// or https:// can start an address"),
    ("http://", SHAPE),
    ("http:///json", SHAPE),
    ("/json", SHAPE),
    (":80", SHAPE),
    ("?x=1", SHAPE),
    ("user@192.168.1.40", SHAPE),
    ("http://user:pw@192.168.1.40", SHAPE),
    ("192.168.1.256", SHAPE),
    ("999.1.1.1", SHAPE),
    ("192.168.1", SHAPE),
    ("192.168.1.40.5", SHAPE),
    ("1..2", SHAPE),
    (".", SHAPE),
    ("-bad.local", SHAPE),
    ("bad-.local", SHAPE),
    ("my..strip", SHAPE),
    ("a" * 64, SHAPE),
    ("bad!host", SHAPE),
    ("my\\strip", SHAPE),
    ("fe80::1::2", SHAPE),
    ("fe80:::1", SHAPE),
    ("gggg::1", SHAPE),
    ("[fe80::1", SHAPE),
    ("fe80::1]", SHAPE),
    ("[fe80::1]x", SHAPE),
    ("[192.168.1.40]", SHAPE),                  # (brackets are for IPv6)
    ("[]", SHAPE),
    ("[my-strip]:80", SHAPE),
    ("1:2:3:4:5:6:7:8:9", SHAPE),
]


class ParseAddress(unittest.TestCase):
    def test_what_is_accepted(self):
        for text, default, expected in GOOD:
            with self.subTest(text=text):
                self.assertEqual(parse_address(text, default), expected)

    def test_what_is_refused(self):
        for text, message in BAD:
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    parse_address(text, 80)
                self.assertTrue(str(caught.exception).startswith(message), str(caught.exception))

    def test_the_message_is_plain_english(self):
        for text, _ in BAD:
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    parse_address(text, 80)
                message = str(caught.exception)
                self.assertNotIn("Traceback", message)
                self.assertNotIn("invalid literal", message)

    def test_ipv4_only_lights_refuse_ipv6_and_keep_the_rest(self):
        for text in ("fe80::1", "[fe80::1]:80", "http://[::1]/", "::1"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    parse_address(text, 80, ipv6=False)
                self.assertIn("IPv4", str(caught.exception))
        self.assertEqual(parse_address("my-strip.local:81", 80, ipv6=False), ("my-strip.local", 81))
        self.assertEqual(parse_address("192.168.1.40", 80, ipv6=False), ("192.168.1.40", 80))

    def test_a_valid_ipv4_address_comes_back_exactly_as_typed(self):
        # (an id built from the host, like twinkly:192.168.1.40, must not change for anyone)
        for ip in ("192.168.1.40", "10.0.0.1", "127.0.0.1", "8.8.8.8"):
            self.assertEqual(parse_address(ip, 80)[0], ip)

    def test_parse_port(self):
        self.assertEqual(parse_port("", 80), 80)
        self.assertEqual(parse_port(None, 80), 80)
        self.assertEqual(parse_port(" 8080 ", 80), 8080)
        self.assertEqual(parse_port(9123, 80), 9123)
        for bad in ("0", "65536", "-1", "abc", "8 0", "1.5"):
            with self.subTest(port=bad):
                with self.assertRaises(ValueError):
                    parse_port(bad, 80)

    def test_url_host_brackets_only_ipv6(self):
        self.assertEqual(url_host("fe80::1"), "[fe80::1]")
        self.assertEqual(url_host("::1"), "[::1]")
        self.assertEqual(url_host("[::1]"), "[::1]")
        self.assertEqual(url_host("192.168.1.40"), "192.168.1.40")
        self.assertEqual(url_host("my-strip.local"), "my-strip.local")
        self.assertEqual(url_host("192.168.1.40:8080"), "192.168.1.40:8080")   # (a saved "host:port" stays)
        self.assertEqual(f"http://{url_host('fe80::1')}:80/", "http://[fe80::1]:80/")


# ---- every driver's manual-add path uses it ---------------------------------------------------------

# (driver module, what its probe is called with for "the host field")
DRIVERS = [elgato, hue, shelly, twinkly, yeelight, wled, nanoleaf, wiz, lifx, govee, magichome, dmx]


def make_driver(module):
    return module.Driver() if module is not govee else govee.Driver(listener=mock.Mock())


class EveryDriverUsesIt(unittest.TestCase):
    def test_probe_asks_the_one_parser(self):
        for module in DRIVERS:
            with self.subTest(driver=module.__name__):
                driver = make_driver(module)
                with mock.patch.object(module, "parse_address", side_effect=ValueError("from the parser")):
                    with self.assertRaises(ValueError) as caught:
                        driver.probe({"host": "192.168.1.40", "protocol": "artnet"})
                self.assertEqual(str(caught.exception), "from the parser")

    def test_no_driver_keeps_its_own_copy(self):
        for module in (elgato, hue, shelly, twinkly, yeelight):
            self.assertFalse(hasattr(module, "_split_host"), module.__name__)

    def test_bad_input_is_refused_before_anything_is_sent(self):
        # (no fake is running: a driver that went on to connect would give another message)
        bad = {"192.168.1.40 x": "no spaces", "ftp://192.168.1.40": "http://", "192.168.1.40:70000": "port",
               "192.168.1.256": "look like an address"}
        for module in DRIVERS:
            for text, word in bad.items():
                with self.subTest(driver=module.__name__, text=text):
                    with self.assertRaises(ValueError) as caught:
                        make_driver(module).probe({"host": text, "protocol": "artnet"})
                    self.assertIn(word, str(caught.exception))

    def test_empty_keeps_each_drivers_own_words(self):
        for module in DRIVERS:
            if module is dmx:
                continue     # (an empty DMX address means broadcast)
            with self.subTest(driver=module.__name__):
                with self.assertRaises(ValueError) as caught:
                    make_driver(module).probe({"host": "  "})
                self.assertTrue(str(caught.exception).startswith("Enter the"), str(caught.exception))

    def test_lights_that_only_speak_ipv4_say_so(self):
        for module in (twinkly, yeelight, wled, nanoleaf, wiz, lifx, govee, magichome, dmx):
            for text in ("fe80::1", "[::1]:80"):
                with self.subTest(driver=module.__name__, text=text):
                    with self.assertRaises(ValueError) as caught:
                        make_driver(module).probe({"host": text, "protocol": "artnet"})
                    self.assertIn("IPv4", str(caught.exception))

    def test_a_port_on_its_own_is_checked_too(self):
        for module in (elgato, shelly, twinkly, yeelight):
            with self.subTest(driver=module.__name__):
                with self.assertRaises(ValueError) as caught:
                    make_driver(module).probe({"host": "192.168.1.40", "port": "70000"})
                self.assertIn("The port must be a number from 1 to 65535", str(caught.exception))

    def test_dmx_keeps_its_rules(self):
        driver = dmx.Driver()
        found = driver.probe({"host": "http://10.0.0.5:6454/", "protocol": "artnet", "universe": "2"})
        self.assertEqual((found.host, found.port, found.dev_id), ("10.0.0.5", 6454, "dmx:artnet:10.0.0.5:2"))
        found = driver.probe({"host": "", "protocol": "sacn"})
        self.assertEqual((found.host, found.port, found.dev_id), ("", 5568, "dmx:sacn:broadcast:1"))
        with self.assertRaises(ValueError) as caught:
            driver.probe({"host": "my-node.local", "protocol": "artnet"})
        self.assertEqual(str(caught.exception), "my-node.local is not a valid IPv4 address")
        with self.assertRaises(ValueError) as caught:
            driver.probe({"host": "10.0.0.5:5568", "protocol": "artnet"})
        self.assertIn("leave the port out", str(caught.exception))

    def test_govee_takes_its_one_port_or_none(self):
        driver = govee.Driver(listener=mock.Mock(ensure=lambda: False))
        found = driver.probe({"host": "http://192.168.1.40/"})
        self.assertEqual((found.dev_id, found.host, found.port), ("govee:192.168.1.40", "192.168.1.40", 4003))
        with self.assertRaises(ValueError) as caught:
            driver.probe({"host": "192.168.1.40:1234"})
        self.assertIn("leave the port out", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            driver.probe({"host": "my-bulb.local"})
        self.assertIn("isn't an IP address", str(caught.exception))

    def test_steelseries_reads_an_address_gg_reports_and_is_not_user_input(self):
        # (it stays as it was: a bad address there means "GG isn't running", not "type it like...")
        from glowstage.devices import steelseries
        self.assertFalse(hasattr(steelseries, "parse_address"))


# ---- drivers that answer over HTTP: fakes on 127.0.0.1 and ::1 ---------------------------------------

ANSWERS = {
    "/elgato/accessory-info": {"productName": "Elgato Light Strip", "serialNumber": "BW12K1A00001",
                               "displayName": "Desk strip"},
    "/api/config": {"bridgeid": "ECB5FAFFFE000001", "name": "Hue Bridge", "modelid": "BSB002"},
    "/shelly": {"mac": "AABBCCDDEEFF", "gen": 2, "app": "PlusRGBW"},
    "/xled/v1/gestalt": {"device_name": "Tree", "mac": "AA:BB:CC:DD:EE:FF"},
    "/json/info": {"name": "Kitchen", "mac": ""},
    "/api/v1/": {},
}


class FakeWeb(ThreadingHTTPServer):
    """A little web server on this PC (127.0.0.1, or ::1 for IPv6) that answers the paths above and
    remembers the Host header it was asked with."""

    daemon_threads = True

    def __init__(self, v6: bool = False):
        self.address_family = socket.AF_INET6 if v6 else socket.AF_INET
        self.hosts: list[str] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake.hosts.append(self.headers.get("Host", ""))
                answer = ANSWERS.get(self.path.split("?")[0])
                if answer is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = json.dumps(answer).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        super().__init__(("::1" if v6 else "127.0.0.1", 0), Handler)
        self.port = self.server_address[1]
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()


def ipv6_works() -> bool:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


class AddByHandOverHttp(unittest.TestCase):
    def web(self, v6=False):
        fake = FakeWeb(v6)
        self.addCleanup(fake.close)
        return fake

    def test_typed_forms_all_reach_the_same_light_with_the_same_id(self):
        fake = self.web()
        forms = [f"127.0.0.1:{fake.port}", f" 127.0.0.1:{fake.port} ", f"HTTP://127.0.0.1:{fake.port}/",
                 f"http://127.0.0.1:{fake.port}/elgato/info", f"127.0.0.1.:{fake.port}"]
        cases = [
            (elgato, "elgato:BW12K1A00001"),
            (hue, "hue:ecb5fafffe000001"),
            (shelly, "shelly:aabbccddeeff"),
            (twinkly, "twinkly:127.0.0.1"),
            (nanoleaf, "nanoleaf:127.0.0.1"),
            (wled, f"wled:127.0.0.1:{fake.port}"),        # (no MAC: the address as typed, with its port, as before)
        ]
        for module, dev_id in cases:
            for text in forms:
                with self.subTest(driver=module.__name__, text=text):
                    found = module.Driver().probe({"host": text})
                    self.assertEqual(found.dev_id.lower(), dev_id.lower())
                    self.assertEqual((found.host, found.port), ("127.0.0.1", fake.port))

    def test_without_a_port_each_driver_keeps_its_own_default(self):
        defaults = {elgato: 9123, hue: 80, shelly: 80, nanoleaf: 16021, wled: 80}
        for module, port in defaults.items():
            with self.subTest(driver=module.__name__):
                # (the call is faked to fail: the address it was given shows which port was tried)
                with mock.patch.object(module, "http_json", side_effect=OSError("refused")) as call:
                    with self.assertRaises(ValueError):
                        module.Driver().probe({"host": "127.0.0.1"})
                self.assertIn(f"127.0.0.1:{port}", call.call_args[0][1])

    @unittest.skipUnless(ipv6_works(), "this PC has no IPv6 loopback")
    def test_ipv6_hosts_go_into_urls_in_brackets(self):
        fake = self.web(v6=True)
        for module, dev_id in ((elgato, "elgato:BW12K1A00001"), (hue, "hue:ecb5fafffe000001"),
                               (shelly, "shelly:aabbccddeeff")):
            for text in (f"[::1]:{fake.port}", f"http://[::1]:{fake.port}/"):
                with self.subTest(driver=module.__name__, text=text):
                    found = module.Driver().probe({"host": text})
                    self.assertEqual(found.dev_id.lower(), dev_id.lower())
                    self.assertEqual((found.host, found.port), ("::1", fake.port))
        self.assertTrue(fake.hosts)
        self.assertTrue(all(h.startswith("[::1]:") for h in fake.hosts), fake.hosts)

    @unittest.skipUnless(ipv6_works(), "this PC has no IPv6 loopback")
    def test_a_saved_ipv6_light_builds_bracketed_urls(self):
        fake = self.web(v6=True)
        light = elgato.ElgatoDevice("elgato:x", "Desk", "::1", fake.port)
        self.assertEqual(light._url("lights"), f"http://[::1]:{fake.port}/elgato/lights")
        self.assertEqual(shelly.ShellyDevice("shelly:x", "S", "::1", fake.port)._url("/rpc"),
                         f"http://[::1]:{fake.port}/rpc")
        bridge = hue.HueBridge("hue:x", {"host": "::1", "port": fake.port, "token": "t"})
        self.assertEqual(bridge._url("lights"), f"http://[::1]:{fake.port}/api/t/lights")

    def test_a_wled_with_a_port_is_reached_on_that_port(self):
        fake = self.web()
        found = wled.Driver().probe({"host": f"http://127.0.0.1:{fake.port}/json"})
        self.assertEqual((found.host, found.port), ("127.0.0.1", fake.port))
        light = wled.Driver().create(found.dev_id, found.entry())
        self.addCleanup(light._sock.close)
        self.assertEqual(light._base, f"http://127.0.0.1:{fake.port}")

    def test_a_saved_wled_keeps_working(self):
        # (saved before the port had its own place: "host:port" in the host, port 80)
        light = wled.WledDevice("wled:x", "Strip", "192.168.1.40:8080")
        self.addCleanup(light._sock.close)
        self.assertEqual(light._base, "http://192.168.1.40:8080")
        plain = wled.Driver().create("wled:y", {"host": "192.168.1.41", "port": 80})
        self.addCleanup(plain._sock.close)
        self.assertEqual(plain._base, "http://192.168.1.41")

    def test_unreachable_names_the_address_without_the_scheme(self):
        with mock.patch.object(shelly, "http_json", side_effect=OSError("refused")):
            with self.assertRaises(ValueError) as caught:
                shelly.Driver().probe({"host": "http://127.0.0.1:9/"})
        self.assertIn("No Shelly answered at 127.0.0.1", str(caught.exception))


class RegisteredDriversStillOfferTheField(unittest.TestCase):
    def test_every_driver_with_a_host_field_is_covered_above(self):
        covered = {m.Driver.kind for m in DRIVERS}
        for kind, driver in registry.drivers().items():
            if any(f.get("key") == "host" for f in driver.fields):
                self.assertIn(kind, covered | {"steelseries"}, kind)


if __name__ == "__main__":
    unittest.main()
