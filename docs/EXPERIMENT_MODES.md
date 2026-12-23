# Experiment modes and cross-validation

Use the same Sample ID for all tests on a plug. Select the experiment
topology in the Permeability analysis dialog for each captured record.
The historical closed-system FDM and late-time analysis are unchanged.

## Closed pulse decay (vacuum or non-vacuum)

With both tanks isolated from gas supply and exhaust after opening the
pulse valve, the core starts at the downstream plateau pressure. Use the
existing calibration, initial upstream arrangement (Combined storage or
Isolated tank), Dicker–Smits tail estimate, closed Boyle porosity, and FDM.
An initially evacuated downstream tank is only one possible initial condition.

## Pre-pressurized downstream pulse (sealed downstream tank)

1. Pressurize the core and both tanks with N2 and allow pressure to equalize.
   Record the nominal pre-test net stress.
2. Isolate the downstream tank VD from the core. Vent VD to atmosphere,
   leaving the core, connected upstream storage VU+DU and downstream-side
   dead volume DD (on the core side of the valve) at the high pressure.
3. **Close the downstream vent**, isolate the gas supply, then open the
   core-to-downstream tank valve. This establishes valve t=0.
4. Capture the high upstream and low vented downstream plateaus immediately
   before reconnection and the final equalized plateaus after the pulse.
   Select Pre-pressurized downstream pulse and enter calibrated DD along
   with the two total connected volumes.

The core initially has approximately uniform high upstream pressure.
The valve reconnects low-pressure VD to high-pressure DD. Rapid isothermal
mixing gives Pmix=(VD Pvent+DD Phigh)/(VD+DD). The BDF spatial discretization
also includes the small core boundary half cell in this mixing step, which
preserves the complete initial gas inventory exactly. The solver then
predicts **both** tank pressures; no pressure trace is prescribed.

Closed-inventory equilibrium is
`Pf = [(VU+DU+DD+Vp)Phigh + VD Pvent]/(VU+DU+DD+VD+Vp)`.
Here Vp is connected core pore volume. The reversed gas-balance porosity
uses the same initial inventories; it allows a core gas-density decrease.
Late-time Dicker–Smits eigenvalue analysis is unchanged because both tanks
are sealed. Use only the small-differential late-time interval.

## Atmospheric fall-off (measured outlet)

1. Select stabilized pre-drainage upstream pressure and temperature windows.
   The core and connected upstream volume must be initially gas-equilibrated.
2. Isolate the gas supply; use the opening of the core-to-downstream valve
   (with downstream exhaust open) as t=0. Keep the full pressure history,
   including initial outlet disturbances, in the capture.
3. Use Atmospheric fall-off and measured connected upstream volume VU+DU.
   The outlet pressure is imposed from its measured absolute-pressure trace,
   even if it is close to atmospheric pressure throughout.
4. Fit upstream pressure only. The downstream volume is not used by this
   boundary condition.

### Optional outlet boundary averaging

The **Outlet averaging (samples)** input defaults to **Raw (no averaging)**.
A setting of 10 averages blocks of ten consecutive outlet samples at
their mean times and linearly reconstructs those pressure values at the
original timestamps. **Keep initial outlet raw (s)** defaults to 60 s;
all samples through that time (and at least the first sample) remain raw.
The final block mean is held to the last recorded time. The sample count
is not a time window when sampling is irregular.

This may reduce numerical work caused by high-frequency outlet sensor
noise. It is not a clipping rule, and should not suppress genuine outlet
transients. The upstream pressure and residual observations are unchanged.
The preview shows measured and averaged-imposed downstream pressure.
Export records the boundary processing settings, RMS and maximum pressure
changes, original measured outlet and actual imposed pressure. Compare
against raw-boundary fits on each sample before using averaging in a report.

The downstream pressure transducer must represent outlet face pressure.
An outlet restriction, valve loss, or pressure gradient between sensor
and core face can bias the inferred permeability. The real outlet need
not equal standard sea-level atmospheric pressure; use the recorded
absolute pressure and measured local barometric pressure for gauge data.

## Temperature and physical model

Atmospheric fall-off uses an implicit finite-volume solver. In the
**FDM time integrator** selector, choose **Adaptive BDF** (the existing
reference implementation) or **Adaptive Radau**. Radau uses an analytical
pressure/concentration Jacobian and a faster, algebraically equivalent
isothermal right-hand side; measured outlet pressure, conservation, grid,
temperature correction and fixed-slip physics are unchanged. Both fall-off
integrators use rtol=1e-6 and an absolute pressure tolerance of 0.5 Pa.
Radau is not used for sealed pulse-decay. The selected backend is saved
in the analysis settings and result, so switching requires a new match.
Each
of N core cells carries the full cell pore volume; the dynamic tank is a
separate rigid storage volume. The imposed boundary is one end of the core.
The gas is ideal with constant viscosity and Klinkenberg coefficient b:

