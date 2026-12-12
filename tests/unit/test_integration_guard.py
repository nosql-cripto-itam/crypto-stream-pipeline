"""La barrera de las pruebas de integración, probada sin ningún clúster."""

from __future__ import annotations

import pytest

from integration.conftest import TEST_ENV, TEST_HOSTS, require_test_cluster


def test_academic_cluster_name_aborts_the_whole_session():
    with pytest.raises(pytest.exit.Exception, match="se aborta antes de escribir"):
        require_test_cluster("cb-cluster")  # nombre del clúster académico (compose.yaml)


def test_only_the_disposable_cluster_passes():
    require_test_cluster("cb-test-cluster")


def test_test_environment_never_points_at_academic_ports():
    assert TEST_HOSTS == "127.0.0.1:19141"
    assert TEST_ENV["CB_CASSANDRA_HOSTS"] == TEST_HOSTS
    assert all(port not in TEST_HOSTS for port in ("19041", "19042", "19043"))
