"""Unit tests for the v0.10.1 audit fixes in tooling scripts (no Docker, no network)."""

from __future__ import annotations

import json
import subprocess

import benchmarks.pg_colocated_bench as bench


def test_redact_cmd_masks_api_key_flag_value() -> None:
    red = bench.redact_cmd(["docker", "run", "--rm", "img", "--api-key", "at_live_secret_value_123"])
    assert "at_live_secret_value_123" not in red
    assert "--api-key ***" in red

    red_eq = bench.redact_cmd(["tool", "--api-key=at_live_secret_value_456"])
    assert "at_live_secret_value_456" not in red_eq
    assert "--api-key=***" in red_eq


def test_redact_cmd_masks_secret_env_and_database_url_but_not_benign_env() -> None:
    cmd = [
        "docker", "run", "-e", "POSTGRES_USER=postgres",
        "-e", "POSTGRES_PASSWORD=pg-secret-pw",
        "-e", "AEGISTRACE_DATABASE_URL=postgresql+psycopg://postgres:pw@db:5432/aegistrace",
        "-e", "AEGISTRACE_BOOTSTRAP_KEY=at_boot_secret",
        "-e", "AEGISTRACE_SIGNING_KEY_PATH=/keys/k.pem",
    ]
    red = bench.redact_cmd(cmd)
    for secret in ("pg-secret-pw", "postgres:pw@", "at_boot_secret"):
        assert secret not in red
    assert "POSTGRES_PASSWORD=***" in red
    assert "AEGISTRACE_DATABASE_URL=***" in red
    assert "AEGISTRACE_BOOTSTRAP_KEY=***" in red
    assert "POSTGRES_USER=postgres" in red
    assert "AEGISTRACE_SIGNING_KEY_PATH=/keys/k.pem" in red


def _fake_proc(cmd, check=True):
    return subprocess.CompletedProcess(cmd, 0, "", "")


def test_main_threads_workload_and_image_flags_and_never_persists_secrets(monkeypatch, tmp_path) -> None:
    calls: list[dict] = []

    def fake_run_once(cfg, run_id, api_image, db_image, key_mount, api_key, db_password, *,
                      workers, batches_per_worker, batch_size, keep, out_dir):
        calls.append({
            "cfg": cfg["name"], "api_image": api_image, "db_image": db_image,
            "api_key": api_key, "db_password": db_password, "workers": workers,
            "batches_per_worker": batches_per_worker, "batch_size": batch_size, "keep": keep,
        })
        return (
            {"errors": 0, "chain_valid_after": True, "audit_valid_after": True,
             "raw_events_checked": workers * batches_per_worker * batch_size},
            "aegis-bench-net-test",
            {"api_healthz_version": "0.10.1", "api_image_id": "sha256:" + "ab" * 32},
        )

    monkeypatch.setattr(bench, "run_once", fake_run_once)
    monkeypatch.setattr(bench, "sh", _fake_proc)

    out1 = tmp_path / "run1.json"
    rc = bench.main([
        "--out", str(out1), "--workers", "2", "--batches-per-worker", "3", "--batch-size", "5",
        "--db-image", "postgres:16.4", "--keep", "--api-key", "at_test_probe_key_xyz",
    ])
    assert rc == 0
    assert len(calls) == 2
    for call in calls:
        assert call["workers"] == 2 and call["batches_per_worker"] == 3 and call["batch_size"] == 5
        assert call["db_image"] == "postgres:16.4"
        assert call["keep"] is True
        assert call["api_key"] == "at_test_probe_key_xyz"
        assert len(call["db_password"]) >= 20  # per-run random, no hard-coded literal
    payload_text = out1.read_text(encoding="utf-8")
    payload = json.loads(payload_text)
    assert payload["probe"] == {"workers": 2, "batches_per_worker": 3, "batch_size": 5, "events": 30}
    assert payload["summary"]["ok"] is True
    assert payload["environment"]["db_image"] == "postgres:16.4"
    assert payload["environment"]["api_healthz_version"] == "0.10.1"
    assert payload["environment"]["api_image_id"].startswith("sha256:")
    assert any("0.10.1" in c for c in payload["caveats"])
    # no secrets persisted
    assert "at_test_probe_key_xyz" not in payload_text
    assert calls[0]["db_password"] not in payload_text

    # --api-key omitted -> random at_bench_ key generated and used for bootstrap + probe
    calls.clear()
    out2 = tmp_path / "run2.json"
    rc2 = bench.main(["--out", str(out2)])
    assert rc2 == 0
    assert calls[0]["api_key"].startswith("at_bench_") and len(calls[0]["api_key"]) > 20
    assert calls[0]["api_key"] not in out2.read_text(encoding="utf-8")
    assert json.loads(out2.read_text(encoding="utf-8"))["probe"]["events"] == 2400


def test_redact_cmd_on_empty_command() -> None:
    assert bench.redact_cmd([]) == ""
