"""Tests for the static packaging assets."""
from __future__ import annotations

import plistlib
import os
import re
import subprocess

from packaging_fixture import BUNDLE_ID, REPO, make_fake_bundle, render_info_plist


PLIST_KEYS = [
    "CFBundleIdentifier", "CFBundleName", "CFBundleExecutable",
    "CFBundleShortVersionString", "CFBundleVersion", "CFBundleIconFile",
    "LSMinimumSystemVersion", "CFBundlePackageType", "NSHighResolutionCapable",
    "NSHumanReadableCopyright",
]


def run(command: list[object]) -> subprocess.CompletedProcess[str]:
    # Test fixtures are always adhoc-signed (no Developer ID available in CI/dev);
    # tell verify-app.sh that is expected so its Gatekeeper check doesn't fail these.
    env = dict(os.environ, LMD_ALLOW_ADHOC="1")
    return subprocess.run([str(value) for value in command], capture_output=True, text=True, env=env)


def test_plist_template_renders_all_keys(tmp_path):
    plist_path = tmp_path / "Info.plist"
    render_info_plist(plist_path, version="9.9.9")
    result = run(["plutil", "-lint", plist_path])
    assert result.returncode == 0, result.stdout + result.stderr
    data = plistlib.loads(plist_path.read_bytes())
    for key in PLIST_KEYS:
        assert key in data and data[key] not in ("", None), f"missing or empty key: {key}"
    assert data["CFBundleShortVersionString"] == "9.9.9"
    assert data["CFBundleVersion"] == "9.9.9"
    assert data["CFBundleIdentifier"] == BUNDLE_ID
    assert data["LSMinimumSystemVersion"] == "15.0"
    assert "@VERSION@" not in plist_path.read_text()


def test_entitlements_is_empty_dict():
    data = plistlib.loads((REPO / "packaging" / "entitlements.plist").read_bytes())
    assert data == {}


LEGACY_PATHS = ("initModels.sh", "run-h3.sh", "run-music3.py", "unload-llm.sh", "media-gui")


def test_no_legacy_scripts_in_repo():
    for relative in LEGACY_PATHS:
        assert not (REPO / relative).exists(), f"遗留原型仍在仓库：{relative}"


def test_icon_source_is_1024_png():
    result = run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", REPO / "packaging" / "icon" / "icon-1024.png"])
    assert result.returncode == 0, result.stderr
    assert "pixelWidth: 1024" in result.stdout
    assert "pixelHeight: 1024" in result.stdout


def test_requirements_locks_are_pinned():
    tops = {
        "desk": "mlx-lm==0.31.3",
        "vision": "mlx-vlm==0.7.12",
        "music": "mlx-minimax-music3==0.0.1a0",
        "h3": "mlx-h3 @ git+https://github.com/appautomaton/mlx-h3.git@adee6a39f8d0dc639e6c5e371fdafb7ef19e4dad",
    }
    for name, top in tops.items():
        lock = REPO / "packaging" / f"requirements-{name}.txt"
        text = lock.read_text()
        lines = [line.strip() for line in text.splitlines()
                 if line.strip() and not line.strip().startswith("#")]
        assert lines, f"{lock} is empty"
        for line in lines:
            assert (re.fullmatch(r"[A-Za-z0-9._\[\],-]+==[A-Za-z0-9.!+-]+", line)
                    or (name == "h3" and line == top)), (
                f"{lock}: unpinned line {line!r}"
            )
        assert top in text, f"{lock} is missing top-level pin {top}"
        for banned in ("file://", "/Users/", "/opt/"):
            assert banned not in text, f"{lock} contains {banned!r}"


def test_image_runtime_explicitly_excludes_unused_opencv():
    exclusions = (REPO / "packaging/excludes-image.txt").read_text()
    packages = [line.strip() for line in exclusions.splitlines()
                if line.strip() and not line.lstrip().startswith("#")]
    assert packages == ["opencv-python"]
    lock = (REPO / "packaging/requirements-image.txt").read_text()
    assert "--excludes packaging/excludes-image.txt" in lock
    assert not re.search(r"^opencv-", lock, re.MULTILINE)
    assert "mlx==0.32.2" in lock
    assert "mflux @ git+https://github.com/mflux-community/mflux.git@bd6c908fea288ea40a4e01db56cc3d923d221613" in lock
    build = (REPO / "scripts/build-app.sh").read_text()
    assert 'if [[ "$name" == image ]]' in build
    assert '--excludes "$REPO/packaging/excludes-image.txt"' in build


