# Tone Research — __PRESET_NAME__

## Target Reference & Musical Role
- **Preset Name:** `__PRESET_NAME__`
- **Preset Class:** `crunch`
- **Pickup Class:** `humbucker_paf`
- **Tuning Root (Hz):** `82.41` (E2 Standard)

## Signal Chain Intent (`single_chain_v1`)
- **Pre-Stomp:** Light overdrive trim or transparent boost + optional noise gate.
- **Amplifier:** Classic British crunch head driven at edge-of-breakup to medium crunch.
- **Cabinet & VIR:** 4x12 closed-back cab with close dynamic mic (`angle: 0`), optional secondary ribbon/condenser mic checked for phase/comb cancellation, and controlled room bus.
- **Post / Master:** Surgical post-cab EQ only if needed after locking VIR position.

## Verification Notes
- Run `at5-forge inventory search` to select verified local slugs before editing `03-at5-blueprint.yaml`.
- Run `at5-forge validate 03-at5-blueprint.yaml --json` before compiling or rendering.
