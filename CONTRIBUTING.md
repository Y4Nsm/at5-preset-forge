# Contributing to at5-preset-forge

Thank you for contributing to `at5-preset-forge`!

## Development Setup

```bash
python -m pip install -e ".[dev]"
# Optional: include Pedalboard for local live VST3 tests
python -m pip install -e ".[dev,render]"
```

## Mandatory Checks

Every pull request must pass all offline checks cleanly:

```bash
ruff check at5_forge tests
mypy at5_forge
pytest -m "not vst3" -v
```

### Architecture & Style Rules
1. **350 LOC Soft Cap:** Keep every Python module under `at5_forge/` `<= 350` lines (split cohesive subpackages rather than creating God modules). Enforced automatically by `tests/test_hygiene.py`.
2. **Typed Python >= 3.11:** Strict `mypy` type annotations (`disallow_untyped_defs = true`).
3. **Zero Static IK GUIDs / Zero Local Paths:** Only `EMPTY_SLOT_GUID` is permitted inside `at5_forge/`; test fixtures must use synthetic `00000000-...` GUIDs. Never commit `.at5p`, `.at4p`, `.wav`, `.flac`, `.pak`, `.cry`, `Presets.db`, `inventory.json`, `.forge-history/`, or `dist/`.
4. **Live VST3 Isolation:** Gate tests touching `AmpliTube 5.vst3` behind `@pytest.mark.vst3` and execute all VST3 loading inside `WorkerJob` (`os._exit(0)`), never inside the `pytest` process directly.
5. **Wheel Packaging Test:** Verify non-editable wheel installation outside the repository root before tagging a release (`python -m build && twine check dist/*`).
