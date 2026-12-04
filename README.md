# Adaptive Spot Bot — starter
Phase 00 design draft + Phase 01 offline foundation. No trading or API connectivity implemented. Risk assumptions pending approval. Windows PowerShell from project root:
```powershell
py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install pytest
$env:PYTHONPATH = Join-Path (Get-Location).Path src
& .\.venv\Scripts\python.exe -m trading_bot check-config
& .\.venv\Scripts\python.exe -m pytest -q
```
If using Git, initialize locally with `git init` after extracting. Do not paste secrets into agent chat. Read AGENTS.md and docs/PHASE_STATUS.md before proceeding. Next: Phase 02.01 contract review only, no signed requests/orders. This project is separate from the stock bot.
