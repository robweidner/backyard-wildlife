# Optional automatic updates

This preview has no production signing key or stable update channel yet. Use the [source setup](../README.md) for now. The instructions below apply once the maintainer publishes a verified release key and a stable release.

The timer checks [Backyard Wildlife releases](https://github.com/robweidner/backyard-wildlife/releases) about every six hours while your systemd user manager runs. GitHub receives the usual HTTPS requests. The updater sends no recordings, station settings or usage reports.

During a demo or listening session, the timer checks only the release metadata. The `available` field in `--status` shows a newer compatible version, if any. This notice comes from GitHub metadata. The updater verifies the actual software separately.

Leave the station idle for the next check to install an update. You can also end the session and run `--update` yourself. The updater never stops a session or starts the microphone.

## Set up a new station

Use a trusted checkout on Linux with Python 3.11 or later, systemd user services and OpenSSH with `ssh-keygen -Y verify`. Run the commands as the station user. Choose a permanent Python environment outside the checkout. The launcher keeps the path to that interpreter.

1. Prepare the listening dependencies in that environment if you plan to use a microphone.
2. Obtain the maintainer's Ed25519 public key through a trusted channel. Save it as `$HOME/backyard-release.pub`.
3. Compare the fingerprint with a value you obtained independently from the maintainer. Stop if they differ.

   ```sh
   ssh-keygen -lf "$HOME/backyard-release.pub"
   ```

4. From the checkout root, install the launcher. Check the local copy before you enable the timer.

   ```sh
   python3 -m updates install --public-key "$HOME/backyard-release.pub"
   "$HOME/.local/bin/backyard-wildlife" --check
   "$HOME/.local/bin/backyard-wildlife" --status
   ```

5. Enable the timer to opt in.

   ```sh
   systemctl --user daemon-reload
   systemctl --user enable --now backyard-wildlife-update.timer
   systemctl --user list-timers backyard-wildlife-update.timer
   ```

Use `"$HOME/.local/bin/backyard-wildlife" --demo` to try the installed version. Press Ctrl+C to stop. The launcher accepts the same listening options as `python3 -m backyard`. Use absolute paths for local photos. Commands in the source checkout continue to run that checkout.

## Check, stop or undo an update

To check now, run the following commands while the station is idle. The first command installs an eligible update immediately.

```sh
"$HOME/.local/bin/backyard-wildlife" --update
"$HOME/.local/bin/backyard-wildlife" --status
journalctl --user -u backyard-wildlife-update.service -n 30
```

If the network or signature check fails, the current version stays in place. The timer tries again later. To stop future checks, disable the timer.

```sh
systemctl --user disable --now backyard-wildlife-update.timer
```

To undo the last switch, wait for the station to become idle. Run the following commands once.

```sh
"$HOME/.local/bin/backyard-wildlife" --rollback
"$HOME/.local/bin/backyard-wildlife" --check
```

The launcher records the highest version it switched to, even after rollback. It skips that version and older ones on later checks. The updater retains old releases. Check disk space periodically. Keep the current and previous directories listed by `--status`.

## What the updater checks

The installer trusts your local checkout. It copies the public key and launcher code outside the release directories in `~/.local/share/backyard-wildlife/updates/`. The installer refuses to overwrite an existing setup. Key changes and launcher changes require manual review.

The updater checks the latest stable GitHub release. It accepts a newer patch in the same 0.x series, such as 0.1.0 to 0.1.1. Starting at 1.0, it accepts newer versions within the same major series. A change to `requirements.txt` requires manual installation. Updates do not install packages, download models or migrate user data. The version that moves listening from BirdNET 2.4 to BirdNET+ V3.0 keeps the same packages but needs new model files. As a patch release it would install automatically and listening would then stop until someone runs `--fetch-models`. As a new minor version the updater leaves existing stations alone. Rolling back to v0.1.1 needs the BirdNET 2.4 model files that version fetched, so keep them in the models folder until you no longer need to go back. See [the manual steps](birdnet3.md#move-an-existing-station).

OpenSSH verifies the signature before the updater opens the ZIP. The updater checks the file list, size limits and version. It runs the offline `--check` before and after it switches `current.json` atomically. This check covers the display and application modules. It cannot confirm microphone or model performance.

If the second check fails, the launcher restores the previous version. If power fails during the switch, the next launch or timer check restores any pending switch. The session lock and `PAUSE` file stay in `~/.local/state/backyard-wildlife/`. The station keeps its models in `~/.local/share/backyard-wildlife/models/`.

## Prepare a release as a maintainer

Use a clean checkout. Keep the dedicated Ed25519 signing key outside it. Set `VERSION` to the new stable number, for example `0.1.1`. Run the offline tests and the hardware checks before publication. The tests generate disposable keys in temporary directories.

```sh
python3 -m unittest discover -s tests -p test_updates.py -v
version=$(cat VERSION)
out=$(mktemp -d)
python3 -m updates build --signing-key "$HOME/.ssh/backyard-release" --output "$out"
python3 -m updates verify --public-key "$HOME/.ssh/backyard-release.pub" \
  --version "$version" --archive "$out/backyard-wildlife-v$version.zip"
```

Inspect the contents with `python3 -m zipfile -l "$out/backyard-wildlife-v$version.zip"`. The bundle includes the runtime, web assets, version, dependency list and license notices. It excludes the updater itself. Keep personal files out of `backyard/` and `web/`.

The build command publishes nothing. For an approved release, use the matching tag `vX.Y.Z`. Attach `backyard-wildlife-vX.Y.Z.zip` and `backyard-wildlife-vX.Y.Z.zip.sig` to that release. Mark it stable and latest only after validation on a supported station. Never upload a private key.