def test_build_verify_does_not_write_bytecode_after_signing():
    build = (REPO / "scripts" / "build-app.sh").read_text()
    verifier = (REPO / "scripts" / "verify-app.sh").read_text()
    verify = 'PYTHONDONTWRITEBYTECODE=1 "$REPO/scripts/verify-app.sh"'
    assert verify in build
    assert 'PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$1"' in verifier


def test_build_relocates_and_sanitizes_embedded_cpython_before_signing():
    build = (REPO / "scripts" / "build-app.sh").read_text()
    sign = (REPO / "scripts" / "sign-app.sh").read_text()
    dependencies_at = build.index('echo "==> [4/9] Install dependency libraries"')
    sanitize_at = build.index("sanitize_host_paths")
    sign_at = build.index('echo "==> [8/9] Sign"')

    assert "MEGASTORM_EMBEDDED_PYTHON" in build
    assert "-name '*.pyc' -delete" in build
    assert "-name __pycache__" in build
    assert 'install_name_tool -id "@rpath/libpython3.13.dylib"' in build
    assert '"$SRC_PY" "$REPO" /opt/homebrew' in build
    assert "grep -r -I -l --null -F --" in build
    assert "grep -Z" not in build
    assert dependencies_at < sanitize_at < sign_at
    assert "MEGASTORM_OFFLINE_CODESIGN" in sign
    assert "--timestamp=none" in sign


def test_adhoc_signing_skips_hardened_runtime():
    # Hardened runtime enforces library validation; ad-hoc signatures carry no
    # Team ID, so the embedded python could not dlopen the ad-hoc-signed .so files.
    sign = (REPO / "scripts" / "sign-app.sh").read_text()
    adhoc_line = next(line for line in sign.splitlines() if "-s -)" in line)
    assert "--options runtime" not in adhoc_line


def test_build_sanitizer_uses_single_perl_quote_meta_escapes():
    build = (REPO / "scripts" / "build-app.sh").read_text()
    assert r"perl -pi -e 's/\Q$ENV{FORBIDDEN}\E//g'" in build
    assert r"perl -pi -e 's/\\Q$ENV{FORBIDDEN}\\E//g'" not in build


def test_sign_adhoc_fixture_verifies(tmp_path):
    app = make_fake_bundle(tmp_path)
    result = run(["codesign", "--verify", "--deep", "--strict", app])
    assert result.returncode == 0, result.stderr


def test_sign_no_identity_found_errors(tmp_path):
    app = make_fake_bundle(tmp_path, sign=False)
    stub_bin = tmp_path / "stubbin"
    stub_bin.mkdir()
    security = stub_bin / "security"
    security.write_text('#!/bin/sh\necho "     0 valid identities found"\n')
    security.chmod(0o755)
    env = os.environ.copy()
    env["PATH"] = f"{stub_bin}:{env['PATH']}"
    env.pop("CODESIGN_IDENTITY", None)
    result = subprocess.run([str(REPO / "scripts" / "sign-app.sh"), str(app)],
                            capture_output=True, text=True, env=env)
    assert result.returncode != 0
    assert "找不到 Developer ID Application" in result.stderr
    assert "0 valid identities found" in result.stderr


def verify(app, source_root):
    return run([REPO / "scripts" / "verify-app.sh", app,
                "--source-root", source_root])


