"""Tests for Cloud-Native Infra parser (`InfraParser`: Ansible, Helm, kubectl)."""

from __future__ import annotations

import time
from pathlib import Path

from ci_triage.cleaner import clean_log
from ci_triage.parsers.infra_parser import InfraParser

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "infra"


def test_ansible_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "ansible_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="ansible_fail.log")
    parser = InfraParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 3
    assert all(it.framework == "ansible" for it in items)

    f1, f2, f3 = items
    assert f1.target == "[web-03] Install nginx TLS config"
    assert "/etc/nginx/tls" in f1.message
    assert f1.error_type == "AnsibleTaskFailure"

    assert f2.target == "[web-04] Reload worker daemon"
    assert f2.error_type == "AnsibleUnreachable"

    assert f3.error_type == "AnsibleSyntaxError"
    assert f3.location is not None
    assert f3.location.file == "roles/web/tasks/main.yml"
    assert f3.location.line == 42
    assert f3.location.column == 7


def test_helm_kubectl_dirty_fixture() -> None:
    raw = (FIXTURES_DIR / "helm_k8s_fail.log").read_bytes()
    assert len(raw.splitlines()) >= 3000

    log = clean_log(raw, source="helm_k8s_fail.log")
    parser = InfraParser()
    assert parser.detect(log) >= 0.9

    items = parser.parse(log, max_context=6)
    assert len(items) == 4

    h1, h2, k1, k2 = items
    assert h1.framework == "helm"
    assert h1.location is not None
    assert h1.location.file == "api/templates/deployment.yaml"
    assert h1.location.line == 42
    assert h1.location.column == 15

    assert h2.framework == "helm"
    assert h2.error_type == "HelmUpgradeFailed"
    assert h2.location is not None
    assert h2.location.file == "api/templates/service.yaml"
    assert h2.location.line == 18

    assert k1.framework == "kubectl"
    assert k1.error_code == "Forbidden"
    assert k1.location is not None
    assert k1.location.file == "k8s/ingress.yaml"

    assert k2.framework == "kubectl"
    assert k2.error_type == "KubectlValidationError"
    assert k2.location is not None
    assert k2.location.file == "k8s/deploy.yaml"


def test_ansible_ignored_and_passing_logs() -> None:
    parser = InfraParser()
    ignored_log = clean_log(
        "TASK [Optional check]\n"
        'fatal: [web-01]: FAILED! => {"changed": false, "msg": "soft error"}\n'
        "...ignoring\n"
        "PLAY RECAP ****\n"
        "web-01 : ok=5 changed=0 unreachable=0 failed=0 skipped=0 rescued=0 ignored=1\n",
        source="ansible_ok.log",
    )
    assert parser.parse(ignored_log) == []


def test_infra_parser_redos_guard() -> None:
    parser = InfraParser()
    evil = "\n".join(
        [
            "fatal: [" + "a" * 5000 + "]: FAILED! => " + "{" * 3000,
            "Error: template: " + "x/" * 3000 + "a.yaml:1:1: boom",
            "Error from server (" + "X" * 4000 + "): boom",
        ]
    )
    log = clean_log(evil, source="evil_infra.log")
    t0 = time.perf_counter()
    parser.detect(log)
    parser.parse(log)
    assert (time.perf_counter() - t0) * 1000.0 < 100.0
