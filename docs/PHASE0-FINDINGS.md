# Phase 0 Empirical Findings & Go/No-Go Decisions — `at5-preset-forge`

**Date:** 2026-11-29  
**Target Binary:** `C:\Program Files\Common Files\VST3\AmpliTube 5.vst3` & `C:\Program Files\IK Multimedia\AmpliTube 5\AmpliTube 5.exe`  
**Runtime Stack:** Python 3.13.14, `pedalboard 0.9.26`, `numpy 2.3.1`, `scipy 1.16.3`  
**Clean-Room Compliance:** Zero `.cry` / `AmpliTube 5.app.pak` reads, zero IK Product Manager / Custom Shop license file access, zero production code written in the repository.

---

## Executive Summary — 7 Gates Go/No-Go Matrix

| Gate | Topic | Verdict | Key Empirical Finding | Architectural Decision for Milestones 0–3 |
| :--- | :--- | :---: | :--- | :--- |
| **0.1** | `Version="2"` in `PresetData`, `> 65,535 B` `ValueTree`, UTF-8, `PresetPath=""`, `Bypass=0` | **PASS** *(with normalization & pan-scale contract)* | `Version="2"` `<Program>` + `<Studio>` (`100` attrs) controls DSP linearly (`-20.000 dB` exact gain delta, `Mute=1` = `-240.0 dB`). **Critical pan-scale split:** `Cab1_Mic1_Pan` uses **`[-1.0, +1.0]`** (`0.0` = center), while `DI_Pan`/`Cab1_Bus_Pan`/`OutputPan` use **`[0.0, 1.0]`** (`0.5` = center). Real `A -> B` switch (`0.254809 -> 0.670541`) with `>72 KB` payload (`72,549 B` XML comment & `72,540 B` `MetaInfo Description`) matched unpadded `B` with `diff = 0.0`. UTF-8 (`Café — Crème 日本語`) round-trips exact; read-back normalizes `Version` to `"1"` (`74` Studio attrs) and strips `Description`. | Compiler emits **`Version="2"`** `<Program>` with `PresetPath=""` and enforces exact `<Studio>` pan conventions (`[-1,+1]` for mics, `[0,1]` for buses/DI/output). Codec dynamically selects 1–4-byte `writeCompressedInt` and recomputes all 6 coupled lengths. |
| **0.2** | Async VIR Settle & Custom Shop Demo-Hiss Canary | **PASS WITH PIVOT** | `plugin.raw_state` flips to the new preset name in **`~22.2–22.8 ms`**, long before the DSP/VIR engine swaps. Without Win32 message pumping, `time.sleep(2.0)` and bare silent pumping stay stuck on the previous preset (`rms=0.459399`). Cold load also starts unsettled (`0.001039` -> `0.254809`). Pumping Win32 `PeekMessageW`/`DispatchMessageW` for **`>= 1.5 s`** + 2-probe convergence (`tol=1e-4`) achieved **`10/10`** exact reloads. All 27 local presets/amps tested (19 presets + 8 paid amps without gates) emitted `0` white-noise bursts (local install is licensed). | **Mandatory Pivot:** Worker must never poll `raw_state` as a settle signal; it must pump Win32 messages for **`>= 1.5 s`** after `plugin.raw_state = ...` before 2-probe convergence (`max_s = 3.0–4.5 s` cap for LFO/hum amps). Canary keeps `>= 2.0 s` pre-flush + `peak > -45 dBFS` & Wiener flatness `> 0.6` (`200 Hz–8 kHz`). |
| **0.3** | Windows DLL Teardown Deadlock (`DllMain`) | **PASS** | `sys.exit(0)` took `12.04 s`; `del plugin; gc.collect()` + Win32 pump took **`21.88 s`**. Subprocess worker under Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) + `os._exit(0)` exited in **`0.1352 s`** and **`0.1248 s`** (`0` zombies); Job Object handle close killed waiting worker in **`0.0025 s`**. | Enforce **Job Object + `os._exit(0)`** isolation in `at5_forge/vst3/daemon.py` & `worker.py`. Never load `AmpliTube 5.vst3` in CLI or `pytest` main process. |
| **0.4** | Live VST3 Auto-Reflection, `LargePedal="1"`, `Chain11` Routing | **PASS** *(with container contract)* | Empty `<Amp/>`, omitted `<Amp>` child, `<Cab/>`, and `<Slot0/>` in `StompA1`, `StompStereo`, `LoopFxA`, `RackA`, and `RackMaster` (all using **`Stomp0..N`**, not `Rack0..N`) auto-populate canonical parameter names & defaults (including `PealReduction="28"`). `LargePedal="1"` (`BigPig`) in `StompA1 Slot5` vs `Slot0` is bit-identical (`max_abs_diff = 0.0`), but in `StompStereo Slot2` produced `rms_diff = 0.0` (mono pedal ignored in stereo slot). `Chain11` mutes `AmpB`/`CabB` (`-240.0 dB`) vs `Chain22` (`-10.98 dB`). | Use live VST3 auto-reflection in `init_cmd.py`. Compiler uses `Stomp0..N` across all stomp/rack/loop containers; `single_chain_v1` routes mono stomps into `StompA1`/`StompA2` (not `StompStereo`). Validator enforces `Chain11`. |
| **0.5** | Buffer Contract, Input Calibration, Latency, Flush & LFO | **PASS** | `(N,)` and `(1, N)` match `(2, N)` dual-mono (`0.0 dB`); single-channel `(2, N)` drops **`-6.0 dB`** in `Chain11`. `440 Hz` sweep (`Input="1"`): linear `< -28 dBFS` (`0.004%` THD), `-12 dBFS` (`0.39%`), `-6 dBFS` (`6.46%`, `-1.44 dB` compression), `-3 dBFS` (`18.35%`). `reported_latency_samples = 7` (matches bypass impulse); isolated Amp = `8` onset / `14` (`44.1k`) or `21` (`48k`) peak (`OS=1/0` identical); isolated Cab = `14–15` onset / `23–25` peak (`High/Low` identical). `reset=True` clears reverb/delay tail to `-240.0 dB` within `0.2 s`. Chorus LFO is **free-running** across `reset=True` and `raw_state` reloads (`max_abs_diff = 0.66–1.01`). | Feed `(2, N)` dual-mono (`L = R`), anchor `pickup_class` peaks (`-12` to `-3.5 dBFS`), apply `reported_latency_samples` (`7`) + `±15 ms` cross-corr alignment, call `reset=True` + `0.5 s` flush, and keep strict **Dry-Core / Wet-Rig** separation (`>= 2.5–3.0 s` integration in Stage 3). |
| **0.6** | VIR Grid Quantum & Dual-Mic Phase Delay | **PASS WITH PIVOT** | On `4x12 Brit 8000` (`repeat diff = 0.0`): `Mic0XAxis`, `Mic0YAxis`, and `Mic0Distance` interpolate **continuously** down to `0.005`, while **`Mic0Angle` is strictly binary `{0, 1}`**. `Mic0Distance = 0.0 -> 1.0` shifts impulse by at most `0..1` samples on both `4x12 Brit 8000` (`+1` sample / `+0.0139 ms`) and `4x12 PPC 412` (`0..1` samples), because VIR IRs are largely time-aligned. Single-mic baseline itself exhibits cabinet cepstrum peak `0.1528` @ `0.204 ms` (`~9` samples), shifting to `0.3855 ms` / `0.1688` under dual-mic phase flip (`+11.13 dB` comb-notch dynamic range). | **Pivot in Stage 2:** Model `Mic0Angle`/`Mic1Angle` as discrete **`{0, 1}`**. Refine `(X, Y, Distance)` via coarse (`>= 0.06`) -> fine (`0.03` / `0.015`) pattern search. Calibrate cepstral comb-filter detector relative to **single-mic baseline delta** rather than an absolute floor. |
| **0.7** | `Presets.db` Sync & SQLite Lock Behavior | **PASS** | `journal_mode=delete`, `page_size=4096`, `2,694` rows. `AmpliTube 5.exe` auto-indexes new `.at5p` on boot and maps `<MetaInfo>` to lookup IDs. Transactional `UPSERT` (`Id=1922280`, `ATInstrument=2`, lookup defaults `=1`) persisted across `AmpliTube 5.exe` reboot with **`0` duplicates** (`1` row before and `1` row after). Open-app `SELECT` and `BEGIN IMMEDIATE; ROLLBACK;` succeeded in `0.0003 s`. | `db_sync.py` writes `.at5p` atomically with `<MetaInfo>` and executes transactional `UPSERT` (`BEGIN IMMEDIATE`, `timeout=2.0`, Windows backslashes, `ATInstrument=2`, defaults `=1`) with non-fatal warning on `OperationalError`. |