def add_image_fixture(resources):
    """Packaging validator fixture only; never image-runtime acceptance evidence."""
    for relative, content in {
        "desk/pi_integration/bundled/lmdesk.ts": "// bundled pi provider fixture\n",
        "desk/pi_integration/models.json": "[]\n",
        "desk/media/image_cli.py": "",
        "desk/media/image_model.py": "",
        "pylibs/image/mlx/core.py": "",
        "pylibs/image/mflux/models/qwen21/variants/txt2img/qwen_image_21.py": "class QwenImage21: pass\n",
    }.items():
        path = resources / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def test_verify_passes_clean_fixture(tmp_path):
    app = make_fake_bundle(tmp_path, sign=False)
    resources = app / "Contents" / "Resources"
    (resources / "AppIcon.icns").write_bytes(b"icns-stub")
    desk_init = resources / "desk" / "__init__.py"
    desk_init.parent.mkdir()
    desk_init.write_text("")
    add_image_fixture(resources)
    fetch_cli = resources / "desk" / "resources" / "fetch_cli.py"
    fetch_cli.parent.mkdir()
    fetch_cli.write_text("")
    for libdir, package in {
        "desk": "mlx_lm",
        "vision": "mlx_vlm",
        "music": "mlx_minimax_music3",
        "h3": "mlx_h3",
    }.items():
        init = resources / "pylibs" / libdir / package / "__init__.py"
        init.parent.mkdir(parents=True)
        init.write_text("")
        if libdir == "vision":
            init.write_text("def load():\n    pass\n")
            (init.parent / "server.py").write_text("")
            crypto = resources / "pylibs/vision/cryptography"
            crypto.mkdir()
            (crypto / "__init__.py").write_text("")
            (crypto / "fernet.py").write_text("class Fernet:\n @staticmethod\n def generate_key(): return b'key'\n def __init__(self, key): pass\n def encrypt(self, value): return value\n def decrypt(self, value): return value\n")
    cli = resources / "pylibs" / "h3" / "mlx_h3" / "cli.py"
    cli.write_text("def main():\n    pass\n")
    hf = resources / "pylibs" / "desk" / "huggingface_hub" / "cli" / "hf.py"
    hf.parent.mkdir(parents=True)
    (hf.parent / "__init__.py").write_text("")
    hf.write_text("def main():\n    pass\n")
    result = run([REPO / "scripts" / "sign-app.sh", app, "--adhoc"])
    assert result.returncode == 0, result.stderr

    source_root = tmp_path / "source"
    source_root.mkdir()
    result = verify(app, source_root)
    assert result.returncode == 0, result.stderr
    assert "verify-app: OK" in result.stdout

    (source_root / "run-h3.sh").write_text("#!/bin/sh\n")
    result = verify(app, source_root)
    assert result.returncode != 0
    assert "V7" in result.stderr


def test_verify_flags_homebrew_reference(tmp_path):
    app = make_fake_bundle(tmp_path)
    leak = app / "Contents" / "Resources" / "pylibs" / "desk" / "leak.txt"
    leak.parent.mkdir(parents=True)
    leak.write_text("interpreter = /opt/homebrew/bin/python3\n")
    result = verify(app, tmp_path / "source")
    assert result.returncode != 0
    assert "/opt/homebrew" in result.stderr
    assert "leak.txt" in result.stderr


def test_verify_flags_checkout_reference(tmp_path):
    app = make_fake_bundle(tmp_path)
    source_root = tmp_path / "source"
    source_root.mkdir()
    leak = app / "Contents" / "Resources" / "desk" / "leak2.txt"
    leak.parent.mkdir(parents=True)
    leak.write_text(f"path = {source_root}/desk\n")
    result = verify(app, source_root)
    assert result.returncode != 0
    assert "leak2.txt" in result.stderr


def test_verify_flags_pyvenv_and_bin(tmp_path):
    app = make_fake_bundle(tmp_path)
    pylibs = app / "Contents" / "Resources" / "pylibs" / "desk"
    pylibs.mkdir(parents=True)
    (pylibs / "pyvenv.cfg").write_text("home = /nowhere\n")
    bindir = pylibs / "bin"
    bindir.mkdir()
    (bindir / "hf").write_text("#!/nowhere/python\n")
    result = verify(app, tmp_path / "source")
    assert result.returncode != 0
    assert "pyvenv.cfg" in result.stderr
    assert "pylibs" in result.stderr
    assert "/bin" in result.stderr


def test_build_has_optional_notarization_gated_on_env_var(tmp_path):
    """未拉的线 #7: 公证段只在设了 LMD_NOTARY_PROFILE 时跑，缺失时明说跳过而不是裸签。"""
    build = (REPO / "scripts" / "build-app.sh").read_text()
    verify_at = build.index('echo "==> [9/9] Verify"')
    assert "LMD_NOTARY_PROFILE" in build
    assert "notarytool submit" in build
    assert "stapler staple" in build
    notarize_at = build.index("notarytool submit")
    assert notarize_at < verify_at, "公证必须在 verify（会检查 staple）之前完成"


def test_readme_documents_notarization_setup():
    text = (REPO / "README.md").read_text()
    assert "notarytool store-credentials" in text
    assert "LMD_NOTARY_PROFILE" in text