```
n R = V P / T
Ndot R = -k A/(2 mu T_core) * d[(P+b)^2]/dx
```

The fixed-slip pressure-potential law is used along the core; the signed
integrated boundary flux and remaining inventory are checked for numerical
gas conservation. Time-scaling
the closed solution is not valid for a time-varying boundary forcing.

The thermal options are:

- **Isothermal:** same fixed gas temperature throughout; its actual value
  cancels from the pressure equations.
- **Recorded tanks; constant core T:** assign upstream and downstream
  temperature channels and enter a representative constant core temperature.
  The dynamic tank uses its time-varying measured temperature in nR=VP/T.
- **Recorded tanks and core/proxy T:** additionally select a core
  temperature channel (or an explicitly justified proxy). Core temperature
  is assumed uniform in space but may vary in time.

The open downstream tank temperature does not enter storage because pressure
is prescribed there. The two tank temperature histories are validated
when correction is enabled. A tank temperature does not automatically
equal the core temperature; choose a proxy only if experimentally justified.
The model does not solve the thermal energy balance, real-gas viscosity
changes, adsorption, inertia, or stress-dependent permeability. Use the
recorded temperature histories as diagnostic evidence even when choosing
the isothermal model. Missing or nonphysical pressure/temperature readings
in a prescribed boundary are rejected, not clipped.

## Cross-validation and limitations

Use independently measured gas-accessible porosity for the atmospheric
fall-off (and preferably consistently across all modes). Closed Boyle porosity
and the closed Dicker–Smits tail calculation are disabled for fall-off, since
the tracked gas inventory exchanges mass at the measured boundary.

Fit k with a common fixed b (e.g. the independently estimated Klinkenberg
coefficient from comparable closed pulses), and use **Compare tests…** for
the same Sample ID. It displays saved valid FDM and fall-off analytical estimates, porosity,
slip, nominal pre-test net stress, and channel-specific RMSE. The analytical
tail identifies apparent permeability at the outlet, not an independent
intrinsic k and b pair. An imposed
channel is explicitly labeled, not assigned a misleading zero residual.
The optional pre-test net stress is metadata; it does not modify k.

For comparable intrinsic k, use the same calibrated geometry, gas
viscosity, porosity and slip; compare similar effective stress and
temperature. Nominal pre-test net stress is not constant during a pulse
or fall-off if confining pressure stays fixed. Separate stress groups
before fitting Klinkenberg regressions. At fixed b, k is conditional on
that value; agreement across modes is a consistency check, not a
certification of reference permeability.

Check grid convergence (e.g. 40, 80 and 160 cells), valve timing,
transducer offsets and fit-window sensitivity. A complete pressure
boundary and valid absolute pressure are necessary. If first retained
sample is after t=0, its boundary pressure and temperature are held back
to t=0: review this approximation. Do not treat injected/vented transients
as closed systems. If only a closed post-injection transient is used,
ensure the initial core profile is sufficiently well represented.

## Numerical verification

Run from the repository root:

```powershell
python -m unittest discover -s tests -v
```

Tests cover synthetic inverse recovery, signed inventory closure,
temperature-corrected fall-off, downstream-generated closed pulse and
reversed gas-balance porosity, grid refinement, a zero-gradient
limit, independent linearized drainage eigenvalue, legacy closed-pulse
equivalence and rejection of invalid boundaries/regressions. Validate
against actual pressure and temperature logs before releasing a reference
sample or a production executable.

### Optional joint Klinkenberg fit (atmospheric fall-off)

The default **Fixed b** workflow remains unchanged. Choose **Fit k and b**
to estimate intrinsic permeability and nonnegative slip factor from the
selected upstream pressure transient. The b input becomes an initial
guess, with user-defined minimum and maximum in the current pressure unit.
The forward model and measured-outlet boundary do not change. Nonlinear
least squares uses log-scaled intrinsic permeability and a pressure-scaled
b, with a bounded finite-difference sensitivity matrix. Effective apparent
permeability varies with absolute pressure as k_app(p) = k_inf (1 + b/p).

A broad pressure range helps separate k_inf and b; a late-time interval alone
typically constrains only their combination. A near-unity absolute sensitivity
cosine (or ill-conditioned scaled Jacobian) triggers a warning. This is a
local sensitivity indicator, not a confidence interval or proof of uniqueness.
In a constant-overburden experiment the changing effective stress may
also change permeability. Review residuals, bounds, repeats, stress conditions,
and matches against the raw outlet before reporting joint estimates.
The export contains the fitted slip, initial slip, bounds, sensitivity diagnostics
and the solver settings; legacy fixed-slip records remain valid.

