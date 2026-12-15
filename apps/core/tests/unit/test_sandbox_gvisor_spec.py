"""The gVisor runtime's pure builders: the OCI spec, the runsc command line,
the guest environment and the skeleton root. Nothing here starts runsc.

The spec is the isolation contract, so these tests state it as properties:
what the guest may see, what it may write, what it cannot become.
"""

import json
import os
import sys
from pathlib import Path

import pytest
from sandbox.services.isolation.base import LaunchRequest
from sandbox.services.isolation.gvisor import (
    FORBIDDEN_RO_ROOTS,
    SELFTEST_SCRIPT,
    Bind,
    GVisorRuntime,
    GVisorSettings,
    build_oci_spec,
    create_rootfs,
    ensure_rootfs,
    guest_environment,
    gvisor_settings_from_env,
    host_environment,
    interpreter_roots,
    prepare_state_dir,
    read_only_binds,
    rootfs_fingerprint,
    runsc_command,
    usr_links,
    validate_ro_path,
)
from sandbox.services.isolation.policy import (
    HARDENED_LIMITS,
    IsolationConfigError,
    IsolationUnavailable,
    ResourceLimits,
    address_space_bytes,
)

ENV = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
BINDS = [Bind("/usr", "dir"), Bind("/etc/fonts", "dir")]


def spec(limits=HARDENED_LIMITS, env=None, binds=BINDS, **extra):
    return build_oci_spec(
        rootfs="/state/rootfs/abc",
        workspace="/srv/tenant/execution-1",
        script_name="tmp1.py",
        python="/usr/local/bin/python3",
        guest_env=guest_environment(env or ENV),
        limits=limits,
        binds=binds,
        **extra,
    )


# ───────────────────────────── the isolation contract ─────────────────────────────


def test_root_is_read_only_and_the_guest_cannot_gain_privileges():
    built = spec()
    assert built["root"]["readonly"] is True
    process = built["process"]
    assert process["noNewPrivileges"] is True
    assert process["user"] == {"uid": 0, "gid": 0}
    assert all(caps == [] for caps in process["capabilities"].values())
    assert set(process["capabilities"]) == {
        "bounding",
        "effective",
        "inheritable",
        "permitted",
        "ambient",
    }


def test_the_guest_gets_a_new_network_namespace_and_nothing_else_shared():
    kinds = {item["type"] for item in spec()["linux"]["namespaces"]}
    assert kinds == {"pid", "ipc", "uts", "mount", "network"}


def test_only_the_workspace_is_writable_from_the_host():
    built = spec()
    writable = [
        mount
        for mount in built["mounts"]
        if mount["type"] == "bind" and "ro" not in mount["options"]
    ]
    assert [(m["destination"], m["source"]) for m in writable] == [
        ("/workspace", "/srv/tenant/execution-1")
    ]
    for mount in built["mounts"]:
        if mount["type"] == "bind":
            assert "nosuid" in mount["options"] and "nodev" in mount["options"]


def test_no_host_path_outside_the_allowlist_is_mounted():
    sources = {m["source"] for m in spec()["mounts"] if m["type"] == "bind"}
    assert sources == {"/usr", "/etc/fonts", "/srv/tenant/execution-1"}
    for source in sources - {"/srv/tenant/execution-1", "/etc/fonts"}:
        assert source == "/usr"
    for forbidden in ("/app", "/root", "/home", "/var", "/proc", "/sys", "/run"):
        assert not any(s == forbidden or s.startswith(forbidden + "/") for s in sources)


def test_scratch_space_is_private_and_size_limited():
    mounts = {m["destination"]: m for m in spec()["mounts"]}
    assert mounts["/tmp"]["type"] == "tmpfs"
    assert f"size={HARDENED_LIMITS.tmp_bytes}" in mounts["/tmp"]["options"]
    assert mounts["/dev/shm"]["type"] == "tmpfs"
    assert "noexec" in mounts["/dev/shm"]["options"]
    assert mounts["/proc"]["type"] == "proc"


def test_the_guest_runs_only_its_script_and_merges_stderr():
    args = spec()["process"]["args"]
    assert args[-3:] == ["/usr/local/bin/python3", "-u", "/workspace/tmp1.py"]
    assert args[:3] == ["/bin/sh", "-c", 'exec "$@" 2>&1']
    assert spec()["process"]["cwd"] == "/workspace"