---

## Detailed Gate Measurements & Evidence

### Gate 0.1 — `Version="2"` in `PresetData`, `ValueTree` 64 KB+, `<Studio>` Contract & Hygiene
- **Default `raw_state` Wire Layout (`17,545` bytes):**
  - Layer 1 (`VC2!`): `b"VC2!"` + `u32 LE = 17,536` (`0x4480`) + outer UTF-8 `<VST3PluginState>` (`17,536` bytes) + trailing `\x00` (`1` byte).
  - Layer 3 (`IComponent` JUCE Base64): Prefix `13073.` + `17,431` chars (alphabet `.A-Za-z0-9+`, 24-bit LSB-first, no `=`). Byte-for-byte self-check round-trip: **exact** (`17,545 == 17,545`).
  - Layer 4 (`VstW`/`CcnK`/`FBCh`, `176` bytes): `VstW` (`0..16`), `CcnK` (`16..24`, `u32 BE byteSize = 13,049` = `total_len - 24`), `FBCh` (`24..176`, `Atb5` v5.0.1, `u32 BE chunkSize at 172 = 12,897` = `total_len - 176`).
  - Layer 5 (`ValueTree` @ offset `176`): Root `'State'` with `3` properties: `PresetData` (`val_len = 12,608` -> `1 + 12,606 + 1`), `Panels` (`81` bytes), `GuiScale` (`105` bytes), `numChildren = 0`.
  - Layer 6 (`FBCh` trailer, `60` bytes): `8` zero bytes + `JUCEPrivateData` `ValueTree` (`29` bytes: `Bypass` raw `0x03` = `varMarker_BoolFalse` -> `Bypass=0`) + `u64 LE (29)` + `b"JUCEPrivateData"`.
