"""Pressure-driven ideal-gas transport (SI, absolute pressure).

Cell-centred finite volumes include the whole core pore volume. The measured
pressure at one end is an imposed Dirichlet boundary, not a fitted reservoir.
Storage at the opposite end is dynamic. Reversing spatial orientation maps
measured-inlet charging to the same equations as measured-outlet drainage.
"""
import numpy as np
from scipy.integrate import solve_ivp
from scipy.sparse import diags, lil_matrix

ENGINE_VERSION = 'pressure-driven-bdf-3'
RADAU_ENGINE_VERSION = 'pressure-driven-radau-1'
RTOL = 1e-6
ATOL_PA = 0.5


OUTLET_AVERAGING_VERSION = 'block-mean-v1'


def average_outlet_pressure(time_s, outlet_pa, samples=1, preserve_s=60.0):
    """Block means at mean sample times, linearly reconstructed at raw times.

    The first sample and all samples through preserve_s (from valve opening)
    are retained exactly. The terminal block mean is held to the last time.
    No upstream measurements or stored recording are altered.
    """
    t=np.asarray(time_s,dtype=float)
    p=np.asarray(outlet_pa,dtype=float)
    if (t.ndim!=1 or p.shape!=t.shape or not len(t) or
            not np.isfinite(t).all() or t[0]<0 or np.any(np.diff(t)<=0) or
            not np.isfinite(p).all() or np.any(p<=0)):
        raise ValueError('Outlet averaging requires strictly increasing time and a complete positive absolute pressure trace.')
    if (not np.isfinite(samples) or int(samples)!=samples or not 1<=samples<=1000
            or not np.isfinite(preserve_s) or preserve_s<0):
        raise ValueError('Outlet averaging requires 1–1000 samples per block and a nonnegative raw duration.')
    if samples==1:
        return p.copy()
    prefix=max(1,int(np.searchsorted(t,preserve_s,side='right')))
    if prefix>=len(t):
        return p.copy()
    starts=np.arange(prefix,len(t),int(samples))
    counts=np.diff(np.r_[starts,len(t)])
    mean_t=np.add.reduceat(t,starts)/counts
    mean_p=np.add.reduceat(p,starts)/counts
    return np.interp(t,np.r_[t[:prefix],mean_t],np.r_[p[:prefix],mean_p])


def solver_metadata(integrator):
    """Keep BDF provenance unchanged; distinguish Radau in saved results."""
    if integrator not in ('BDF', 'Radau'):
        raise ValueError('Fall-off integrator must be BDF or Radau.')
    return dict(version=RADAU_ENGINE_VERSION if integrator == 'Radau' else ENGINE_VERSION,
                rtol=RTOL, atol_pa=ATOL_PA)


def run_falloff(*, V_up, L, D, porosity, k, mu, b, P_initial,
                time_s, outlet_pa, N=40, max_evaluations=250000,
                check_cancel=None, storage_temperature_k=None,
                core_temperature_k=None, initial_storage_temperature_k=None,
                initial_core_temperature_k=None, integrator="BDF"):
    """Solve from valve opening with core and dynamic tank initially equilibrated.

    Inventory is Tref × pressure × volume / temperature (proportional to moles).
    The cumulative outlet flux is signed: negative means flow into the core.
    No closed downstream tank or artificial equilibrium is introduced.
    """
    metadata = solver_metadata(integrator)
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
            raise ValueError(f'Fall-off {integrator} exceeded maximum solver work. Review grid, inputs and pressure history.')
        # Avoid repeated allocation and interpolation of constant temperature
        # arrays for the Radau isothermal case. The equations are unchanged.
        if integrator == 'Radau' and storage_temperature_k is None and core_temperature_k is None:
            squared=np.empty(N+2)
            squared[:-1]=(state[:-1]+b/scale)**2
            squared[-1]=(np.interp(time,t,outlet)/scale+b/scale)**2
            flux=conductance*(squared[:-1]-squared[1:])
            dy=np.empty(N+2)
            dy[0]=-flux[0]/volumes[0]
            dy[1:-1]=(flux[:-1]-flux[1:])/volumes[1:]
            dy[-1]=flux[-1]/total
            return dy
        ts=np.interp(time,t,Ts)
        tc=np.interp(time,t,Tc)
        pressure=state[:-1]*np.r_[ts,np.full(N,tc)]/Tref
        downstream=np.interp(time,t,outlet)/scale
        squared=(np.r_[pressure,downstream]+b/scale)**2
        # Positive flux is from upstream to downstream. Flux here /scale.
        flux=conductance*(squared[:-1]-squared[1:])*Tref/tc
        return np.r_[-flux[0]/volumes[0],(flux[:-1]-flux[1:])/volumes[1:],flux[-1]/total]

    def jacobian(time,state):
        # Derivative of the squared shifted pressure with respect to scaled
        # concentration. Temperature and outlet pressure are prescribed inputs.
        if check_cancel:check_cancel()
        ts=np.interp(time,t,Ts)
        tc=np.interp(time,t,Tc)
        ratio=np.r_[ts,np.full(N,tc)]/Tref
        g=2*(state[:-1]*ratio+b/scale)*ratio
        C=conductance*(Tref/tc)
        diagonal=np.zeros(N+2)
        lower=np.empty(N+1)
        upper=np.zeros(N+1)
        diagonal[0]=-C[0]*g[0]/volumes[0]
        diagonal[1:-1]=-(C[:-1]+C[1:])*g[1:]/volumes[1:]
        lower[:-1]=C[:-1]*g[:-1]/volumes[1:]
        lower[-1]=C[-1]*g[-1]/total
        upper[:-1]=C[:-1]*g[1:]/volumes[:-1]
        # Dense factorization is efficient on the usual small grid (N=40).
        # Retain sparse tridiagonal structure on finer grids.
        if N <= 80:
            return np.diag(diagonal)+np.diag(lower,-1)+np.diag(upper,1)
        return diags((lower,diagonal,upper),(-1,0,1),format='csc')

    # Keep the existing BDF path unchanged as an independent reference.
    jac_options = {'jac':jacobian} if integrator == 'Radau' else {'jac_sparsity':sparse.tocsc()}
    solution=solve_ivp(rhs,(0.,float(t[-1])),initial,method=integrator,
        rtol=RTOL,atol=ATOL_PA/scale,dense_output=True,**jac_options)
    if check_cancel:check_cancel()
    if not solution.success:
        raise ValueError(f'Fall-off {integrator} failed: '+solution.message)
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
        engine_version=metadata['version'],rtol=RTOL,atol_pa=ATOL_PA,integrator=integrator,
        nfev=solution.nfev,njev=solution.njev,nlu=solution.nlu)
