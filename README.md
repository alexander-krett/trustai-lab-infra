# Trustworthy AI Lab DGX Spark Infrastructure

Infrastructure-as-Code for the **Trustworthy AI Lab NVIDIA DGX Spark** at WPI.

Designed so a new graduate student inheriting this machine can understand, operate, and maintain it in an afternoon.

## Architecture at a Glance

- **Scheduler:** Single-node exclusive **Slurm** (`OverSubscribe=EXCLUSIVE`) with MariaDB + `slurmdbd` accounting, multifactor fair-share, `normal` (12h default / 72h max) and `interactive` (2h default / 24h max) QOS, and `cgroup/v2` with explicit GPU allocation via `/dev/nvidia0`.
- **Privacy & Storage:** Private `0700` home directories, `300 GB` hard (`270 GB` soft) per-user disk quotas, per-user `uv` Python environments, and no `sudo` or `docker` group access for students.
- **User Onboarding:** Manual-only sync (`make sync-users`) from a lab Google Sheet (`Name`, `WPI Email`, `SSH Public Key`, `Admin (Default False)`, `Disable Account (Default False)`) into Ansible `users.yml`. Both checkboxes default to false (active student). Disable Account overrides Admin.
- **Visibility:** Lightweight read-only web dashboard (localhost and the Spark’s IPv4 subnet on port 8080) and `idle_gpus` CLI showing GPU state, current user, queue order, 128 GB unified memory usage, unscheduled GPU processes, and per-user/total disk usage.

Students can use the familiar WPI Turing commands `idle_gpus` and `sinteractive` on the Spark. The original `spark-status` and `spark-interactive` commands remain available. See the [student quick start](docs/student-guide.md#quick-start) for Spark-specific resource limits and examples.

## Quick Start (Administrator)

```bash
cp .env.example .env
# Edit .env with your Google Sheet URL, SPARK_HOST, and ANSIBLE_USER

uv sync
ansible-galaxy collection install -r requirements.yml

make sync-users   # Syncs the roster from Google Sheet -> inventory/group_vars/all/users.yml
make check        # Dry-run Ansible against the DGX Spark
make apply        # Apply configuration to the DGX Spark
make test         # Run local unit tests & Ansible syntax checks
```

Git ignores downloaded collections in `.ansible/` and the generated user roster in `inventory/group_vars/all/users.yml`. Run `make sync-users` before `make check` or `make apply` on a fresh checkout. See [the example roster](examples/users.example.yml) for the format.

See [docs/admin-setup.md](docs/admin-setup.md) for initial setup and [docs/student-guide.md](docs/student-guide.md) for student onboarding.

## Documentation site

Start with the [documentation home](docs/index.md) for student guides, examples, troubleshooting and administrator runbooks.

From the repository root, preview the site locally or build it with strict link validation:

```bash
uv run --locked --only-group docs mkdocs serve
uv run --locked --only-group docs mkdocs build
```

The preview opens at `http://127.0.0.1:8000/trustai-lab-infra/`. To publish, select **GitHub Actions** as the source in the repository's **Settings → Pages**, then run the **Documentation** workflow from `main`. The workflow also validates documentation pull requests and deploys updates from `main` to [GitHub Pages](https://alexander-krett.github.io/trustai-lab-infra/).