- **Real `A -> B` Switch & `> 65,535` Bytes Proof (`Default` -> `OR-120` v2):**
  - `A1` (`Default.at5p`): `rms = 0.254809`
  - `B_ref` (`Creep - Clean.at5p` v2, unpadded, `StompA1 Bypass=1`): `rms = 0.670541`
  - `A2` (switched back): `rms = 0.254809` (`max_abs_diff vs A1 = 1.4e-05`)
  - `B_comment` (`72,549` bytes UTF-8 via `<!-- P*62000 -->`, `writeCompressedInt` `0x03`): `rms = 0.670541` (`diff vs A1 = 0.863065`, **`diff vs B_ref = 0.0`**)
  - `A3` (switched back): `rms = 0.254809` (`max_abs_diff vs A1 = 0.0`)
  - `B_meta` (`72,540` bytes UTF-8 via `<MetaInfo Description="Z"*62000/>`): `rms = 0.670541` (`diff vs A1 = 0.863065`, **`diff vs B_ref = 0.0`**)
  - UTF-8 `PresetName="Café — Crème 日本語"` (`16` chars / `26` UTF-8 bytes) round-tripped back from `plugin.raw_state` **exact** (`exact_match = true`); `PresetPath=""` created `0` stray files in `Presets/`.
- **Linear `Version="2"` `<Studio>` Control Matrix (`100` attributes: `Cab1_*`/`Cab2_*`/`Cab3_*`, NO `MasterLevel`):**
  - Stripping all `Studio_*` attrs from `<CabA>` and all `Mic*Level`/`Mic*Mute`/`Mic*Pan`/`Room*` attrs from `<Cab>` proves `<Studio>` controls DSP linearly:

