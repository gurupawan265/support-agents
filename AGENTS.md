# AGENTS.md — Project Rules & Working Conventions

This file defines mandatory rules for contributors and AI coding assistants working in this repository.

## 1. Git Workflow & Commits

- **One branch per feature or doc change.** Do not commit ongoing work directly to `main`.
  - Branch naming: `feat/<short-name>`, `fix/<short-name>`, `docs/<short-name>`, `chore/<short-name>`, `test/<short-name>`, `refactor/<short-name>`.
- **Small, focused conventional commits.**
  - Format: `<type>(<optional-scope>): <imperative summary>`
  - Allowed types: `feat`, `fix`, `docs`, `chore`, `test`, `refactor`, `style`, `perf`, `ci`.
  - Keep each commit small, logical, and easy to review.
- **Review before commit/push.** Present changes to the user for review and wait for explicit approval before committing or pushing to `origin` (`https://github.com/gurupawan265/support-agents`).

## 2. Security & Data Hygiene

- **Never commit secrets.** No API keys, tokens, credentials, or `.env` files in git history or documentation. Use `.env.example` with placeholders only.
- **Never commit raw datasets.** `data/raw/` (and derived CSV/Parquet/SQLite files) must remain excluded via `.gitignore`.
- **Pin safe dependencies.** Avoid known compromised versions of packages (e.g., avoid `litellm` 1.82.7 / 1.82.8; prefer `litellm>=1.84`).
- **No real PII.** Only use public datasets and fictional store/user data.

## 3. Communication & Transparency

- **Explain each change.** Whenever creating, editing, or deleting a file, briefly explain *what* changed and *why* to the user.
- **Mark unverified facts.** Never guess license terms, API limits, model capabilities, or package compatibility. Verify from official sources and explicitly mark anything that could not be verified.

## 4. SDLC & Phase Discipline

- Follow the agreed SDLC phases in order.
- Do **not** write application code during **Phase 0 (Planning)**.
- Keep documentation concise, accurate, and updated alongside code in later phases.
- Prefer simple, readable, testable Python code following standard formatting and type hints once implementation begins.
