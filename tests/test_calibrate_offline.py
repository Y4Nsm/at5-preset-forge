"""Offline unit and end-to-end calibration tests using MockPluginEngine / MockDaemonClient."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from at5_forge.calibrate import HistoryTracker, run_calibration_pipeline
from at5_forge.cli.main import main as cli_main
from at5_forge.dsp.probes import generate_synthetic_di_suite
from at5_forge.inventory.models import GearItem, InventoryDocument, ParamSpec, save_inventory_atomic
from at5_forge.ir.blueprint import PresetBlueprint, load_blueprint_yaml
from at5_forge.ir.targets import TargetsSpec
from at5_forge.templates import scaffold_preset_workspace
from tests.fakes.mock_amp import MockDaemonClient
from tests.test_ir_and_validator import _make_sample_inventory


def _make_rich_inventory() -> InventoryDocument:
    inv = _make_sample_inventory(authorized_amp=True)
    inv.items["noise-gate"] = GearItem(
        slug="noise-gate",
        display_name="Noise Gate",
        category="stomp",
        guid="00000000-0000-0000-0000-000000000061",
        authorized=True,
        params={
            "Bypass": ParamSpec(key="Bypass", value_type="bool", min_val=0.0, max_val=1.0),
            "Threshold": ParamSpec(key="Threshold", value_type="float", min_val=-85.0, max_val=-15.0),
        },
    )
    inv.items["post-eq-7"] = GearItem(
        slug="post-eq-7",
        display_name="Post EQ 7",
        category="rack",
        guid="00000000-0000-0000-0000-000000000071",
        authorized=True,
        params={
            "Bypass": ParamSpec(key="Bypass", value_type="bool", min_val=0.0, max_val=1.0),
            "HPF": ParamSpec(key="HPF", value_type="float", min_val=40.0, max_val=140.0),
            "LPF": ParamSpec(key="LPF", value_type="float", min_val=5000.0, max_val=14000.0),
            "MidGain": ParamSpec(key="MidGain", value_type="float", min_val=-6.0, max_val=6.0),
            "HighGain": ParamSpec(key="HighGain", value_type="float", min_val=-6.0, max_val=6.0),
        },
    )
    inv.items["studio-reverb"] = GearItem(
        slug="studio-reverb",
        display_name="Studio Reverb",
        category="loop_fx",
        guid="00000000-0000-0000-0000-000000000081",
        authorized=True,
        params={
            "Bypass": ParamSpec(key="Bypass", value_type="bool", min_val=0.0, max_val=1.0),
            "Mix": ParamSpec(key="Mix", value_type="float", min_val=0.0, max_val=100.0),
            "DecayTime": ParamSpec(key="DecayTime", value_type="float", min_val=0.2, max_val=5.0),
        },
    )
    return inv


def test_history_tracker_rollback_restores_best_yaml_verbatim(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_preset_workspace(ws, "RollbackTest")
    bp0 = load_blueprint_yaml(ws / "03-at5-blueprint.yaml")

    tracker = HistoryTracker(tmp_path / ".forge-history")
    assert tracker.record_candidate("baseline", bp0, loss=12.0, hard_failures=1) is True

    bp1 = PresetBlueprint.model_validate(bp0.model_dump())
    bp1.rig.amp.params["Treble_JCM800AT4"] = 6.75
    assert tracker.record_candidate("stage_1c", bp1, loss=3.2, hard_failures=0) is True

    bp_bad = PresetBlueprint.model_validate(bp0.model_dump())
    bp_bad.rig.amp.params["Treble_JCM800AT4"] = 9.9
    assert tracker.record_candidate("adverse", bp_bad, loss=18.5, hard_failures=2) is False

    restored = tracker.rollback_to_best()
    assert restored.rig.amp.params["Treble_JCM800AT4"] == 6.75
    assert (tmp_path / ".forge-history" / "best.yaml").is_file()


def _make_compact_di(sr: int = 26000) -> tuple[np.ndarray, dict[str, tuple[float, float]]]:
    """Build compact 9.0 s @ 26 kHz DI suite preserving real chug hits, sustain, and soft/hard touch."""
    full_di, _ = generate_synthetic_di_suite(sr=sr, tuning_root_hz=82.41)
    n = int(9.0 * sr)
    di = np.zeros(n, dtype=np.float32)
    # 0.0..1.2s silence_pre + 1.5..4.8s 4 isolated chug hits copied directly
    di[int(1.5 * sr) : int(4.8 * sr)] = full_di[int(1.5 * sr) : int(4.8 * sr)]
    # 4.8..6.2s power_chord_sustain
    pc_len = int(1.3 * sr)
    di[int(4.8 * sr) : int(4.8 * sr) + pc_len] = full_di[int(7.55 * sr) : int(7.55 * sr) + pc_len]
    # 6.2..7.5s lead_sustain_decay
    ld_len = int(1.3 * sr)
    di[int(6.2 * sr) : int(6.2 * sr) + ld_len] = full_di[int(12.1 * sr) : int(12.1 * sr) + ld_len]
    # 7.5..9.0s dynamic_touch (soft then hard)
    w0 = int(0.6 * sr)
    t_seg = np.arange(w0, dtype=np.float64) / sr
    s0, h0 = int(7.55 * sr), int(8.25 * sr)
    di[s0 : s0 + w0] = (0.08 * np.sin(2.0 * np.pi * 220.0 * t_seg)).astype(np.float32)
    di[h0 : h0 + w0] = (0.42 * np.sin(2.0 * np.pi * 220.0 * t_seg)).astype(np.float32)
    segs = {
        "silence_pre": (0.0, 1.2),
        "chug_isolated": (1.5, 4.8),
        "power_chord_sustain": (4.8, 6.2),
        "open_complex_chord": (4.8, 6.2),
        "lead_sustain_decay": (6.2, 7.5),
        "dynamic_touch": (7.5, 9.0),
    }
    return di, segs


def test_calibrate_three_archetypes_converge_on_mock_engine(tmp_path: Path) -> None:
    sr = 26000
    inv = _make_rich_inventory()
    di_audio, di_segments = _make_compact_di(sr=sr)

    ws_base = tmp_path / "base"
    scaffold_preset_workspace(ws_base, "ArchBase")
    bp_template = load_blueprint_yaml(ws_base / "03-at5-blueprint.yaml")
    client = MockDaemonClient()

    # 1) Clean / Edge-of-Breakup archetype
    d1 = bp_template.model_dump()
    d1["meta"]["name"] = "CleanEdge"
    d1["rig"]["stomp_pre"] = []
    d1["rig"]["amp"]["params"]["PreAmp_JCM800AT4"] = 2.0
    d1["rig"]["amp"]["params"]["Bass_JCM800AT4"] = 1.5
    d1["rig"]["amp"]["params"]["Treble_JCM800AT4"] = 8.5
    d1["knob_bindings"]["pre_drive_slot_index"] = None
    d1["knob_bindings"]["pre_drive_param"] = None
    t1 = TargetsSpec.model_validate(
        {
            "preset_class": "clean",
            "pickup_class": "single_coil_vintage",
            "max_warnings": 5,
            "dry_core": {"cr_eff_min": 1.0, "cr_eff_max": 3.5, "silence_floor_max_dbfs": -40.0},
        }
    )
    res1 = run_calibration_pipeline(
        PresetBlueprint.model_validate(d1), t1, inv, client,
        di_audio=di_audio, di_sr=sr, di_segments=di_segments,
        out_dir=tmp_path / "out_clean", calibrate=True,
    )
    assert res1.hard_failures == 0
    assert res1.loss_final <= res1.loss_initial

    # 2) Classic Crunch archetype (skewed bass/treble + distant mic)
    d2 = bp_template.model_dump()
    d2["meta"]["name"] = "ClassicCrunch"
    d2["rig"]["amp"]["params"]["Bass_JCM800AT4"] = 9.0
    d2["rig"]["amp"]["params"]["Treble_JCM800AT4"] = 1.5
    d2["rig"]["cab"]["mic_0"]["distance"] = 0.5
    t2 = TargetsSpec.model_validate(
        {"preset_class": "crunch", "max_warnings": 5, "dry_core": {"cr_eff_min": 1.1, "silence_floor_max_dbfs": -40.0}}
    )
    res2 = run_calibration_pipeline(
        PresetBlueprint.model_validate(d2), t2, inv, client,
        di_audio=di_audio, di_sr=sr, di_segments=di_segments,
        out_dir=tmp_path / "out_crunch", calibrate=True,
    )
    assert res2.hard_failures == 0
    assert res2.loss_final < res2.loss_initial

    # 3) High-Gain Tight + Noise Gate + Dual-Mic + Post-EQ + Wet Reverb
    d3 = bp_template.model_dump()
    d3["meta"]["name"] = "HighGainTight"
    d3["rig"]["stomp_pre"] = [
        {"model": "noise-gate", "bypass": False, "is_wet_fx": False, "params": {"Threshold": -35.0}},
        {"model": "overscream", "bypass": False, "is_wet_fx": False, "params": {"Drive": 2.0, "Level": 7.0, "Tone": 6.0}},
    ]
    d3["rig"]["amp"]["params"]["PreAmp_JCM800AT4"] = 7.5
    d3["rig"]["loop_fx"] = [
        {"model": "studio-reverb", "bypass": False, "is_wet_fx": True, "params": {"Mix": 22.0, "DecayTime": 1.4}},
    ]
    d3["rig"]["cab"]["mic_1"] = {
        "model": "dynamic-57", "enabled": True, "level_db": -6.0, "pan": 0.2,
        "mute": False, "solo": False, "phase_invert": False,
        "x_axis": 0.2, "y_axis": 0.0, "distance": 0.35, "angle": 0, "speaker_index": 0,
    }
    d3["rig"]["rack_master"] = [
        {"model": "post-eq-7", "bypass": False, "is_wet_fx": False, "params": {"HPF": 80.0, "LPF": 8500.0, "MidGain": 0.0, "HighGain": 0.0}},
    ]
    d3["knob_bindings"]["gate_slot_index"] = 0
    d3["knob_bindings"]["gate_threshold_param"] = "Threshold"
    d3["knob_bindings"]["pre_drive_slot_index"] = 1
    d3["knob_bindings"]["post_eq_target_slot"] = 0
    t3 = TargetsSpec.model_validate(
        {"preset_class": "high_gain", "pickup_class": "humbucker_high_output", "max_warnings": 5, "dry_core": {"cr_eff_min": 1.2}}
    )
    res3 = run_calibration_pipeline(
        PresetBlueprint.model_validate(d3), t3, inv, client,
        di_audio=di_audio, di_sr=sr, di_segments=di_segments,
        out_dir=tmp_path / "out_hg", calibrate=True,
    )
    assert res3.hard_failures == 0
    assert Path(res3.best_yaml_path).is_file()
    assert Path(res3.report_json_path).is_file()
    assert Path(res3.report_md_path).is_file()
    assert Path(res3.plots_png_path).is_file()
    assert "drr_db" in res3.report.metrics


def test_auto_test_cli_mock_with_reference_and_write_blueprint(tmp_path: Path, capsys: object) -> None:
    ws = tmp_path / "cli_ws"
    scaffold_preset_workspace(ws, "CliPreset")
    inv_path = tmp_path / "inventory.json"
    save_inventory_atomic(inv_path, _make_rich_inventory())

    targets_txt = (
        (ws / "02-spec-targets.yaml")
        .read_text(encoding="utf-8")
        .replace("max_warnings: 3", "max_warnings: 5")
        .replace("silence_floor_max_dbfs: -55.0", "silence_floor_max_dbfs: -40.0")
        .replace("cr_eff_min: 1.5", "cr_eff_min: 1.1")
    )
    (ws / "02-spec-targets.yaml").write_text(targets_txt, encoding="utf-8")

    sr = 26000
    ref_wav = tmp_path / "ref.wav"
    t = np.arange(sr, dtype=np.float32) / sr
    sf.write(str(ref_wav), 0.25 * np.sin(2.0 * np.pi * 440.0 * t), sr, subtype="FLOAT")

    di_short, segs = _make_compact_di(sr=sr)
    di_wav = tmp_path / "cli_di.wav"
    sf.write(str(di_wav), di_short, sr, subtype="FLOAT")
    man_path = tmp_path / "cli_man.json"
    man_path.write_text(
        json.dumps({
            "schema_version": "1.0",
            "sample_rate": sr,
            "pickup_class": "humbucker_paf",
            "tuning_root_hz": 82.41,
            "anchor_segment": "power_chord_sustain",
            "segments": [
                {"name": k, "start_s": v[0], "end_s": v[1]} for k, v in segs.items()
            ],
        }),
        encoding="utf-8",
    )

    rc = cli_main([
        "auto-test", str(ws),
        "--inventory", str(inv_path),
        "--di", str(di_wav),
        "--manifest", str(man_path),
        "--ref", str(ref_wav),
        "--mock", "--calibrate", "--write-blueprint", "--json",
    ])
    assert rc == 0
    captured = capsys.readouterr().out  # type: ignore[attr-defined]
    payload = json.loads(captured)
    assert payload["ok"] is True
    assert payload["hard_failures"] == 0
    assert payload["reference_comparison"]["advisory_only"] is True
    assert (ws / "test-report.json").is_file()
    assert (ws / "diagnostic-plots.png").is_file()
    assert (ws / ".forge-history" / "best.yaml").is_file()

    # Non-destructive audit-only run (calibrate=False) preserves best.yaml and history.json, writes audit_history.json
    best_before = (ws / ".forge-history" / "best.yaml").read_text(encoding="utf-8")
    hist_before = (ws / ".forge-history" / "history.json").read_text(encoding="utf-8")
    rc_audit = cli_main([
        "auto-test", str(ws),
        "--inventory", str(inv_path),
        "--di", str(di_wav),
        "--manifest", str(man_path),
        "--mock", "--json",
    ])
    assert rc_audit in (0, 1)
    _ = capsys.readouterr()  # type: ignore[attr-defined]
    assert (ws / ".forge-history" / "best.yaml").read_text(encoding="utf-8") == best_before
    assert (ws / ".forge-history" / "history.json").read_text(encoding="utf-8") == hist_before
    assert (ws / ".forge-history" / "audit_history.json").is_file()
    assert "Calibrated:** `False`" in (ws / "04-calibration-log.md").read_text(encoding="utf-8")


def test_post_eq_adapters_and_stage1c_wet_bypass(tmp_path: Path) -> None:
    from at5_forge.calibrate.post_eq import _build_eq_trials
    from at5_forge.ir.blueprint import SlotSpec

    inv = _make_rich_inventory()
    for slug, keys in (
        ("eq-81", {"HPFreq", "LPFreq", "Low", "Hi", "LowPresence", "HiPresence"}),
        ("parametric-eq", {"Freq1", "Gain1", "Freq2", "Gain2"}),
        ("6-band-eq", {"Band100", "Band200", "Band400", "Band3200"}),
        ("vintage-eq1-a", {"LFAtten", "HFAtten", "HFBoost"}),
    ):
        inv.items[slug] = GearItem(
            slug=slug, display_name=slug, category="rack", guid="00000000-0000-0000-0000-000000000090",
            authorized=True, params={k: ParamSpec(key=k, min_val=-12.0 if "Gain" in k or "Band" in k else 0.0, max_val=12.0 if "Gain" in k or "Band" in k else 20000.0) for k in keys},
        )
        trials = _build_eq_trials(SlotSpec(model=slug), keys, inv)
        assert len(trials) >= 3

    # Stage 1C Jacobian must bypass is_wet_fx slots while perturbing tone stack
    from at5_forge.calibrate.common import HistoryTracker
    from at5_forge.calibrate.dry_core import run_stage_1c_tone_stack_jacobian

    ws = tmp_path / "s1c_ws"
    scaffold_preset_workspace(ws, "S1CWetBypass")
    bp = load_blueprint_yaml(ws / "03-at5-blueprint.yaml")
    d = bp.model_dump()
    d["rig"]["loop_fx"] = [{"model": "studio-reverb", "bypass": False, "is_wet_fx": True, "params": {"Mix": 50.0, "DecayTime": 2.5}}]
    bp_wet = PresetBlueprint.model_validate(d)
    di_audio, di_segs = _make_compact_di(sr=22050)

    seen_wet_bypass: list[str] = []

    class _SpyClient(MockDaemonClient):
        def render_array(self, preset_xml: str, audio: np.ndarray, sample_rate: int, *, preset_name: str = "ForgePreset", bypass: bool = False) -> tuple[np.ndarray, dict[str, Any]]:
            seen_wet_bypass.append(preset_xml)
            return super().render_array(preset_xml, audio, sample_rate, preset_name=preset_name, bypass=bypass)

    tracker = HistoryTracker(tmp_path / "hist_s1c")
    run_stage_1c_tone_stack_jacobian(
        bp_wet, TargetsSpec(max_warnings=5), inv, _SpyClient(), di_audio, 22050, di_segs, tracker, max_iters=1
    )
    assert seen_wet_bypass
    import xml.etree.ElementTree as ET
    for xml_s in seen_wet_bypass:
        lf = ET.fromstring(xml_s).find("LoopFxA")
        assert lf is not None and lf.find("Slot0") is not None
        assert lf.find("Slot0").attrib.get("Bypass") == "1"  # type: ignore[union-attr]


def test_guide_by_ref_and_stage3_wet_opt_with_wet_features(tmp_path: Path) -> None:
    from at5_forge.dsp.profile_ref import profile_reference_audio

    sr = 22050
    inv = _make_rich_inventory()
    di_audio, di_segments = _make_compact_di(sr=sr)
    ws = tmp_path / "wet_opt_ws"
    scaffold_preset_workspace(ws, "WetOptTone")
    bp = load_blueprint_yaml(ws / "03-at5-blueprint.yaml")
    d = bp.model_dump()
    d["rig"]["loop_fx"] = [
        {"model": "studio-reverb", "bypass": False, "is_wet_fx": True, "params": {"Mix": 65.0, "DecayTime": 3.5}},
    ]
    d["knob_bindings"]["wet_reverb_container"] = "loop_fx"
    d["knob_bindings"]["wet_reverb_slot_index"] = 0
    bp_w = PresetBlueprint.model_validate(d)

    t = np.arange(sr * 2, dtype=np.float64) / sr
    ref_audio = (0.3 * np.sin(2.0 * np.pi * 440.0 * t) + 0.15 * np.sin(2.0 * np.pi * 1200.0 * t)).astype(np.float32)
    ref_prof = profile_reference_audio(ref_audio, sr)
    targets = TargetsSpec.model_validate(
        {"preset_class": "crunch", "max_warnings": 5, "dry_core": {"cr_eff_min": 1.0, "silence_floor_max_dbfs": -40.0}}
    )
    res = run_calibration_pipeline(
        bp_w, targets, inv, MockDaemonClient(),
        di_audio=di_audio, di_sr=sr, di_segments=di_segments,
        out_dir=tmp_path / "out_wet_opt", calibrate=True,
        ref_profile=ref_prof, guide_by_ref=True,
    )
    assert res.hard_failures == 0
    assert "wet_features" in res.report.metrics
    assert res.reference_comparison is not None
    assert "masked_lsd_150_6k_db" in res.reference_comparison
