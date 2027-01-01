## Summary

Describe what changed and why.

## Verification

- [ ] Backend tests run (`pytest backend/tests -q`)
- [ ] Frontend lint + build run (`npm run lint && npm run build`)
- [ ] `scripts/check_migrations.py` passes (if schema changed)
- [ ] `benchmarks/attackbench/run_attackbench.py` and `run_detection_bench.py` pass (if rules/graph changed)
- [ ] `scripts/secret_scan.py` clean
- [ ] Docs updated for behavior / API / config changes
- [ ] No fabricated claims, no unverified benchmarks marked as verified

## Security review notes

Describe authZ/tenant-isolation, input-validation, secret-handling or evidence-integrity implications.
