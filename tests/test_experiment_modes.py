"""Numerical regressions for new boundary conditions; no Qt required."""
import unittest
import json
from dataclasses import replace
import numpy as np

from pulse_selector.permeability import (
    AnalysisSettings,PulseTrace,simulate,history_match,late_time,fit_klinkenberg,
    FALLOFF,PREPRESSURIZED_PULSE,RECORDED_CORE,
    MICRODARCY_M2,VARIABLE_SLIP,
)
from pulse_selector.falloff import run_falloff, average_outlet_pressure


class ExperimentTests(unittest.TestCase):
    falloff_backend = "Adaptive BDF"
    falloff_integrator = "BDF"

    def setUp(self):
        self.k=300*MICRODARCY_M2
        self.t=np.linspace(0,240,121)
        self.settings=AnalysisSettings(
            upstream_key='U',downstream_key='D',length_m=.05,diameter_m=.038,
            porosity=.15,upstream_volume_m3=10e-6,downstream_volume_m3=13e-6,
            viscosity_pa_s=1.8e-5,fit_start_s=0,fit_end_s=240,
            late_start_s=120,late_end_s=240,slip_pa=1e5,
            initial_k_m2=200*MICRODARCY_M2,min_k_m2=10*MICRODARCY_M2,
            max_k_m2=2000*MICRODARCY_M2,cells=30,fdm_backend='Adaptive BDF')

    def test_falloff_inverse_and_inventory(self):
        s=replace(self.settings,experiment_mode=FALLOFF,fdm_backend=self.falloff_backend)
        outlet=85000+6000*np.exp(-self.t/4)
        t= self.t
        template=PulseTrace(t,np.full_like(t,800000),outlet,800000,85000,85000,85000)
        direct=simulate(template,s,self.k)
        measured=direct['evaluate_upstream'](t)
        self.assertLess(direct['max_inventory_error'],1e-8)
        self.assertGreater(direct['exported_inventory'][-1],0)
        self.assertLess(measured[-1],measured[0])
        trace=replace(template,upstream_pa=measured,final_upstream_pa=measured[-1])
        result=history_match(trace,s)
        self.assertAlmostEqual(result['fitted_k_m2']/self.k,1,places=5)
        self.assertEqual(result['fdm_backend'],self.falloff_backend)
        self.assertIsNone(result['rmse_downstream_pa'])
        self.assertLess(result['rmse_upstream_pa'],1)
        with self.assertRaisesRegex(ValueError,'Dicker'):
            late_time(trace,s)

    def test_joint_slip_inverse_and_provenance(self):
        s=replace(self.settings,experiment_mode=FALLOFF,fdm_backend=self.falloff_backend,
                  outlet_average_samples=5,outlet_preserve_s=10)
        t=self.t
        outlet=85000+6000*np.exp(-t/4)+200*np.sin(t*1.33)
        template=PulseTrace(t,np.full_like(t,800000),outlet,800000,85000,85000,85000)
        measured=simulate(template,s,self.k)['evaluate_upstream'](t)
        trace=replace(template,upstream_pa=measured,final_upstream_pa=measured[-1])
        result=history_match(trace,replace(s,slip_fit_mode=VARIABLE_SLIP,slip_pa=0,
                             min_slip_pa=0,max_slip_pa=500000))
        self.assertAlmostEqual(result['fitted_k_m2']/self.k,1,delta=.002)
        self.assertAlmostEqual(result['fitted_slip_pa']/s.slip_pa,1,delta=.005)
        self.assertIsNone(result['fixed_slip_pa'])
        self.assertEqual(result['slip_fit_mode'],VARIABLE_SLIP)
        self.assertEqual(result['initial_slip_pa'],0)
        self.assertTrue(-1<=result['slip_sensitivity_cosine']<=1)
        self.assertLess(result['rmse_upstream_pa'],3)
        self.assertLess(result['max_inventory_error'],1e-8)
        json.dumps(result,allow_nan=False)

    def test_joint_slip_validation(self):
        joint=replace(self.settings,slip_fit_mode=VARIABLE_SLIP)
        with self.assertRaisesRegex(ValueError,'fall-off only'):
            joint.validate()
        with self.assertRaisesRegex(ValueError,'minimum b'):
            replace(joint,experiment_mode=FALLOFF,fdm_backend=self.falloff_backend,
                    max_slip_pa=50000).validate()
        with self.assertRaisesRegex(ValueError,'minimum b'):
            replace(joint,experiment_mode=FALLOFF,fdm_backend=self.falloff_backend,
                    min_slip_pa=-1).validate()

    def test_falloff_temperature_corrected_inverse(self):
        s=replace(self.settings,experiment_mode=FALLOFF,thermal_model=RECORDED_CORE,fdm_backend=self.falloff_backend)
        t=self.t
        outlet=85000+6000*np.exp(-t/7)
        td=298.15+2*(1-np.exp(-t/45))
        tc=298.15+.5*(1-np.exp(-t/30))
        template=PulseTrace(t,np.full_like(t,500000),outlet,500000,85000,500000,85000,
            storage_temperature_k=td,core_temperature_k=tc,
            initial_storage_temperature_k=td[0],initial_core_temperature_k=tc[0])
        direct=simulate(template,s,self.k)
        measured=direct['evaluate_upstream'](t)
        self.assertLess(direct['max_inventory_error'],1e-8)
        self.assertGreater(direct['exported_inventory'][-1],0)
        self.assertLess(measured[-1],measured[0])
        result=history_match(replace(template,upstream_pa=measured,final_upstream_pa=measured[-1]),s)
        self.assertAlmostEqual(result['fitted_k_m2']/self.k,1,places=5)
        self.assertEqual(result['fdm_backend'],self.falloff_backend)
        self.assertIsNone(result['rmse_downstream_pa'])
        self.assertLess(result['rmse_upstream_pa'],1)

    def test_outlet_averaging_preserves_initial_and_raw(self):
        t=np.arange(9.,dtype=float)
        raw=100000.+np.array([0.,2.,4.,12.,0.,6.,4.,10.,1.])
        original=raw.copy()
        actual=average_outlet_pressure(t,raw,3,2.)
        expected=np.interp(t,[0,1,2,4,7],[100000,100002,100004,100006,100005])
        np.testing.assert_allclose(actual,expected,rtol=0,atol=1e-8)
        np.testing.assert_array_equal(raw,original)
        np.testing.assert_array_equal(average_outlet_pressure(t,raw,1,0),raw)
        invalid=raw.copy();invalid[-1]=0
        with self.assertRaises(ValueError):
            average_outlet_pressure(t,invalid,3,2.)

    def test_averaged_outlet_inverse_and_provenance(self):
        s=replace(self.settings,experiment_mode=FALLOFF,fdm_backend=self.falloff_backend,
                  outlet_average_samples=5,outlet_preserve_s=10)
        t=self.t
        raw=85000+6000*np.exp(-t/4)+200*np.sin(t*1.33)
        original=raw.copy()
        template=PulseTrace(t,np.full_like(t,800000),raw,800000,85000,85000,85000)
        direct=simulate(template,s,self.k)
        measured=direct['evaluate_upstream'](t)
        result=history_match(replace(template,upstream_pa=measured,final_upstream_pa=measured[-1]),s)
        self.assertAlmostEqual(result['fitted_k_m2']/self.k,1,places=5)
        np.testing.assert_array_equal(raw,original)
        np.testing.assert_array_equal(result['recorded_downstream_pa'],original)
        effective=average_outlet_pressure(t,raw,5,10)
        np.testing.assert_array_equal(result['imposed_downstream_pa'],effective)
        self.assertEqual(result['boundary_processing']['samples_per_block'],5)
        self.assertIsNone(result['rmse_downstream_pa'])
        self.assertLess(direct['max_inventory_error'],1e-8)

    def test_constant_pressure_zero_gradient(self):
        t=self.t
        direct=run_falloff(V_up=1e-5,L=.05,D=.038,porosity=.15,k=self.k,mu=1.8e-5,
            b=1e5,P_initial=600000,time_s=t,outlet_pa=np.full_like(t,600000),integrator=self.falloff_integrator)
        np.testing.assert_allclose(direct['evaluate_upstream'](t),600000,atol=.001)
        self.assertLess(abs(direct['exported_inventory'][-1]),1e-8)

    def test_grid_convergence(self):
        s=replace(self.settings,experiment_mode=FALLOFF,fdm_backend=self.falloff_backend)
        trace=PulseTrace(self.t,np.full_like(self.t,800000),np.full_like(self.t,85000),
                         800000,85000,85000,85000)
        p30=simulate(trace,s,self.k)['evaluate_upstream'](self.t)
        p60=simulate(trace,replace(s,cells=60),self.k)['evaluate_upstream'](self.t)
        p120=simulate(trace,replace(s,cells=120),self.k)['evaluate_upstream'](self.t)
        self.assertLess(np.max(abs(p60-p120)),np.max(abs(p30-p60)))
        self.assertLess(np.max(abs(p60-p120)),.002*trace.initial_upstream_pa)

    def test_small_perturbation_against_analytical_eigenvalue(self):
        # Linear diffusion with finite tank storage at x=0 and constant
        # pressure at x=L has first eigenvalue q*tan(q)=Vp/Vtank.
        from scipy.optimize import brentq
        V=10e-6;L=.05;D=.038;phi=.15;mu=1.8e-5;b=1e5;p=1e5
        Vp=phi*np.pi*D**2/4*L
        q=brentq(lambda q:q*np.tan(q)-Vp/V,1e-9,np.pi/2-1e-9)
        lam=self.k*(p+b)*q*q/(phi*mu*L*L)
        t=np.linspace(0,4/lam,101)
        direct=run_falloff(V_up=V,L=L,D=D,porosity=phi,k=self.k,mu=mu,b=b,
            P_initial=p+1000,time_s=t,outlet_pa=np.full_like(t,p),N=100,integrator=self.falloff_integrator)
        pred=direct['evaluate_upstream'](t)
        mask=(t>1.5/lam)&(t<3.5/lam)
        fitted=-np.polyfit(t[mask],np.log(pred[mask]-p),1)[0]
        self.assertAlmostEqual(fitted/lam,1,delta=.005)

    def test_reverse_closed_pulse_and_boyle(self):
        from pulse_selector.porosity import gas_balance
        s=replace(self.settings,experiment_mode=PREPRESSURIZED_PULSE,downstream_dead_volume_m3=2e-6)
        t=self.t
        pu=600000;pd=85000
        vp=s.porosity*np.pi*s.diameter_m**2*s.length_m/4
        vd=s.downstream_volume_m3-s.downstream_dead_volume_m3
        total=s.upstream_volume_m3+s.downstream_volume_m3+vp
        pfinal=(pu*(total-vd)+pd*vd)/total
        template=PulseTrace(t,np.full_like(t,pu),np.full_like(t,pd),pu,pd,pfinal,pfinal)
        direct=simulate(template,s,self.k)
        observed=direct['evaluate'](t)
        self.assertLess(direct['max_inventory_error'],1e-8)
        self.assertAlmostEqual(direct['inventory'][0],pu*(total-vd)+pd*vd,places=9)
        self.assertGreater(observed[1,0],pd)
        self.assertLess(observed[0,-1],pu)
        result=history_match(replace(template,upstream_pa=observed[0],downstream_pa=observed[1]),s)
        self.assertAlmostEqual(result['fitted_k_m2']/self.k,1,places=5)
        self.assertAlmostEqual(result['predicted_continuous_equilibrium_pa'],pfinal,places=6)
        balance=gas_balance(upstream_volume_m3=s.upstream_volume_m3,downstream_volume_m3=s.downstream_volume_m3,
            length_m=s.length_m,diameter_m=s.diameter_m,initial_upstream_pa=pu,initial_downstream_pa=pd,
            final_pressure_pa=pfinal,temperatures_k={key:298.15 for key in ('ui','di','ci','uf','df','cf')},
            initial_core_pressure_pa=pu,downstream_dead_volume_m3=s.downstream_dead_volume_m3)
        self.assertAlmostEqual(balance['porosity_fraction'],s.porosity,places=8)

    def test_closed_pulse_matches_legacy(self):
        s=self.settings
        t=self.t
        template=PulseTrace(t,np.full_like(t,600000),np.full_like(t,500000),
                            600000,500000,535000,535000)
        a=simulate(template,s,self.k)
        from pulse_selector.adaptive_fdm import run_adaptive_fdm
        c=run_adaptive_fdm(V_up=s.upstream_volume_m3,V_down=s.downstream_volume_m3,L=s.length_m,D=s.diameter_m,
            porosity=s.porosity,k=self.k,mu=s.viscosity_pa_s,b=s.slip_pa,
            P_up_initial=600000,P_down_initial=500000,P_core_initial=500000,N=s.cells,t_end=t[-1])
        np.testing.assert_allclose(a['evaluate'](t),c['evaluate'](t),atol=1e-8)
        measured=a['evaluate'](t)
        result=history_match(replace(template,upstream_pa=measured[0],downstream_pa=measured[1]),
            s)
        self.assertAlmostEqual(result['fitted_k_m2']/self.k,1,places=5)

    def test_reject_nonpositive_boundary(self):
        s=replace(self.settings,experiment_mode=FALLOFF,fdm_backend=self.falloff_backend)
        t=self.t
        outlet=np.full_like(t,85000)
        outlet[12]=0
        trace=PulseTrace(t,np.full_like(t,800000),outlet,800000,85000,85000,85000)
        with self.assertRaises(ValueError):
            simulate(trace,s,self.k)

    def test_reject_driven_regression(self):
        records=[dict(mean_absolute_pa=p,k_apparent_m2=self.k,experiment_mode=FALLOFF)
                 for p in (100000,200000,300000)]
        with self.assertRaisesRegex(ValueError,'Pressure-driven'):
            fit_klinkenberg(records)


class RadauExperimentTests(ExperimentTests):
    falloff_backend = "Adaptive Radau"
    falloff_integrator = "Radau"

    def test_radau_rejects_closed_topologies(self):
        with self.assertRaisesRegex(ValueError,'fall-off only'):
            replace(self.settings,fdm_backend=self.falloff_backend).validate()
        with self.assertRaises(ValueError):
            replace(self.settings,experiment_mode=PREPRESSURIZED_PULSE,
                    fdm_backend=self.falloff_backend).validate()


if __name__=='__main__':
    unittest.main()
