# Operations Runbook

## Notifications (`logs/notifications.jsonl`)

| Level | Meaning | What to do |
| --- | --- | --- |
| `info` | Routine progress (lesson verified, demo complete) | No action needed |
| `warn` | Recovered issue or budget reached | Check `logs/diagnostics.jsonl` if repeated |
| `action_needed` | Login required, CAPTCHA/2FA, confirmation gate, disk low, or course checkpoint | Sign in / solve challenge manually in the Chromium profile, free disk space, or reply `yes` / `no` / `continue` |
| `fatal` | Unrecoverable error or supervisor restart limit reached | Inspect the latest bundle under `logs/failures/` |

## Common Maintenance Commands

```powershell
# Validate typed config and inspect resolved values
python -m jarvis2.config --print-effective

# Run local dependency / binary / Ollama / disk checks
python -m jarvis2.core.startup_check

# Apply recommended Ollama 16 GB RAM env vars before serving
. .\scripts\ollama_env.ps1

# Launch Chromium with CDP remote debugging (isolated profile)
.\scripts\start_debug_chromium.ps1
```

## Profile Directory Security

`data/browser-profile/` stores logged-in browser sessions. Keep it excluded from git, backups, and failure bundles. Log in manually once inside that profile; Jarvis never stores passwords or attempts to bypass logins or CAPTCHAs.
