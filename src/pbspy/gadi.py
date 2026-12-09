"""Queue resource limits and storage for the Gadi supercomputer (Australia)."""

import os
from pathlib import PurePath

from pbspy import QueueLimits, QueueLimitsMap

__all__ = ["gadi_queue_limits", "storage_for"]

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
