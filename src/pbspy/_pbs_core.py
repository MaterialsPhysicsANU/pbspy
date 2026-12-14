"""
Core PBS operations: qsub submission, qstat polling, and result file reading.

These functions are used by :class:`pbspy.LocalBackend` and are also available
to applications that need lower-level PBS state queries.
"""

from __future__ import annotations

import logging
import re
import shlex
import subprocess
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pbspy import Job, JobResult

__all__ = [
    "PBSRunner",
    "QStatError",
    "JobNotVisibleError",
    "pbs_submit",
    "pbs_wait_for_jobs",
    "pbs_get_result",
    "pbs_get_states",
    "pbs_delete",
    "try_get_exit_code",
]

logger = logging.getLogger(__name__)

_POLL_INTERVAL_SECONDS = 60

# While qstat is failing, polls back off from the interval above, doubling up to this
_MAX_OUTAGE_POLL_INTERVAL_SECONDS = 600

# qstat normally answers in under a second
_QSTAT_TIMEOUT_SECONDS = 60

# A job can queue for days, so this limits how long qstat may fail, not how long to wait
DEFAULT_MAX_OUTAGE_SECONDS = 3600.0

# What qstat and qdel say of a job that has left the queue
_GONE_MESSAGES = ("has finished", "Unknown Job Id")

# The exit statuses of a qstat that answered: 35 when a job it was asked about has finished, 153 when one is unknown
_ANSWERED_STATUSES = (0, 35, 153)


class QStatError(RuntimeError):
    """``qstat`` failed, so the state of a job is unknown. It may still be queued or running."""


class JobNotVisibleError(QStatError):
    """
    ``qstat`` answered but said nothing of some jobs: *job_ids*. *states* holds what it said of the others.

    PBS hides other users' jobs when the server's ``query_other_jobs`` is False
    (``qstat -Bf | grep query_other_jobs``). Gadi's ``qstat`` then prints nothing at all for another
    user's job that is still queued or running, and gives the exit status of the other jobs it was asked about.
    Once the job has finished, ``qstat`` says so, as for any job.
    """

    def __init__(
        self, message: str, job_ids: list[str] | None = None, states: dict[str, str | None] | None = None
    ) -> None:
        super().__init__(message)
        # these have defaults because pickle rebuilds an exception from its message, then restores them
        self.job_ids = job_ids if job_ids is not None else []
        self.states = states if states is not None else {}