def test_build_writes_copyright_into_info_plist():
    """未拉的线 #8: 「关于」面板不该留一行空文本——版权行必须真的写进 Info.plist。

    版权行来自 packaging/Info.plist.template，构建只做 @VERSION@ 替换，所以真实产物与
    测试夹具（同一模板渲染）都带上它；PLIST_KEYS 与 verify-app V2 负责断言它非空。
    """
    template = (REPO / "packaging" / "Info.plist.template").read_text()
    assert "<key>NSHumanReadableCopyright</key>" in template
    value = template.split("<key>NSHumanReadableCopyright</key>", 1)[1].split("<string>", 1)[1]
    assert value.split("</string>", 1)[0].strip(), "版权行不能为空"
    assert "NSHumanReadableCopyright" in (REPO / "scripts" / "verify-app.sh").read_text()


def test_build_precompiles_desk_bytecode_before_signing():
    build = (REPO / "scripts" / "build-app.sh").read_text()
    precompile_at = build.index("compileall -q -f")
    sign_at = build.index('SIGN=("$REPO/scripts/sign-app.sh"')
    assert '-s "$RES" -p "LocalModelDesk.app/Contents/Resources" "$RES/desk"' in build
    assert precompile_at < sign_at


def test_verify_flags_a_broken_seal(tmp_path):
    """包内多出 .pyc 就等于封条破了，verify 必须报出来而不是让 codesign 裸奔（V8）。"""
    app = make_fake_bundle(tmp_path)
    intruder = app / "Contents" / "Resources" / "desk" / "__pycache__"
    intruder.mkdir(parents=True)
    (intruder / "app.cpython-313.pyc").write_bytes(b"\x00")

    result = verify(app, tmp_path / "source")
    assert result.returncode != 0
    assert "封条" in result.stdout + result.stderr


def test_verify_reports_all_failures_at_once(tmp_path):
    app = make_fake_bundle(tmp_path)
    resources = app / "Contents" / "Resources"
    (resources / "desk").mkdir()
    (resources / "desk" / "leak.txt").write_text("/opt/homebrew\n")
    pylibs = resources / "pylibs" / "music"
    pylibs.mkdir(parents=True)
    (pylibs / "pyvenv.cfg").write_text("home = x\n")
    result = verify(app, tmp_path / "source")
    assert result.returncode != 0
    assert "leak.txt" in result.stderr
    assert "pyvenv.cfg" in result.stderr


def test_build_failure_leaves_no_half_product(tmp_path):
    output = tmp_path / "dist"
    output.mkdir()
    existing = output / "LocalModelDesk.app"
    existing.mkdir()
    marker = existing / "marker.txt"
    marker.write_text("intact prior product")

    result = run([
        REPO / "scripts" / "build-app.sh",
        "--output", output,
        "--adhoc",
        "--python-version", "cpython-0.0.0-bogus",
    ])

    assert result.returncode != 0
    assert marker.read_text() == "intact prior product"
    assert [path.name for path in output.iterdir() if path.name.startswith(".staging")] == []


