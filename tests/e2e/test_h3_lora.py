import hashlib
from dataclasses import replace

from playwright.sync_api import expect

from desk.resources import h3_adapters
from desk.testing import launch_test_harness
from desk.testing.scripts import default_media_steps


def test_h3_lora_downloads_on_selection_and_runs_with_saved_recipe(page, tmp_path, monkeypatch, wait_until):
    item = replace(h3_adapters.LARRY, size=123, sha256=hashlib.sha256(b"x" * 123).hexdigest())
    monkeypatch.setattr(h3_adapters, "LARRY", item)
    with launch_test_harness(tmp_path) as harness:
        harness.media_script.jobs.append(default_media_steps())
        harness.resources.h3_adapters._turbo_flag = lambda _roots: True
        page.goto(f"{harness.base_url}/#tab=video")
        video = page.locator("#pane-video")
        video.locator("[data-video-advanced] summary").click()
        select = video.locator("[data-video-lora]")
        status = video.locator("[data-video-lora-status]")
        start = video.locator("[data-video-start]")
        expect(select.locator(f'option[value="{item.id}"]')).to_be_enabled()
        assert harness.download_control.spawns == []
        video.locator("[data-video-prompt]").fill("mist over a lake")
        select.select_option(item.id)
        expect(video.locator("[data-video-lora-purpose]")).to_contain_text("加速出草稿")
        wait_until(lambda: len(harness.download_control.spawns) == 1)
        expect(status).to_contain_text("下载")
        expect(start).to_be_disabled()
        select.select_option("")
        expect(start).to_be_enabled()
        harness.download_control.finish([("adapter.safetensors", item.size)])
        expect(select).to_have_value("")
        select.select_option(item.id)
        expect(status).to_contain_text("已就绪")
        assert len(harness.download_control.spawns) == 1
        start.click()
        expect(video.locator(".attempt-log pre")).to_contain_text("step 1/10")
        argv = harness.media_script.spawned_argvs[-1]
        assert argv[argv.index("--steps") + 1] == "8"
        assert argv[argv.index("--turbo-lora") + 1].endswith("adapter.safetensors")
        harness.media_script.step()
        harness.media_script.step()
        expect(video.locator(".attempt-spec").last).to_contain_text(item.name)
        page.reload()
        expect(select).to_have_value("")

        # A cached "present" state is not enough: remove just the managed file after the UI has loaded.
        version = video.locator("[data-attempt-version]")
        expect(version).to_be_enabled()
        adapter = harness.models_root / "h3-loras" / item.sha256 / "adapter.safetensors"
        adapter.unlink()
        version.click()
        download = video.locator("[data-video-replay-status]")
        expect(download).to_contain_text("完成后自动生成")
        wait_until(lambda: len(harness.download_control.spawns) == 2)
        expect(start).to_be_enabled()  # The form stays unlocked for a base H3 job.
        version.click()  # Repeat clicks do not start another download or generation.
        assert len(harness.media_script.spawned_argvs) == 1
        harness.download_control.finish([("adapter.safetensors", item.size)])
        expect(video.locator(".attempt-log pre")).to_contain_text("step 1/10", timeout=10_000)
        expect(download).to_be_empty()
        assert len(harness.media_script.spawned_argvs) == 2
        replay = harness.media_script.spawned_argvs[-1]
        assert replay[replay.index("--turbo-lora") + 1] == str(adapter)
        assert replay[replay.index("--seed") + 1] != argv[argv.index("--seed") + 1]
        harness.media_script.step()
        harness.media_script.step()
        expect(video.locator(".attempt-spec").last).to_contain_text(item.name)

        # A new preset at the same ID must not silently replace the old weights.
        catalog = "**/api/resources/h3-loras"
        page.route(catalog, lambda route: route.fulfill(json={"presets": [
            {"id": item.id, "sha256": "0" * 64, "builtin": True},
        ]}))
        version.click()
        expect(video.locator("[data-video-error]")).to_contain_text("重新选择 LoRA")
        assert len(harness.media_script.spawned_argvs) == 2
        assert len(harness.download_control.spawns) == 2
        page.unroute(catalog)

        # Force the library's parameter-only fallback by making the saved session inaccessible.
        page.route("**/api/media-sessions/video/*", lambda route: route.abort())
        page.locator("#tabs [data-tab='library']").click()
        library = page.locator("#pane-library")
        library.locator("[data-lib-view-btn='list']").click()
        adapter.unlink()
        library.locator("li").filter(has_text="mist over a lake").first.get_by_role("button", name="回填参数").click()
        expect(select).to_have_value(item.id)
        wait_until(lambda: len(harness.download_control.spawns) == 3)
        harness.download_control.finish([("adapter.safetensors", item.size)])
        expect(status).to_contain_text("已就绪", timeout=10_000)


