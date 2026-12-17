"""Exercise the direct-Python handler in the candidate image, without network I/O."""

import asyncio
import os
import secrets
import tempfile
from pathlib import Path
from unittest.mock import patch

from sandbox.services import code_execution_service as service
from sandbox.services.isolation import (
    UNSAFE_ACKNOWLEDGEMENT,
    UNSAFE_ACKNOWLEDGEMENT_VARIABLE,
    startup_check,
)


class Socket:
    def __init__(self):
        self.messages = []

    async def send_json(self, message):
        self.messages.append(message)

    async def close(self):
        pass


async def main():
    os.environ["SANDBOX_RUNTIME"] = "none"
    os.environ[UNSAFE_ACKNOWLEDGEMENT_VARIABLE] = UNSAFE_ACKNOWLEDGEMENT
    assert startup_check()["state"] == "ready"
    uploaded = []
    expected_upload_token = secrets.token_urlsafe(32)

    async def upload(owner, filename, path, *, upload_token):
        assert owner == "build-owner"
        assert upload_token == expected_upload_token
        uploaded.append((filename, Path(path).read_bytes()))
        return {"id": "build-artifact", "filename": filename}

    with tempfile.TemporaryDirectory() as directory:
        previous = os.getcwd()
        os.chdir(directory)
        try:
            with patch.object(service, "upload_artifact", upload):

                async def execute(code):
                    socket = Socket()
                    handler = service.StreamingCodeExecutionHandler(
                        "build-owner",
                        run_id="build-run",
                        framed_stdout=True,
                        artifact_upload_token=expected_upload_token,
                    )
                    assert handler.runtime.name == "none"
                    await handler.execute_code_streaming(socket, code, "build-owner")
                    assert not any(
                        "error" in m for m in socket.messages
                    ), socket.messages
                    assert socket.messages[-1]["status"] == "complete", socket.messages
                    return socket.messages

                first = await execute(
                    "import pandas as pd\n"
                    'pd.DataFrame({"n": range(1,1001), '
                    '"s": [i*i for i in range(1,1001)]})'
                    '.to_csv("numbers.csv", index=False)\n'
                    'print("created")'
                )
                assert first[-1]["uploaded_files"] == [
                    {"id": "build-artifact", "filename": "numbers.csv"}
                ]
                second = await execute(
                    "import pandas as pd\n"
                    'df = pd.read_csv("numbers.csv")\n'
                    "print(int(df.n.sum()), int(df.s.sum()))"
                )
                assert any(
                    m.get("type") == "stdout"
                    and m["content"].strip() == "500500 333833500"
                    for m in second
                ), second
                assert second[-1]["uploaded_files"] == []
                assert len(uploaded) == 1 and uploaded[0][0] == "numbers.csv"
                assert uploaded[0][1].splitlines()[-1] == b"1000,1000000"
        finally:
            os.chdir(previous)
    print(
        "Direct Python / Pandas / persistent workspace / artifact upload contract PASS"
    )


if __name__ == "__main__":
    asyncio.run(main())
