"""Analytical limiting models for isothermal fall-off to a constant outlet.

The finite-storage first eigenmode is exact for the linearized PDE at late
time. The nonlinear reservoir solution is exact only in the quasi-steady
(negligible core gas storage) limit. Neither replaces the measured-boundary
transient solver for a large pulse with finite storage.
"""
from hashlib import sha256
import numpy as np
from scipy.optimize import brentq, least_squares

from .permeability import (
    FALLOFF, ISOTHERMAL, FIXED_SLIP, VARIABLE_SLIP, MICRODARCY_M2,
    TIME_TOLERANCE_S, analysis_fingerprint, validate_absolute_states,
    _check_cancel,
)

ANALYTICAL_VERSION = 'falloff-analytical-v1'
TAIL_METHOD = 'falloff_tail'
QS_METHOD = 'falloff_analytical'


def method_fingerprint(project, pulse, settings, method):
    """Preserve legacy fingerprints; independently version analytical records."""
    base = analysis_fingerprint(project, pulse, settings)
    if method in (TAIL_METHOD, QS_METHOD):
        return sha256(f'{base}:{ANALYTICAL_VERSION}:{method}'.encode()).hexdigest()
    return base


def _validate(trace, settings):
    settings.validate()
    validate_absolute_states(trace)
    if trace.pressure_error:
        raise ValueError(trace.pressure_error)
    if settings.experiment_mode != FALLOFF:
        raise ValueError('These analytical solutions are for atmospheric fall-off only.')
    if settings.thermal_model != ISOTHERMAL:
        raise ValueError('Analytical fall-off requires the isothermal model. Use FDM for recorded temperatures.')
    t = np.asarray(trace.time_s)
    if len(t)<5 or not np.isfinite(t).all() or t[0]<0 or np.any(np.diff(t)<=0):
        raise ValueError('Require at least five increasing valve-relative times.')


def _interval(trace, start, end):
    t = np.asarray(trace.time_s)
    if not (0 <= start < end <= t[-1]+TIME_TOLERANCE_S):
        raise ValueError('Select an increasing analysis interval within the captured transient.')
    mask = (t>=start-TIME_TOLERANCE_S)&(t<=end+TIME_TOLERANCE_S)
    if mask.sum()<5:
        raise ValueError('The analytical interval needs at least five observations.')
    pd = np.asarray(trace.downstream_pa)[mask]
    if not np.isfinite(pd).all() or np.any(pd<=0):
        raise ValueError('Analytical fall-off needs a complete positive measured outlet in the selected interval.')
    return mask, float(np.mean(pd)), float(np.std(pd)), float(np.ptp(pd))


def _geometry(settings):
    area = np.pi*settings.diameter_m**2/4
    vp = settings.porosity*area*settings.length_m
    return area, vp/settings.upstream_volume_m3


def _warnings(trace, settings, pd, std, span):
    # The analytical approximation differs from the numerical boundary treatment.
    warnings = [w for w in trace.warnings if 'outlet is open and measured' not in w
                and 'Imposed pressure from valve opening' not in w]
    warnings.extend([
        'Analytical approximation uses a constant absolute outlet equal to the raw measured mean over the selected interval; FDM uses the measured time-dependent boundary.',
        'Isothermal, ideal gas, constant viscosity, Darcy-Klinkenberg transport. Effective-stress dependence and inertial resistance are not modeled.',
    ])
    if span>max(6*settings.sigma_down_pa,.02*pd):
        warnings.append('Outlet varies appreciably inside the selected interval; the constant-outlet approximation may be poor.')
    if settings.outlet_average_samples>1:
        warnings.append('Outlet averaging controls apply only to the numerical solver; analytical reference uses raw outlet samples.')
    return warnings