| `<Studio>` Setting (`AmpA Bypass=1`) | L RMS (dBFS) | R RMS (dBFS) | Verified Behavior |
| :--- | :---: | :---: | :--- |
| `Cab1_Mic1_Level="0"`, `Cab1_Mic1_Pan="0.5"` | `-24.453` | `-17.296` | `Pan="0.5"` skewed right (`+7.16 dB` R > L) |
| `Cab1_Mic1_Level="-20"`, `Cab1_Mic1_Pan="0.5"` | `-44.453` | `-37.296` | **Exact `-20.000 dB` attenuation on both channels** |
| **`Cab1_Mic1_Pan="0"`** (`Level="0"`) | **`-19.938`** | **`-19.938`** | **Exact Center** (`Cab1_Mic1_Pan` scale is **`[-1.0, +1.0]`**) |
| `Cab1_Mic1_Pan="1"` (`Level="0"`) | `-240.0` | `-15.422` | Hard Right (`+4.52 dB` pan law on R) |
| `Cab1_Mic2_Mute="0"` (Mic1 muted, Pan=`0.5`) | `-20.437` | `-13.280` | Mic2 active; `Mic2_Mute="1"` -> `-240.0 / -240.0 dBFS` |
| `Cab1_Room_Mute="0"` (Mic1/2 muted, `Room_Level="0"`) | `-18.348` | `-21.513` | Room bus active via `<Studio>` alone |
| `DI_Mute="0"` (Cab1 Bus muted, `DI_Pan="0.5"`) | `-16.498` | `-16.498` | Exact center (`DI_Pan` scale is **`[0.0, 1.0]`**); `DI_Mute="1"` -> `-240.0 / -240.0 dBFS` |

### Gate 0.2 — Settle Mechanism, `raw_state` Timing & Demo-Hiss Canary
- **Why Polling `plugin.raw_state` Fails & Why Early Probing False-Converges:**
  - In `Default -> Appetite` and `Appetite -> Metal`, `cp.parse_raw_state(bytes(plugin.raw_state))` already returned the **new** `PresetName` in **`0.0228 s` / `0.0222 s`**, while the DSP audio engine only swaps asynchronously on the Windows message loop (`PeekMessageW`/`DispatchMessageW`).
  - Cold load starts unsettled (`rms = 0.001039` -> `0.254809` after `0.52 s` Win32 pump).
  - Without Win32 message pumping, `time.sleep(0.5/1.0/2.0)` and `silent_convergence` stayed stuck on `Metal Flag` (`rms = 0.459399`).
  - Probing before `1.0 s` false-converged on the **old** preset (`0.46 s`, `rms = 0.2433` instead of `0.3687`).
- **10-Reload Strategy Matrix Results:**

| Strategy | Presets Tested | Pass Rate | Drops (`rms < 0.002`) | Mean / Max Settle |
| :--- | :--- | :---: | :---: | :---: |
| `no_settle` | Default, Appetite, Metal Flag, Late Night | **1/10** | 0 | `0.010 s` / `0.011 s` |
| `sleep_0.5` / `1.0` / `2.0` | same 4 | **3/10** | 0 | `0.51–2.01 s` |
| `silent_convergence` (no Win32) | same 4 | **4/10** | 0 | `7.233 s` / `8.007 s` |
| `win32_pump_1.0` / `2.0` | Default, Appetite, Metal Flag, Creep Dist | **9/10** | 0 | `1.02–2.02 s` |
| **`win32_pump(>=1.5s) + silent_conv(tol=1e-4)`** | **4 Dry stateless (`Default`, `Appetite`, `MetalNoGate`, `CreepDistNoRev`)** | **10/10** | **0** | **`~1.6–1.8 s`** |

- **Demo-Hiss Canary (`15–20 s` across 19 presets + `12 s` across 8 diverse paid amps):**
  - Tested 19 presets (`Default`, `CS`, `Limp bizkit - Heavy.at5p`, `Creep`, `Brian May`, `Dimebag`, `Fender 1/2`, `Fulltone`, `Jimi Hendrix`, `Mesa Boogie 2`, `Joe Satriani`, `Slash`, `SVX`, `MAX`) plus 8 isolated paid amps (`American Clean MKIII`, `Metal Lead W`, `V3M`, `MAZ 18 Jr`, `'65 Princeton`, `'53 Bassman`, `SLO 100`, `VHandcraft 4`) with all gates/stomps bypassed: **`0` white-noise bursts** detected (`max_flat = 0.0`, quiet floors down to `-240.0 dBFS`, residual amp/reverb hum `-39.9` to `-45.6 dBFS` with `flatness = 0.0`). On unprivileged user machines, keeping `>= 2.0 s` silence flush before measuring `peak > -45 dBFS` + Wiener flatness `> 0.6` prevents reverb tails from causing false positives.