def test_limits_become_rlimits_and_unset_limits_are_absent():
    rlimits = {r["type"]: r["hard"] for r in spec()["process"]["rlimits"]}
    assert rlimits["RLIMIT_CORE"] == 0
    assert rlimits["RLIMIT_NPROC"] == HARDENED_LIMITS.processes
    assert rlimits["RLIMIT_FSIZE"] == HARDENED_LIMITS.file_size_bytes
    assert rlimits["RLIMIT_NOFILE"] == HARDENED_LIMITS.open_files
    assert rlimits["RLIMIT_CPU"] == HARDENED_LIMITS.cpu_seconds
    assert rlimits["RLIMIT_AS"] == address_space_bytes(HARDENED_LIMITS)
    assert rlimits["RLIMIT_AS"] >= HARDENED_LIMITS.memory_bytes * 4
    bare = {r["type"] for r in spec(ResourceLimits())["process"]["rlimits"]}
    assert bare == {"RLIMIT_CORE"}


def test_cgroup_memory_is_only_requested_when_the_host_delegates_one():
    assert "resources" not in spec()["linux"]
    with_cgroup = spec(use_cgroups=True)["linux"]["resources"]["memory"]
    assert with_cgroup["limit"] == HARDENED_LIMITS.memory_bytes * 5 // 4
    assert with_cgroup["swap"] == with_cgroup["limit"]


def test_the_spec_is_json_serialisable_and_has_no_service_secret():
    text = json.dumps(spec(env={**ENV, "ADMIN_API_KEY": "leak", "HOME": "/root"}))
    assert "leak" not in text and "HOME=/root" not in text
    assert "HOME=/workspace" in text


# ───────────────────────────── environment ─────────────────────────────


def test_guest_environment_is_an_allowlist_with_private_paths():
    env = guest_environment(
        {
            "PATH": "/opt/py/bin:/usr/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C",
            "PYTHONPATH": "/app/src",
            "HOME": "/root",
            "ADMIN_API_KEY": "secret",
            "MPLCONFIGDIR": "/app/mpl_cache",
            "TMPDIR": "/var/tmp",
        }
    )
    assert env["HOME"] == "/workspace" and env["TMPDIR"] == "/tmp"
    assert env["MPLCONFIGDIR"] == "/tmp/matplotlib"
    assert env["PATH"] == "/opt/py/bin:/usr/bin"
    assert "PYTHONPATH" not in env and "ADMIN_API_KEY" not in env
    assert guest_environment({}, pythonpath="/opt/libs")["PYTHONPATH"] == "/opt/libs"
    assert "PATH" in guest_environment({})


# ───────────────────────────── runsc command line ─────────────────────────────


def command(**overrides):
    settings = GVisorSettings(state_dir="/state", **overrides)
    return runsc_command(
        settings, bundle="/state/bundles/x", container_id="x", rootless=True
    )


def test_runsc_runs_without_network_and_with_a_read_only_root():
    argv = command()
    assert "--network=none" in argv
    assert "--overlay2=none" in argv
    assert "--platform=systrap" in argv
    assert "--rootless" in argv and "--ignore-cgroups" in argv
    assert argv[-4:] == ["run", "--bundle", "/state/bundles/x", "x"]
    assert argv[argv.index("--root") + 1] == "/state/runsc"


def test_runsc_flags_follow_the_settings():
    assert "--platform=kvm" in command(platform="kvm")
    assert "--ignore-cgroups" not in command(use_cgroups=True)
    root = runsc_command(
        GVisorSettings(state_dir="/state"),
        bundle="/b",
        container_id="x",
        rootless=False,
    )
    assert "--rootless" not in root
    deletion = runsc_command(
        GVisorSettings(state_dir="/state"),
        bundle="",
        container_id="x",
        rootless=True,
        action="delete",
    )
    assert deletion[-3:] == ["delete", "--force", "x"]


def test_runsc_writes_debug_logs_only_when_a_diagnosis_asks_for_them():
    assert not any(arg.startswith("--debug") for arg in command())
    argv = command(debug_log="/var/tmp/runsc-debug")
    assert "--debug" in argv and "--debug-log=/var/tmp/runsc-debug/" in argv
    assert "--debug-log=/var/tmp/runsc-debug/" in command(
        debug_log="/var/tmp/runsc-debug/"
    )
    # runsc's own flags come before the subcommand, where it reads them.
    assert argv.index("--debug") < argv.index("run")


def test_the_debug_log_setting_is_an_absolute_directory():
    assert gvisor_settings_from_env({}).debug_log == ""
    settings = gvisor_settings_from_env({"SANDBOX_GVISOR_DEBUG_LOG": " /var/tmp/d "})
    assert settings.debug_log == "/var/tmp/d"
    with pytest.raises(IsolationConfigError, match="absolute"):
        gvisor_settings_from_env({"SANDBOX_GVISOR_DEBUG_LOG": "relative/dir"})


@pytest.mark.parametrize("value", ["kata", "ptrace; rm", "", "KVM2"])
def test_an_unknown_platform_is_rejected(value):
    env = {"SANDBOX_GVISOR_PLATFORM": value} if value else {}
    if value in ("",):
        assert gvisor_settings_from_env(env).platform == "systrap"
        return
    with pytest.raises(IsolationConfigError):
        gvisor_settings_from_env(env)


