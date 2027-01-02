"""How many requests the shipped proxy lets a caller make, asked of a real nginx.

The image is the one that the stack runs, its configuration the one that the package ships, and a
second nginx stands in for Core. Docker gives the proxy two networks: callers on the one come from
a private address, as a proxy of the operator's own does, and callers on the other from an address
of the range that is set aside for documentation, as a visitor from outside.
"""

from __future__ import annotations

import http.client
import json
import random
import secrets
import shutil
import subprocess
import time
from importlib import resources
from types import SimpleNamespace

import pytest
import yaml

PACKAGE = resources.files("projectdavid_platform")
NGINX = (PACKAGE / "docker" / "nginx" / "nginx.conf").read_text(encoding="utf-8")
IMAGE = yaml.safe_load((PACKAGE / "docker-compose.yml").read_text(encoding="utf-8"))[
    "services"
]["nginx"]["image"]
CORE = """
events {}
http {
    server {
        listen 9000;
        location = /v1/own { return 429 "Core refuses this itself"; }
        location / { return 200 "$http_x_forwarded_for"; }
    }
}
"""
ONE = {"X-API-Key": "ea_" + "a" * 22}
OTHER = {"X-API-Key": "ea_" + "b" * 22}

pytestmark = pytest.mark.skipif(
    shutil.which("docker") is None, reason="docker is not installed"
)


def docker(*arguments, check=True):
    done = subprocess.run(["docker", *arguments], capture_output=True, text=True)
    assert not check or done.returncode == 0, done.stderr
    return done.stdout.strip()


def behind(*addresses):
    return {"X-Forwarded-For": ", ".join(addresses)}


@pytest.fixture
def proxy(tmp_path):
    name = "pd-allowance-" + secrets.token_hex(4)
    (tmp_path / "core.conf").write_text(CORE, encoding="utf-8")
    (tmp_path / "nginx.conf").write_text(NGINX, encoding="utf-8")
    outside = f"203.0.113.{16 * random.randrange(16)}/28"
    try:
        docker("network", "create", name)
        docker("network", "create", "--subnet", outside, name + "-out")
        for service, file, alias in (
            ("core", "core.conf", "api"),
            ("proxy", "nginx.conf", "p"),
        ):
            docker(
                *("run", "-d", "--name", f"{name}-{service}"),
                *("--network", name, "--network-alias", alias),
                *("-v", f"{tmp_path / file}:/etc/nginx/nginx.conf:ro", IMAGE),
            )
        docker("network", "connect", name + "-out", name + "-proxy")
        networks = json.loads(
            docker(
                "inspect", "-f", "{{json .NetworkSettings.Networks}}", name + "-proxy"
            )
        )

        def ask(path="/v1/x", headers=None, network=name):
            address = networks[network]["IPAddress"]
            connection = http.client.HTTPConnection(address, 80, timeout=10)
            try:
                connection.request("GET", path, headers=headers or {})
                answer = connection.getresponse()
                return SimpleNamespace(
                    status=answer.status,
                    headers=answer.headers,
                    body=answer.read().decode(),
                )
            finally:
                connection.close()

        for _ in range(100):
            try:
                if ask("/v1/own").status == 429:
                    break
            except OSError:
                pass
            time.sleep(0.1)

        def let_in(headers, network=name):
            """How many requests are answered before one is refused."""
            return next(
                i
                for i in range(1000)
                if ask(headers=headers(i), network=network).status != 200
            )

        yield SimpleNamespace(
            ask=ask,
            outside=name + "-out",
            let_in=let_in,
            logs=lambda: subprocess.run(
                ["docker", "logs", name + "-proxy"], capture_output=True, text=True
            ),
        )
    finally:
        for service in ("core", "proxy"):
            docker("rm", "-f", f"{name}-{service}", check=False)
        for network in (name, name + "-out"):
            docker("network", "rm", network, check=False)


# A caller whose allowance is fresh gets 50 requests through at once, and the one that the time since
# then allows. Who comes as another caller that has just been refused gets through with fewer.
FRESH = 51


def test_each_key_has_an_allowance_of_its_own_wherever_it_comes_from(proxy):
    assert proxy.let_in(lambda i: ONE) >= FRESH
    assert proxy.let_in(lambda i: OTHER) >= FRESH
    bearer = {"Authorization": "Bearer " + ONE["X-API-Key"]}
    for same in (ONE, bearer, {**ONE, **behind("198.51.100.9")}):
        assert proxy.let_in(lambda i: same) < FRESH


def test_who_has_no_key_is_counted_as_the_visitor_that_the_proxy_in_front_names(proxy):
    for visitor in ("198.51.100.1", "198.51.100.2", "2001:db8::1"):
        assert proxy.let_in(lambda i: behind(visitor)) >= FRESH
    for same in (
        # The first address is the visitor's own word.
        behind("198.51.100.77", "198.51.100.1"),
        behind("198.51.100.1:4711"),
        behind("[2001:db8::1]:443"),
    ):
        assert proxy.let_in(lambda i: same) < FRESH
    # From outside nobody is believed: whatever address they name, they are one visitor.
    from_outside = {"network": proxy.outside}
    assert proxy.let_in(lambda i: {}, **from_outside) >= FRESH
    forged = proxy.let_in(lambda i: behind(f"198.51.100.{i % 256}"), **from_outside)
    assert forged < FRESH


def test_made_up_keys_bring_nobody_further_than_the_last_limit(proxy):
    visitor = behind("198.51.100.1")
    made_up = [{**visitor, "X-API-Key": f"ea_{i:022d}"} for i in range(900)]
    begun = time.monotonic()
    let_in = sum(proxy.ask(headers=h).status == 200 for h in made_up)
    assert 501 <= let_in <= 502 + 50 * (time.monotonic() - begun)


def test_a_refusal_says_when_to_ask_again_and_core_keeps_its_own(proxy):
    while (refusal := proxy.ask(headers=ONE)).status == 200:
        pass
    assert refusal.status == 429 and refusal.headers["Retry-After"] == "2"
    assert refusal.headers["Content-Type"] == "application/json"
    said = json.loads(refusal.body)
    assert said["detail"] == said["error"]["message"]
    assert said["code"] == said["error"]["code"] == "rate_limit_exceeded"
    own = proxy.ask("/v1/own", OTHER)
    assert own.status == 429 and own.body == "Core refuses this itself"
    assert own.headers["Retry-After"] is None


def test_a_refused_download_link_is_in_no_log(proxy):
    signature = "5e1f" * 16
    while proxy.ask(f"/v1/files/download?signature={signature}").status == 200:
        pass
    while proxy.ask("/v1/other").status == 200:
        pass
    logs = proxy.logs()
    assert signature not in logs.stdout + logs.stderr
    assert '"GET /v1/other HTTP/1.1" 429 ' in logs.stdout
