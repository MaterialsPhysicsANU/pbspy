"""The charge model, against what Gadi has charged for jobs."""

from __future__ import annotations

import pytest

from pbspy import ChargeModel
from pbspy.gadi import gadi_charges, gadi_queue_limits


@pytest.mark.parametrize(
    ("queue", "ncpus", "mem", "seconds", "service_units"),
    [
        # charged by memory
        ("normal", 8, 48, 139, 0.93),
        ("copyq", 1, 8, 2679, 2.98),
        ("normalsr", 10, 140, 1875, 29.17),
        ("normalsr", 24, 144, 5473, 87.57),
        ("normalbw", 84, 768, 3645, 108.0),
        ("gpuvolta", 12, 380, 18000, 716.23),  # from NCI's Job Cost Examples
        # charged by CPUs
        ("normal", 4, 16, 1224, 2.72),
        ("normalsr", 104, 510, 108, 6.24),
        ("normalsr", 48, 235, 7312, 194.99),
        ("normalbw", 28, 250, 492, 4.78),
    ],
)
def test_service_units_match_charged_jobs(
    queue: str, ncpus: int, mem: float, seconds: int, service_units: float
) -> None:
    charged = gadi_charges.service_units(queue, ncpus, mem, seconds / 3600)
    assert round(charged, 2) == service_units


def test_a_whole_node_is_charged_by_its_cpus() -> None:
    for queue in ("normal", "express", "hugemem", "megamem", "normalsl", "hugemembw", "normalsr", "expresssr"):
        limits = gadi_queue_limits[queue]
        assert (
            gadi_charges.rates[queue].charged_cpus(limits.cpus_per_node, limits.max_mem_per_node)
            == limits.cpus_per_node
        )


def test_every_gadi_queue_has_a_rate() -> None:
    charges: ChargeModel = gadi_charges
    assert all(charges.service_units(queue, 1, 1, 1) > 0 for queue in gadi_queue_limits)
    with pytest.raises(ValueError, match="no charge rate for queue 'nosuchq'"):
        charges.service_units("nosuchq", 1, 1, 1)