def test_h3_catalog_respects_mode_and_only_locks_distilled_steps(page, tmp_path, monkeypatch, wait_until):
    def fixture(id, name, size, purpose):
        return replace(h3_adapters.LARRY, id=id, name=name, size=size, purpose=purpose,
                       sha256=hashlib.sha256(b"x" * size).hexdigest())

    style = fixture("test-style", "人物写实", 151, "用于人像近景")
    ref = fixture("test-reference", "参考快档", 163, "参考视频 6 步")
    monkeypatch.setattr(h3_adapters, "_APPROVED", (
        (style, h3_adapters.Recipe(trigger="people", strength=.8)),
        (ref, h3_adapters.Recipe(modes=("reference",), steps=6, sampler="pika_renoise", encoding="pika_peft")),
    ))
    with launch_test_harness(tmp_path) as harness:
        harness.resources.h3_adapters._bridge_capable = lambda _roots: True
        page.goto(f"{harness.base_url}/#tab=video")
        video = page.locator("#pane-video")
        video.locator("[data-video-advanced] summary").click()
        picker = video.locator("[data-video-lora]")
        status = video.locator("[data-video-lora-status]")
        steps = video.locator("[data-video-steps]")
        start = video.locator("[data-video-start]")
        picker.select_option(ref.id)
        expect(status).to_contain_text("仅用于视频参考")
        expect(start).to_be_disabled()
        assert harness.download_control.spawns == []
        video.locator("[data-video-mode]").select_option("reference")
        wait_until(lambda: len(harness.download_control.spawns) == 1)
        harness.download_control.finish([("adapter.safetensors", ref.size)])
        expect(status).to_contain_text("6 步")
        expect(steps).to_be_hidden()

        video.locator("[data-video-mode]").select_option("text")
        picker.select_option(style.id)
        wait_until(lambda: len(harness.download_control.spawns) == 2)
        harness.download_control.finish([("adapter.safetensors", style.size)])
        expect(status).to_have_text("已就绪")
        expect(steps).to_be_enabled()
        steps.fill("13")
        video.locator("[data-video-prompt]").fill("a ceramicist in a workshop")
        start.click()
        expect(video.locator(".attempt-log pre")).to_contain_text("step 1/10")
        argv = harness.media_script.spawned_argvs[-1]
        assert any(x.endswith("h3_adapter_cli.py") for x in argv)
        assert argv[argv.index("--steps") + 1] == "13"
        assert "people" in argv and "--turbo-lora" not in argv
        harness.media_script.step()
        harness.media_script.step()
        expect(video.locator(".attempt-spec")).to_contain_text("13 步 · 人物写实")

        page.locator("#tabs [data-tab='resources']").click()
        row = page.locator("[data-lora-list] li").filter(has_text="人物写实")
        expect(row).to_contain_text("用于人像近景")
        row.locator("summary").click()
        expect(row.locator("details")).to_have_attribute("open", "")
        expect(row).to_contain_text(style.revision)
