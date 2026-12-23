"""Independent regression checks for the fall-off analytical limiting models."""
import json
import unittest
from dataclasses import replace

import numpy as np
from scipy.integrate import solve_ivp
from pulse_selector.permeability import (
    AnalysisSettings,PulseTrace,simulate,FALLOFF,RECORDED_CORE,VARIABLE_SLIP,
    CLOSED_PULSE,MICRODARCY_M2,
)
from pulse_selector.falloff_analytical import (
    falloff_eigenvalue,quasi_steady_pressure,fit_falloff_tail,fit_falloff_quasi_steady,
)


class AnalyticalTests(unittest.TestCase):
    def setUp(self):
        self.k=325*MICRODARCY_M2
        self.pd=90000.
        self.p0=800000.
        self.s=AnalysisSettings(upstream_key='U',downstream_key='D',
            length_m=.05,diameter_m=.038,porosity=.15,upstream_volume_m3=57e-6,
            downstream_volume_m3=60e-6,viscosity_pa_s=1.8e-5,
            fit_start_s=0,fit_end_s=4000,late_start_s=2000,late_end_s=4000,
            slip_pa=115000,initial_k_m2=200*MICRODARCY_M2,
            min_k_m2=10*MICRODARCY_M2,max_k_m2=2000*MICRODARCY_M2,
            experiment_mode=FALLOFF,fdm_backend='Adaptive Radau',cells=100)
        self.area=np.pi*self.s.diameter_m**2/4

    def trace(self,t,p,p0=None,pd=None):
        pd=self.pd if pd is None else pd
        return PulseTrace(t,p,np.full_like(t,pd),self.p0 if p0 is None else p0,pd,float(p[-1]),pd)

    def test_eigenvalue_and_small_storage_limit(self):
        for a in (1e-7,.01,.15,1.,20.):
            q=falloff_eigenvalue(a)
            self.assertAlmostEqual(q*np.tan(q)/a,1,places=7)
        q=falloff_eigenvalue(1e-7)
        self.assertAlmostEqual(q*q/1e-7,1,places=6)

    def test_nonlinear_pressure_against_independent_tank_ode(self):
        s=self.s
        t=np.linspace(0,4000,500)
        coeff=self.k*self.area/(2*s.viscosity_pa_s*s.length_m*s.upstream_volume_m3)
        ode=solve_ivp(lambda t,y:-coeff*(y-self.pd)*(y+self.pd+2*s.slip_pa),
            (0,t[-1]),[self.p0],t_eval=t,rtol=1e-11,atol=1e-5)
        analytical=quasi_steady_pressure(t,self.p0,self.pd,self.k,s.slip_pa,
            area=self.area,length=s.length_m,mu=s.viscosity_pa_s,volume=s.upstream_volume_m3)
        np.testing.assert_allclose(analytical,ode.y[0],rtol=1e-9,atol=1e-3)

    def test_quasi_steady_fixed_and_joint_inverse(self):
        s=self.s
        t=np.linspace(0,4000,500)
        # Synthetic data generated independently, using the lumped ODE.
        coeff=self.k*self.area/(2*s.viscosity_pa_s*s.length_m*s.upstream_volume_m3)
        pressure=solve_ivp(lambda t,y:-coeff*(y-self.pd)*(y+self.pd+2*s.slip_pa),
            (0,t[-1]),[self.p0],t_eval=t,rtol=1e-11,atol=1e-5).y[0]
        trace=self.trace(t,pressure)
        fixed=fit_falloff_quasi_steady(trace,s)
        self.assertAlmostEqual(fixed['fitted_k_m2']/self.k,1,places=7)
        joint=fit_falloff_quasi_steady(trace,replace(s,slip_fit_mode=VARIABLE_SLIP,slip_pa=0))
        self.assertAlmostEqual(joint['fitted_k_m2']/self.k,1,places=7)
        self.assertAlmostEqual(joint['fitted_slip_pa']/s.slip_pa,1,places=6)
        self.assertLess(joint['rmse_upstream_pa'],.01)
        self.assertIsNone(joint['fixed_slip_pa'])
        self.assertEqual(joint['initial_condition_source'],'pre-opening plateau')
        for result in (joint,fixed):
            json.dumps(result,allow_nan=False)

    def test_quasi_steady_later_anchor(self):
        s=self.s
        t=np.linspace(0,4000,401)
        pressure=quasi_steady_pressure(t,self.p0,self.pd,self.k,s.slip_pa,
            area=self.area,length=s.length_m,mu=s.viscosity_pa_s,volume=s.upstream_volume_m3)
        result=fit_falloff_quasi_steady(self.trace(t,pressure),replace(s,fit_start_s=200))
        self.assertAlmostEqual(result['fitted_k_m2']/self.k,1,places=7)
        self.assertEqual(result['initial_condition_source'],'first retained upstream sample')
        self.assertEqual(result['initial_condition_time_s'],200)

    def test_finite_storage_tail_against_nonlinear_fdm_small_perturbation(self):
        s=self.s
        a=s.porosity*self.area*s.length_m/s.upstream_volume_m3
        q=falloff_eigenvalue(a)
        lam=self.k*(self.pd+s.slip_pa)*q*q/(s.porosity*s.viscosity_pa_s*s.length_m**2)
        t=np.linspace(0,3/lam,301)
        s=replace(s,fit_end_s=t[-1],late_start_s=0.8/lam,late_end_s=2.0/lam,
            sigma_up_pa=.05,sigma_down_pa=.05,delta_floor_pa=.05)
        p0=self.pd+2000
        template=self.trace(t,np.full_like(t,p0),p0=p0)
        for backend in ('Adaptive BDF','Adaptive Radau'):
            settings=replace(s,fdm_backend=backend)
            p=simulate(template,settings,self.k)['evaluate_upstream'](t)
            result=fit_falloff_tail(self.trace(t,p,p0=p0),settings)
            self.assertAlmostEqual(result['conditional_intrinsic_k_m2']/self.k,1,delta=.006)
            self.assertGreater(result['r_squared'],.999)
            self.assertLess(result['storage_factor'],1)
            json.dumps(result,allow_nan=False)
            joint=fit_falloff_tail(self.trace(t,p,p0=p0),replace(settings,slip_fit_mode=VARIABLE_SLIP))
            self.assertIsNone(joint['conditional_intrinsic_k_m2'])
            self.assertIsNone(joint['fixed_slip_pa'])
            self.assertAlmostEqual(joint['k_apparent_m2']/result['k_apparent_m2'],1,places=9)

    def test_reject_invalid_topology_temperature_and_tail(self):
        s=self.s;t=np.linspace(0,4000,401)
        trace=self.trace(t,np.linspace(self.p0,self.pd+200,t.size))
        for settings in (replace(s,experiment_mode=CLOSED_PULSE,fdm_backend='Adaptive BDF'),
                         replace(s,thermal_model=RECORDED_CORE)):
            for function in (fit_falloff_tail,fit_falloff_quasi_steady):
                with self.assertRaises(ValueError):
                    function(trace,settings)
        with self.assertRaises(ValueError):
            fit_falloff_tail(trace,replace(s,late_end_s=5000))
        no_decay=self.trace(t,np.full_like(t,self.pd+1),p0=self.pd+1)
        with self.assertRaises(ValueError):
            fit_falloff_tail(no_decay,s)


if __name__=='__main__':
    unittest.main()
