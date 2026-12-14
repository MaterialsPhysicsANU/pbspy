"""
Utilities for PBS job submission and output retrieval.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, Self, TypeAlias

from pbspy._backend import Backend
from pbspy._local_backend import LocalBackend
from pbspy._pbs_core import JobNotVisibleError, QStatError, pbs_get_states, try_get_exit_code

# Shared LocalBackend instance so all locally-submitted jobs are grouped together
# when calling Job.wait_all() / Job.result_all(), restoring concurrent polling.
_DEFAULT_LOCAL_BACKEND = LocalBackend()

__all__ = [
    "JobDescription",
    "Job",
    "JobResult",
    "QueueLimits",
    "QueueLimitsMap",
    "ChargeModel",
    "Backend",
    "LocalBackend",
    "QStatError",
    "JobNotVisibleError",
    "pbs_get_states",
    "try_get_exit_code",
    "gadi",
]


@dataclass
class JobResult:
    """
    The result (stdout, stderr, etc.) of a completed PBS job.
    """

    exit_code: int | None = None
    """The exit code of the job if it could be determined, ``None`` otherwise.

    It is negative when PBS ended the job itself, e.g. -29 for exceeding its walltime.
    """

    output: str = ""
    """The job output (stdout).

    PBS stats are separated from the job output into ``stats``.
    """

    error: str = ""
    """The job error (stderr)."""

    stats: dict[str, str] | None = None
    """PBS stats extracted from the job output."""


@dataclass(kw_only=True)
class Job:
    """A PBS job."""

    job_name: str | None = None
    """The job name."""

    job_id: str
    """The job identifier."""

    description: str | None = None
    """A description of the job. Unused by PBS."""

    backend: Backend = field(default=_DEFAULT_LOCAL_BACKEND, repr=False, compare=False)
    """The backend used to submit and track this job."""

    output_path: str | None = None
    """Custom path for the job's stdout output file (``#PBS -o``), if any."""

    error_path: str | None = None
    """Custom path for the job's stderr error file (``#PBS -e``), if any."""

    def wait(self) -> None:
        """
        Wait for the job to complete.
        """
        self.backend.wait([self])

    def result(self) -> JobResult:
        """
        Waits for the job to complete and returns the result.
        """
        self.wait()
        return self.backend.get_result(self)

    def cancel(self) -> None:
        """Cancel (``qdel``) this job."""
        self.backend.delete([self.job_id])

    @staticmethod
    def wait_all(jobs: list[Job], on_update: Callable[[str, str | None], None] | None = None) -> None:
        """
        Waits for multiple jobs to complete.

        :param jobs: The jobs to wait for.
        :param on_update: Optional callback ``(job_id, state)`` with the first
            state of each job and on each status change. *state* is ``None``
            when the job has finished.
        """
        if not jobs:
            return
        # Group by backend so each backend can wait for its own jobs efficiently
        _wait_all_grouped(jobs, on_update)

    @staticmethod
    def result_all(jobs: list[Job]) -> list[JobResult]:
        """
        Waits for multiple jobs to complete and returns their results.
        """
        Job.wait_all(jobs)
        return [job.backend.get_result(job) for job in jobs]


def _wait_all_grouped(jobs: list[Job], on_update: Callable[[str, str | None], None] | None) -> None:
    """Group jobs by backend identity and wait per group."""
    groups: dict[int, tuple[Backend, list[Job]]] = {}
    for job in jobs:
        bid = id(job.backend)
        if bid not in groups:
            groups[bid] = (job.backend, [])
        groups[bid][1].append(job)
    for backend, group in groups.values():
        backend.wait(group, on_update)


@dataclass(kw_only=True)
class QueueLimits:
    """Represents the resource limits of a queue."""

    cpus_per_node: int
    """The number of CPUs per node."""

    max_mem_per_node: int
    """The maximum memory per node (in GB)."""

    max_jobfs_per_node: int
    """The maximum JOBFS per node (in GB)."""


QueueLimitsMap: TypeAlias = dict[str, QueueLimits]
"""
A map of queue names to queue limits.
"""