def falloff_eigenvalue(a):
    """First root of q tan(q)=Vp/Vu, without evaluating a pole."""
    if not np.isfinite(a) or a<=0:
        raise ValueError('Require positive finite pore-to-upstream volume ratio.')
    return float(brentq(lambda q:q*np.sin(q)-a*np.cos(q),0,np.pi/2,xtol=1e-14))


def fit_falloff_tail(trace, settings):
    """Finite-storage late-time estimator using ln(Pu-Pout).

    Linearized around Pout, a finite upstream tank is a dynamic boundary.
    Lambda = (k_inf*(Pout+b)/(phi*mu))*q^2/L^2.
    Only k_app(Pout) is identifiable from the single eigenvalue.
    """
    _validate(trace,settings)
    interval,pd,pd_std,pd_span=_interval(trace,settings.late_start_s,settings.late_end_s)
    t=np.asarray(trace.time_s)
    pu=np.asarray(trace.upstream_pa)
    dp=pu-pd
    # Do not log pressures below the selected floor or below sensor resolution.
    floor=max(settings.delta_floor_pa,3*np.hypot(settings.sigma_up_pa,settings.sigma_down_pa),
              3*pd_std)
    valid=interval & np.isfinite(dp) & (dp>floor)
    if valid.sum()<5:
        raise ValueError('Tail needs five positive excess pressures above the noise floor; choose an earlier interval.')
    x=t[valid]
    normalization=trace.initial_upstream_pa-pd
    if normalization<=0:
        raise ValueError('Initial upstream pressure must exceed the constant outlet.')
    y=np.log(dp[valid]/normalization)
    slope,intercept=np.polyfit(x,y,1)
    if slope>=0 or np.ptp(dp[valid])<=3*settings.sigma_up_pa:
        raise ValueError('Selected tail has no resolvable decay.')
    pred=slope*x+intercept
    sse=float(np.sum((y-pred)**2))
    sst=float(np.sum((y-y.mean())**2))
    if sst<=0:
        raise ValueError('Selected tail has no measurable logarithmic decay.')
    r2=1-sse/sst
    _,a=_geometry(settings)
    q=falloff_eigenvalue(a)
    factor=q*q/a
    k_app=float(-slope*settings.porosity*settings.viscosity_pa_s*settings.length_m**2/(pd*q*q))
    # A single late-time mode estimates apparent permeability at Pout. Only
    # independent fixed b can convert it to intrinsic permeability.
    fixed=settings.slip_fit_mode==FIXED_SLIP
    b=settings.slip_pa if fixed else None
    k_inf=k_app/(1+b/pd) if fixed else None
    warnings=_warnings(trace,settings,pd,pd_std,pd_span)
    warnings.append('Single-mode small-perturbation solution; only apparent permeability at the constant outlet is independently identified. Earlier modes and nonlinear pressure diffusion are omitted.')
    if not fixed:
        warnings.append('Fit k and b is not identifiable from a single tail eigenvalue; no intrinsic estimate or fitted b is reported. Select Fixed b to apply an independently known slip factor.')
    # Nonlinearity is controlled by DeltaP/(Pout+b). If b is not fixed, use
    # conservative b=0 rather than interpreting the initial guess as data.
    fraction=float(np.max(dp[valid])/(pd+(b if fixed else 0)))
    if fraction>.1:
        warnings.append('Maximum excess pressure exceeds 10% of Pout+b (b=0 if unknown); choose a later tail or use the full nonlinear FDM.')
    if r2<.98:
        warnings.append('Tail R-squared below 0.98; inspect semilog curvature and sensor offsets.')
    excluded=int(interval.sum()-valid.sum())
    if excluded:
        warnings.append(f'Excluded {excluded} missing or below-noise-floor tail observations.')
    mid=len(x)//2
    if mid>=3 and len(x)-mid>=3:
        first,last=np.polyfit(x[:mid],y[:mid],1)[0],np.polyfit(x[mid:],y[mid:],1)[0]
        if abs(first-last)/abs(slope)>.2:
            warnings.append('First/second half tail slopes differ by >20%; a single late-time mode is not established.')
    prediction=pd+normalization*np.exp(pred)
    residual=prediction-pu[valid]
    return dict(method='Fall-off finite-storage analytical first mode',
        analytical_version=ANALYTICAL_VERSION,experiment_mode=FALLOFF,
        thermal_model=ISOTHERMAL,tail_start_s=settings.late_start_s,tail_end_s=settings.late_end_s,
        outlet_reference_pa=pd,outlet_std_pa=pd_std,outlet_span_pa=pd_span,
        normalization_pa=float(normalization),noise_floor_pa=float(floor),
        k_apparent_m2=k_app,k_apparent_microdarcy=k_app/MICRODARCY_M2,
        negligible_storage_microdarcy=k_app*factor/MICRODARCY_M2,
        conditional_intrinsic_k_m2=k_inf,
        conditional_intrinsic_microdarcy=k_inf/MICRODARCY_M2 if k_inf is not None else None,
        fixed_slip_pa=b,slip_fit_mode=settings.slip_fit_mode,
        slope_per_s=float(slope),intercept=float(intercept),r_squared=float(r2),
        theta_1=q,storage_ratio=float(a),storage_factor=float(factor),
        max_relative_excess=fraction,samples=int(valid.sum()),excluded=excluded,
        rmse_upstream_pa=float(np.sqrt(np.mean(residual**2))),rmse_downstream_pa=None,
        time_s=x.tolist(),log_normalized_delta=y.tolist(),predicted_log_delta=pred.tolist(),
        simulated_upstream_pa=prediction.tolist(),upstream_residual_pa=residual.tolist(),
        warnings=warnings)


