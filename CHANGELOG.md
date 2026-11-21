# Changelog

Notable changes to ScannUs. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/).

## 0.2.0 - 2026-11-20

This entry covers the work from late October 2026 onwards. Earlier changes since
0.1.0 are in the git history.

### Added

- **Search engines:** Tavily and Exa next to DuckDuckGo and Brave. When DuckDuckGo
  blocks a search, the first engine with a key takes over. An engine that rejects
  its key or has no credit left is left out for the rest of the session, and the
  AI planner is offered only the engines that can search.
- **AI planner:**
  - evidence tracking and a step-by-step loop in which each tool call sees the
    results of the earlier ones;
  - `OR` in a query runs each alternative as its own search (up to 3), so engines
    without an `OR` operator still cover them;
  - a search that reuses most words of an earlier successful one is skipped;
  - the report lists every domain, email address, phone number and @handle that
    no step result supports;
  - when the model declines a step or does not answer, the TUI offers the other
    configured providers, saying whether the goal would leave the machine.
- **Cases:** `--list-cases`, `--delete-case` and a "Delete Saved Case" menu entry.
- **Setup wizard:** Shodan key; keys already saved are kept.
- **Ollama:** a model that has been pulled is used when the configured one has not.
- **Tests:** contract tests that run the installed Sherlock, Maigret and Holehe
  code offline, and a scripted terminal for the interactive menus. Coverage is
  97 % and the Python 3.14 CI job reports it in the job summary.
- **CI:** a non-blocking Python 3.15 job. It cannot install the dependencies yet:
  presidio-analyzer, sherlock-project and google-genai cap numpy, pandas and
  websockets below the first releases with 3.15 wheels.

### Changed

- **Holehe** runs in-process. Its command line, which upgrades itself with pip on
  every launch, never starts, so the pinned version stays in place. Requests get a
  numeric 10-second timeout, a service that answers twice keeps its most definite
  answer, and a service that does not answer counts as unchecked.
- **Technology scan** uses the maintained `wappalyzer` package instead of
  `python-Wappalyzer` (last released in 2020). Its browser scan finds far more,
  for example 9 technologies on mozilla.org where the old package found 2. Without
  a browser it drops to an HTTP scan. The package does not verify certificates,
  so ScannUs checks the certificate first and warns when it fails.
- **AI providers** raise `ProviderError` instead of returning failure text, also
  when a stream breaks partway, so a partial reply is never taken for an answer.
  Planner and report rules go in the system prompt.
- **TUI:** a tool that crashes, or Ctrl+C, returns to the menu with the Findings
  Hub and the case intact; the traceback goes to `outputs/logs/scannus.log`.
- **Maigret 0.6** reports are read, where each site's status is an object.
- **Exit codes** report failed domain lookups and media scrapes.
- **Media downloads** retry in the async path, never overwrite a file with the
  same name, and stop at once on a permanent HTTP failure.
- **Exports** neutralise spreadsheet formulas in CSV cells and accept a folder in
  the output path.
- Sherlock and Maigret are found next to the virtual environment's interpreter, so
  the environment does not need to be activated.
- The startup screen shows the version from `pyproject.toml` and the configured
  AI providers.
- A deprecated API used from ScannUs's own packages fails the test suite.

### Removed

- The Google Search engine.
- The unused breach catalog.
- The `setuptools<82` pin, which only `python-Wappalyzer` needed.

## 0.1.0 - 2026-02-17

First public version.
