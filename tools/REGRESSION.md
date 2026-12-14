# Regression qualification

Run from an isolated checkout without production credentials, mounts or services. Use a disposable Linux worker with host-enforced egress denial, including for frontend lifecycle scripts and native extensions. Allow loopback inside the worker only. The Python guard applies to the test interpreter and Python fixture children that retain the bootstrap path. It complements worker isolation and cannot constrain arbitrary native programs or interpreters launched without that path.

```sh
python tools/run_regression.py /absolute/evidence offline numeric loopback qualification
```

The offline lane runs unit and synthetic end-to-end tests. The numeric lane permits literal-address resolution and denies IP sockets. The loopback lane selects only the three named MCP transport test modules. The qualification lane runs custody, frozen identity, acquired-data integrity and Phase 2A.0 contract tests with IP sockets denied. The qualification lane requires Linux and libseccomp. Its kernel filter denies IP socket creation in the test interpreter and its children without introducing a measured startup hook. All four lanes resolve disjoint test sets. Each starts with a real temporary home and a scrubbed environment. The numeric and loopback lanes deny external DNS and the loopback lane restricts binds and connections to numeric loopback addresses. Named Unix socket operations are blocked.

The cache defaults to disabled inside this test runner. Provider mocks receive isolated per-test cache directories even when the cache is enabled. To exercise cache-enabled behavior, use `--cache 1` or run the provider test modules with `VIBE_TRADING_DATA_CACHE=1` in a scrubbed offline environment. Dedicated cache fixtures can replace the per-test location.

## Locked Python lane

Use Python 3.11, the version used to generate the agent lock. Provision approved test tooling separately in the disposable environment and retain its wheel fingerprints. The agent runtime lock does not capture every development tool or the separate TradingAgents package.

```sh
python3.11 -m venv /absolute/qual-venv
/absolute/qual-venv/bin/python -m pip install --no-index --find-links /absolute/approved-wheels \
  --require-hashes -r requirements-lock.txt
/absolute/qual-venv/bin/python -m pip check
/absolute/qual-venv/bin/python tools/run_regression.py /absolute/locked-evidence \
  offline numeric loopback qualification --require-lock
```

The version check refuses drift before testing. The pip hash check supplies artifact integrity during provisioning. Review platform markers and wheel availability against the lock before approving a different platform.

## TradingAgents and frontend

TradingAgents has a dependency manifest and a requirements file that installs that project. It lacks a project-specific transitive lock. Use an approved reviewer-retained wheelhouse or a separately approved TradingAgents lock and preserve the wheel hashes and installed package list. Do not overlay dependencies onto the agent qualification environment.

```sh
python3.11 -m venv /absolute/ta-venv
cd TradingAgents
/absolute/ta-venv/bin/python -m pip install --no-index --find-links /absolute/approved-ta-wheels '.[dev]' pytest-socket
/absolute/ta-venv/bin/python -m pip check
/absolute/ta-venv/bin/python -m pytest --disable-socket --allow-unix-socket
```

The frontend uses its npm lockfile. In the disposable worker with an approved prefilled npm cache, run from `frontend/`:

```sh
npm ci --offline --no-audit --no-fund --cache /absolute/approved-npm-cache
npm run build
npm run test:run
```

## Acquisition staging and publication

The worker store is private (directory mode 0700). Raw objects request read-only mode 0444 at creation and inherit the worker umask. The acquisition test verifies exact staging modes 0444 under umask 022 and 0400 under umask 077. Verified publication is a separate offline copy, with read-only published files and digest checks. The test checks both contracts without changing production modes, worker identity, root-only approval custody or path confinement. Any material change to these contracts belongs with the Phase 2 owner.
