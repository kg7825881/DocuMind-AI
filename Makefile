.DEFAULT_GOAL := help
.PHONY: help env up down logs check organization reset-link lint test security

help: ## Show this list
	@awk -F ':.*## ' '/^[a-z-]+:.*## /{printf "  %-13s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

env: ## Create .env with random local passwords, or add what is missing
	@./scripts/create-env.sh

up: env ## Build and start everything
	docker compose up --build --detach --wait
	@echo "Ready at http://localhost:$$(sed -n 's/^WEB_PORT=//p' .env)"

down: ## Stop everything and keep the data
	docker compose down

logs: ## Follow the application logs
	docker compose logs --follow api worker scheduler

check: ## Check every dependency of the running stack
	docker compose exec -T api documind check

# Run in the migration container, the only one that has the database owner's password.
organization: ## Create an organization: make organization NAME="Acme" ADMIN=you@example.com
	@docker compose run --rm --no-deps migrate documind create-organization "$(NAME)" "$(ADMIN)"

reset-link: ## Create a password reset link: make reset-link EMAIL=you@example.com
	@docker compose run --rm --no-deps migrate documind reset-password "$(EMAIL)"

lint: ## Check formatting, types and module boundaries
	cd backend && uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run lint-imports
	cd frontend && npm run lint && npm run typecheck

test: ## Run all tests (needs Docker)
	cd backend && uv run pytest
	cd frontend && npm test

security: ## Check dependencies for vulnerabilities and licences
	cd backend && uv run pip-audit --skip-editable --vulnerability-service osv --timeout 30 && ../scripts/check-python-licences.sh
	cd frontend && npm audit --omit=dev && npm run licenses