# ─────────────────────────── read-only paths and mounts ───────────────────────────


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/app",
        "/app/account_executions",
        "/etc",
        "/proc",
        "/var/run",
        "/home/x",
        "/root",
        "/tmp/x",
        "relative/path",
    ],
)
def test_dangerous_or_relative_read_only_paths_are_refused(path):
    with pytest.raises(IsolationConfigError):
        validate_ro_path(path)


def test_a_symlink_into_a_forbidden_root_is_refused(tmp_path):
    link = tmp_path / "innocent"
    link.symlink_to("/proc")
    with pytest.raises(IsolationConfigError):
        validate_ro_path(str(link), strict=False)


def test_an_allowed_path_must_exist(tmp_path):
    assert validate_ro_path("/usr") == "/usr"
    with pytest.raises(IsolationConfigError):
        validate_ro_path(str(tmp_path / "missing"))
    assert not {"/app", "/etc", "/proc"} - set(FORBIDDEN_RO_ROOTS)


def test_extra_paths_from_the_environment_are_validated():
    with pytest.raises(IsolationConfigError):
        gvisor_settings_from_env({"SANDBOX_GVISOR_RO_PATHS": "/usr:/app"})


def test_a_virtualenv_is_mounted_with_the_base_it_links_to(tmp_path):
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    python = venv / "bin" / "python3"
    python.symlink_to(sys.executable)
    roots = interpreter_roots(str(python), {})
    assert str(venv) in roots
    base = os.path.dirname(os.path.dirname(os.path.realpath(sys.executable)))
    assert (base in roots) or base.startswith("/usr")


def test_a_system_interpreter_needs_no_extra_mount():
    assert interpreter_roots("/usr/bin/python3", {}) == []


def test_read_only_binds_start_from_usr_and_skip_missing_files(tmp_path):
    binds = read_only_binds(GVisorSettings(state_dir="/s"), "/usr/bin/python3", ENV)
    assert binds[0] == Bind("/usr", "dir")
    assert len({b.path for b in binds}) == len(binds)
    extra = tmp_path / "libs"
    extra.mkdir()
    with_extra = read_only_binds(
        GVisorSettings(state_dir="/s", extra_ro_paths=(str(extra),)),
        "/usr/bin/python3",
        ENV,
    )
    assert Bind(str(extra), "dir") in with_extra


# ───────────────────────────── the skeleton root ─────────────────────────────


def test_skeleton_holds_mount_points_and_four_tiny_files_and_no_host_data(tmp_path):
    root = tmp_path / "rootfs"
    root.mkdir()
    links = {"bin": "usr/bin", "lib": "usr/lib"}
    create_rootfs(str(root), BINDS + [Bind("/etc/ld.so.cache", "file")], links)
    files = sorted(
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file() or p.is_symlink()
    )
    assert files == [
        "bin",
        "etc/group",
        "etc/hosts",
        "etc/ld.so.cache",
        "etc/nsswitch.conf",
        "etc/passwd",
        "lib",
    ]
    assert os.readlink(root / "bin") == "usr/bin"
    assert (root / "usr").is_dir() and (root / "etc" / "fonts").is_dir()
    assert (root / "etc" / "ld.so.cache").stat().st_size == 0
    passwd = (root / "etc" / "passwd").read_text()
    assert passwd.startswith("root:x:0:0:") and "sandbox" not in passwd
    assert [line.split(":")[0] for line in passwd.splitlines()] == ["root", "nobody"]


