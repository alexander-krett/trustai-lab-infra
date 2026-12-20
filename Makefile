SHELL := /bin/bash
.PHONY: help sync-users require-users check apply test lint galaxy

help:
	@echo "Trustworthy AI Lab DGX Spark Infrastructure"
	@echo ""
	@echo "Admin workflow:"
	@echo "  make galaxy      Install required Ansible Galaxy collections"
	@echo "  make sync-users  Fetch roster from GSHEET_URL into users.yml"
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

define RUN_ANSIBLE
	@if [ -f .env ]; then . ./.env || exit 1; fi; \
	if [ -z "$$SPARK_HOST" ] || [ "$$SPARK_HOST" = REPLACE_WITH_SPARK_HOST ]; then \
		echo "Error: Set SPARK_HOST in .env to the DGX Spark hostname or IP address." >&2; \
		exit 1; \
	fi; \
	if [ -z "$$ANSIBLE_USER" ]; then \
		echo "Error: ANSIBLE_USER is not set. Copy .env.example to .env and set ANSIBLE_USER." >&2; \
		exit 1; \
	fi; \
	ansible_args=(-e "ansible_user=$$ANSIBLE_USER"); \
	ssh_opts=(-o BatchMode=yes -o ConnectTimeout=10); \
	if [ -n "$$ANSIBLE_SSH_COMMON_ARGS" ]; then \
		ansible_args+=("--ssh-common-args=$$ANSIBLE_SSH_COMMON_ARGS"); \
		read -r -a common_ssh_args <<< "$$ANSIBLE_SSH_COMMON_ARGS"; \
		ssh_opts+=("$${common_ssh_args[@]}"); \
	fi; \
	if [ -n "$$ANSIBLE_SSH_KEY" ]; then \
		key_path="$${ANSIBLE_SSH_KEY/#\~/$$HOME}"; \
		ansible_args+=(-e "ansible_ssh_private_key_file=$$key_path"); \
		ssh_opts+=(-i "$$key_path"); \
	fi; \
	if ssh "$${ssh_opts[@]}" "$$ANSIBLE_USER@$$SPARK_HOST" "sudo -n true" >/dev/null 2>&1; then \
		:; \
	else \
		rc=$$?; \
		if [ "$$rc" -eq 1 ]; then \
			echo "Passwordless sudo not enabled for $$ANSIBLE_USER; prompting for sudo password..."; \
			ansible_args+=(--ask-become-pass); \
		fi; \
	fi; \
	export SPARK_HOST; \
	ansible-playbook playbooks/site.yml "$${ansible_args[@]}" $(1)
endef

check: require-users
	$(call RUN_ANSIBLE,--check --diff)

apply: require-users
	$(call RUN_ANSIBLE,--diff)

test:
	uv run pytest tests/ -v
	ansible-playbook playbooks/site.yml --syntax-check
	@if command -v ansible-lint >/dev/null 2>&1; then \
		ansible-lint playbooks/site.yml; \
	else \
		echo "ansible-lint not found; skipping lint."; \
	fi
