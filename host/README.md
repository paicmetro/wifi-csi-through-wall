# csiwall (host side)

Python package for the PC side of the project: serial frame decoding, session storage,
signal processing, feature extraction, models and evaluation.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e "host[dev]"
.venv\Scripts\python -m pytest host
```

See the top-level `README.md` and `docs/` for the full picture.
