"""Polling ``qstat``, when it answers and when it fails. No PBS is needed."""

from __future__ import annotations

import pickle
import subprocess

import pytest

from pbspy import (
    Backend,
    Job,
    JobNotVisibleError,
    JobResult,
    LocalBackend,
    QStatError,
    pbs_get_states,
    try_get_exit_code,
)
from pbspy._pbs_core import PBSRunner, pbs_submit, pbs_wait_for_jobs

_Answer = dict[str, str | None] | subprocess.CompletedProcess[bytes] | Exception


def _failure(stderr: bytes, status: int = 1) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(["qstat"], status, b"", stderr)


OUTAGE = _failure(b"qstat: cannot connect to server gadi-pbs (errno=111)\n")
UNKNOWN = _failure(b"qstat: Unknown Job Id 1.gadi-pbs\n", 153)  # as once PBS has dropped a job's history
HIDDEN = "hidden"  # the state of another user's job that is still queued or running, of which qstat says nothing


class _FakeQstat(PBSRunner):
    """Answers each call with the next of *answers*, as Gadi's ``qstat`` prints them.

    An answer is the state of every job (``None`` for a finished one, `HIDDEN` for another user's), a `_failure`,
    or an exception to raise.
    """

    def __init__(self, *answers: _Answer) -> None:
        self.answers = iter(answers)
        self.asked: list[list[str]] = []

    def run(
        self, cmd: list[str], *, input: bytes | None = None, timeout: float | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        assert cmd[0] == "qstat"
        assert timeout is not None, "a qstat that hangs would block for ever"
        self.asked.append(cmd[1:])
        answer = next(self.answers)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, subprocess.CompletedProcess):
            return answer
        table = "Job id                 Name             User              Time Use S Queue\n"
        table += "---------------------  ---------------- ----------------  -------- - -----\n"
        gone = ""
        for job_id in cmd[1:]:
            number = job_id.split(".")[0]
            state = answer[number]
            if state is None:
                gone += (
                    f"qstat: {number}.gadi-pbs Job has finished, use -x or -H to obtain historical job information\n"
                )
            elif state != HIDDEN:
                table += f"{number}.gadi-pbs      job_a            user00            00:00:12 {state} normal-exec\n"
        return subprocess.CompletedProcess(cmd, 35 if gone else 0, table.encode(), gone.encode())