def quasi_steady_pressure(elapsed_s, p_initial, pd, k, b, *, area, length, mu, volume):
    """Exact solution of the lumped nonlinear tank ODE with fixed outlet."""
    if not (p_initial>pd>0 and k>0 and b>=0 and min(area,length,mu,volume)>0):
        raise ValueError('Require physical quasi-steady pressure and geometry.')
    rate=k*area*(pd+b)/(mu*length*volume)
    z=(p_initial-pd)/(p_initial+pd+2*b)*np.exp(-rate*np.asarray(elapsed_s))
    return pd+2*(pd+b)*z/(1-z)


def fit_falloff_quasi_steady(trace, settings, *, cancel=None, progress=None):
    """Fit k (and optionally b) using the full nonlinear lumped solution.

    Start at the pre-opening plateau if fitting from valve t=0; when the
    selected interval starts later, anchor the solution to its first finite
    upstream observation. This avoids backward extrapolation through an
    excluded valve-opening transient, but makes that observation an input.
    """
    _validate(trace,settings)
    interval,pd,pd_std,pd_span=_interval(trace,settings.fit_start_s,settings.fit_end_s)
    t=np.asarray(trace.time_s)
    pu=np.asarray(trace.upstream_pa)
    mask=interval&np.isfinite(pu)&(pu>0)
    if mask.sum()<5 or np.ptp(pu[mask])<=3*settings.sigma_up_pa:
        raise ValueError('Analytical fit requires at least five positive upstream observations and resolvable decay.')
    x=t[mask]; observed=pu[mask]
    at_valve=settings.fit_start_s<=TIME_TOLERANCE_S
    t0=0. if at_valve else float(x[0])
    p0=float(trace.initial_upstream_pa if at_valve else observed[0])
    if p0<=pd or p0-observed[-1]<=3*settings.sigma_up_pa:
        raise ValueError('Selected interval does not represent a resolvable fall-off from the initial pressure.')
    elapsed=x-t0
    area,a=_geometry(settings)
    joint=settings.slip_fit_mode==VARIABLE_SLIP
    scale=max(pd,settings.slip_pa,1000.)
    init=[np.log(settings.initial_k_m2/MICRODARCY_M2)]
    lo=[np.log(settings.min_k_m2/MICRODARCY_M2)]
    hi=[np.log(settings.max_k_m2/MICRODARCY_M2)]
    if joint:
        init.append(settings.slip_pa/scale)
        lo.append(settings.min_slip_pa/scale)
        hi.append(settings.max_slip_pa/scale)
    def parameters(v):
        return MICRODARCY_M2*float(np.exp(v[0])),float(v[1]*scale if joint else settings.slip_pa)
    def predict(v):
        k,b=parameters(v)
        return quasi_steady_pressure(elapsed,p0,pd,k,b,area=area,length=settings.length_m,
            mu=settings.viscosity_pa_s,volume=settings.upstream_volume_m3)
    def residual(v):
        _check_cancel(cancel)
        return (predict(v)-observed)/settings.sigma_up_pa
    if progress:
        progress('Fitting nonlinear closed-form fall-off (quasi-steady).')
    fit=least_squares(residual,init,bounds=(lo,hi),jac='3-point',max_nfev=100,
        ftol=1e-10,xtol=1e-10,gtol=1e-10)
    if not fit.success:
        raise ValueError('Analytical fall-off fit did not converge: '+fit.message)
    k,b=parameters(fit.x)
    prediction=predict(fit.x)
    res=prediction-observed
    warnings=_warnings(trace,settings,pd,pd_std,pd_span)
    warnings.append('Quasi-steady approximation neglects core pore gas accumulation and assumes an instantaneous steady pressure profile; it is not the finite-storage transient solution.')
    if a>.05:
        warnings.append('Pore-to-upstream volume ratio exceeds 5%; neglecting core storage may bias k and b. Compare with the finite-storage tail and full FDM.')
    if not at_valve:
        warnings.append('Analytical curve is anchored to the first retained upstream measurement in the selected fit interval; this measurement is an initial condition.')
    if np.any(fit.active_mask):
        warnings.append('One or more parameters reached a search bound; review model adequacy and identifiability.')
    cosine=None
    if joint:
        norm=np.linalg.norm(fit.jac,axis=0)
        if np.all(norm>0):
            cosine=float(np.clip(np.dot(fit.jac[:,0],fit.jac[:,1])/np.prod(norm),-1,1))
        if cosine is None or abs(cosine)>.95:
            warnings.append('Joint-fit sensitivity indicates strongly overlapping k and b effects; validate with independently measured slip or repeated pulses.')
    return dict(method='Fall-off nonlinear analytical quasi-steady reservoir fit',
        analytical_version=ANALYTICAL_VERSION,experiment_mode=FALLOFF,thermal_model=ISOTHERMAL,
        fit_start_s=settings.fit_start_s,fit_end_s=settings.fit_end_s,
        outlet_reference_pa=pd,outlet_std_pa=pd_std,outlet_span_pa=pd_span,
        storage_ratio=float(a),initial_condition_time_s=t0,initial_condition_pressure_pa=p0,
        initial_condition_source='pre-opening plateau' if at_valve else 'first retained upstream sample',
        fitted_k_m2=k,fitted_k_microdarcy=k/MICRODARCY_M2,slip_fit_mode=settings.slip_fit_mode,
        fixed_slip_pa=None if joint else b,fitted_slip_pa=b if joint else None,
        initial_slip_pa=settings.slip_pa,slip_bounds_pa=[settings.min_slip_pa,settings.max_slip_pa] if joint else None,
        slip_sensitivity_cosine=cosine,
        apparent_at_outlet_microdarcy=k*(1+b/pd)/MICRODARCY_M2,
        rmse_upstream_pa=float(np.sqrt(np.mean(res**2))),rmse_downstream_pa=None,
        normalized_cost=float(fit.cost),evaluations=int(fit.nfev),
        samples=int(mask.sum()),time_s=x.tolist(),simulated_upstream_pa=prediction.tolist(),
        upstream_residual_pa=res.tolist(),warnings=warnings)