## Analytical fall-off models (constant outlet, isothermal)

These are independent limiting models, not exact solutions of the full
nonlinear PDE with finite core storage and a measured time-dependent outlet.
Use absolute pressures and the calibrated connected upstream volume Vu.
Both methods use a constant outlet pressure Po equal to the arithmetic mean
of the **raw** downstream observations within the selected interval. Outlet
averaging is only used by the numerical solver. The outlet is not fitted.
The thermal-correction modes require the full numerical solver.

### Finite-storage analytical tail (open-outlet analogue of Dicker-Smits)

For intrinsic permeability k, constant Klinkenberg b, porosity phi, gas
viscosity mu, core area A, length L, and uniform temperature, mass conservation
and gas Darcy flow give:

    phi * dP/dt = (k/mu) * d/dx[(P+b) * dP/dx]

Initial state: P(x,0) = Pu(0) = initial equilibrated pressure.
Boundary conditions: P(0,t) = Pu(t), P(L,t) = Po, and

    Vu * dPu/dt = (k*A/mu) * (Pu+b) * dP/dx at x=0.

This is not a closed two-tank experiment. There is no downstream storage
equation. Let u = P - Po and assume |u|/(Po+b) << 1, so that

    du/dt = D * d²u/dx²,   D = k*(Po+b)/(phi*mu)

The boundary tank has Vu*du(0,t)/dt = A*phi*D*du/dx at x=0;
the outlet has u(L,t) = 0. For the separated first eigenmode
u(x,t) = C*sin(q*(1-x/L))*exp(-lambda*t), the dynamic tank boundary
gives the characteristic equation

    q*tan(q) = a,    a = Vp/Vu = phi*A*L/Vu,
    0 < q < pi/2,   lambda = D*q²/L².

The first mode dominates sufficiently late, so

    ln((Pu-Po)/(Pu(0)-Po)) = C0 - lambda*t
    k_app(Po) = lambda*phi*mu*L²/(Po*q²)
    k_intrinsic = k_app(Po)/(1+b/Po)     [only when b is fixed independently]
    storage factor = q²/a
    k_app, negligible storage = k_app(Po)*q²/a.

Choose **Analytical tail** and adjust **Tail start/end** to select the straight
semilog interval after higher modes decay. The regression intercept is free:
the first-mode amplitude is not the initial pressure excess. The software
excludes missing and below-floor excess pressures (maximum of entered floor,
three times combined sensor noise and three times the outlet standard
deviation), and warns for curvature, excessive relative pressure excess,
or drifting outlet conditions. A high R² alone is not sufficient, especially
when the final pressure difference approaches sensor offset/noise.
With **Fit k and b** selected the result reports only apparent k at Po;
a single eigenvalue cannot separately identify intrinsic k and b.
The result is stored independently of closed-system Dicker-Smits fits
and is excluded from the closed-pulse Klinkenberg regression.

### Nonlinear quasi-steady analytical fit (large pressure range)

If core gas accumulation is negligible, integration of the steady
Darcy-Klinkenberg mass-flux law through the core gives the tank equation

    dPu/dt = -k*A/(2*mu*L*Vu) * [(Pu+b)^2 - (Po+b)^2].

For constant Po and initial Pu(t0) = P0, define

    z0 = (P0-Po)/(P0+Po+2*b)
    lambda0 = k*A*(Po+b)/(mu*L*Vu)
    z(t) = z0*exp[-lambda0*(t-t0)]
    Pu(t) = Po + 2*(Po+b)*z(t)/(1-z(t)).

Choose **Analytical fit** to fit the measured upstream pressure over the
history-fit interval with this closed-form expression. Choose Fixed b or
Fit k and b with the same bounded k and b inputs used by numerical matching.
The pre-opening plateau is the initial condition for a valve-zero fit.
If the interval begins later, the first retained upstream observation
anchors the curve; the model does not extrapolate through excluded data.

The expression retains nonlinear gas compressibility and slip but assumes
an instantaneous steady core pressure profile. It neglects pore storage;
the software flags Vp/Vu above 5% as a review heuristic, not a rigorous
accuracy guarantee. The analytical tail includes finite core storage but
requires small pressure excess instead. Joint quasi-steady fitting can
be sensitive to k/b correlation and model error; an apparently excellent
curve match may give biased parameters. Compare both analytical estimates
with the full FDM fit at comparable pressure and stress rather than using
them as automatic certification values. Tail and full-window RMSE values
refer to different intervals and are not directly comparable.

The analytical methods, warnings, fit windows, constant outlet, pore
storage ratio and parameters are exported and saved separately.
