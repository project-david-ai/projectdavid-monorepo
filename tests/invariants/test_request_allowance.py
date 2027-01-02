"""How many requests the shipped proxy lets a caller make: INV-ARC-18.

The configuration is read here as nginx reads it: its maps, its geo table and its limits say under
which names a request is counted. ``packages/platform/tests/test_proxy_allowances.py`` asks a real
nginx the same questions.
"""

import importlib
import json
import re
from ipaddress import ip_address, ip_network
from types import SimpleNamespace

import httpx
import pytest
import yaml

_TOKEN = re.compile(r'#[^\n]*|"((?:[^"\\]|\\.)*)"|\'([^\']*)\'|([{};])|([^\s{};"\']+)')


def parsed(text):
    """An nginx configuration as nested lists: each directive's words, and a block's directives."""
    found = [[]]
    words = []
    for token in _TOKEN.finditer(text):
        if token[0].startswith("#"):
            continue
        if token[3] is None:
            words.append(next(part for part in token.groups() if part is not None))
        elif token[3] == "}":
            found.pop()
        else:
            block = [] if token[3] == "{" else None
            found[-1].append((words, block))
            words = []
            if block is not None:
                found.append(block)
    assert len(found) == 1 and not words
    return found[0]


def only(block, *begins):
    """The one directive of a block that begins with these words."""
    fitting = [(w, inner) for w, inner in block if w[: len(begins)] == list(begins)]
    assert len(fitting) == 1, f"{begins}: {len(fitting)}"
    return fitting[0]


class Proxy:
    """What one shipped configuration does with a request to Core."""

    def __init__(self, path):
        self.http = only(parsed(path.read_text(encoding="utf-8")), "http")[1]
        self.server = only(self.http, "server")[1]
        self.core = only(self.server, "location", "/")[1]
        self.tables = {
            words[-1]: (words, block)
            for words, block in self.http
            if words[0] in ("map", "geo")
        }

    def value(self, text, request, captured=()):
        """A text with its variables, as they stand for a request."""
        known = dict(captured)

        def one(match):
            name = match[1]
            if name in known:
                return known[name]
            if name in ("remote_addr", "binary_remote_addr"):
                return request.peer
            if name.startswith("http_"):
                return request.headers.get(name[5:].replace("_", "-"), "")
            return self.looked_up("$" + name, request)

        return re.sub(r"\$(\w+)", one, text)

    def looked_up(self, name, request):
        words, block = self.tables[name]
        rows = [(row[0], row[1]) for row, _ in block]
        default = dict(rows).get("default", "")
        if words[0] == "geo":
            peer = ip_address(request.peer)
            nets = [(ip_network(net), v) for net, v in rows if net != "default"]
            fitting = [(net.prefixlen, v) for net, v in nets if peer in net]
            return max(fitting)[1] if fitting else default
        source = self.value(words[1], request)
        for pattern, value in rows:
            if pattern != "default" and pattern.lower() == source.lower():
                return self.value(value, request)
        for pattern, value in rows:
            if pattern.startswith("~"):
                flags = re.IGNORECASE if pattern.startswith("~*") else 0
                # The one difference between its regular expressions and Python's.
                found = re.search(
                    pattern.lstrip("~*").replace("(?<", "(?P<"), source, flags
                )
                if found:
                    return self.value(value, request, found.groupdict())
        return self.value(default, request)

    def counted(self, peer="172.18.0.1", **headers):
        """Under which names a request is counted, and how many a minute, at once and then only after
        a wait that lets in."""
        request = SimpleNamespace(
            peer=peer, headers={k.replace("_", "-"): v for k, v in headers.items()}
        )
        zones = {}
        for words, _ in self.http:
            if words[0] == "limit_req_zone":
                settings = dict(word.split("=", 1) for word in words[2:])
                name = settings["zone"].split(":")[0]
                assert settings["rate"].endswith("r/m")
                zones[name] = (words[1], int(settings["rate"][:-3]))
        limits = {}
        for words, _ in self.core:
            if words[0] == "limit_req":
                settings = dict(word.split("=", 1) for word in words[1:] if "=" in word)
                source, rate = zones[settings["zone"]]
                burst = int(settings["burst"])
                # nginx lets nobody in at once where neither word says so.
                free = burst if "nodelay" in words else int(settings.get("delay", 0))
                if name := self.value(source, request):  # an empty one is not counted
                    limits[settings["zone"], name] = (rate, free, burst - free)
        return limits


