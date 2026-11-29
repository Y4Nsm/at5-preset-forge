"""Live AmpliTube 5.vst3 calibration test on 2 CS Free presets (skipped in CI)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from at5_forge.calibrate import run_calibration_pipeline
from at5_forge.dsp.probes import generate_synthetic_di_suite
from at5_forge.inventory.init_cmd import build_inventory
from at5_forge.ir.blueprint import PresetBlueprint, load_blueprint_yaml
from at5_forge.ir.targets import TargetsSpec
from at5_forge.paths import resolve_paths
from at5_forge.templates import scaffold_preset_workspace
from at5_forge.vst3.daemon import DaemonServer


@pytest.mark.vst3
def test_live_vst3_calibrates_two_cs_free_presets(tmp_path: Path) -> None:
    paths = resolve_paths()
    if not paths.vst3_path.exists():
        pytest.skip(f"AmpliTube 5.vst3 not installed at {paths.vst3_path}")

    inv, _ = build_inventory(paths, no_pak=False, output_path=tmp_path / "inv.json")
    di_audio, di_segments = generate_synthetic_di_suite(sr=48000, tuning_root_hz=82.41)

    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "LiveBaseCS")
    bp_base = load_blueprint_yaml(ws / "03-at5-blueprint.yaml")

    srv = DaemonServer(
        backend="vst3",
        vst3_path=paths.vst3_path,
        max_reloads=80,
        state_dir=tmp_path / "daemon",
    )
    srv.start()
    try:
        client = srv.client()

        # Preset 1: Classic Crunch (detuned tone stack + offset mic)
        d_crunch = bp_base.model_dump()
        d_crunch["meta"]["name"] = "LiveCrunchCS"
        d_crunch["rig"]["amp"]["params"]["Bass_JCM800AT4"] = 9.0
        d_crunch["rig"]["amp"]["params"]["Treble_JCM800AT4"] = 1.5
        d_crunch["rig"]["cab"]["mic_0"]["distance"] = 0.42
        t_crunch = TargetsSpec.model_validate({"preset_class": "crunch", "pickup_class": "humbucker_paf"})
        res1 = run_calibration_pipeline(
            PresetBlueprint.model_validate(d_crunch),
            t_crunch,
            inv,
            client,
            di_audio=di_audio,
            di_sr=48000,
            di_segments=di_segments,
            out_dir=tmp_path / "out_crunch",
            calibrate=True,
        )
        assert res1.hard_failures == 0
        assert res1.loss_final < res1.loss_initial
        assert Path(res1.best_yaml_path).is_file()
        assert Path(res1.plots_png_path).is_file()

        # Preset 2: Clean / Edge-of-Breakup (no OD stomp, low preamp, open headroom)
        d_clean = bp_base.model_dump()
        d_clean["meta"]["name"] = "LiveCleanEdgeCS"
        d_clean["rig"]["stomp_pre"] = []
        d_clean["rig"]["amp"]["params"]["PreAmp_JCM800AT4"] = 2.0
        d_clean["rig"]["amp"]["params"]["Bass_JCM800AT4"] = 2.0
        d_clean["rig"]["amp"]["params"]["Treble_JCM800AT4"] = 8.0
        d_clean["rig"]["amp"]["params"]["Master_JCM800AT4"] = 6.0
        d_clean["knob_bindings"]["pre_drive_slot_index"] = None
        d_clean["knob_bindings"]["pre_drive_param"] = None
        t_clean = TargetsSpec.model_validate(
            {
                "preset_class": "clean",
                "pickup_class": "single_coil_vintage",
                "dry_core": {"cr_eff_min": 1.0, "cr_eff_max": 3.5},
            }
        )
        res2 = run_calibration_pipeline(
            PresetBlueprint.model_validate(d_clean),
            t_clean,
            inv,
            client,
            di_audio=di_audio,
            di_sr=48000,
            di_segments=di_segments,
            out_dir=tmp_path / "out_clean",
            calibrate=True,
        )
        assert res2.hard_failures == 0
        assert res2.loss_final <= res2.loss_initial
        assert Path(res2.report_json_path).is_file()
    finally:
        t0 = time.perf_counter()
        srv.stop()
        assert (time.perf_counter() - t0) < 3.0
