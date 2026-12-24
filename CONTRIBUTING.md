# Contributing

Start with a GitHub issue describing what you heard, expected and observed. Include the version, operating system, hardware class and steps to reproduce with synthetic data. Keep household names, photographs, locations, audio, device identifiers, pairing links, keys and logs private.

Use a focused branch and pull request. Reference the issue, document any install or consent changes, and include a repeatable check. Maintainers also link their project tracker issue by identifier and add the pull request back to that issue. Anyone can contribute without access to a private tracker.

Use generated signals or appropriately licensed fixtures. Changes to capture, networking or updates need tests for safe failure. Preserve the distinction between model predictions, confirmed repeated calls and individual animals. Run the checks in the README before proposing a change.

Phone and tablet viewing and sharing are unreleased and off by default. [The station protocol](docs/protocol.md) says what a station may send, and `tests/test_protocol.py` compares its examples with the code. Change the page, the station, the pretend service in `tests/fake_cloud.py` and the real one in `cloud/supabase` together. Anything new that leaves a home needs its own choice, off at first. Do not describe the speech check as protection. It has not been tested on real voices. Keep service keys out of the repository. Use `python3 -m tools.slice --check` to see one simulated station work from pairing to sharing.

First setup is described in [docs/setup.md](docs/setup.md). Its consent text has a version in `backyard/setup.py`. Change both together, and only with the maintainer's approval. Everything setup asks of the computer goes through `backyard/hardware.py`, so tests can replace it and never open a microphone. Use `python3 -m tools.setup` to see it.

Report sensitive security issues through GitHub private vulnerability reporting if available. Never post private details in a public issue.
