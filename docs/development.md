# Developing Airsensor

## Unit tests

Run from the repository root with Python 3.13 and the PyYAML and Paho MQTT
versions in `requirements.txt`. The tests need no Pi or broker.

```bash
python -m unittest discover -s tests -v
```

Check the verbose output for skipped tests. Both installer download tests
need Bash, and the release check also needs a non-root user. The Polkit
rule test uses Node.js. On Windows, Git for Windows supplies Bash. If the
local dependency folders are available, Codex can use the
[PowerShell fallback](../AGENTS.md#windows-powershell-fallback-for-codex).

## Development checkout on the Pi

For frequent Python changes, run the same service from a Git checkout.
First let the normal v2 installer finish and verify that the service works.
The [systemd override](../installer/development.conf) changes only the working
directory. Python loads the `airsensor` package from that directory. Both
modes use the installed virtual environment, `airsensor` service account and
`--config /etc/airsensor/config.yaml`. Only trusted users should edit the checkout
because its code can read the MQTT credentials.

**Upgrading from the old development launcher.** If the override still runs
`src/main.py`, follow **Return to the installed release** below before pulling.
Check that the installed service works. Rerun the normal v2 installer to get
the new service command and check it starts. Then update the checkout with
`git -C /opt/airsensor-dev pull --ff-only` and enable development mode again.
The old override points to a file that has moved.

**Set up once** as your normal Pi user. Install Git with `sudo apt install git`
if needed. Start with an unused `/opt/airsensor-dev` path.

```bash
sudo mkdir -m 0755 /opt/airsensor-dev &&
sudo chown "$(id -u):$(id -g)" /opt/airsensor-dev &&
cd /opt/airsensor-dev &&
(umask 022 && git clone --branch main --single-branch https://github.com/jerbzz/airsensor.git .)
```

**Enable development mode** on a new or existing checkout.

```bash
cd /opt/airsensor-dev &&
cmp requirements.txt /opt/airsensor-v2/current/requirements.txt &&
sudo install -Dm644 installer/development.conf /etc/systemd/system/airsensor.service.d/development.conf &&
sudo systemctl daemon-reload &&
sudo systemctl restart airsensor
```

**Update after a push** with these commands.

```bash
cd /opt/airsensor-dev &&
(umask 022 && git pull --ff-only) &&
cmp requirements.txt /opt/airsensor-v2/current/requirements.txt &&
sudo systemctl restart airsensor
```

If `cmp` reports a difference, the restart is skipped. Disable the override
below and rerun the normal installer before re-enabling development mode.
Do the same for service or installer changes.

**Verify** that the working directory is `/opt/airsensor-dev` and the service
command includes `-m airsensor --config /etc/airsensor/config.yaml`.
Compare the short commit ID with the startup log or Home Assistant device
information. A `-dirty` suffix indicates tracked changes at startup.

```bash
git -C /opt/airsensor-dev log -1 --oneline
sudo systemctl show airsensor -p WorkingDirectory -p ExecStart
sudo systemctl status airsensor --no-pager
sudo journalctl -u airsensor -g 'Starting Airsensor' -n 1 --no-pager
```

**Return to the installed release** by removing only this override.
The checkout stays in place. The override survives reboots and reinstalls
until you remove it.

```bash
sudo rm /etc/systemd/system/airsensor.service.d/development.conf &&
sudo systemctl daemon-reload &&
sudo systemctl restart airsensor
```

## Running the package manually on the Pi

From the checkout or release root, `python -m airsensor` reads
`config/config.yaml` by default. Use `--config PATH` to select another file.
To check the command without opening the hardware, run
`/opt/airsensor-v2/current/venv/bin/python -m airsensor --help`.
Stop the service before starting a second copy that would access the HAT.
