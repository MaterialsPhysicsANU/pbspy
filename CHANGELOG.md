# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased](https://github.com/MaterialsPhysicsANU/pbspy/compare/v0.1.0...HEAD)

### Added

- Add `gadi.storage_for`, which determines the `JobDescription.storage` a job needs from the paths it uses
- Add `ChargeModel`, the service units (SU) a site charges for a job
- Add `gadi_charges`, the charge rates of Gadi's queues (`NciCharges` and `NciRate`)
- Add `QStatError`, raised when the state of a job is unknown because `qstat` failed
- Add `JobNotVisibleError`, a `QStatError` that `pbs_get_states` raises when `qstat` says nothing of a job, as when the PBS server's `query_other_jobs` is False (Gadi's) for another user's job still queued or running. It holds the states of the other jobs, and a wait carries on until such a job has finished
- Add `max_outage` to `LocalBackend`, which limits how long a wait carries on while `qstat` is failing (default: one hour)
- Add `on_update` to `Job.wait_all()`
- Export `pbs_get_states` and `try_get_exit_code` from `pbspy`

### Changed

- **Breaking**: `pbs_get_states` raises `QStatError` unless `qstat` accounts for every job
- **Breaking**: `PBSRunner.run` takes a `timeout`, which every `qstat` call passes, so a subclass's `run` must accept it
- Waiting for jobs polls immediately, and makes one `qstat` call for all of them
- Waiting for jobs polls less often while `qstat` is failing, backing off from one minute to ten

### Fixed

- Do not treat jobs as finished when `qstat` fails
- Call `on_update` on each status change, rather than only when a job finishes
- Read negative exit statuses, which PBS gives to jobs it ends itself (e.g. -29 for exceeding the walltime)
  - `JobResult.exit_code` was `None` for these jobs
- Read the `Service Units` of jobs whose exit status comes with an explanation
- `try_get_exit_code` returns `None` for a job whose history PBS has dropped, rather than raising
- Submitting a job without a name gives up on a `qstat` that hangs, and names the queued job if `qstat` fails

## [0.1.0](https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.1.0) - 2026-07-30

### Added

- Add the public `Backend` interface and default `LocalBackend` implementation
  - `JobDescription.submit()` accepts a backend supplied by the caller
  - Each `Job` retains its backend for waiting, result retrieval, and cancellation
- Add `Job.cancel()`
- Add batched PBS state-query and deletion helpers

### Changed

- Group `Job.wait_all()` and `Job.result_all()` calls by backend so each backend can wait for its jobs together
- Reuse a shared `LocalBackend` for jobs submitted without an explicit backend
- Return `None` when PBS has not reported a completed job's exit status

### Fixed

- Preserve `JobDescription.output_path` and `error_path` on submitted jobs and use them when retrieving results
- Treat cancellation of finished or unknown PBS jobs as successful
- Update `JOBFS` limit for jobs on the `copyq` queue of the `Gadi` supercomputer

### Removed

- Remove progress display from the `Job` wait and result methods
- Remove `rich` dependency

## [0.0.9](https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.0.9) - 2026-05-18

### Added

- Add `output_path` and `error_path` to `JobDescription`

## [0.0.8] - 2025-03-18

### Added

- Add `project` to `JobDescription`

## [0.0.7] - 2025-01-21

### Fixed

- Change `typer` to a dev dependency

## [0.0.6] - 2025-01-08

### Added

- Add `progress` arg to `Job.{wait,wait_all,result,result_all}` defaulting to `True`
  - If `False`, these methods will not output to stdout during execution or on job completion
- Add publish GH action

### Changed

- Change `makefile` to use `uv`

## [0.0.5] - 2024-09-24

### Changed

- Change refresh rate to 1Hz in `_pbs_wait_for_jobs` and remove progress spinner

### Fixed

- Fix `CHANGELOG.md` URL in package metadata

## [0.0.4] - 2024-09-24

### Added

- Add `JobDescription.add_commands()`

### Fixed

- Fix `JobDescription.from_nodes()` not scaling `jobfs` with the number of nodes

## [0.0.3] - 2024-09-08

### Added

- Add links to pypi and docs in README

### Fixed

- Handle missing output/error file

## [0.0.2] - 2024-09-08

### Added

- Add `str` support to `JobDescription.add_command()`

### Changed

- Switch to the MIT license from the Apache Software License, Version 2.0
- Use Python version badge from `pyproject.toml`

### Fixed

- Fix `pyproject.toml` project description to match README/docs
- Cleanup outputs in makefile `docs`, `build`, and `publish`

## [0.0.1] - 2024-09-08

### Added

- Initial release

[0.0.8]: https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.0.8
[0.0.7]: https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.0.7
[0.0.6]: https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.0.6
[0.0.5]: https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.0.5
[0.0.4]: https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.0.4
[0.0.3]: https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.0.3
[0.0.2]: https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.0.2
[0.0.1]: https://github.com/MaterialsPhysicsANU/pbspy/releases/tag/v0.0.1
