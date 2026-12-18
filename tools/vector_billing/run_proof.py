"""Run Step 36D.3b from the repository root with python -B tools/vector_billing/run_proof.py.

No external DB URL, existing container, volume or application network is used.
--sqlite-smoke is a local diagnostic only and cannot certify MySQL behaviour.
"""

import argparse
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORE = ROOT / "apps/core"
ORM = ROOT / "packages/orm/src"
TEST = "pd_raw_publication_proof.py"
PYTEST = ["-B", "-m", "pytest", "-p", "no:cacheprovider", "-vs", "--tb=short"]
DOCKER = ["docker", "--context", "desktop-linux"]
ENV = {
    "DATABASE_URL": "mysql+pymysql://unused@127.0.0.1:1/unused",
    "SPECIAL_DB_URL": "",
    "REDIS_URL": "redis://127.0.0.1:1/0",
    "VECTOR_INVENTORY_SHADOW": "0",
    "PYTHONUTF8": "1",
}


def docker_output(*args, env=None):
    return subprocess.check_output([*DOCKER, *args], text=True, env=env).strip()


def image(ref, prefix):
    result = docker_output("image", "inspect", "--format", "{{.Id}}", ref)
    if not result.startswith("sha256:" + prefix):
        raise RuntimeError(f"Unexpected image for {ref}")
    return result


def run_mysql():
    core = image("thanosprime/projectdavid-core-api:1.74.4", "e6150fe0ac86")
    mysql = image("64756cc92f70", "64756cc92f70")
    nonce = secrets.token_hex(12)
    hostname = "pd-proof-" + nonce
    name = "pd_proof_" + nonce
    env = dict(
        os.environ,
        MYSQL_PASSWORD=secrets.token_hex(24),
        MYSQL_ROOT_PASSWORD=secrets.token_hex(24),
    )
    server = docker_output(
        "run",
        "--detach",
        "--pull=never",
        "--network=none",
        "--hostname",
        hostname,
        "--tmpfs",
        "/var/lib/mysql",
        "-e",
        "MYSQL_ROOT_PASSWORD",
        "-e",
        "MYSQL_PASSWORD",
        "-e",
        "MYSQL_USER=proof",
        "-e",
        f"MYSQL_DATABASE={name}",
        mysql,
        env=env,
    )
    try:
        mode = docker_output(
            "inspect",
            "--format",
            "{{.HostConfig.NetworkMode}} {{len .HostConfig.PortBindings}}",
            server,
        )
        if mode != "none 0":
            raise RuntimeError("Expected isolated MySQL without published ports")
        for _ in range(90):
            result = subprocess.run(
                [
                    *DOCKER,
                    "exec",
                    server,
                    "mysqladmin",
                    "ping",
                    "--protocol=tcp",
                    "--host=127.0.0.1",
                    "--connect-timeout=1",
                    "--silent",
                ],
                capture_output=True,
            )
            if result.returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Disposable MySQL did not start")
        config = dict(
            ENV,
            PD_PROOF_HOST=hostname,
            PD_PROOF_DB=name,
            PYTHONPATH="/proof/core:/proof/orm",
            PD_PROOF_MODE="mysql",
        )
        args = [
            *DOCKER,
            "run",
            "--rm",
            "--pull=never",
            "--network",
            f"container:{server}",
            "--entrypoint",
            "python",
            "--workdir",
            "/proof/core",
            "-e",
            "MYSQL_PASSWORD",
        ]
        for source, target in ((CORE, "core"), (ORM, "orm"), (HERE, "tests")):
            args.extend(
                [
                    "--mount",
                    f"type=bind,source={source},target=/proof/{target},readonly",
                ]
            )
        for key, value in config.items():
            args.extend(["-e", f"{key}={value}"])
        return subprocess.run(
            [*args, core, *PYTEST, f"/proof/tests/{TEST}"], env=env
        ).returncode
    finally:
        subprocess.run([*DOCKER, "rm", "--force", "--volumes", server], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite-smoke", action="store_true")
    args = parser.parse_args()
    if args.sqlite_smoke:
        print(
            "SQLite diagnostic only. No MySQL locking, clock or schema certification.",
            flush=True,
        )
        paths = [
            CORE,
            ORM,
            ROOT / "packages/common/src",
            ROOT / "packages/services/src",
        ]
        env = {
            **os.environ,
            **ENV,
            "PD_PROOF_MODE": "sqlite",
            "PYTHONPATH": os.pathsep.join(map(str, paths)),
        }
        return subprocess.run(
            [sys.executable, *PYTEST, str(HERE / TEST)], cwd=CORE, env=env
        ).returncode
    try:
        return run_mysql()
    except (subprocess.CalledProcessError, OSError, RuntimeError) as exc:
        print(f"MySQL proof unavailable: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