class PBSRunner:
    """Abstracts command execution and file reading for PBS operations. Runs commands locally."""

    def run(
        self, cmd: list[str], *, input: bytes | None = None, timeout: float | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(cmd, input=input, capture_output=True, timeout=timeout)

    def read_file(self, path: str) -> str:
        """Read a local file and return its text."""
        result = self.run(["cat", path])
        if result.returncode != 0:
            raise FileNotFoundError(path)
        return result.stdout.decode("utf-8")


_LOCAL_RUNNER = PBSRunner()


def _qstat(args: list[str], runner: PBSRunner) -> subprocess.CompletedProcess[bytes]:
    """Run ``qstat``, raising a :class:`QStatError` if it hangs."""
    try:
        return runner.run(["qstat", *args], timeout=_QSTAT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        raise QStatError(f"qstat did not answer within {_QSTAT_TIMEOUT_SECONDS} seconds") from error


def _job_number(job_id: str) -> str:
    """The part of a job id before the server name, which a caller may leave out."""
    return job_id.split(".")[0]


def _get_job_name(job_id: str, runner: PBSRunner = _LOCAL_RUNNER) -> str:
    # qsub has queued the job by now, so the errors name it
    failed = f"Submitted {job_id}, but could not get its name"
    try:
        process = _qstat(["-fx", job_id], runner)
    except QStatError as error:
        raise QStatError(f"{failed}: {error}") from error
    if process.returncode != 0:
        raise QStatError(f"{failed}: {process.stderr.decode('utf-8').strip()}")
    output = process.stdout.decode("utf-8")
    re_match = re.search(r"Job_Name = ([^\s]+)", output)
    if re_match is not None:
        group = re_match.group(1)
        assert group
        return group
    raise RuntimeError(failed)


def try_get_exit_code(job_id: str, runner: PBSRunner = _LOCAL_RUNNER) -> int | None:
    """
    Return the exit status of a finished PBS job, or ``None`` if unavailable, as once PBS has dropped its history.

    The status is negative when PBS ended the job itself, e.g. -29 for exceeding its walltime.

    Raises:
        QStatError: If ``qstat`` fails.
    """
    process = _qstat(["-fx", job_id], runner)
    if process.returncode != 0:
        stderr = process.stderr.decode("utf-8")
        if any(message in stderr for message in _GONE_MESSAGES):
            return None
        raise QStatError(f"Failed to get job status: {stderr}")
    output = process.stdout.decode("utf-8")
    exit_code_match = re.search(r"Exit_status = (-?\d+)", output)
    if exit_code_match is not None:
        exit_code_group = exit_code_match.group(1)
        assert exit_code_group
        return int(exit_code_group)
    return None


def pbs_submit(script: str, name: str | None, runner: PBSRunner = _LOCAL_RUNNER) -> tuple[str, str]:
    """
    Submit a PBS job script via ``qsub``.

    Returns:
        A tuple of ``(job_id, job_name)``.

    Raises:
        QStatError: If *name* is ``None`` and ``qstat`` fails to give the job's name. The job is queued, and the
            message names it.
    """
    process = runner.run(["qsub"], input=script.encode("utf-8"))
    if process.returncode != 0:
        raise RuntimeError(f"Failed to submit job: {process.stderr.strip().decode('utf-8')}")
    job_id = process.stdout.strip().decode("utf-8")
    if name is None:
        name = _get_job_name(job_id, runner)
    return job_id, name


def pbs_wait_for_jobs(
    jobs: list[Job],
    on_update: Callable[[str, str | None], None] | None = None,
    runner: PBSRunner = _LOCAL_RUNNER,
    max_outage: float | None = DEFAULT_MAX_OUTAGE_SECONDS,
) -> None:
    """
    Poll qstat until all jobs in *jobs* have finished.

    qstat is asked once a minute. While it is failing, the wait carries on for up to
    *max_outage* seconds at a time, asking less often: after 1, 2, 4 and 8 minutes, then
    every 10. qstat may hide another user's job until it has finished (see
    :class:`JobNotVisibleError`), so the wait learns nothing of that job until then.

    :param jobs: The jobs to wait for.
    :param on_update: Optional callback invoked with the first state of each job and
        on each status change. Called as ``on_update(job_id, state)`` where *state* is
        one of ``"Q"``, ``"R"``, ``"E"``, etc. or ``None`` when the job has finished.
    :param runner: Runs the ``qstat`` commands.
    :param max_outage: How long qstat may keep failing, in seconds. ``None`` sets no limit.
    :raises QStatError: If qstat keeps failing for longer than that. The jobs are left as they are.
    """
    pending = list(dict.fromkeys(job.job_id for job in jobs))
    states: dict[str, str | None] = {}
    hidden: set[str] = set()
    failing_since: float | None = None
    interval: float = _POLL_INTERVAL_SECONDS
    while pending:
        try:
            try:
                latest = pbs_get_states(pending, runner)
            except JobNotVisibleError as error:
                # qstat answered, and hides other users' jobs until they have finished
                if not hidden.issuperset(error.job_ids):
                    hidden.update(error.job_ids)
                    logger.warning("%s Waiting for them to finish", error)
                latest = error.states
        except QStatError as error:
            now = time.monotonic()
            outage = 0.0 if failing_since is None else now - failing_since
            if max_outage is not None and outage >= max_outage:
                raise QStatError(
                    f"Gave up waiting after qstat failed for {outage / 60:.0f} minutes: {error}. "
                    f"These jobs may still be queued or running: {', '.join(pending)}"
                ) from error
            if failing_since is None:
                failing_since = now
                interval = _POLL_INTERVAL_SECONDS
                logger.warning("%s. Still waiting for %s", error, ", ".join(pending))
            else:
                interval = min(2 * interval, _MAX_OUTAGE_POLL_INTERVAL_SECONDS)
            if max_outage is not None:
                # ask once more at the limit, not a whole interval past it
                interval = min(interval, max_outage - outage)
        else:
            interval = _POLL_INTERVAL_SECONDS
            if failing_since is not None:
                failing_since = None
                logger.warning("qstat is answering again")
            for job_id, state in latest.items():
                if on_update is not None and (job_id not in states or states[job_id] != state):
                    on_update(job_id, state)
                states[job_id] = state
            pending = [job_id for job_id in pending if job_id not in latest or latest[job_id] is not None]
        if pending:
            time.sleep(interval)


def pbs_get_states(job_ids: list[str], runner: PBSRunner = _LOCAL_RUNNER) -> dict[str, str | None]:
    """
    Look up the PBS state of each id in *job_ids* with a single ``qstat`` call.

    Returns:
        A mapping of job id -> state (``"Q"``, ``"R"``, ``"E"``, etc.), or ``None`` when ``qstat``
        says the job has finished or is unknown.

    Raises:
        JobNotVisibleError: If ``qstat`` answers but says nothing of some jobs, as for another user's. It holds
            the states of the others.
        QStatError: If ``qstat`` does not account for every job, e.g. because the PBS server is down.
    """
    if not job_ids:
        return {}

    process = _qstat(job_ids, runner)

    listed: dict[str, str] = {}
    for line in process.stdout.decode("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("Job id") or line.startswith("---"):
            continue
        fields = line.split()
        if len(fields) < 5:
            continue
        listed[_job_number(fields[0])] = fields[4]

    gone: set[str] = set()
    errors: list[str] = []
    for line in process.stderr.decode("utf-8").splitlines():
        if any(message in line for message in _GONE_MESSAGES):
            gone.update(_job_number(word) for word in line.split())
        elif line.strip():
            errors.append(line.strip())

    # A missing job has only finished if qstat says so. When qstat fails, every job is missing.
    known = listed.keys() | gone
    missing = [job_id for job_id in job_ids if _job_number(job_id) not in known]
    states = {job_id: listed.get(_job_number(job_id)) for job_id in job_ids if _job_number(job_id) in known}
    if missing and not errors and process.returncode in _ANSWERED_STATUSES:
        raise JobNotVisibleError(
            f"qstat says nothing of {', '.join(missing)}: jobs of another user, still queued or running, "
            "which PBS hides when the server's query_other_jobs is False?",
            missing,
            states,
        )
    if missing:
        reason = "; ".join(errors) or "no error message"
        raise QStatError(f"qstat failed with exit status {process.returncode} ({reason})")

    return states


def pbs_delete(job_ids: list[str], runner: PBSRunner = _LOCAL_RUNNER) -> None:
    """
    Cancel jobs via a single ``qdel`` call. Idempotent: already-finished or unknown job ids
    are treated as success rather than raising.
    """
    if not job_ids:
        return

    process = runner.run(["qdel", *job_ids])
    if process.returncode != 0:
        stderr = process.stderr.decode("utf-8")
        if not any(message in stderr for message in _GONE_MESSAGES):
            raise RuntimeError(f"Failed to delete job(s): {stderr.strip()}")


def pbs_get_result(job: Job, runner: PBSRunner = _LOCAL_RUNNER) -> JobResult:
    """
    Read the output/error files for a completed job and return a :class:`~pbspy.JobResult`.

    The job must have already finished; this function does **not** wait.
    """
    from pbspy import JobResult

    job_id_num = job.job_id.split(".")[0]
    output_file = job.output_path or f"{job.job_name}.o{job_id_num}"
    error_file = job.error_path or f"{job.job_name}.e{job_id_num}"

    try:
        output = runner.read_file(output_file)
    except FileNotFoundError:
        output = ""
    try:
        error = runner.read_file(error_file)
    except FileNotFoundError:
        error = ""

    output_split = output.split(
        "\n======================================================================================\n"
    )
    exit_code = None
    pbs_stats: dict[str, str] | None = None
    if len(output_split) == 3:
        output = output_split[0]
        stats_block = output_split[1].strip()
        stats_block = "\n".join(stats_block.split("\n")[1:])  # Skip "Resource usage on .." line
        pbs_stats = {}
        pattern = re.compile(r"([^:\n]+):\s*([^\s]+)")
        for match in pattern.finditer(stats_block):
            key = match.group(1).strip()
            value = match.group(2).strip()
            pbs_stats[key] = value
            if key == "Exit Status":
                exit_code_match = re.search(r"^-?\d+", value)
                if exit_code_match is not None:
                    exit_code = int(exit_code_match.group())

    if exit_code is None:
        exit_code = try_get_exit_code(job.job_id, runner)

    return JobResult(exit_code=exit_code, output=output, error=error, stats=pbs_stats)


def format_job_script(
    name: str | None,
    project: str | None,
    queue: str | None,
    ncpus: int | None,
    mem: str | None,
    jobfs: str | None,
    walltime: str | None,
    storage: str | None,
    wd: bool,
    output_path: str | None,
    error_path: str | None,
    afterok_ids: list[str],
    commands: list[str | list[str]],
) -> str:
    """Format a PBS job script from the given parameters."""
    command_strs: list[str] = []
    for command in commands:
        if isinstance(command, str):
            command_strs.append(command)
        elif isinstance(command, list):
            command_strs.append(" ".join(shlex.quote(arg) for arg in command))
    commands_str = "\n".join(command_strs)

    return f"""#!/bin/bash
{f"#PBS -P {project}" if project else ""}
{f"#PBS -N {name}" if name else ""}
{f"#PBS -q {queue}" if queue else ""}
{f"#PBS -l ncpus={ncpus}" if ncpus else ""}
{f"#PBS -l mem={mem}" if mem else ""}
{f"#PBS -l jobfs={jobfs}" if jobfs else ""}
{f"#PBS -l walltime={walltime}" if walltime else ""}
{f"#PBS -l storage={storage}" if storage else ""}
{f"#PBS -o {output_path}" if output_path else ""}
{f"#PBS -e {error_path}" if error_path else ""}
{"#PBS -l wd" if wd else ""}
{f'#PBS -W depend=afterok:{":".join(afterok_ids)}' if afterok_ids else ""}
{commands_str}
"""
