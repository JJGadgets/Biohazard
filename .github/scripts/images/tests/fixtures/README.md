# Test fixtures for the image build scripts

Synthetic material for `.github/scripts/images/tests/run_tests.py` only.
Nothing here is discovered by `validate.py`/`prepare.py` (they scan `kube/`
and `images/` only) and nothing here is built by CI.

- `upstream-demo/` — the ADR-0010 remote-Dockerfile mechanism pilot fixture:
  a schema-valid image dir whose upstream Dockerfile base is simulated by
  `remote/upstream-Dockerfile` (the `--fetch-override` test seam feeds it to
  `assemble_remote.py`/`sync_pins.py` offline). The lean-lsp-mcp restructuring
  assessment and the fallback rationale live in `docs/images.md`.
