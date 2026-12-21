"""The owner's network credentials client over scripted routes (spec 016 task T047)."""

import json

import httpx
import pytest

from projectdavid import Entity
from projectdavid.clients.network_credentials_client import NetworkCredentialsClient

SECRET = "tok-4242424242"
HOST = "registry.owner-example.net"
SHOWN = {
    "host": HOST,
    "kind": "bearer",
    "created_at": "2026-12-20T10:00:00Z",
    "updated_at": "2026-12-20T10:00:00Z",
}
PATH = f"/v1/coding/network-credentials/{HOST}"


def _client(handler):
    client = NetworkCredentialsClient(
        base_url="https://project-david.test", api_key="pd-key"
    )
    client.client.close()
    client.client = httpx.Client(
        base_url=client.base_url,
        headers={"X-API-Key": client.api_key},
        transport=httpx.MockTransport(handler),
    )
    return client


def _never(request):  # pragma: no cover - nothing is sent
    raise AssertionError("sent")


def test_the_entity_offers_the_client():
    entity = Entity(base_url="https://project-david.test", api_key="pd-key")
    assert isinstance(entity.network_credentials, NetworkCredentialsClient)
    assert entity.network_credentials is entity.network_credentials


def test_a_credential_is_stored_read_listed_and_deleted_with_the_owners_key():
    seen = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        seen.append(
            (request.method, request.url.path, body, request.headers["X-API-Key"])
        )
        if request.method == "PUT":
            return httpx.Response(201, json=SHOWN)
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.url.path.endswith("network-credentials"):
            return httpx.Response(200, json=[SHOWN])
        return httpx.Response(200, json=SHOWN)

    with _client(handler) as client:
        assert client.put_credential(HOST, kind="bearer", value=SECRET) == SHOWN
        assert client.retrieve_credential(HOST) == SHOWN
        assert client.list_credentials() == [SHOWN]
        assert client.delete_credential(HOST) is True
    assert [(method, path, body) for method, path, body, _ in seen] == [
        ("PUT", PATH, {"kind": "bearer", "value": SECRET}),
        ("GET", PATH, None),
        ("GET", "/v1/coding/network-credentials", None),
        ("DELETE", PATH, None),
    ]
    assert {key for *_, key in seen} == {"pd-key"}


@pytest.mark.parametrize(
    "arguments, sent",
    [
        ({"kind": "bearer"}, {"kind": "bearer", "value": SECRET}),
        (
            {"kind": "basic", "username": "ci"},
            {"kind": "basic", "username": "ci", "value": SECRET},
        ),
        (
            {"kind": "header", "header": "X-Token"},
            {"kind": "header", "header": "X-Token", "value": SECRET},
        ),
    ],
)
def test_each_kind_sends_only_the_fields_it_has(arguments, sent):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=SHOWN)

    with _client(handler) as client:
        client.put_credential(HOST, value=SECRET, **arguments)
    assert bodies == [sent]


def test_a_host_is_one_segment_of_the_path_whatever_it_holds():
    paths = []

    def handler(request):
        paths.append(request.url.raw_path)
        return httpx.Response(204)

    with _client(handler) as client:
        client.delete_credential("a/b?c#d..")
    assert paths == [b"/v1/coding/network-credentials/a%2Fb%3Fc%23d.."]


def test_no_credential_reads_as_none_and_deletes_as_false():
    missing = httpx.Response(404, json={"detail": "Network credential not found"})

    with _client(lambda request: missing) as client:
        assert client.retrieve_credential(HOST) is None
        assert client.delete_credential(HOST) is False


def test_other_refusals_raise_without_the_secret():
    answers = iter(
        [
            httpx.Response(404, json={"detail": "Not Found"}),
            httpx.Response(404, json={"detail": "Not Found"}),
            httpx.Response(
                403, json={"detail": "Network credentials are not enabled."}
            ),
            httpx.Response(409, json={"detail": "The credential limit is reached."}),
            httpx.Response(422, json={"detail": "The credential's host is not valid."}),
        ]
    )

    with _client(lambda request: next(answers)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            client.retrieve_credential(HOST)
        with pytest.raises(httpx.HTTPStatusError):
            client.delete_credential(HOST)
        for host in (HOST, "other.owner-example.net", "bad..host"):
            with pytest.raises(httpx.HTTPStatusError) as refused:
                client.put_credential(host, kind="bearer", value=SECRET)
            assert SECRET not in str(refused.value)


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.put_credential("", kind="bearer", value=SECRET),
        lambda c: c.put_credential(None, kind="bearer", value=SECRET),
        lambda c: c.put_credential(HOST, kind="token", value=SECRET),
        lambda c: c.put_credential(HOST, kind="", value=SECRET),
        lambda c: c.put_credential(HOST, kind="bearer", value=""),
        lambda c: c.put_credential(HOST, kind="bearer", value=None),
        lambda c: c.put_credential(HOST, kind="bearer", value=42),
        lambda c: c.retrieve_credential(""),
        lambda c: c.retrieve_credential(None),
        lambda c: c.delete_credential(""),
        lambda c: c.delete_credential(None),
    ],
)
def test_what_is_not_a_host_a_kind_or_a_secret_is_refused_before_any_request(call):
    with _client(_never) as client:
        with pytest.raises(ValueError):
            call(client)


def test_a_refusal_before_the_request_does_not_repeat_the_secret():
    with _client(_never) as client:
        with pytest.raises(ValueError) as refused:
            client.put_credential(HOST, kind=SECRET, value=SECRET)
    assert SECRET not in str(refused.value)
