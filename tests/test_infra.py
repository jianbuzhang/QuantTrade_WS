from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def test_compose_defines_bff_and_monitoring() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert {"bff", "prometheus", "grafana"} <= set(services)
    assert "8000:8000" in services["bff"]["ports"]
    assert "9090:9090" in services["prometheus"]["ports"]
    assert "3000:3000" in services["grafana"]["ports"]
    assert "/app/data" in services["bff"]["volumes"][0]
    assert services["bff"]["healthcheck"]["test"]
    assert "qt_data" in compose["volumes"]


def test_dockerfile_runs_external_uvicorn_and_healthcheck() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert 'CMD ["uvicorn", "server.main:app", "--host", "0.0.0.0"' in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "USER app" in dockerfile
    assert "QT_DB_PATH=/app/data/qt_console.sqlite3" in dockerfile


def test_ci_workflow_covers_quality_and_e2e() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    assert {"backend", "frontend", "docker"} <= set(jobs)
    backend = str(jobs["backend"])
    for tool in ("ruff", "black", "mypy", "pytest"):
        assert tool in backend
    assert "vitest" in str(jobs["frontend"]) and "playwright" in str(jobs["frontend"])


def test_precommit_hooks_configured() -> None:
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = {hook["id"] for repo in config["repos"] for hook in repo["hooks"]}
    assert {"ruff", "black", "tasklist-consistency"} <= hooks
