"""A signed link to a file, the client's side (Core's spec 008 FR-021)."""

import httpx
import pytest

from projectdavid.clients.files_client import FileClient


def _client(handler):
    client = FileClient(base_url="https://project-david.test", api_key="pd-key")
    client.client.close()
    client.client = httpx.Client(
        base_url=client.base_url,
        headers={"X-API-Key": client.api_key},
        transport=httpx.MockTransport(handler),
    )
    return client


@pytest.mark.parametrize("asked,sent", [(True, "true"), (False, "false"), (None, None)])
def test_the_link_asks_to_save_only_where_the_caller_says_so(asked, sent):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"signed_url": "https://files.test/x"})

    link = _client(handler).get_signed_url("file_1", as_attachment=asked)

    assert link == "https://files.test/x"
    (request,) = seen
    assert request.url.path == "/v1/files/file_1/signed-url"
    assert request.url.params.get("as_attachment") == sent
