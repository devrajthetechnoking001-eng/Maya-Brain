# MAYA LLM FACTORY — Phase 3 Rollback Plan

## Confirmed reserved ports
- `maya-coder`: `9001`
- `maya-general`: `9002`

## Principles
- Roll back only Maya LLM Factory components.
- Never stop/restart/modify unrelated VPS services (including existing Maya App).
- Never delete model files or repo history as a rollback shortcut.
- Never expose secrets during rollback.

## When to roll back
- Port conflict with an existing service.
- RAM exhaustion / swap thrashing / OOM risk.
- llama.cpp runtime incompatibility (`granite` or `qwen35` fails to load).
- API auth bypass, unexpected public exposure, or security concern.
- Any impact on unrelated services.

## Rollback steps (operator)

### 1) Stop Maya LLM Factory processes only
If running in foreground: stop the foreground process (Ctrl+C).

If operator installed systemd units for Maya only:
```bash
sudo systemctl stop maya-coder.service || true
sudo systemctl stop maya-general.service || true
sudo systemctl disable maya-coder.service || true
sudo systemctl disable maya-general.service || true
```
Do not run broad service restarts.

### 2) Confirm ports released
```bash
ss -ltnpH "sport = :9001" || true
ss -ltnpH "sport = :9002" || true
```
Expected: no listeners for those ports.

### 3) Confirm no stray Maya model processes
```bash
pgrep -af "llama-server|uvicorn api.coder.app|uvicorn api.general.app" || true
```
Only terminate processes that are clearly Maya LLM Factory test processes started by the operator.

### 4) Remove only Maya systemd units (if installed)
```bash
sudo rm -f /etc/systemd/system/maya-coder.service
sudo rm -f /etc/systemd/system/maya-general.service
sudo systemctl daemon-reload
```
Only remove Maya unit files named above.

### 5) Preserve config/logs for diagnosis
- Keep `maya-llm-factory/logs/` for review.
- Keep `.env.local` files outside git; rotate keys if exposure suspected.
- Keep model files.

### 6) Revert repo code only if needed
```bash
cd /home/rai/projects/Maya-Brain
git log --oneline -5
# If a bad local change was made (operator decision only):
# git revert <commit>
```
Do not rewrite pushed history.

### 7) Security rollback
- If any API key/token was exposed: revoke/rotate immediately.
- If unintended public exposure occurred: remove only the Maya-specific proxy route (operator-approved), do not alter unrelated routes.
- Verify existing Maya App still responds normally.

## Post-rollback verification
- Existing Maya App unaffected.
- No unrelated ports/services changed.
- No Maya LLM Factory listeners remain.
- RAM/CPU returned to baseline.
