SHELL := /bin/bash
.PHONY: help sync-users require-users check apply test lint galaxy

help:
	@echo "Gerych Lab DGX Spark Infrastructure"
	@echo ""
	@echo "Admin workflow:"
	@echo "  make galaxy      Install required Ansible Galaxy collections"
	@echo "  make sync-users  Fetch approved users from GSHEET_URL into users.yml"
	@echo "  make check       Dry-run Ansible playbook (--check --diff)"
	@echo "  make apply       Apply Ansible configuration to the DGX Spark"
	@echo "  make test        Run local pytest suite and Ansible syntax/lint checks"

galaxy:
	ansible-galaxy collection install -r requirements.yml

sync-users:
	@if [ -f .env ]; then . ./.env || exit 1; fi; \
	if [ -z "$$GSHEET_URL" ]; then \
		echo "Error: GSHEET_URL is not set. Copy .env.example to .env and set GSHEET_URL."; \
		exit 1; \
	fi; \
	uv run python scripts/sync_users.py --sheet-url "$$GSHEET_URL"

require-users:
	@if [ ! -s inventory/group_vars/all/users.yml ]; then \
		echo "User inventory is missing or empty. Run 'make sync-users' first." >&2; \
		exit 1; \
	fi

check: require-users
	ansible-playbook playbooks/site.yml --check --diff

apply: require-users
	ansible-playbook playbooks/site.yml --diff

test:
	uv run pytest tests/ -v
	ansible-playbook playbooks/site.yml --syntax-check
	@if command -v ansible-lint >/dev/null 2>&1; then \
		ansible-lint playbooks/site.yml; \
	else \
		echo "ansible-lint not found; skipping lint."; \
	fi