def shipped(code_root):
    found = [
        path
        for path in sorted(code_root.rglob("nginx.conf"))
        if "tests" not in path.relative_to(code_root).parts
    ]
    packaged = code_root / "packages/platform/projectdavid_platform/docker/nginx"
    assert packaged / "nginx.conf" in found, "the shipped proxy is not found"
    return found


@pytest.fixture
def proxies(code_root):
    return [Proxy(path) for path in shipped(code_root)]


#: Two keys that are the same in the eight characters by which Core finds a key.
ONE, OTHER = "ea_Ab3dEfGh1jKlMnOpQrStU", "ea_Ab3dEZZZZZZZZZZZZZZZZ"
#: What everybody may ask for, and what one visitor may ask for whatever it presents. Ten requests
#: may wait for their turn: enough for a program that asks for one thing after the other, and only
#: two seconds for an application that waits for all of them.
ALLOWANCE, LAST = (300, 50, 10), (3000, 500, 0)


@pytest.mark.invariant("INV-ARC-18")
def test_each_key_has_an_allowance_of_its_own_wherever_it_comes_from(proxies):
    for proxy in proxies:
        one = proxy.counted(x_api_key=ONE)
        other = proxy.counted(x_api_key=OTHER)
        assert sorted(one.values()) == sorted(other.values()) == [ALLOWANCE, LAST]
        # An application that calls for many people is one visitor with many keys.
        assert {one[name] for name in set(one) & set(other)} == {LAST}
        elsewhere = proxy.counted(x_api_key=ONE, x_forwarded_for="198.51.100.9")
        assert {one[name] for name in set(one) & set(elsewhere)} == {ALLOWANCE}
        for bearer in ("Bearer ", "bearer  "):
            assert proxy.counted(authorization=bearer + ONE) == one


@pytest.mark.invariant("INV-ARC-18")
def test_what_comes_without_a_key_is_counted_for_each_visitor(proxies):
    for proxy in proxies:
        visitors = [
            proxy.counted(x_forwarded_for=address)
            for address in ("198.51.100.1", "198.51.100.2", "2001:db8::1")
        ]
        assert len(set().union(*visitors)) == 2 * len(visitors)
        for limits in visitors:
            assert sorted(limits.values()) == [ALLOWANCE, LAST]
        # No key that Core could have given out, so no allowance for it.
        for nothing in ("", "ea_short", "ea_" + "a" * 200, "a key", "ea_ä" + "a" * 20):
            assert (
                proxy.counted(x_forwarded_for="198.51.100.1", x_api_key=nothing)
                == visitors[0]
            ), nothing


@pytest.mark.invariant("INV-ARC-18")
def test_only_a_proxy_in_front_says_who_the_visitor_is(proxies):
    for proxy in proxies:
        visitor = proxy.counted(x_forwarded_for="198.51.100.1")
        for said in (
            "203.0.113.5, 198.51.100.1",  # the visitor wrote the first one itself
            "203.0.113.5,198.51.100.1",
            "198.51.100.1:4711",
        ):
            assert proxy.counted(x_forwarded_for=said) == visitor, said
        for peer in ("127.0.0.1", "10.1.2.3", "192.168.1.4", "fd00::7"):
            assert proxy.counted(peer, x_forwarded_for="198.51.100.1") == visitor
        for peer in ("203.0.113.9", "172.32.0.1", "2001:db8::9"):
            alone = proxy.counted(peer)
            assert proxy.counted(peer, x_forwarded_for="198.51.100.1") == alone
            assert set(alone).isdisjoint(visitor)
        v6 = proxy.counted(x_forwarded_for="2001:db8::1")
        assert proxy.counted(x_forwarded_for="[2001:db8::1]:443") == v6
        # A proxy that names nobody, or something that is no address, is the visitor itself.
        for said in ("", "unknown", "198.51.100.1, unknown"):
            assert proxy.counted(x_forwarded_for=said) == proxy.counted()