class _Clock:
    """Stands in for the ``time`` module, so that sleeping takes no time."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr("pbspy._pbs_core.time", clock)
    return clock


def _jobs(*numbers: int) -> list[Job]:
    return [Job(job_id=f"{number}.gadi-pbs") for number in numbers]


def test_ids_may_leave_out_the_server_name() -> None:
    assert pbs_get_states(["1", "2"], _FakeQstat({"1": "R", "2": None})) == {"1": "R", "2": None}


def test_an_unknown_job_has_finished() -> None:
    assert pbs_get_states(["1.gadi-pbs"], _FakeQstat(UNKNOWN)) == {"1.gadi-pbs": None}


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        pytest.param(OUTAGE, "cannot connect to server", id="server down"),
        pytest.param(_failure(b""), "no error message", id="killed without a word"),
        pytest.param(subprocess.TimeoutExpired("qstat", 60), "did not answer within 60 seconds", id="hung"),
        pytest.param(
            _failure(b"qstat: 12.gadi-pbs Job has finished\nqstat: End of File\n"),
            "End of File",
            id="failed part way",
        ),
    ],
)
def test_a_failed_qstat_does_not_mean_finished(answer: _Answer, message: str) -> None:
    with pytest.raises(QStatError, match=message):
        pbs_get_states(["12.gadi-pbs", "2.gadi-pbs"], _FakeQstat(answer))


def test_qstat_says_nothing_of_another_users_job() -> None:
    # Gadi, asked as one user about another's running job (1) and a finished job (2):
    # nothing at all of 1, and the exit status of 2
    with pytest.raises(JobNotVisibleError, match=r"nothing of 1\.gadi-pbs: .*query_other_jobs is False") as error:
        pbs_get_states(["1.gadi-pbs", "2.gadi-pbs"], _FakeQstat({"1": HIDDEN, "2": None}))
    assert (error.value.job_ids, error.value.states) == (["1.gadi-pbs"], {"2.gadi-pbs": None})
    # a process pool pickles it, and pickle rebuilds it from its message
    copy = pickle.loads(pickle.dumps(error.value))
    assert (copy.job_ids, copy.states) == (error.value.job_ids, error.value.states)


def test_a_wait_carries_on_until_another_users_job_has_finished(
    clock: _Clock, caplog: pytest.LogCaptureFixture
) -> None:
    # qstat says nothing of 1, alone (exit 0) or with others, until it has finished
    runner = _FakeQstat({"1": HIDDEN, "2": "R"}, {"1": HIDDEN, "2": None}, {"1": HIDDEN}, {"1": None})
    updates: list[tuple[str, str | None]] = []

    pbs_wait_for_jobs(_jobs(1, 2), lambda job_id, state: updates.append((job_id, state)), runner)

    one, two = "1.gadi-pbs", "2.gadi-pbs"
    assert updates == [(two, "R"), (two, None), (one, None)]
    assert clock.slept == 3 * 60
    assert [record.getMessage().endswith("Waiting for them to finish") for record in caplog.records] == [True]


def test_reading_an_exit_code_fails_only_if_qstat_does() -> None:
    with pytest.raises(QStatError, match="cannot connect to server"):
        try_get_exit_code("1.gadi-pbs", _FakeQstat(OUTAGE))
    assert try_get_exit_code("1.gadi-pbs", _FakeQstat(UNKNOWN)) is None


def test_a_failed_qstat_after_qsub_names_the_queued_job() -> None:
    class _Qsub(_FakeQstat):
        def run(
            self, cmd: list[str], *, input: bytes | None = None, timeout: float | None = None
        ) -> subprocess.CompletedProcess[bytes]:
            if cmd[0] == "qsub":
                return subprocess.CompletedProcess(cmd, 0, b"123.gadi-pbs\n", b"")
            return super().run(cmd, input=input, timeout=timeout)

    with pytest.raises(QStatError, match=r"^Submitted 123\.gadi-pbs, but could not get its name: .*cannot connect"):
        pbs_submit("true\n", None, _Qsub(OUTAGE))


def test_the_runner_stops_a_command_that_hangs() -> None:
    with pytest.raises(subprocess.TimeoutExpired):
        PBSRunner().run(["sleep", "10"], timeout=0.05)


def test_waiting_for_finished_jobs_does_not_sleep(clock: _Clock) -> None:
    pbs_wait_for_jobs(_jobs(1, 2), runner=_FakeQstat({"1": None, "2": None}))
    assert clock.slept == 0


def test_a_wait_reports_every_change_in_one_call_per_poll(clock: _Clock) -> None:
    runner = _FakeQstat(
        {"1": "Q", "2": "Q"},
        {"1": "R", "2": "Q"},
        {"1": "R", "2": "Q"},
        {"1": None, "2": "R"},
        {"2": None},
    )
    updates: list[tuple[str, str | None]] = []

    pbs_wait_for_jobs(_jobs(1, 2), lambda job_id, state: updates.append((job_id, state)), runner)

    one, two = "1.gadi-pbs", "2.gadi-pbs"
    assert updates == [(one, "Q"), (two, "Q"), (one, "R"), (one, None), (two, "R"), (two, None)]
    assert runner.asked == [[one, two]] * 4 + [[two]]
    assert clock.slept == 4 * 60


def test_a_wait_carries_on_through_an_outage(clock: _Clock, caplog: pytest.LogCaptureFixture) -> None:
    hung = subprocess.TimeoutExpired("qstat", 60)
    updates: list[str | None] = []

    pbs_wait_for_jobs(
        _jobs(1),
        lambda _, state: updates.append(state),
        _FakeQstat({"1": "R"}, OUTAGE, hung, OUTAGE, {"1": "R"}, OUTAGE, {"1": None}),
    )

    assert updates == ["R", None]
    # once per outage, not once per poll
    messages = [record.getMessage() for record in caplog.records]
    assert [message.startswith("qstat failed") for message in messages] == [True, False, True, False]
    assert messages[0].endswith("Still waiting for 1.gadi-pbs")
    assert messages[1] == "qstat is answering again"


def test_a_wait_gives_up_when_qstat_keeps_failing(clock: _Clock) -> None:
    runner = _FakeQstat({"1": None, "2": "R"}, *[OUTAGE] * 1000)

    with pytest.raises(QStatError, match=r"failed for 60 minutes: .*cannot connect.* running: 2\.gadi-pbs$"):
        pbs_wait_for_jobs(_jobs(1, 2), runner=runner)

    assert clock.slept == 60 + 3600
    # backing off: after 1, 2, 4 and 8 minutes, then every 10, then once more at the limit
    assert len(runner.asked) == 1 + 10


def test_an_answer_restarts_the_outage_limit(clock: _Clock) -> None:
    outage = [OUTAGE] * 4  # 7 minutes each
    runner = _FakeQstat(*outage, {"1": "R"}, *outage, {"1": None})
    pbs_wait_for_jobs(_jobs(1), runner=runner, max_outage=600)
    assert clock.slept > 600


def test_a_wait_without_a_limit_never_gives_up(clock: _Clock) -> None:
    runner = _FakeQstat(*[OUTAGE] * 20, {"1": None})
    pbs_wait_for_jobs(_jobs(1), runner=runner, max_outage=None)
    assert clock.slept == 60 + 120 + 240 + 480 + 16 * 600


def test_the_local_backend_sets_the_limit(clock: _Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pbspy._pbs_core.subprocess.run", lambda *_, **__: OUTAGE)
    with pytest.raises(QStatError, match="failed for 10 minutes"):
        Job(job_id="1.gadi-pbs", backend=LocalBackend(max_outage=600)).result()


def test_wait_all_passes_updates_on_from_each_backend() -> None:
    class _Finished(Backend):
        def submit(self, script: str, name: str | None = None) -> tuple[str, str]:
            raise NotImplementedError

        def wait(self, jobs: list[Job], on_update=None) -> None:  # type: ignore[no-untyped-def]
            for job in jobs:
                on_update(job.job_id, None)

        def get_result(self, job: Job) -> JobResult:
            raise NotImplementedError

        def delete(self, job_ids: list[str]) -> None:
            raise NotImplementedError

    updates: list[tuple[str, str | None]] = []
    jobs = [Job(job_id="1", backend=_Finished()), Job(job_id="2", backend=_Finished())]
    Job.wait_all(jobs, on_update=lambda job_id, state: updates.append((job_id, state)))
    assert updates == [("1", None), ("2", None)]