def test_install_to_tmp_dest(tmp_path):
    app = make_fake_bundle(tmp_path, sign=False)
    resources = app / "Contents" / "Resources"
    (resources / "AppIcon.icns").write_bytes(b"icns-stub")
    (resources / "desk").mkdir()
    add_image_fixture(resources)
    fetch_cli = resources / "desk" / "resources" / "fetch_cli.py"
    fetch_cli.parent.mkdir()
    fetch_cli.write_text("")
    for libdir, package in {
        "desk": "mlx_lm",
        "vision": "mlx_vlm",
        "music": "mlx_minimax_music3",
        "h3": "mlx_h3",
    }.items():
        init = resources / "pylibs" / libdir / package / "__init__.py"
        init.parent.mkdir(parents=True)
        init.write_text("")
        if libdir == "vision":
            init.write_text("def load():\n    pass\n")
            (init.parent / "server.py").write_text("")
            crypto = resources / "pylibs/vision/cryptography"
            crypto.mkdir()
            (crypto / "__init__.py").write_text("")
            (crypto / "fernet.py").write_text("class Fernet:\n @staticmethod\n def generate_key(): return b'key'\n def __init__(self, key): pass\n def encrypt(self, value): return value\n def decrypt(self, value): return value\n")
    (resources / "pylibs" / "h3" / "mlx_h3" / "cli.py").write_text("")
    hf = resources / "pylibs" / "desk" / "huggingface_hub" / "cli" / "hf.py"
    hf.parent.mkdir(parents=True)
    (hf.parent / "__init__.py").write_text("")
    hf.write_text("def main():\n    pass\n")
    assert run([REPO / "scripts" / "sign-app.sh", app, "--adhoc"]).returncode == 0

    source_root = tmp_path / "source"
    source_root.mkdir()
    dest = tmp_path / "FakeApplications"
    dest.mkdir()
    result = run([REPO / "scripts" / "install-app.sh", "--app", app,
                  "--dest", dest, "--source-root", source_root])
    assert result.returncode == 0, result.stderr
    installed = dest / "LocalModelDesk.app"
    assert (installed / "Contents" / "MacOS" / "LocalModelDesk").exists()
    assert (installed / "Contents" / "Resources" / "bundle.json").exists()

    other_dest = tmp_path / "OtherApplications"
    other = other_dest / "LocalModelDesk.app" / "Contents"
    other.mkdir(parents=True)
    other_plist = other / "Info.plist"
    other_plist.write_bytes((app / "Contents" / "Info.plist").read_bytes().replace(
        BUNDLE_ID.encode(), b"com.other.thing"))
    refused = run([REPO / "scripts" / "install-app.sh", "--app", app,
                   "--dest", other_dest, "--source-root", source_root])
    assert refused.returncode != 0
    assert other_plist.exists()

    repeated = run([REPO / "scripts" / "install-app.sh", "--app", app,
                    "--dest", dest, "--source-root", source_root])
    assert repeated.returncode == 0, repeated.stderr


def test_install_help_exits_zero():
    out = run([REPO / "scripts" / "install-app.sh", "--help"])
    assert out.returncode == 0
    assert "--dest" in out.stdout


def test_install_names_the_missing_dest(tmp_path):
    missing = tmp_path / "nope"
    out = run([REPO / "scripts" / "install-app.sh", "--dest", missing])
    assert out.returncode == 2
    assert "目标目录不存在" in out.stderr
    assert str(missing) in out.stderr


def test_install_reports_the_missing_dest_before_the_missing_app(tmp_path):
    """两个参数都错时先说目标目录——原顺序让没构建过 dist/ 的检出里 test_install_names_the_missing_dest 失败。"""
    out = run([REPO / "scripts" / "install-app.sh",
               "--app", tmp_path / "nope.app", "--dest", tmp_path / "nope"])
    assert out.returncode == 2
    assert "目标目录不存在" in out.stderr
    assert "应用包不存在" not in out.stderr


def uninstall(app, launch_agents, data_root, env, *extra, custom_la_dir=True):
    argv = [str(REPO / "scripts" / "uninstall-app.sh"), "--app-path", app, "--data-root", data_root]
    if custom_la_dir:
        argv += ["--launch-agents-dir", launch_agents]
    return subprocess.run([*argv, *extra], capture_output=True, text=True, env=env)


def uninstall_layout(tmp_path, bundle_id=BUNDLE_ID, *, bootout_exit=0):
    apps = tmp_path / "Applications"
    apps.mkdir()
    app = make_fake_bundle(apps, sign=False)
    plist = app / "Contents" / "Info.plist"
    plist.write_bytes(plist.read_bytes().replace(BUNDLE_ID.encode(), bundle_id.encode()))
    home = tmp_path / "home"
    launch_agents = home / "Library" / "LaunchAgents"
    launch_agents.mkdir(parents=True)
    (launch_agents / f"{BUNDLE_ID}.plist").write_text("<plist/>")
    data = tmp_path / "data"
    (data / "models").mkdir(parents=True)
    (data / "models" / "weights.bin").write_bytes(b"weights")
    (data / "sessions").mkdir()
    (data / "sessions" / "session.json").write_text("{}")
    stub_bin = tmp_path / "stubbin"
    stub_bin.mkdir()
    launchctl_log = tmp_path / "launchctl.log"
    launchctl = stub_bin / "launchctl"
    launchctl.write_text(
        f'#!/bin/sh\necho "$@" >> "{launchctl_log}"\n'
        f'if [ "$1" = bootout ]; then exit {bootout_exit}; fi\nexit 0\n')
    launchctl.chmod(0o755)
    env = os.environ.copy()
    env["PATH"] = f"{stub_bin}:{env['PATH']}"
    env["HOME"] = str(home)
    return app, launch_agents, data, env, launchctl_log


