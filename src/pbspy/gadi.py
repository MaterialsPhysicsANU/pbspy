"""
Queue resource limits, charge rates and storage for the Gadi supercomputer (Australia).

See NCI's `Queue Limits <https://opus.nci.org.au/display/Help/Queue+Limits>`_
and `Job Cost Examples <https://opus.nci.org.au/display/Help/2.2+Job+Cost+Examples>`_.
"""

import os
from dataclasses import dataclass
from pathlib import PurePath

from pbspy import QueueLimits, QueueLimitsMap

__all__ = ["NciCharges", "NciRate", "gadi_charges", "gadi_queue_limits", "storage_for"]

gadi_queue_limits: QueueLimitsMap = {
    "normal": QueueLimits(cpus_per_node=48, max_mem_per_node=190, max_jobfs_per_node=400),
    "express": QueueLimits(cpus_per_node=48, max_mem_per_node=190, max_jobfs_per_node=400),
    "hugemem": QueueLimits(cpus_per_node=48, max_mem_per_node=1470, max_jobfs_per_node=1400),
    "megamem": QueueLimits(cpus_per_node=48, max_mem_per_node=2990, max_jobfs_per_node=1400),
    "gpuvolta": QueueLimits(cpus_per_node=12, max_mem_per_node=382, max_jobfs_per_node=400),
    "normalbw": QueueLimits(cpus_per_node=28, max_mem_per_node=256, max_jobfs_per_node=400),
    "expressbw": QueueLimits(cpus_per_node=28, max_mem_per_node=256, max_jobfs_per_node=400),
    "normalsl": QueueLimits(cpus_per_node=32, max_mem_per_node=192, max_jobfs_per_node=400),
    "hugemembw": QueueLimits(cpus_per_node=28, max_mem_per_node=1020, max_jobfs_per_node=390),
    "megamembw": QueueLimits(cpus_per_node=64, max_mem_per_node=3000, max_jobfs_per_node=800),
    "copyq": QueueLimits(cpus_per_node=1, max_mem_per_node=190, max_jobfs_per_node=200),
    "dgxa100": QueueLimits(cpus_per_node=16, max_mem_per_node=2000, max_jobfs_per_node=28000),
    "normalsr": QueueLimits(cpus_per_node=104, max_mem_per_node=500, max_jobfs_per_node=400),
    "expresssr": QueueLimits(cpus_per_node=104, max_mem_per_node=500, max_jobfs_per_node=400),
}


@dataclass(frozen=True)
class NciRate:
    """One queue's charge rate, as NCI charges: by CPUs, or by memory if that is larger."""

    su_per_cpu_hour: float
    """The service units (SU) charged for one CPU for one hour."""

    mem_per_charged_cpu: float
    """The memory charged as one CPU (in GB)."""

    def charged_cpus(self, ncpus: int, mem: float) -> float:
        """Return the larger of the CPUs requested and the CPUs *mem* (in GB) is charged as."""
        return max(float(ncpus), mem / self.mem_per_charged_cpu)

    def service_units(self, ncpus: int, mem: float, hours: float) -> float:
        """Return the service units (SU) a job is charged."""
        return self.charged_cpus(ncpus, mem) * hours * self.su_per_cpu_hour


@dataclass(frozen=True)
class NciCharges:
    """A :class:`~pbspy.ChargeModel` for NCI: a rate for each queue."""

    rates: dict[str, NciRate]

    def service_units(self, queue: str, ncpus: int, mem: float, hours: float) -> float:
        """
        Return the service units (SU) a job is charged.

        :raises ValueError: If *queue* has no rate.
        """
        if queue not in self.rates:
            raise ValueError(f"no charge rate for queue {queue!r}")
        return self.rates[queue].service_units(ncpus, mem, hours)


# mem_per_charged_cpu is 4, 5 and 9 for the nodes of normal, normalsr and normalbw, going by what jobs were charged.
# For the other queues it is a node's memory over its CPUs, as NCI documents, and may be a few percent out.
gadi_charges = NciCharges(
    {
        "normal": NciRate(2, 4),
        "express": NciRate(6, 4),
        "hugemem": NciRate(3, 1470 / 48),
        "megamem": NciRate(5, 2990 / 48),
        "gpuvolta": NciRate(3, 382 / 48),
        "normalbw": NciRate(1.25, 9),
        "expressbw": NciRate(3.75, 9),
        "normalsl": NciRate(1.5, 192 / 32),
        "hugemembw": NciRate(1.25, 1020 / 28),
        "megamembw": NciRate(1.25, 3000 / 32),
        "copyq": NciRate(2, 4),
        "dgxa100": NciRate(4.5, 2000 / 128),
        "normalsr": NciRate(2, 5),
        "expresssr": NciRate(6, 5),
    }
)


def storage_for(*paths: str | os.PathLike[str] | None, extra: str | None = None) -> str:
    """
    Return the :attr:`JobDescription.storage <pbspy.JobDescription.storage>` a job needs to use *paths*.

    A job only has the ``/g/data`` and ``/scratch`` directories of the projects it requests.
    Both a link and what it points to are included, but links inside a directory are not followed.

    >>> storage_for("/g/data/ab01/x/y", "/scratch/cd02/tmp", "/g/data/ab01/z")
    'gdata/ab01+scratch/cd02'

    :param paths: The paths the job uses. ``None`` and paths on other filesystems are ignored.
    :param extra: More storage to include, such as ``massdata/ab01``.
    """
    storage: dict[str, None] = {}  # ordered, without duplicates
    for path in paths:
        if not path:
            continue
        for location in (os.path.abspath(path), os.path.realpath(path)):
            match PurePath(location).parts:
                case (_, "g", "data", project, *_):
                    storage[f"gdata/{project}"] = None
                case (_, "scratch", project, *_):
                    storage[f"scratch/{project}"] = None
    if extra:
        storage.update(dict.fromkeys(extra.split("+")))
    return "+".join(storage)
