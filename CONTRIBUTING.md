# Contributing to Mantik Industrial PPE

Keep changes within factories, construction sites, industrial workshops, warehouses and industrial areas. The single approved checkpoint is `Model/ppe.pt`; do not add alternative loaders, downloads or production demo detections. Preserve the fixed MANTIK Navy + Gold tokens in `frontend/src/theme/mantik.css`.

Report reproducible issues in [this repository](https://github.com/DevMagdi/Nexora---PPE/issues). Do not include real credentials, model artifacts, site databases or identifying evidence images in public reports.

Before submitting a pull request, run the pipeline. Every check is defined once, in
`scripts/ci.sh`, and CI calls the same stages without restating a check, a path list or a flag.
The workflow still owns the toolchain (python and node versions, caches), the artifact paths it
uploads, and the PostgreSQL service:

```bash
scripts/ci.sh              # every stage, in the order CI runs them
scripts/ci.sh backend      # one stage
```

The `postgres` stage needs `TEST_DATABASE_URL` pointing at an empty PostgreSQL database; it
applies the migrations from scratch and runs the suite against them.

Add regression tests for behavior changes. Browser fixtures and synthetic detectors must remain test-only and must never be reported as genuine-model accuracy. Explain schema migrations, data deletion, model-contract changes and deployment limitations in the PR. The industrial CI workflow repeats these checks.

Follow the [Code of Conduct](CODE_OF_CONDUCT.md). For vulnerabilities use the private reporting guidance in [SECURITY.md](SECURITY.md), not a public issue containing secrets.