def test_uninstall_removes_app_and_plist(tmp_path):
    app, launch_agents, data, env, launchctl_log = uninstall_layout(tmp_path)
    result = uninstall(app, launch_agents, data, env, custom_la_dir=False)
    assert result.returncode == 0, result.stderr
    assert not app.exists()
    assert not (launch_agents / f"{BUNDLE_ID}.plist").exists()
    assert "bootout" in launchctl_log.read_text()


def test_uninstall_with_custom_launch_agents_dir_never_touches_launchctl(tmp_path):
    # Deviation from the plan: uninstall_layout()'s launch_agents dir is
    # home/Library/LaunchAgents with HOME=home, which is byte-identical to the
    # script's own $HOME/Library/LaunchAgents default. Passing that same path
    # via --launch-agents-dir would not exercise the "non-default dir" branch
    # at all, so this test builds a directory that is genuinely not the
    # default one — matching the interface ("非默认目录时不调用 launchctl").
    app, _default_la, data, env, launchctl_log = uninstall_layout(tmp_path)
    custom_la = tmp_path / "OtherLaunchAgents"
    custom_la.mkdir()
    (custom_la / f"{BUNDLE_ID}.plist").write_text("<plist/>")
    result = uninstall(app, custom_la, data, env)
    assert result.returncode == 0, result.stderr
    assert not launchctl_log.exists()
    assert "不对当前用户域执行 launchctl bootout" in result.stdout
    assert not (custom_la / f"{BUNDLE_ID}.plist").exists()


def test_uninstall_reports_a_failed_bootout(tmp_path):
    app, launch_agents, data, env, _log = uninstall_layout(tmp_path, bootout_exit=5)
    result = uninstall(app, launch_agents, data, env, custom_la_dir=False)
    assert result.returncode == 1
    assert "LaunchAgent" in result.stderr
    assert "complete" not in result.stdout


def test_uninstall_keeps_data_by_default(tmp_path):
    app, launch_agents, data, env, _ = uninstall_layout(tmp_path)
    result = uninstall(app, launch_agents, data, env)
    assert result.returncode == 0, result.stderr
    assert (data / "models" / "weights.bin").read_bytes() == b"weights"
    assert (data / "sessions" / "session.json").read_text() == "{}"


def test_uninstall_dry_run_touches_nothing(tmp_path):
    app, launch_agents, data, env, launchctl_log = uninstall_layout(tmp_path)
    result = uninstall(app, launch_agents, data, env, "--purge-data", "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "[dry-run]" in result.stdout
    assert app.exists()
    assert (launch_agents / f"{BUNDLE_ID}.plist").exists()
    assert (data / "models" / "weights.bin").exists()
    assert not launchctl_log.exists()


def test_uninstall_wrong_bundle_id_refuses(tmp_path):
    app, launch_agents, data, env, _ = uninstall_layout(tmp_path, "com.other.app")
    result = uninstall(app, launch_agents, data, env)
    assert result.returncode != 0
    assert app.exists()


def test_uninstall_purge_never_touches_models(tmp_path):
    app, launch_agents, data, env, _ = uninstall_layout(tmp_path)
    nested_models = data / "sessions" / "configured-models"
    nested_models.mkdir()
    (nested_models / "weights.bin").write_bytes(b"configured weights")
    (data / "config.json").write_text(
        '{"models_root": ' + repr(str(nested_models)).replace("'", '"') + "}"
    )
    result = uninstall(app, launch_agents, data, env, "--purge-data")
    assert result.returncode == 0, result.stderr
    assert (data / "models" / "weights.bin").read_bytes() == b"weights"
    assert (nested_models / "weights.bin").read_bytes() == b"configured weights"


def test_uninstall_purge_refuses_on_corrupt_config(tmp_path):
    app, launch_agents, data, env, _ = uninstall_layout(tmp_path)
    (data / "config.json").write_text("{not valid json")
    result = uninstall(app, launch_agents, data, env, "--purge-data")
    assert result.returncode != 0
    assert (data / "models" / "weights.bin").exists()
    assert (data / "sessions" / "session.json").exists()

    # A dangling config symlink is unreadable config, rather than absent config.
    (data / "config.json").unlink()
    (data / "config.json").symlink_to(data / "missing-config.json")
    result = uninstall(app, launch_agents, data, env, "--purge-data")
    assert result.returncode != 0
    assert (data / "models" / "weights.bin").exists()
    assert (data / "sessions" / "session.json").exists()


def test_build_refuses_silent_adhoc_and_verify_checks_gatekeeper():
    build = (REPO / "scripts" / "build-app.sh").read_text(encoding="utf-8")
    verify = (REPO / "scripts" / "verify-app.sh").read_text(encoding="utf-8")
    assert "LMD_ALLOW_ADHOC" in build and "--adhoc" in build
    assert "spctl --assess --type execute" in verify and "LMD_ALLOW_ADHOC" in verify


def test_readme_states_real_behavior():
    text = (REPO / "README.md").read_text()
    for statement in (
        "安装后不会自动启动",
        "菜单栏",
        "选择模型目录",
        "收编已有模型目录",
        "0.0.0.0:8770",
        "无鉴权",
    ):
        assert statement in text


def test_verify_app_checks_the_resumable_fetcher_is_bundled():
    text = (REPO / "scripts" / "verify-app.sh").read_text(encoding="utf-8")
    assert "desk/resources/fetch_cli.py" in text


def test_precompiled_bytecode_never_embeds_the_build_directory(tmp_path):
    """dist/ 在仓库里时，pyc 的 co_filename 会带仓库路径，V3 拒绝整个包（cross-exam 2026-09-13 G1）。"""
    import marshal
    import sys

    res = tmp_path / "repo-marker" / "dist" / "LocalModelDesk.app" / "Contents" / "Resources"
    (res / "desk").mkdir(parents=True)
    (res / "desk" / "mod.py").write_text("def f():\n    return 1\n", encoding="utf-8")

    subprocess.run([sys.executable, "-s", "-m", "compileall", "-q", "-f",
                    "-s", str(res), "-p", "LocalModelDesk.app/Contents/Resources", str(res / "desk")],
                   check=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})

    pyc = next((res / "desk" / "__pycache__").glob("mod.*.pyc"))
    assert b"repo-marker" not in pyc.read_bytes()
    code = marshal.loads(pyc.read_bytes()[16:])
    assert code.co_filename == "LocalModelDesk.app/Contents/Resources/desk/mod.py"