### Gate 0.3 — Windows DLL Teardown Deadlock
| Mode | Load Wall Time | Teardown Time | Return Code | Zombie `python.exe` |
| :--- | :---: | :---: | :---: | :---: |
| `os_exit` + Job Object (Trial 1) | `17.70 s` | **`0.1352 s`** | `0` | `0` |
| `os_exit` + Job Object (Trial 2) | `47.06 s` | **`0.1248 s`** | `0` | `0` |
| `wait_for_job_kill` (close Job handle) | `21.58 s` | **`0.0025 s`** | `0` | `0` |
| `normal_exit` (`sys.exit(0)`) | `16.43 s` | `12.0357 s` | `0` | `0` |
| `del plugin; gc.collect()` + Win32 pump | `23.37 s` | `21.8755 s` | `0` | `0` |

### Gate 0.4 — Live Auto-Reflection, Container Contract & `LargePedal="1"`
- **Auto-Reflection Across All Container Types (`Stomp0..N` attribute naming):**
  - `<AmpA Model="8fe96936-..."><Amp/></AmpA>` -> `Sensitivity_JCM800AT4`, `Presence_JCM800AT4`, `Bass_JCM800AT4`, `Middle_JCM800AT4`, `Treble_JCM800AT4`, `Master_JCM800AT4`, `PreAmp_JCM800AT4`.
  - `<AmpA Model="6e8690b3-..."/>` (no `<Amp/>` child) -> `FAC`, `EQHz`, `EQKhz`, `HFDrive`, `Gain`.
  - `<StompA1 Stomp0="5e65abef-..."><Slot0/></StompA1>` -> `Bypass`, `Drive`, `Volume`, `Tone`.
  - `<LoopFxA Stomp0="59ab0817-..."><Slot0/></LoopFxA>` -> `Bypass`, `DecayTime`, `Density`, `Color`, `Mix`, `OutLevel`.
  - `<RackA Stomp0="1189979a-..."><Slot0/></RackA>` -> `Bypass`, `Mode`, `DelayTime`, `Feedback`, `Filter`, `Mix`, `OutLevel`, `BPMSync`, `BPMMeter`.
  - `<StompStereo Stomp0="bc6a9f33-..."><Slot0/></StompStereo>` -> `Bypass`, `Rate`, `Depth`, `Level`, `BPMSync`, `BPMMeter`.
  - `<RackMaster Stomp0="719106ad-..."><Slot0/></RackMaster>` -> `Bypass`, `Output`, `PealReduction`, `LimitOnOff` *(using `Rack0=` fails silently; `Stomp0=` is mandatory)*.
  - `<CabA CabModel="7c0b8ce1-..."><Cab/></CabA>` -> all `34` `<Cab>` attributes populated with defaults.
- **`LargePedal="1"` & `Chain11` vs `Chain22`:**
  - `BigPig` (`58dbec22-...`) in `StompA1`: **`Slot0` vs `Slot5` audio is bit-identical (`max_abs_diff = 0.0`, both `rms = 0.586881`)**; `Slot0` + `Slot1` coexist cleanly; `10 Band Graphic` works in `Slot5`.
  - `BigPig` in `StompStereo Slot2`: read-back populates `Slot2`, **but audio is bypassed/unprocessed (`rms_on = 0.603658`, `rms_off = 0.603658`, `rms_diff = 0.0`)** — mono pedals do not process in `StompStereo`.
  - `Chain11` (A muted, B active): **`-240.0 dBFS`**; `Chain22`: **`-10.98 dBFS`**.

### Gate 0.5 — Buffer Contract, Input Calibration, Latency, Flush & LFO
- **Buffer Contract (`440 Hz` `-18 dBFS` sine):**
  - `Chain11`: `(N,)` = `-29.749 dBFS`, `(1, N)` = `-29.719 dBFS` (`+0.03 dB`), `(2, N)` dual-mono = `-29.749 / -28.653 dBFS`, `(2, N)` left-only = `-35.722 dBFS` (`-5.973 dB`), `(2, N)` right-only = `-35.750 dBFS` (`-6.001 dB`).
  - `Chain22`: `(N,)` / `(1, N)` match dual-mono L; left-only drops `-4.960 dB` (`-31.678` / `-32.226`), right-only asymmetric (`-31.752` L / `-26.585` R).