class ChargeModel(Protocol):
    """How a site charges for jobs, for sites that do."""

    def service_units(self, queue: str, ncpus: int, mem: float, hours: float) -> float:
        """
        Return the service units (SU) a job is charged.

        :param queue: The queue the job runs in.
        :param ncpus: The number of CPUs requested.
        :param mem: The memory requested (in GB).
        :param hours: The walltime used, or the walltime requested for the most the job can be charged.
        """
        ...


@dataclass(kw_only=True)
class JobDescription:
    """A description of a PBS job for submission."""

    name: str | None = None
    """The job name.

    Note that PBS systems have constraints on valid job names.
    A job will be rejected if the name is not valid.
    """

    description: str | None = None
    """A description of the job. Unused by PBS."""

    commands: list[str | list[str]] = field(default_factory=list)
    """A list of commands to be executed in the job."""

    project: str | None = None
    """The project under which to run the job."""

    queue: str | None = None
    """The name of the queue to submit the job to."""

    ncpus: int | None = None
    """The number of CPUs required for the job."""

    mem: str | None = None
    """The amount of memory required for the job. Example: ``100GB``"""

    jobfs: str | None = None
    """The amount of job file system space required for the job. Example: ``1GB``."""

    walltime: str | None = None
    """The maximum walltime for the job. Example: ``00:05:00``."""

    storage: str | None = None
    """The storage requirements for the job. Example: ``gdata/ab01+scratch/ab01``.

    On Gadi, :func:`pbspy.gadi.storage_for` determines this from paths.
    """

    wd: bool = True
    """A flag indicating whether the working directory should be used."""

    afterok: list[Job] = field(default_factory=list)
    """A list of jobs that this job depends on."""

    output_path: str | None = None
    """Path for the job's stdout output file. Example: ``/scratch/project/job.out``"""

    error_path: str | None = None
    """Path for the job's stderr error file. Example: ``/scratch/project/job.err``"""

    @classmethod
    def from_nodes(cls, nnodes: int, queue: str, queue_limits: QueueLimits, **kwargs: Any) -> JobDescription:
        """
        Creates a job description that uses all available resources for some number of nodes.
        """
        kwargs["ncpus"] = nnodes * queue_limits.cpus_per_node
        if "mem" not in kwargs:
            kwargs["mem"] = f"{nnodes * queue_limits.max_mem_per_node}GB"
        if "jobfs" not in kwargs:
            kwargs["jobfs"] = f"{nnodes * queue_limits.max_jobfs_per_node}GB"
        return cls(queue=queue, **kwargs)

    def add_command(self, command: str | list[str]) -> Self:
        """
        Adds a command to the list of commands for the job.
        """
        self.commands.append(command)
        return self

    def add_commands(self, commands: list[str | list[str]]) -> Self:
        """
        Adds a list of commands to the job.
        """
        for command in commands:
            self.add_command(command)
        return self

    def script(self) -> str:
        """
        Generate a PBS job script based on job description.
        """
        from pbspy._pbs_core import format_job_script

        return format_job_script(
            name=self.name,
            project=self.project,
            queue=self.queue,
            ncpus=self.ncpus,
            mem=self.mem,
            jobfs=self.jobfs,
            walltime=self.walltime,
            storage=self.storage,
            wd=self.wd,
            output_path=self.output_path,
            error_path=self.error_path,
            afterok_ids=[job.job_id for job in self.afterok],
            commands=self.commands,
        )

    def submit(self, backend: Backend | None = None) -> Job:
        """
        Submits the job to the PBS queue.

        Args:
            backend: The backend to use for submission.  Defaults to
                :class:`~pbspy.LocalBackend` (runs ``qsub`` locally).
        """
        if backend is None:
            backend = _DEFAULT_LOCAL_BACKEND

        job_script = self.script()
        job_id, job_name = backend.submit(job_script, self.name)

        if self.name is None:
            self.name = job_name

        return Job(
            job_name=job_name,
            job_id=job_id,
            description=self.description,
            backend=backend,
            output_path=self.output_path,
            error_path=self.error_path,
        )
