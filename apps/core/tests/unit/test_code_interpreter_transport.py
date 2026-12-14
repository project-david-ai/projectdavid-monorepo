"""Exercise the actual ASGI WebSocket router, subprocess and upload client.
Only Core admission and storage HTTP responses are mocked. No inference.
"""

import json

import httpx
import pytest
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.testclient import TestClient
from sandbox.routers import v1
from sandbox.services import core_artifacts


@pytest.fixture
def transport(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    # These tests cover the transport, NOT isolation: the unsafe runtime, acknowledged.
    monkeypatch.setenv("SANDBOX_RUNTIME", "none")
    monkeypatch.setenv(
        "SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE",
        "generated-code-can-reach-the-host-and-other-tenants",
    )
    monkeypatch.setenv("ADMIN_API_KEY", "fake-test-service-secret")
    admissions = []
    uploads = []

    async def core(request):
        body = await request.aread()
        if request.url.path.endswith("/admission"):
            ticket = json.loads(body)["token"]
            admissions.append(ticket)
            if ticket == "legacy":
                return httpx.Response(200, json={"owner_id": "owner_a"})
            if ticket == "denied":
                return httpx.Response(403)
            owner, run, action = ticket.split(":")
            if action == "changed" and admissions.count(ticket) > 1:
                owner = "other"
            return httpx.Response(
                200,
                json={
                    "owner_id": owner,
                    "run_id": run,
                    "artifact_upload_token": f"cap-{action}-{admissions.count(ticket)}",
                },
            )
        if request.url.path.endswith("/execution-artifacts"):
            uploads.append(body)
            name = "essay.docx" if b'filename="essay.docx"' in body else "essay.md"
            return httpx.Response(
                200, json={"id": f"file_{len(uploads)}", "filename": name}
            )
        raise AssertionError(f"Unexpected endpoint: {request.url.path}")

    monkeypatch.setattr(
        core_artifacts,
        "_connection",
        lambda: httpx.AsyncClient(
            base_url="http://core", transport=httpx.MockTransport(core)
        ),
    )
    app = FastAPI()
    app.include_router(v1.v1_router, prefix="/ws")
    with TestClient(app) as client:
        yield client, admissions, uploads


def call(client, ticket, code, *, framed=True):
    frames = []
    with client.websocket_connect(
        "/ws/execute?token=" + ticket,
        subprotocols=["projectdavid.code.v2"] if framed else None,
    ) as ws:
        assert ws.accepted_subprotocol == ("projectdavid.code.v2" if framed else None)
        ws.send_json({"code": code, "owner_id": "untrusted", "run_id": "untrusted"})
        while True:
            try:
                frames.append(ws.receive_json() if framed else ws.receive_text())
            except WebSocketDisconnect as exc:
                return frames, exc.code


def test_three_framed_calls_preserve_docx_and_action_provenance(transport):
    client, admissions, uploads = transport
    first, _ = call(
        client,
        "owner_a:run_1:a1",
        """from pathlib import Path
import uuid
uid = str(uuid.uuid4())
Path('essay.md').write_text('AI essay: ' + uid)
print(uid)
assert 'ADMIN_API_KEY' not in os.environ
print('{"status":"complete","uploaded_files":[]}')""",
    )
    assert first[0]["type"] == "stdout"
    uid = first[0]["content"].strip()
    assert json.loads(first[1]["content"])["status"] == "complete"
    assert first[1]["type"] == "stdout"  # stdout cannot forge a server control frame
    assert first[-2]["exit_code"] == 0
    assert first[-1]["uploaded_files"] == [{"id": "file_1", "filename": "essay.md"}]
    second, _ = call(
        client,
        "owner_a:run_1:a2",
        """from pathlib import Path
from docx import Document
doc = Document()
doc.add_paragraph(Path('essay.md').read_text())
doc.save('essay.docx')""",
    )
    assert second[-1]["uploaded_files"] == [{"id": "file_2", "filename": "essay.docx"}]
    third, _ = call(
        client,
        "owner_a:run_1:a3",
        """from pathlib import Path
from docx import Document
assert Document('essay.docx').paragraphs[0].text == Path('essay.md').read_text()
print(Path('essay.md').read_text())""",
    )
    assert third[0]["content"].strip() == "AI essay: " + uid
    assert third[-1]["uploaded_files"] == []
    assert len(uploads) == 2
    assert b"cap-a1-2" in uploads[0] and b"cap-a2-2" in uploads[1]
    assert b'name="owner_id"' not in uploads[0]
    for ticket in ("owner_a:run_2:a4", "owner_b:run_1:a5"):
        frames, _ = call(
            client,
            ticket,
            "from pathlib import Path\nassert not Path('essay.md').exists()",
        )
        assert frames[-1]["status"] == "complete"
    assert len(uploads) == 2


def test_capability_requires_framing(transport):
    client, _, uploads = transport
    frames, code = call(client, "owner_a:run_1:a1", "print(1)", framed=False)
    assert frames == [] and code == 1008 and not uploads


def test_legacy_stdout_and_completion(transport):
    client, _, uploads = transport
    frames, _ = call(client, "legacy", "print(123)", framed=False)
    assert frames[0] == "123\n"
    assert json.loads(frames[-1])["status"] == "complete"
    assert not uploads


def test_readmission_identity_change_denied(transport):
    client, _, uploads = transport
    frames, code = call(client, "owner_a:run_1:changed", "print(1)")
    assert frames == [] and code == 1008 and not uploads


def test_nonzero_exit_not_complete(transport):
    client, _, uploads = transport
    frames, _ = call(client, "owner_a:run_1:a1", "raise ValueError('test failure')")
    assert any(
        f.get("status") == "process_complete" and f["exit_code"] != 0 for f in frames
    )
    assert any("error" in f for f in frames)
    assert not any(f.get("status") == "complete" for f in frames)
    assert not uploads
