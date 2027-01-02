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
from concurrent.futures import ThreadPoolExecutor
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

        def at_once(*headers, path="/v1/x", network=name):
            """The answers to requests of the same moment, one with each of these headers."""
            with ThreadPoolExecutor(len(headers)) as people:
                return list(people.map(lambda h: ask(path, h, network), headers))

        def let_in(*callers, network=name):
            """How many of a hundred requests each of these gets through, all at the same moment."""
            answers = at_once(
                *[c for c in callers for _ in range(100)], network=network
            )
            got = [answer.status == 200 for answer in answers]
            return [sum(got[i : i + 100]) for i in range(0, len(got), 100)]

        yield SimpleNamespace(
            ask=ask,
            outside=name + "-out",
            at_once=at_once,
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


# Of a caller whose allowance is fresh 50 requests get through at once and ten after a wait, and the
# one that the time since then allows. Who comes as another caller that has just been refused gets
# through with fewer.
FRESH = 61


def test_each_key_has_an_allowance_of_its_own_wherever_it_comes_from(proxy):
    assert min(proxy.let_in(ONE, OTHER)) >= FRESH
    bearer = {"Authorization": "Bearer " + ONE["X-API-Key"]}
    same = (ONE, bearer, {**ONE, **behind("198.51.100.9")})
    assert max(proxy.let_in(*same)) < FRESH


def test_who_has_no_key_is_counted_as_the_visitor_that_the_proxy_in_front_names(proxy):
    visitors = ("198.51.100.1", "198.51.100.2", "2001:db8::1")
    assert min(proxy.let_in(*map(behind, visitors))) >= FRESH
    same = (
        # The first address is the visitor's own word.
        behind("198.51.100.77", "198.51.100.1"),
        behind("198.51.100.1:4711"),
        behind("[2001:db8::1]:443"),
    )
    assert max(proxy.let_in(*same)) < FRESH
    # From outside nobody is believed: whatever address they name, they are one visitor.
    assert proxy.let_in({}, network=proxy.outside)[0] >= FRESH
    forged = [behind(f"198.51.100.{i}") for i in range(100)]
    answers = proxy.at_once(*forged, network=proxy.outside)
    assert sum(answer.status == 200 for answer in answers) < FRESH


def test_who_asks_for_one_thing_after_the_other_is_slowed_down_and_never_refused(proxy):
    begun = time.monotonic()
    assert {proxy.ask(headers=ONE).status for _ in range(75)} == {200}
    # Five a second, once the first 50 are through.
    assert time.monotonic() - begun >= 4


def test_made_up_keys_bring_nobody_further_than_the_last_limit(proxy):
    visitor = behind("198.51.100.1")
    made_up = [{**visitor, "X-API-Key": f"ea_{i:022d}"} for i in range(900)]
    begun = time.monotonic()
    let_in = sum(proxy.ask(headers=h).status == 200 for h in made_up)
    assert 501 <= let_in <= 502 + 50 * (time.monotonic() - begun)


def test_a_refusal_says_when_to_ask_again_and_core_keeps_its_own(proxy):
    refusal = next(a for a in proxy.at_once(*[ONE] * 100) if a.status != 200)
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
    for path in (f"/v1/files/download?signature={signature}", "/v1/other"):
        answers = proxy.at_once(*[{}] * 100, path=path)
        assert {answer.status for answer in answers} == {200, 429}
    logs = proxy.logs()
    assert signature not in logs.stdout + logs.stderr
    assert '"GET /v1/other HTTP/1.1" 429 ' in logs.stdout
