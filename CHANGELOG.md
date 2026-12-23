# Changelog

## v1.1.0 — Atmospheric fall-off and expanded pulse-decay analysis (2026-12-22)

- New experiment modes: pre-pressurized downstream-generated closed pulse and atmospheric fall-off with a prescribed measured outlet pressure.
- Implicit conservative numerical fall-off model with adaptive BDF and Radau integration, optional recorded-temperature inputs, and inventory closure diagnostics.
- Configurable outlet-pressure block averaging, retaining raw data and the valve-opening transient, to reduce numerical effort.
- Fixed-slip or joint intrinsic permeability and Klinkenberg slip history matching, including bounded optimization and local sensitivity diagnostics.
- Two analytical fall-off estimators: finite-core-storage late-time eigenvalue analysis and a nonlinear quasi-steady, negligible-core-storage fit. Both assume an isothermal constant outlet; the full numerical model remains the primary method for large pulses with finite storage or varying outlet pressure.
- Saved analytical and numerical results, measured and predicted pressure/residual plots, and same-sample comparison.
- Updated governing equations, boundary conditions, limitations, and validation documentation.
- 33 automated regression tests cover inverse recovery, solvers, analytical limits and legacy behavior.

Existing closed pulse-decay, calibration and saved-session workflows are retained. Joint fits require adequate pressure range and independent validation; analytical estimates are not interchangeable with the full transient model.

## v1.0.0 — Initial public release (2026-10-29)

- PySide6 desktop application for gas pulse-decay measurements and analysis.
- Interactive pressure/temperature pulse selection and check-plug volume calibration.
- Explicit and adaptive-BDF finite-difference history matching, late-time methods, porosity and Klinkenberg analysis.
- Anonymized shale pulse-decay and check-plug example sessions.
- Documentation, Windows build script, and application icons.