- **440 Hz Input Calibration (`Input="1"`, `cab_bypass_1`):**
  - `-40` to `-28 dBFS` peak: linear (`gain = -0.32 dB`, `THD = 0.0038–0.0040%`).
  - `-12 dBFS` peak: `THD = 0.3934%`, `gain = -0.473 dB`.
  - `-6 dBFS` peak: `THD = 6.4646%`, `gain = -1.440 dB` *(~1 dB compression point)*.
  - `-3 dBFS` peak: `THD = 18.3531%`, `gain = -3.534 dB`.
- **Isolated Amp vs Cab Latency (`reported_latency_samples = 7` in ALL modes):**
  - `all_bypass`: onset = `7`, peak = `7` samples (`0.159 ms` @ 44.1 kHz, `0.146 ms` @ 48 kHz).
  - `amp_only` (`AmpOversampling=1` and `0` identical): onset = `8` samples, peak = `14` (`0.317 ms`) @ 44.1 kHz / `21` (`0.438 ms`) @ 48 kHz.
  - `cab_only` (`CabResolution=High` and `Low` identical): onset = `14` (`44.1k`) / `15` (`48k`), peak = `23` (`0.522 ms`) @ 44.1 kHz / `25` (`0.521 ms`) @ 48 kHz.
  - Combined `Amp + Cab`: onset = `17`, peak = `25` (`44.1k`) / `27` (`48k`).
- **Flush & Free-Running LFO:**
  - `reset=False` on `Efx.at5p` leaves `-15.46 dB` at `0.4–0.5 s` and `-28.31 dB` at `1.4–1.5 s`. `reset=True` drops `0.0–0.1 s` to `-193.89 dB` and `0.2–0.3 s` to **`-240.0 dB`**.
  - `Late Night` Chorus LFO does NOT reset on `reset=True` (`max_abs_diff = 1.014`, 2.5s 1/3-oct diff `4.728 dB`) or `raw_state` reload (`max_abs_diff = 0.661`, 2.5s 1/3-oct diff `1.739 dB`).

### Gate 0.6 — VIR Grid Quantum, Dual-Mic Phase Delay & Cepstrum
- **Clean Impulse Sweep (`4x12 Brit 8000`, `Version="2"`, repeat `max_abs_diff = 0.00000000`):**
  - `Mic0XAxis`, `Mic0YAxis`, `Mic0Distance`: continuous interpolation down to `0.005` (`X`: `1.25e-5` per `0.005`; `Distance`: `1.68e-5` per `0.005`; `Y`: `1.927e-4` off center `0->0.005`, then `~3.2e-6` per `0.005`).
  - `Mic0Angle`: **strictly binary `{0, 1}`** (`0.0..0.5` -> `"0"`, `0.0` diff; `1.0` -> `"1"`, `7.609e-4` diff).
- **Distance Lag Across 2 Cabs & Dual-Mic Cepstrum:**
  - `4x12 Brit 8000` (`Mic0Distance` `0.0 -> 1.0`): `+1` sample int / `+0.611` sub-sample (`+0.0139 ms`, `xcorr_norm` `1.0 -> 0.9422`).
  - `4x12 PPC 412` (`Mic0Distance` `0.0 -> 1.0`): `0..1` sample integer lag across `0.0, 0.25, 0.5, 1.0`.
  - Dual-mic (`Mic0` at `0.0` + `Mic1` at `0.5`, equal level): `300 Hz–5 kHz` spectral dynamic range `56.22 dB` (`Mic1Phase=0`) vs `67.35 dB` (`Mic1Phase=1`). Real cepstrum in `0.15–3.0 ms`: single-mic baseline already peaks at `0.15283` (`0.2041 ms`), shifting to `0.12818` (`0.3855 ms`) at `Phase=0` and `0.16880` (`0.2041 ms`) at `Phase=1` — confirming Stage 2 comb detection must evaluate **delta vs single-mic baseline**.

