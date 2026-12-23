# Permeability Studio

**Version 1.1.0 — atmospheric fall-off and expanded pulse-decay analysis**

Permeability Studio is a Python/PySide6 desktop application for processing gas pulse-decay experiments, calibrating gas-accessible volumes, and estimating permeability and porosity. The original public release was based on an internally developed and tested application previously designated 4.5.2. Historical numerical methods and saved-session schemas are preserved.

## Features

- Import pressure/temperature recordings and interactively select valve-opening times and stabilized initial/final regions.
- Estimate upstream, downstream, and dead volumes from check-plug expansion measurements.
- Compute pulse-decay permeability with late-time analysis and finite-difference forward/history-matching models (reference explicit and adaptive BDF integration).
- Estimate gas-accessible porosity from gas balance and review multiple pulses with Klinkenberg regression.
- Analyze pre-pressurized downstream-generated closed pulses and atmospheric fall-off (measured outlet pressure, optional recorded-temperature correction), with a same-sample cross-validation table.
- Accelerate atmospheric fall-off history matching using adaptive Radau or BDF integration and optional outlet-pressure averaging.
- Estimate intrinsic permeability and Klinkenberg slip jointly from nonlinear fall-off data; review parameter sensitivity and identifiability warnings.
- Cross-check fall-off estimates using a finite-storage analytical tail and nonlinear quasi-steady analytical fit; each has distinct assumptions and limitations.
- Inspect plots, model fits, and export analysis/session results.

## Requirements

Windows (or a supported platform with PySide6) and Python with the dependencies in `requirements.txt`.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python permeability_studio.py
```

Alternative launcher: `python pulse_log_selector.py`.

## Windows executable

Run `build_windows.bat` on a Windows computer with Python installed to produce `dist\permeability_studio.exe` (single-file distribution). The script creates a separate `.venv-build` environment. Alternatively see [Windows build instructions](docs/WINDOWS_APP.md).

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Pulse picker](docs/PULSE_PICKER_GUIDE.md)
- [Calibration](docs/CALIBRATION_GUIDE.md)
- [Permeability analysis](docs/PERMEABILITY_GUIDE.md)
- [Porosity and Klinkenberg regression](docs/POROSITY_AND_KLINKENBERG.md)
- [Adaptive FDM](docs/ADAPTIVE_FDM.md)
- [Experiment modes and cross-validation](docs/EXPERIMENT_MODES.md)
- [Pressure and vacuum units](docs/VACUUM_AND_PRESSURE_UNITS.md)
- [Shale Sample 1 reference inputs and dimensions](docs/SHALE_SAMPLE_1_INPUTS.md)

## Scientific scope

Review the assumptions, pressure basis, calibration topology, convergence, and fit warnings before interpreting experimental results. The baseline pulse-decay treatment includes assumptions about isothermal gas flow, calibrated boundary storage, and constitutive transport laws; model outputs are not independent experimental validation.


## Example sessions

- `examples/pulse_session.json`: recorded shale-sample pulse-decay data with captured pulses and analysis results. Open through the application session loader.
- `examples/check_plug_session.json`: check-plug volume-calibration session. Open from the calibration tab.

The example datasets are anonymized for source-path and sample-label disclosure; they retain original measured values and acquisition timestamps. [Reference chamber volumes and plug dimensions](docs/SHALE_SAMPLE_1_INPUTS.md) are provided separately for testing; these differ from values stored in the original session and have not replaced them.