@pytest.mark.invariant("INV-ARC-18")
def test_a_refusal_says_when_to_ask_again_and_is_written_to_no_error_log(proxies):
    for proxy in proxies:
        assert only(proxy.http, "limit_req_status")[0] == ["limit_req_status", "429"]
        # The error log takes what is an error, and it would hold a download link's signature.
        assert only(proxy.http, "limit_req_log_level")[0][1] in ("info", "notice", "warn")
        for block in (proxy.http, proxy.server, proxy.core):
            assert not [w for w, _ in block if w[0] in ("error_log", "proxy_intercept_errors")]
        code, place = only(proxy.core, "error_page")[0][1:]
        answer = only(proxy.server, "location", place)[1]
        assert code == "429"
        assert only(answer, "default_type")[0][1] == "application/json"
        assert only(answer, "add_header")[0][1:] == ["Retry-After", "2", "always"]
        status, body = only(answer, "return")[0][1:]
        said = json.loads(body)
        assert status == "429" and said["detail"] and said["code"] == "rate_limit_exceeded"
        assert said["error"] == {
            "message": said["detail"],
            "type": "rate_limit_exceeded",
            "param": None,
            "code": "rate_limit_exceeded",
        }


@pytest.mark.invariant("INV-ARC-18")
def test_an_upgrade_brings_the_allowances_to_a_runtime_of_an_earlier_release(
    code_root, tmp_path
):
    module = importlib.import_module("projectdavid_platform.runtime_reconcile")
    package = code_root / "packages/platform"
    compose = (package / "projectdavid_platform/docker-compose.yml").read_text()
    current = (package / "projectdavid_platform/docker/nginx/nginx.conf").read_text()
    earlier = sorted((package / "tests/fixtures").glob("nginx-shipped-*.conf"))
    assert len(earlier) == 2
    for number, shipped_once in enumerate(earlier):
        runtime = tmp_path / str(number)
        (runtime / "docker/nginx").mkdir(parents=True)
        (runtime / "docker/nginx/nginx.conf").write_bytes(shipped_once.read_bytes())
        (runtime / "docker-compose.yml").write_text(compose)
        overlay = runtime / ".projectdavid-reconciled.yml"
        module.reconcile_compose(
            packaged_compose=compose,
            local_compose=runtime / "docker-compose.yml",
            overlay_path=overlay,
            packaged_nginx=current,
        )
        mount = yaml.safe_load(overlay.read_text())["services"]["nginx"]["volumes"]
        source, target, _ = mount[0].split(":")
        assert len(mount) == 1 and target == "/etc/nginx/nginx.conf"
        assert (runtime / source).read_text().endswith(current)


@pytest.mark.invariant("INV-ARC-18")
@pytest.mark.parametrize(
    "named, called",
    [
        ("assistants_client.AssistantsClient", "/v1/assistants/asst_1"),
        ("tools.ToolsClient", "/v1/tools/tool_1"),
        ("computer_client.ComputerClient", "/v1/computer/session"),
    ],
)
def test_the_sdk_asks_again_after_a_refusal_where_it_asks_again_at_all(
    monkeypatch, named, called
):
    module_name, _, client_name = named.partition(".")
    module = importlib.import_module(f"projectdavid.clients.{module_name}")
    answers, waited = [429, 429, 200], []
    monkeypatch.setattr(module.time, "sleep", waited.append)
    client = getattr(module, client_name)(base_url="http://core.test", api_key=ONE)
    client.client = httpx.Client(
        base_url="http://core.test",
        transport=httpx.MockTransport(lambda _: httpx.Response(answers.pop(0), json={})),
    )
    assert client._request_with_retries("GET", called).status_code == 200
    assert waited == [1, 2] and not answers
    answers.extend([429] * 3)
    with pytest.raises((httpx.HTTPStatusError, getattr(module, client_name + "Error"))):
        client._request_with_retries("GET", called)
    assert not answers  # three times in all, and then the program is told