def test_skeleton_is_built_once_per_mount_set(tmp_path):
    first = ensure_rootfs(str(tmp_path), BINDS)
    again = ensure_rootfs(str(tmp_path), BINDS)
    other = ensure_rootfs(str(tmp_path), BINDS + [Bind("/etc/fonts/x", "dir")])
    assert first == again and first != other
    assert Path(first + ".complete").is_file()
    assert rootfs_fingerprint(BINDS, usr_links()) != rootfs_fingerprint(
        BINDS[:1], usr_links()
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root owns everything")
def test_state_directory_must_be_private_and_ours(tmp_path):
    state = tmp_path / "state"
    prepare_state_dir(str(state))
    assert oct(state.stat().st_mode & 0o777) == "0o700"
    assert {p.name for p in state.iterdir()} == {"runsc", "bundles", "tmp", "rootfs"}
    state.chmod(0o755)
    with pytest.raises(IsolationUnavailable):
        prepare_state_dir(str(state))


# ─────────────────────── preparing a launch writes a private bundle ───────────────────────


def test_prepare_writes_a_private_bundle_and_never_the_service_environment(tmp_path):
    runtime = GVisorRuntime(
        HARDENED_LIMITS, GVisorSettings(state_dir=str(tmp_path / "state"))
    )
    workspace = tmp_path / "ws"
    workspace.mkdir()
    script = workspace / "tmp1.py"
    script.write_text("print(1)")
    request = LaunchRequest(
        workspace=str(workspace),
        script=str(script),
        env={"PATH": os.environ["PATH"], "ADMIN_API_KEY": "leak"},
        limits=HARDENED_LIMITS,
    )
    container_id, bundle, argv = runtime._prepare(request)
    config = Path(bundle) / "config.json"
    assert oct(config.stat().st_mode & 0o777) == "0o600"
    assert oct(Path(bundle).stat().st_mode & 0o777) == "0o700"
    text = config.read_text()
    assert "leak" not in text and "ADMIN_API_KEY" not in text
    built = json.loads(text)
    assert built["process"]["args"][-1] == "/workspace/tmp1.py"
    assert argv[-1] == container_id and container_id.startswith("sbx-")


def test_a_preparation_that_fails_leaves_no_bundle_behind(tmp_path, monkeypatch):
    from sandbox.services.isolation import gvisor

    def broken(**_kwargs):
        raise RuntimeError("the specification could not be built")

    monkeypatch.setattr(gvisor, "build_oci_spec", broken)
    runtime = GVisorRuntime(
        HARDENED_LIMITS, GVisorSettings(state_dir=str(tmp_path / "state"))
    )
    workspace = tmp_path / "ws"
    workspace.mkdir()
    script = workspace / "tmp1.py"
    script.write_text("print(1)")
    request = LaunchRequest(
        workspace=str(workspace),
        script=str(script),
        env={"PATH": os.environ["PATH"]},
        limits=HARDENED_LIMITS,
    )
    with pytest.raises(RuntimeError):
        runtime._prepare(request)
    assert os.listdir(tmp_path / "state" / "bundles") == []


def test_a_script_outside_the_workspace_is_refused(tmp_path):
    runtime = GVisorRuntime(
        HARDENED_LIMITS, GVisorSettings(state_dir=str(tmp_path / "state"))
    )
    workspace = tmp_path / "ws"
    workspace.mkdir()
    outside = tmp_path / "other.py"
    outside.write_text("print(1)")
    with pytest.raises(IsolationUnavailable):
        runtime._prepare(
            LaunchRequest(
                workspace=str(workspace),
                script=str(outside),
                env={"PATH": os.environ["PATH"]},
                limits=HARDENED_LIMITS,
            )
        )


def test_preflight_reports_a_missing_runsc_as_unavailable(tmp_path):
    runtime = GVisorRuntime(
        HARDENED_LIMITS,
        GVisorSettings(state_dir=str(tmp_path), runsc="runsc-does-not-exist"),
    )
    with pytest.raises(IsolationUnavailable, match="not found"):
        runtime.preflight()


def test_runsc_is_started_by_the_path_that_the_start_up_check_found(
    tmp_path, monkeypatch
):
    # runsc gets a small environment of its own with a fixed PATH, so a binary that the
    # service finds elsewhere (a CI runner, a different image) must be started by its path.
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    binary = folder / "fake-runsc"
    binary.write_text("#!/bin/sh\nexit 0\n")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    runtime = GVisorRuntime(
        HARDENED_LIMITS,
        GVisorSettings(state_dir=str(tmp_path / "state"), runsc="fake-runsc"),
    )
    assert str(folder) not in host_environment(runtime.settings)["PATH"]
    run = runtime._command(bundle="/b", container_id="x")
    delete = runtime._command(bundle="", container_id="x", action="delete")
    assert run[0] == delete[0] == str(binary)
    assert run[-4:] == ["run", "--bundle", "/b", "x"]
    assert delete[-3:] == ["delete", "--force", "x"]


def test_a_runsc_that_is_not_on_the_path_keeps_its_configured_name(tmp_path):
    runtime = GVisorRuntime(
        HARDENED_LIMITS,
        GVisorSettings(state_dir=str(tmp_path), runsc="runsc-does-not-exist"),
    )
    assert runtime._command(bundle="/b", container_id="x")[0] == "runsc-does-not-exist"


def test_a_runsc_that_cannot_be_started_makes_the_self_test_unavailable(tmp_path):
    runtime = GVisorRuntime(
        HARDENED_LIMITS,
        GVisorSettings(state_dir=str(tmp_path / "state"), runsc="runsc-does-not-exist"),
    )
    with pytest.raises(IsolationUnavailable, match="could not be started"):
        runtime._selftest()
    assert os.listdir(tmp_path / "state" / "bundles") == []


def test_the_self_test_script_is_valid_python():
    compile(SELFTEST_SCRIPT.format(canary="/tmp/x", port=1234), "selftest", "exec")