### Gate 0.7 — `Presets.db` Schema, Auto-Indexing & Non-Duplicate UPSERT
- **Lookup Table IDs Observed:** `pXcATInstrument` (`1=None`, `2=Electric Guitar`, `3=Acoustic Guitar`, `4=Electric Bass`, `5=Acoustic Bass`, `6=Other`); `pXcATInstrumentsType` (`1=None`, `2=Solid Body`, ...); `pXcATPickupType` (`1=None`, `3=S-S-S (Str.)`, `4=H-H (LP)`, ...); `pXcPickupPositions` (`1=None`, `7=Bridge`, ...); `pXcATSoundCharacters` (`1=None`, `2=Clean`, `3=Crunch`, `4=Hi-Gain`, ...); `pXcGenre` (`1=None`, ...); `pXcSongStructureElements` (`1=None`, ...).
- **Boot Auto-Indexing vs Non-Duplicate `UPSERT`:**
  - Dropping an unindexed `.at5p` caused `AmpliTube 5.exe` to auto-insert row `Id=1914197` on boot (`2,694 -> 2,695`).
  - Pre-inserting via `db_sync.py` transactional `UPSERT` (`BEGIN IMMEDIATE`, `timeout=2.0`, Windows backslash `OriginalFileName`/`FileFolder`, `ATInstrument=2`, lookup defaults `=1`) created `Id=1922280` (`1` row). After launching and closing `AmpliTube 5.exe` (`18 s` scan), **`post_boot_row_count = 1`** (`Id=1922280` preserved intact, **`zero_duplicates = true`**).
  - Open-app concurrency: `SELECT` and `BEGIN IMMEDIATE; ROLLBACK;` succeeded in `0.0003 s` (no persistent lock held after boot scan). Note `taskkill /IM "AmpliTube 5.exe"` requires `/F` if closing headlessly.

---

## Auditoria Adversarial da Fase 0 (Protocolo Anti-Atalho)

Durante a revisão cética da primeira bateria da Fase 0, 6 falhas potenciais foram identificadas e corrigidas empiricamente nesta entrega:
1. **Falsa prova de troca `> 65,535 B`:** A checagem anterior havia medido `out_v2_big` após `out_v2_a` sobre o mesmo preset base. Corrigido com troca real `Preset A (Default, 0.254809) -> Preset B >72 KB (OR-120, 0.670541) -> A -> B`, validando tanto comentário XML (`72,549 B`) quanto `MetaInfo Description` (`72,540 B`) com `diff = 0.0` contra `B` sem padding.
2. **Escala assimétrica de Pan em `<Studio>` `Version="2"`:** Testar apenas `Level` e `Mute` ocultaria a diferença de escala de Pan. A matriz linear revelou que `Cab1_Mic1_Pan` opera em **`[-1.0, +1.0]` (`0.0` = centro)**, enquanto `DI_Pan`/`Cab1_Bus_Pan`/`OutputPan` operam em **`[0.0, 1.0]` (`0.5` = centro)**.
3. **Ilusão de polling de `raw_state` como sinal de settle:** Medição em janela de `40–50 ms` provou que `plugin.raw_state` atualiza o nome do preset em **`~22 ms`**, muito antes do swap DSP na fila Win32 — tornando obrigatório o mínimo de `1.5 s` de bomba Win32 antes da checagem de convergência.
4. **Cobertura parcial de containers e `LargePedal` em `StompStereo`:** Testar apenas `StompA1`/`CabA` ocultava `StompStereo`, `LoopFxA` e `RackA`. Todos usam `Stomp0..N`, `BigPig` é bit-idêntico em `StompA1` `Slot0` vs `Slot5` (`diff = 0.0`), mas é **ignorado em `StompStereo Slot2`** (`rms_diff = 0.0`).
5. **Latência acoplada e cepstrum absoluto no VIR:** Separar `Amp` vs `Cab` mostrou exatamente onde ocorre cada atraso (`Amp`: `8` onset / `14–21` pico; `Cab`: `14–15` onset / `23–25` pico, independentes de `OS` e `CabResolution`). Além disso, o cepstrum de single-mic já apresenta pico em `0.204 ms` (`0.1528`), exigindo baseline relativo no Stage 2.
6. **Persistência de `UPSERT` no `Presets.db` após reboot do `AmpliTube 5.exe`:** Confirmado empiricamente que o scanner de boot do `AmpliTube 5.exe` respeita `OriginalFileName` normalizado e mantém `1` única linha (`Id=1922280`, `zero_duplicates = true`).