def test_build_script_strips_build_paths_from_bytecode():
    text = (REPO / "scripts" / "build-app.sh").read_text(encoding="utf-8")
    assert "export PYTHONDONTWRITEBYTECODE=1" in text
    assert '-s "$RES" -p "LocalModelDesk.app/Contents/Resources" "$RES/desk"' in text
    assert 'find "$RES/python" "$RES/pylibs" "$RES/desk" -type d -name __pycache__ -prune -exec rm -rf {} +' in text
    # Clearing the variable for compileall lets the stdlib it imports cache pycs carrying the build path.
    assert "PYTHONDONTWRITEBYTECODE= " not in text


def test_bundle_declares_chinese_development_region():
    template = (REPO / "packaging" / "Info.plist.template").read_text(encoding="utf-8")
    assert "<key>CFBundleDevelopmentRegion</key>\n\t<string>zh_CN</string>" in template
    assert "<key>CFBundleLocalizations</key>" in template
    build = (REPO / "scripts" / "build-app.sh").read_text(encoding="utf-8")
    assert 'mkdir -p "$RES/zh-Hans.lproj"' in build


def test_build_ships_lmdesk_launcher_using_embedded_python():
    build = (REPO / "scripts" / "build-app.sh").read_text()
    assert '"$RES/bin/lmdesk"' in build
    assert "-m desk.agent_cli" in build
    assert 'python3.13" -s -P -m desk.agent_cli' in build
    assert 'chmod 755 "$RES/bin/lmdesk"' in build


def test_openssl_defaults_relocate_without_shifting_binary_offsets():
    import importlib.util
    spec = importlib.util.spec_from_file_location('relocate_openssl', REPO / 'scripts/relocate-openssl.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    old = b'/opt/homebrew/etc/openssl@3/cert.pem\0'
    source = b'\xfe\xed\xfa\xcf\0' + old + b'UNCHANGED_MACHINE_CODE'
    out = module.relocate(source)
    assert len(out) == len(source)
    assert out[:5] == source[:5] and out[-22:] == source[-22:]
    assert b'/etc/ssl/cert.pem\0' in out
    import pytest
    with pytest.raises(ValueError, match='unexpected Homebrew'):
        module.relocate(b'unknown:/opt/homebrew/other\0')
