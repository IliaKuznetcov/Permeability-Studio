"""Pressure-driven ideal-gas transport (SI, absolute pressure).

Cell-centred finite volumes include the whole core pore volume. The measured
pressure at one end is an imposed Dirichlet boundary, not a fitted reservoir.
Storage at the opposite end is dynamic. Reversing spatial orientation maps
measured-inlet charging to the same equations as measured-outlet drainage.
"""
import numpy as np
from scipy.integrate import solve_ivp
from scipy.sparse import lil_matrix

ENGINE_VERSION = 'pressure-driven-bdf-2'
RTOL = 1e-8
ATOL_PA = .01


def run_falloff(*, V_up, L, D, porosity, k, mu, b, P_initial,
                time_s, outlet_pa, N=40, max_evaluations=250000,
                check_cancel=None, storage_temperature_k=None,
                core_temperature_k=None, initial_storage_temperature_k=None,
                initial_core_temperature_k=None):
    """Solve from valve opening with core and dynamic tank initially equilibrated.

    Inventory is Tref × pressure × volume / temperature (proportional to moles).
    The cumulative outlet flux is signed: negative means flow into the core.
    No closed downstream tank or artificial equilibrium is introduced.
    """
    t = np.asarray(time_s, dtype=float)
    outlet = np.asarray(outlet_pa, dtype=float)
    if (t.ndim != 1 or len(t) < 5 or outlet.shape != t.shape or
            not np.isfinite(t).all() or not np.isfinite(outlet).all() or
            np.any(outlet <= 0) or t[0] < 0 or np.any(np.diff(t) <= 0)):
        raise ValueError('Fall-off requires a complete positive absolute downstream pressure history at increasing times.')
    if (not np.isfinite([V_up,L,D,porosity,k,mu,b,P_initial]).all() or
            min(V_up,L,D,k,mu,P_initial) <= 0 or not 0 < porosity < 1 or
            b < 0 or int(N)!=N or N < 4 or max_evaluations < 1):
        raise ValueError('Invalid fall-off physical or numerical inputs.')
    N=int(N)
    Tref=298.15
    Ts=np.full_like(t,Tref) if storage_temperature_k is None else np.asarray(storage_temperature_k,float)
    Tc=np.full_like(t,Tref) if core_temperature_k is None else np.asarray(core_temperature_k,float)
    Tsi=Ts[0] if initial_storage_temperature_k is None else initial_storage_temperature_k
    Tci=Tc[0] if initial_core_temperature_k is None else initial_core_temperature_k
    if (Ts.shape!=t.shape or Tc.shape!=t.shape or
            not np.isfinite(np.r_[Ts,Tc,Tsi,Tci]).all() or min(Ts.min(),Tc.min(),Tsi,Tci)<=0):
        raise ValueError('Temperature correction requires complete, positive absolute temperature histories and initial temperatures.')
    area=np.pi*D**2/4
    dx=L/N
    volumes=np.r_[V_up,np.full(N,porosity*area*dx)]
    total=float(volumes.sum())
    scale=max(P_initial,float(outlet.max()))+b
    # State is concentration scaled by Tref/scale, not pressure: this makes
    # gas conservation exact even when temperature changes. Last state is
    # cumulative exported inventory/(scale*Vtotal).
    initial=np.r_[P_initial*Tref/(scale*Tsi),np.full(N,P_initial*Tref/(scale*Tci)),0.]
    # Boundary-to-first-cell and last-cell-to-outlet distances are dx/2.
    conductance=np.full(N+1,k*area*scale/(2*mu*dx))
    conductance[[0,-1]]*=2
    sparse=lil_matrix((N+2,N+2),dtype=int)
    for j in range(N+1):
        sparse[j,max(0,j-1):min(N+1,j+2)]=1
    sparse[-1,N]=1
    calls=0

    def rhs(time,state):
        nonlocal calls
        if check_cancel:check_cancel()
        calls+=1
        if calls>max_evaluations:
            raise ValueError('Fall-off BDF exceeded maximum solver work. Review grid, inputs and pressure history.')
        ts=np.interp(time,t,Ts)
        tc=np.interp(time,t,Tc)
        pressure=state[:-1]*np.r_[ts,np.full(N,tc)]/Tref
        downstream=np.interp(time,t,outlet)/scale
        squared=(np.r_[pressure,downstream]+b/scale)**2
        # Positive flux is from upstream to downstream. Flux here /scale.
        flux=conductance*(squared[:-1]-squared[1:])*Tref/tc
        return np.r_[-flux[0]/volumes[0],(flux[:-1]-flux[1:])/volumes[1:],flux[-1]/total]

    solution=solve_ivp(rhs,(0.,float(t[-1])),initial,method='BDF',
        jac_sparsity=sparse.tocsc(),rtol=RTOL,atol=ATOL_PA/scale,dense_output=True)
    if check_cancel:check_cancel()
    if not solution.success:
        raise ValueError('Fall-off BDF failed: '+solution.message)
    storage_t=np.interp(solution.t,t,Ts)
    core_t=np.interp(solution.t,t,Tc)
    pressure=solution.y[:-1]*scale*np.vstack((storage_t,np.tile(core_t,(N,1))))/Tref
    inventory=volumes@solution.y[:-1]*scale
    exported=solution.y[-1]*scale*total
    closure=(inventory+exported-inventory[0])/inventory[0]

    def evaluate(times):
        times=np.asarray(times,dtype=float)
        if not np.isfinite(times).all() or np.any(times<0) or np.any(times>t[-1]):
            raise ValueError('Fall-off interpolation outside simulated interval.')
        values=solution.sol(times)[0]*scale*np.interp(times,t,Ts)/Tref
        if not np.isfinite(values).all() or np.any(values<=0):
            raise ValueError('Fall-off produced nonphysical absolute pressure.')
        return values

    if not np.isfinite(pressure).all() or np.any(pressure<=0):
        raise ValueError('Fall-off produced nonphysical absolute pressure.')
    return dict(time=solution.t,P_up=pressure[0],
        P_down=np.interp(solution.t,t,outlet),P_final=pressure[1:,-1],
        evaluate_upstream=evaluate,dx=dx,dt=None,num_steps=len(solution.t)-1,
        inventory=inventory,exported_inventory=exported,inventory_reference_temperature_k=Tref,
        max_inventory_error=float(np.max(abs(closure))),
        engine_version=ENGINE_VERSION,rtol=RTOL,atol_pa=ATOL_PA,
        nfev=solution.nfev,njev=solution.njev,nlu=solution.nlu)
