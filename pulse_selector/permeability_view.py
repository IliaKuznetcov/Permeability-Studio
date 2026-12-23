"""Selected-pulse analysis with explicit inputs, tail selection and diagnostic plots."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
from threading import Event
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QScrollArea, QSplitter, QVBoxLayout,
    QWidget, QTextBrowser,
)
from .calibration_view import number
from .models import PRESSURE_UNITS
from .pressure_widgets import PressureSpinBox
from .pressure_display import pressure_text
from .permeability import (
    AnalysisSettings, MICRODARCY_M2, extract_trace, late_time, history_match,
    _finite_list, falloff_outlet,
    CLOSED_PULSE, PREPRESSURIZED_PULSE,FALLOFF,DRIVEN_MODES,TIME_TOLERANCE_S,
    ISOTHERMAL,RECORDED_CONSTANT_CORE,RECORDED_CORE,FIXED_SLIP,VARIABLE_SLIP,
)

from .falloff_analytical import (
    TAIL_METHOD, QS_METHOD, method_fingerprint,
    fit_falloff_tail, fit_falloff_quasi_steady,
)


class AnalysisWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, trace, settings, method, parent=None):
        super().__init__(parent)
        self.trace, self.settings, self.method = trace, settings, method
        self.cancel = Event()

    def run(self):
        try:
            if self.method == 'late':
                result = late_time(self.trace, self.settings)
            elif self.method == TAIL_METHOD:
                result = fit_falloff_tail(self.trace, self.settings)
            elif self.method == QS_METHOD:
                result = fit_falloff_quasi_steady(self.trace, self.settings,
                    cancel=self.cancel,progress=self.progress.emit)
            else:
                result = history_match(self.trace, self.settings, cancel=self.cancel,
                                       progress=self.progress.emit)
            self.completed.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class PermeabilityDialog(QDialog):
    """One captured record at a time; computed results are stored in its project."""

    def __init__(self, controller, pulse):
        super().__init__(controller.view)
        self.controller, self.pulse = controller, pulse
        self.project = controller.project
        controller.restore_project_settings()
        self.worker = None
        self.pending_result = None
        self.result = None
        self.syncing = False
        self.pressure_unit='kPa'
        self.setWindowTitle(f'Permeability analysis — {pulse.label}')
        available = self.screen().availableGeometry()
        self.resize(min(1450, int(available.width()*.94)),
                    min(960, int(available.height()*.90)))
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        root = QVBoxLayout(self)
        note = QLabel('Analyze the captured record, including its own recording snapshot. '
                      'Check the pressure channels and enter measured geometry, porosity and connected volumes. '
                      'Negative gauge readings under vacuum are valid; model plots and calculations use absolute pressure. '
                      'Choose the experiment topology; FDM uses constant-temperature ideal gas.')
        note.setWordWrap(True)
        root.addWidget(note)
        setup=QHBoxLayout()
        self.display_units=QComboBox();self.display_units.addItems(['kPa','psi'])
        self.display_units.setCurrentText(controller.main.model.pressure_display_unit)
        self.recording_basis=QComboBox();self.recording_basis.addItems(['Gauge','Absolute'])
        self.recording_basis.setCurrentText(self.project.pressure_basis)
        self.barometric=PressureSpinBox(0,1e5,self.project.barometric_kpa or 0,6,'Not entered')
        for label,widget in [('Pressure display',self.display_units),('Recording basis (session)',self.recording_basis),('Measured atmospheric P',self.barometric)]:
            setup.addWidget(QLabel(label));setup.addWidget(widget)
        root.addLayout(setup)
        self.atmospheric_readout=QLabel()
        self.atmospheric_readout.setWordWrap(True)
        root.addWidget(self.atmospheric_readout)
        self.update_atmospheric_readout()
        split = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(split, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(320)
        panel = QWidget()
        scroll.setWidget(panel)
        left = QVBoxLayout(panel)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.controls = {}
        mode=QComboBox()
        for choice in (CLOSED_PULSE,PREPRESSURIZED_PULSE,FALLOFF):
            mode.addItem(choice,choice)
        self.controls['experiment_mode']=mode
        form.addRow('Experiment mode',mode)
        mode.setToolTip('Closed: core initially at downstream pressure. Pre-pressurized: core initially at upstream pressure, vented downstream tank is sealed before reconnection. Fall-off: downstream vent remains open.')
        snapshot = self.project.snapshots[pulse.dataset_id]
        pressure_channels = [c for c in snapshot.channels if c.quantity == 'Pressure']
        for name, label, location in [('upstream_key','Upstream pressure','upstream'),
                                      ('downstream_key','Downstream pressure','downstream')]:
            combo = QComboBox()
            combo.addItem('Choose channel…', '')
            for c in pressure_channels:
                combo.addItem(f'{c.source_column} [{c.unit}] — {c.location}', c.key)
            # Only suggest a channel when its assigned location is explicit.
            candidates = [c.key for c in pressure_channels if c.location.lower() == location]
            if len(candidates) == 1:
                combo.setCurrentIndex(combo.findData(candidates[0]))
            self.controls[name] = combo
            form.addRow(label, combo)
        defaults = {
            'length_m': (50.0, 'Core length (mm)', .001, 10000, 4),
            'diameter_m': (25.4, 'Core diameter (mm)', .001, 10000, 4),
            'porosity': (.1, 'Porosity (fraction)', .00001, .99999, 5),
            'upstream_volume_m3': (5, 'Connected upstream volume (cm³)', .00001, 1e7, 5),
            'downstream_volume_m3': (5, 'Connected downstream volume (cm³)', .00001, 1e7, 5),
            'viscosity_pa_s': (18, 'Gas viscosity (µPa·s)', .001, 10000, 5),
            'slip_pa': (0, 'Fixed slip factor b (kPa)', 0, 1e5, 5),
            'initial_k_m2': (10, 'Initial k (µD)', 1e-7, 1e8, 7),
            'min_k_m2': (.001, 'Minimum k (µD)', 1e-8, 1e8, 8),
            'max_k_m2': (10000, 'Maximum k (µD)', 1e-7, 1e10, 5),
            'cells': (40, 'FDM spatial intervals', 4, 400, 0),
            'max_steps': (250000, 'Maximum FDM steps per solve', 100, 10000000, 0),
            'safety_factor': (.8, 'Timestep safety factor', .01, .8, 3),
            'sigma_up_pa': (.1, 'Upstream noise σ (kPa)', .000001, 1e4, 6),
            'sigma_down_pa': (.1, 'Downstream noise σ (kPa)', .000001, 1e4, 6),
            'delta_floor_pa': (.1, 'Late-time ΔP floor (kPa)', .000001, 1e4, 6),
            'upstream_pressure_correction_pa': (0,'Upstream sensor correction (+kPa)',-1e4,1e4,6),
            'downstream_pressure_correction_pa': (0,'Downstream sensor correction (+kPa)',-1e4,1e4,6),
            'pretest_net_stress_pa': (0,'Nominal pre-test net stress (kPa; 0=unknown)',0,1e6,5),
        }
        for name, (value, label, low, high, decimals) in defaults.items():
            spin = number(low, high, value, decimals)
            self.controls[name] = spin
            if name=='upstream_pressure_correction_pa':form.insertRow(3,label,spin)
            elif name=='downstream_pressure_correction_pa':form.insertRow(4,label,spin)
            else:form.addRow(label, spin)
        for name,label,choices in [
            ('initial_upstream_mode','Before valve opening',('Isolated tank','Combined storage')),
            ('dead_pressure_mode','Initial DU pressure source',('Downstream initial','Entered absolute pressure')),
        ]:
            combo=QComboBox()
            for choice in choices:
                combo.addItem(choice,choice)
            self.controls[name]=combo
        self.controls['upstream_dead_volume_m3']=number(0,1e7,0,5)
        self.controls['downstream_dead_volume_m3']=number(0,1e7,0,5)
        self.controls['initial_dead_pressure_pa']=number(.000001,1e6,101.325,6)
        for row,(name,label) in enumerate([
            ('initial_upstream_mode','Before valve opening'),
            ('upstream_dead_volume_m3','Upstream dead volume DU (cm³)'),
            ('dead_pressure_mode','Initial DU pressure source'),
            ('initial_dead_pressure_pa','Entered initial DU pressure (kPa abs)'),
            ('downstream_dead_volume_m3','Downstream dead volume DD (cm³)'),
        ],start=10):
            form.insertRow(row,label,self.controls[name])
        self.controls['slip_fit_mode']=QComboBox()
        for choice in (FIXED_SLIP,VARIABLE_SLIP):
            self.controls['slip_fit_mode'].addItem(choice,choice)
        row=form.getWidgetPosition(self.controls['slip_pa'])[0]
        form.insertRow(row,'Klinkenberg fitting',self.controls['slip_fit_mode'])
        self.controls['slip_fit_mode'].setToolTip(
            'Joint fitting is available for fall-off only. Fit k and b uses the entire selected upstream transient. '
            'The entered b becomes an initial guess; minimum and maximum b bound the search.')
        self.controls['min_slip_pa']=number(0,1e5,0,6)
        self.controls['max_slip_pa']=number(0,1e5,689.4757293168,6)
        form.insertRow(row+2,'Minimum b (kPa)',self.controls['min_slip_pa'])
        form.insertRow(row+3,'Maximum b (kPa)',self.controls['max_slip_pa'])
        self.controls['fdm_backend']=QComboBox()
        for choice in ('Adaptive BDF','Adaptive Radau','Reference explicit'):
            self.controls['fdm_backend'].addItem(choice,choice)
        form.insertRow(form.getWidgetPosition(self.controls['cells'])[0],
                       'FDM time integrator',self.controls['fdm_backend'])
        self.controls['fdm_backend'].setToolTip('Adaptive BDF and Adaptive Radau use implicit adaptive timesteps. Radau is available only for fall-off and uses an analytical Jacobian. Reference explicit retains the original verified Euler solver. Compare time/grid convergence before reporting results.')
        self.controls['outlet_average_samples']=number(1,1000,1,0,special='Raw (no averaging)')
        form.insertRow(5,'Outlet averaging (samples)',self.controls['outlet_average_samples'])
        self.controls['outlet_average_samples'].setToolTip(
            'Fall-off only. One sample uses the original measured outlet. Larger groups '
            'are averaged at their mean time and reconstructed linearly; upstream fit data remain raw.')
        self.controls['outlet_preserve_s']=number(0,1e7,60,2)
        form.insertRow(6,'Keep initial outlet raw (s)',self.controls['outlet_preserve_s'])
        self.controls['outlet_preserve_s'].setToolTip(
            'Time from valve opening before averaging begins. Protect the valve-opening transient; '
            'review raw and averaged curves and compare raw/averaged fits before reporting.')
        self.controls['thermal_model']=QComboBox()
        for choice in (ISOTHERMAL,RECORDED_CONSTANT_CORE,RECORDED_CORE):
            self.controls['thermal_model'].addItem(choice,choice)
        form.addRow('Pressure-driven thermal model',self.controls['thermal_model'])
        temperature_channels=[c for c in snapshot.channels if c.quantity=='Temperature']
        for key,label,location in [
            ('upstream_temperature_key','Upstream temperature','upstream'),
            ('downstream_temperature_key','Downstream temperature','downstream'),
            ('core_temperature_key','Core or explicitly selected proxy T','core')]:
            combo=QComboBox()
            combo.addItem('Choose channel…','')
            for c in temperature_channels:
                combo.addItem(f'{c.source_column} [{c.unit}] — {c.location}',c.key)
            candidates=[c.key for c in temperature_channels if c.location.lower()==location]
            if len(candidates)==1:combo.setCurrentIndex(combo.findData(candidates[0]))
            self.controls[key]=combo
            form.addRow(label,combo)
        self.controls['core_temperature_c']=number(-273.14,500,25,3)
        form.addRow('Constant core temperature (°C)',self.controls['core_temperature_c'])
        self.controls['core_temperature_key'].setToolTip('A tank temperature is only a core proxy when physically justified. The selected channel is applied uniformly along the plug.')
        self.budget_label=form.labelForField(self.controls['max_steps'])
        left.addLayout(form)
        self.pressure_labels={name:form.labelForField(self.controls[name]) for name in
            ('slip_pa','min_slip_pa','max_slip_pa','sigma_up_pa','sigma_down_pa','delta_floor_pa','initial_dead_pressure_pa',
             'upstream_pressure_correction_pa','downstream_pressure_correction_pa','pretest_net_stress_pa')}
        self.base_pressure_labels={name:label.text() for name,label in self.pressure_labels.items()}
        for name in ('upstream_pressure_correction_pa','downstream_pressure_correction_pa'):
            self.controls[name].setToolTip('Add only a known sensor calibration/zero correction. Applied to the plateau means and every transient sample; raw recording remains unchanged. Do not fit an offset merely to make absolute pressure positive.')
        volumes = QLabel('Connected volumes exclude core pore volume. With unchanged calibration boundaries: '
                         'upstream = VU + DU; downstream = VD + DD. Review valve topology. '
                         'Defaults above are teaching values, not measurements.')
        volumes.setWordWrap(True)
        left.addWidget(volumes)
        self.storage_note=QLabel()
        self.storage_note.setWordWrap(True)
        left.addWidget(self.storage_note)
        self.volume_button = QPushButton('Use linked calibration: VU+DU / VD+DD')
        self.volume_button.clicked.connect(self.use_calibration)
        left.addWidget(self.volume_button)
        times = snapshot.data.Time.to_numpy(float)
        end = float(times[pulse.decay_end_row]-pulse.valve_time_s)
        fit_start = pulse.fit_start_s-pulse.valve_time_s
        fit_end = pulse.fit_end_s-pulse.valve_time_s
        timing = QFormLayout()
        for name, label, value in [
            ('fit_start_s', 'FDM fit start (s from valve)', fit_start),
            ('fit_end_s', 'FDM fit end (s from valve)', fit_end),
            ('late_start_s', 'Tail start (s from valve)', fit_start+.6*(fit_end-fit_start)),
            ('late_end_s', 'Tail end (s from valve)', fit_end),
        ]:
            spin = number(0, max(1,end), value, 6)
            self.controls[name] = spin
            timing.addRow(label, spin)
        left.addLayout(timing)
        self.confirm = QCheckBox('I have checked these sample, gas and volume inputs')
        left.addWidget(self.confirm)
        self.porosity_button = QPushButton('Boyle porosity…')
        self.porosity_button.clicked.connect(self.estimate_porosity)
        self.late_button = QPushButton('Late-time estimate')
        self.analytical_button = QPushButton('Analytical fit')
        self.analytical_button.setToolTip('Nonlinear isothermal fall-off to a constant outlet, neglecting core gas storage. Uses the history fit interval and selected fixed or joint slip mode.')
        self.analytical_button.clicked.connect(lambda: self.start(QS_METHOD))
        self.fit_button = QPushButton('FDM history match')
        self.fit_button.setToolTip('Fit permeability with the entered slip factor b held fixed.')
        self.export_button = QPushButton('Export result…')
        self.klinkenberg_button = QPushButton('Klinkenberg…')
        self.klinkenberg_button.setToolTip('Estimate intrinsic permeability and slip from saved late-time fits for the same sample.')
        self.compare_button = QPushButton('Compare tests…')
        self.compare_button.clicked.connect(self.compare_tests)
        self.cancel_button = QPushButton('Cancel calculation')
        self.cancel_button.setEnabled(False)
        self.late_button.clicked.connect(lambda: self.start(TAIL_METHOD if self.controls['experiment_mode'].currentData()==FALLOFF else 'late'))
        self.fit_button.clicked.connect(lambda: self.start('fdm'))
        self.export_button.clicked.connect(self.export_result)
        self.klinkenberg_button.clicked.connect(self.klinkenberg)
        self.cancel_button.clicked.connect(self.cancel)
        actions = QHBoxLayout()
        for button in (self.porosity_button,self.late_button,self.analytical_button,self.fit_button,self.export_button,self.klinkenberg_button,self.compare_button,self.cancel_button):
            actions.addWidget(button)
        left.addStretch()
        split.addWidget(scroll)
        right = QWidget()
        plots = QVBoxLayout(right)
        self.pressure_plot = pg.PlotWidget(title='Measured and simulated reservoir pressures')
        self.tail_plot = pg.PlotWidget(title='Drag the shaded interval to choose the late-time tail')
        self.residual_plot = pg.PlotWidget(title='FDM residuals: simulated − measured')
        for plot, ylabel, units in ((self.pressure_plot,'Absolute pressure','kPa'),
                                    (self.tail_plot,'ln(ΔP / initial ΔP)',None),
                                    (self.residual_plot,'Pressure residual','kPa')):
            plot.setLabel('bottom','Time from valve opening',units='s')
            plot.setLabel('left',ylabel,units=units)
            plot.getAxis('bottom').enableAutoSIPrefix(False)
            plot.getAxis('left').enableAutoSIPrefix(False)
            plot.showGrid(x=True,y=True,alpha=.2)
            plot.addLegend()
            plots.addWidget(plot, 2)
        self.tail_plot.setXLink(self.pressure_plot)
        self.residual_plot.setXLink(self.pressure_plot)
        self.summary = QTextBrowser()
        self.summary.setMinimumHeight(160)
        plots.addWidget(self.summary, 2)
        split.addWidget(right)
        split.setSizes([400, 1000])
        root.addLayout(actions)
        self.status = QLabel('Choose pressure channels. Defaults must be checked before calculation.')
        self.status.setWordWrap(True)
        self.status.setStyleSheet('QLabel { background: #fff4d6; color: #3b2b10; padding: 6px; }')
        root.insertWidget(1, self.status)
        saved = self.project.analysis_settings.get(pulse.uid)
        if saved:
            # Do not silently reinterpret old sessions as a different valve setup.
            self.set_settings({'initial_upstream_mode':'Combined storage','fdm_backend':'Reference explicit','experiment_mode':CLOSED_PULSE,**saved})
        for name, control in self.controls.items():
            if isinstance(control, QComboBox):
                control.currentIndexChanged.connect(self.inputs_changed)
            else:
                control.valueChanged.connect(self.inputs_changed)
                # textEdited is user-only, unlike valueChanged. An explicit
                # entry must replace a hidden full-precision saved value even
                # when the new text equals its rounded display value.
                control.lineEdit().textEdited.connect(
                    lambda _text, key=name: self.numeric_input_edited(key))
        main_view=controller.main.view
        self.display_units.currentTextChanged.connect(main_view.pressure_units.setCurrentText)
        main_view.pressure_units.currentTextChanged.connect(self.set_pressure_unit)
        self.recording_basis.currentTextChanged.connect(controller.view.pressure_basis.setCurrentText)
        self.barometric.valueChanged.connect(lambda _:controller.view.barometric.set_canonical_value(self.barometric.canonical_value()))
        controller.view.pressure_basis.currentTextChanged.connect(self.recording_setup_changed)
        controller.view.barometric.valueChanged.connect(self.recording_setup_changed)
        self.set_pressure_unit(controller.main.model.pressure_display_unit)
        stored = self.project.analysis_results.get(pulse.uid, {})
        for method in ('fdm',QS_METHOD,TAIL_METHOD,'late'):
            record = stored.get(method)
            if record:
                try:
                    settings = self.settings()
                    if record['fingerprint'] == method_fingerprint(self.project,pulse,settings,method):
                        self.display(method,record['result'])
                        break
                except (ValueError, KeyError):
                    pass
        # Keep the complete dialog, including the fixed action row, on screen.
        self.move(available.center()-self.rect().center())

    def settings(self):
        values = {key:(c.currentData() if isinstance(c,QComboBox) else c.value())
                  for key,c in self.controls.items()}
        for key,factor in self.unit_factors().items():
            values[key] *= factor
        # Spin boxes have display precision. Preserve exact saved SI values
        # while their displayed controls are unchanged, so reopening a valid
        # saved fit does not invalidate it through harmless unit-rounding.
        for key,value in getattr(self,'restored_settings',{}).items():
            control = self.controls.get(key)
            if control is None:
                values[key] = value
            elif not isinstance(control,QComboBox):
                shown = value/self.unit_factors().get(key,1)
                if control.value() == round(shown,control.decimals()):
                    values[key] = value
        values['cells'] = int(values['cells'])
        values['max_steps'] = int(values['max_steps'])
        values['outlet_average_samples'] = int(values['outlet_average_samples'])
        return AnalysisSettings(**values)

    def numeric_input_edited(self, key):
        self.restored_settings.pop(key, None)
        self.inputs_changed()

    def unit_factors(self):
        pressure=PRESSURE_UNITS[self.pressure_unit]
        return dict(length_m=1e-3,diameter_m=1e-3,upstream_volume_m3=1e-6,
                    downstream_volume_m3=1e-6,upstream_dead_volume_m3=1e-6,downstream_dead_volume_m3=1e-6,
                    initial_dead_pressure_pa=pressure,viscosity_pa_s=1e-6,slip_pa=pressure,
                    min_slip_pa=pressure,max_slip_pa=pressure,
                    initial_k_m2=MICRODARCY_M2,min_k_m2=MICRODARCY_M2,max_k_m2=MICRODARCY_M2,
                    sigma_up_pa=pressure,sigma_down_pa=pressure,delta_floor_pa=pressure,
                    pretest_net_stress_pa=pressure,
                    upstream_pressure_correction_pa=pressure,downstream_pressure_correction_pa=pressure)

    def set_pressure_unit(self,unit):
        settings=asdict(self.settings())
        previous=self.result
        old_factor=PRESSURE_UNITS[self.pressure_unit]
        new_factor=PRESSURE_UNITS[unit]
        for name in self.pressure_labels:
            spin=self.controls[name];blocked=spin.blockSignals(True)
            spin.setRange(spin.minimum()*old_factor/new_factor,spin.maximum()*old_factor/new_factor)
            spin.setValue(settings[name]/new_factor)
            spin.blockSignals(blocked)
            self.pressure_labels[name].setText(self.base_pressure_labels[name].replace('kPa',unit))
        self.pressure_unit=unit
        self.restored_settings=settings
        self.barometric.set_pressure_unit(unit)
        blocked=self.display_units.blockSignals(True);self.display_units.setCurrentText(unit);self.display_units.blockSignals(blocked)
        self.pressure_plot.setLabel('left','Absolute pressure',units=unit)
        self.residual_plot.setLabel('left','Pressure residual',units=unit)
        if previous:self.display(previous[0],previous[1])
        else:self.redraw()

    def recording_setup_changed(self,*_):
        blocked=self.recording_basis.blockSignals(True)
        self.recording_basis.setCurrentText(self.project.pressure_basis)
        self.recording_basis.blockSignals(blocked)
        blocked=self.barometric.blockSignals(True)
        self.barometric.set_canonical_value(self.project.barometric_kpa or 0)
        self.barometric.blockSignals(blocked)
        self.update_atmospheric_readout()
        self.inputs_changed()

    def update_atmospheric_readout(self):
        bar=self.project.barometric_kpa
        text='Atmospheric reference not entered.' if bar is None else (
            f'Atmospheric reference: {bar:.7g} kPa abs = {bar*1000/PRESSURE_UNITS["psi"]:.7g} psia. '
            'Enter the measured local atmospheric pressure in the selected input unit.')
        self.atmospheric_readout.setText(text)

    def pressure_text(self,value,absolute=False):
        return pressure_text(value,self.pressure_unit,absolute=absolute)

    def set_settings(self, values):
        self.restored_settings = dict(values)
        for key,c in self.controls.items():
            if key not in values:
                continue
            if isinstance(c,QComboBox):
                c.setCurrentIndex(max(0,c.findData(values[key])))
            else:
                c.setValue(values[key]/self.unit_factors().get(key,1))

    def use_calibration(self):
        v = self.project.calibrated_volumes_cm3
        if not all(key in v for key in ('VU','VD','DU','DD')):
            QMessageBox.information(self,'No linked calibration','First link the current calibration in the Pulse picker, or enter connected volumes explicitly.')
            return
        self.controls['upstream_volume_m3'].setValue(v['VU']+v['DU'])
        self.controls['downstream_volume_m3'].setValue(v['VD']+v['DD'])
        self.controls['upstream_dead_volume_m3'].setValue(v['DU'])
        self.controls['downstream_dead_volume_m3'].setValue(v['DD'])

    def estimate_porosity(self):
        if self.controls['experiment_mode'].currentData() in DRIVEN_MODES:
            QMessageBox.information(self,'Prescribed pressure','Closed-system Boyle porosity is invalid over a pressure-driven record. Use independently measured connected porosity.')
            return
        from .porosity_view import PorosityDialog
        dialog = PorosityDialog(self)
        dialog.exec()

    def inputs_changed(self, *_):
        if self.syncing:
            return
        self.result = None
        self.summary.setPlainText('Inputs changed. Run the calculation to obtain a result for these inputs.')
        self.redraw()

    def redraw(self,show_averaging=True):
        mode=self.controls['experiment_mode'].currentData()
        falloff=mode==FALLOFF
        driven=mode in DRIVEN_MODES
        reverse=mode==PREPRESSURIZED_PULSE
        # Keep only the integrators compatible with the selected topology.
        backend=self.controls['fdm_backend']
        allowed=('Adaptive BDF','Adaptive Radau') if falloff else (
            ('Adaptive BDF',) if reverse else ('Adaptive BDF','Reference explicit'))
        blocked=backend.blockSignals(True)
        for index in range(backend.count()):
            backend.model().item(index).setEnabled(backend.itemData(index) in allowed)
        if backend.currentData() not in allowed:
            backend.setCurrentIndex(backend.findData('Adaptive BDF'))
        backend.blockSignals(blocked)
        if driven or reverse:
            control=self.controls['initial_upstream_mode']
            blocked=control.blockSignals(True)
            control.setCurrentIndex(control.findData('Combined storage'))
            control.blockSignals(blocked)
        if not driven:
            control=self.controls['thermal_model']
            blocked=control.blockSignals(True);control.setCurrentIndex(control.findData(ISOTHERMAL));control.blockSignals(blocked)
        adaptive=backend.currentData() in ('Adaptive BDF','Adaptive Radau')
        integrator=backend.currentData().removeprefix('Adaptive ')
        self.budget_label.setText(f'Maximum {integrator} RHS evaluations' if adaptive else 'Maximum FDM steps per solve')
        self.controls['safety_factor'].setEnabled(not adaptive and not (self.worker and self.worker.isRunning()))
        self.controls['safety_factor'].setToolTip('Used only by the reference explicit solver. Fall-off adaptive tolerances are rtol=1e-6 and pressure atol=0.5 Pa; closed BDF uses rtol=1e-8 and atol=0.01 Pa.')
        isolated=self.controls['initial_upstream_mode'].currentData()=='Isolated tank'
        entered=self.controls['dead_pressure_mode'].currentData()=='Entered absolute pressure'
        busy=self.worker is not None and self.worker.isRunning()
        analytical_available=falloff and self.controls['thermal_model'].currentData()==ISOTHERMAL
        for key in ('late_start_s','late_end_s','delta_floor_pa'):
            self.controls[key].setEnabled((not driven or analytical_available) and not busy)
        backend.setEnabled(not reverse and not busy)
        self.controls['initial_upstream_mode'].setEnabled(not (driven or reverse) and not busy)
        self.controls['downstream_dead_volume_m3'].setEnabled(reverse and not busy)
        self.controls['downstream_volume_m3'].setEnabled(not falloff and not busy)
        self.controls['upstream_volume_m3'].setEnabled(not busy)
        slip_mode=self.controls['slip_fit_mode']
        if not falloff and slip_mode.currentData()!=FIXED_SLIP:
            blocked=slip_mode.blockSignals(True)
            slip_mode.setCurrentIndex(slip_mode.findData(FIXED_SLIP))
            slip_mode.blockSignals(blocked)
        joint=falloff and slip_mode.currentData()==VARIABLE_SLIP
        slip_mode.setEnabled(falloff and not busy)
        for key in ('min_slip_pa','max_slip_pa'):
            self.controls[key].setEnabled(joint and not busy)
        self.pressure_labels['slip_pa'].setText(
            f"{'Initial slip factor b' if joint else 'Fixed slip factor b'} ({self.pressure_unit})")
        self.controls['outlet_average_samples'].setEnabled(falloff and not busy)
        self.controls['outlet_preserve_s'].setEnabled(
            falloff and self.controls['outlet_average_samples'].value()>1 and not busy)
        self.controls['thermal_model'].setEnabled(driven and not busy)
        thermal=self.controls['thermal_model'].currentData()
        for key in ('upstream_temperature_key','downstream_temperature_key'):
            self.controls[key].setEnabled(driven and thermal!=ISOTHERMAL and not busy)
        self.controls['core_temperature_key'].setEnabled(driven and thermal==RECORDED_CORE and not busy)
        self.controls['core_temperature_c'].setEnabled(driven and thermal==RECORDED_CONSTANT_CORE and not busy)
        self.late_button.setText('Analytical tail' if falloff else 'Late-time estimate')
        self.late_button.setToolTip('Finite-core-storage first eigenmode, linearized about the constant outlet. Estimates apparent k at outlet pressure; intrinsic k requires a fixed b.' if falloff else 'Closed-system Dicker-Smits / Brace tail estimate.')
        self.late_button.setEnabled((not driven or analytical_available) and not busy)
        self.analytical_button.setVisible(falloff)
        self.analytical_button.setEnabled(analytical_available and not busy)
        self.fit_button.setToolTip('Full numerical history match using the selected slip fitting mode.')
        self.residual_plot.setTitle('FDM residuals: simulated - measured')
        self.porosity_button.setEnabled(not driven and not busy)
        self.controls['upstream_dead_volume_m3'].setEnabled(isolated and not busy)
        self.controls['dead_pressure_mode'].setEnabled(isolated and not busy)
        self.controls['initial_dead_pressure_pa'].setEnabled(isolated and entered and not busy)
        charged=self.controls['upstream_volume_m3'].value()-self.controls['upstream_dead_volume_m3'].value()
        self.storage_note.setText(
            'Atmospheric fall-off: initially equilibrated upstream tank and core; isolate gas supply. '
            'Measured downstream absolute pressure is imposed as the outlet boundary. '
            'Downstream storage and Boyle porosity are not used. Enter independent porosity.'
            if falloff else
            'Pre-pressurized downstream pulse: upstream and core initially at stabilized high pressure. '
            'Downstream tank VD is vented while isolated; close exhaust before opening the core-to-VD valve. '
            'Enter calibrated DD (initially high-pressure), and select the pre-opening pressure windows. '
            'Both tanks are sealed after opening, so Boyle balance, tail and FDM are available.'
            if reverse else
            f'Isolated tank: charged VU = (VU+DU) − DU = {charged:.6g} cm³. '
            'Boyle balance uses the pre-opening tank plateau. DU uses core/proxy temperature. '
            'FDM approximates rapid isothermal VU–DU mixing at valve t=0; select a fit start after valve artifacts.'
            if isolated else
            'Combined storage (legacy assumption): all VU+DU starts at the upstream plateau. '
            'For a charged VU isolated from DU by the valve, select Isolated tank and load/enter DU.')
        for plot in (self.pressure_plot,self.tail_plot,self.residual_plot):
            plot.clear()
            plot.plotItem.legend.clear()
        try:
            settings = self.settings()
            trace = extract_trace(self.project,self.pulse,settings,preview=True)
            averaged_outlet = (falloff_outlet(trace,settings)
                if show_averaging and falloff and settings.outlet_average_samples>1 else None)
        except ValueError as exc:
            self.status.setText(str(exc))
            self.summary.setPlainText('Preview cannot be drawn:\n'+str(exc))
            return
        t = trace.time_s
        for values,color,name in ((trace.upstream_pa,'#35a7ff','Upstream measured'),
                                  (trace.downstream_pa,'#f6b44c','Downstream measured')):
            self.pressure_plot.plot(t,values/PRESSURE_UNITS[self.pressure_unit],pen=pg.mkPen(color,width=1.5),name=name,connect='finite')
        if averaged_outlet is not None:
            self.pressure_plot.plot(t,averaged_outlet/PRESSURE_UNITS[self.pressure_unit],
                pen=pg.mkPen('#55c2aa',width=2,style=Qt.PenStyle.DashLine),
                name='Downstream imposed (averaged)')
        self.tail_plot.setVisible(not driven or analytical_available)
        if not driven or analytical_available:
            if analytical_available:
                selected=(t>=settings.late_start_s-TIME_TOLERANCE_S)&(t<=settings.late_end_s+TIME_TOLERANCE_S)
                outlet=trace.downstream_pa[selected]
                pd=float(np.mean(outlet)) if len(outlet) and np.isfinite(outlet).all() else np.nan
                dp=trace.upstream_pa-pd
                normalization=trace.initial_upstream_pa-pd
                self.tail_plot.setTitle('Fall-off analytical tail: constant outlet over the shaded interval')
                self.tail_plot.setLabel('left','ln((Pu - Pout) / initial excess)')
                label='Measured upstream excess (constant tail outlet)'
            else:
                dp=trace.upstream_pa-trace.downstream_pa
                normalization=trace.initial_upstream_pa-trace.initial_downstream_pa
                self.tail_plot.setTitle('Drag the shaded interval to choose the late-time tail')
                self.tail_plot.setLabel('left','ln(ΔP / initial ΔP)')
                label='Measured log difference'
            mask=np.isfinite(dp)&(dp>0)
            if np.isfinite(normalization) and normalization>0:
                self.tail_plot.plot(t[mask],np.log(dp[mask]/normalization),
                    pen=pg.mkPen('#bca7ff'),name=label)
            self.tail_region=pg.LinearRegionItem((settings.late_start_s,settings.late_end_s),
                brush=(100,180,100,45),bounds=(0,float(t[-1])))
            self.tail_plot.addItem(self.tail_region)
            self.tail_region.sigRegionChangeFinished.connect(self.region_changed)
        fit_region = pg.LinearRegionItem((settings.fit_start_s,settings.fit_end_s),
                                         movable=False,brush=(100,150,200,25))
        self.pressure_plot.addItem(fit_region)
        self.residual_plot.addItem(pg.InfiniteLine(pos=0,angle=0,pen=pg.mkPen('#999')))
        self.status.setText('Shaded pressure interval = numerical or quasi-steady analytical fit; semilog interval = analytical finite-storage tail. FDM always starts at valve t=0.' if analytical_available else
            'Shaded interval = dynamic-tank FDM observations; opposite measured pressure drives the simulation from valve t=0.'
            if driven else 'Shaded pressure interval = FDM observations; shaded semilog interval = late-time fit. FDM always starts at valve t=0.')
        if trace.pressure_error:
            self.status.setText('Preview only — '+trace.pressure_error)

    def region_changed(self):
        start,end = self.tail_region.getRegion()
        self.syncing = True
        self.controls['late_start_s'].setValue(start)
        self.controls['late_end_s'].setValue(end)
        self.syncing = False
        self.inputs_changed()

    def start(self, method):
        if self.worker and self.worker.isRunning():
            return
        if not self.confirm.isChecked():
            QMessageBox.information(self,'Check physical inputs','Check the measured sample, gas and connected-volume inputs, then tick the confirmation box.')
            return
        try:
            settings = self.settings()
            trace = extract_trace(self.project,self.pulse,settings)
        except ValueError as exc:
            QMessageBox.warning(self,'Cannot analyze pulse',str(exc))
            return
        self.running_settings = settings
        self.running_fingerprint = method_fingerprint(self.project,self.pulse,settings,method)
        self.pending_result = None
        self.running_method = method
        self.set_busy(True)
        self.worker = AnalysisWorker(trace,settings,method,self)
        self.worker.progress.connect(self.status.setText)
        self.worker.completed.connect(self.calculation_complete)
        self.worker.failed.connect(self.calculation_failed)
        self.worker.finished.connect(self.worker_finished)
        self.status.setText('Calculating…')
        self.worker.start()

    def set_busy(self,busy):
        for c in self.controls.values():
            c.setEnabled(not busy)
        self.controls['safety_factor'].setEnabled(not busy and self.controls['fdm_backend'].currentData()=='Reference explicit')
        for button in (self.porosity_button,self.late_button,self.analytical_button,self.fit_button,self.export_button,self.klinkenberg_button,self.compare_button,self.volume_button):
            button.setEnabled(not busy)
        self.confirm.setEnabled(not busy)
        self.recording_basis.setEnabled(not busy);self.barometric.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        if hasattr(self,'tail_region'):
            self.tail_region.setMovable(not busy)
        if not busy:self.redraw()

    def calculation_complete(self,result):
        if not self.worker.cancel.is_set():
            self.pending_result = result

    def calculation_failed(self,message):
        self.status.setText(message)
        self.summary.setPlainText(message)

    def worker_finished(self):
        self.set_busy(False)
        if self.worker.cancel.is_set():
            self.status.setText('Cancelled. No new result saved.')
            self.pending_result = None
        if self.pending_result is not None:
            method,result = self.running_method,self.pending_result
            self.project.analysis_settings[self.pulse.uid] = asdict(self.running_settings)
            self.project.analysis_results.setdefault(self.pulse.uid,{})[method] = dict(
                fingerprint=self.running_fingerprint,result=result,settings=asdict(self.running_settings))
            self.controller.changed()
            self.display(method,result)
        self.worker.deleteLater()
        self.worker = None

    def display(self,method,result):
        self.redraw(show_averaging=method not in (TAIL_METHOD,QS_METHOD))
        self.result = (method,result,method_fingerprint(self.project,self.pulse,self.settings(),method))
        if method in ('fdm',QS_METHOD) and result.get('experiment_mode')==FALLOFF:
            self.tail_plot.setVisible(False)
        if method == 'late':
            self.tail_plot.plot(result['time_s'],result['predicted_log_delta'],
                                pen=pg.mkPen('#ff6868',width=3),name='Late-time regression')
            text = (f"Dicker–Smits apparent k: {result['k_apparent_microdarcy']:.6g} µD\n"
                    f"Brace (negligible core storage): {result['brace_microdarcy']:.6g} µD\n"
                    f"R²: {result['r_squared']:.6g}; slope: {result['slope_per_s']:.6g} s⁻¹; "
                    f"n={result['samples']}; mean pressure={self.pressure_text(result['mean_absolute_pa'],True)}\n"
                    f"First eigenvalue: {result['theta_1']:.6g}; storage factor: {result['storage_factor']:.6g}\n"
                    'This is apparent gas permeability; intrinsic k needs slip correction across pressures.\n')
        elif method in (TAIL_METHOD,QS_METHOD):
            unit=PRESSURE_UNITS[self.pressure_unit]
            t=result['time_s']
            label='Finite-storage tail' if method==TAIL_METHOD else 'Quasi-steady analytical'
            self.pressure_plot.plot(t,np.array(result['simulated_upstream_pa'])/unit,
                pen=pg.mkPen('#55c2aa',width=3,style=Qt.PenStyle.DashLine),name=label)
            self.pressure_plot.plot(t,np.full(len(t),result['outlet_reference_pa']/unit),
                pen=pg.mkPen('#f6b44c',width=2,style=Qt.PenStyle.DashLine),name='Constant analytical outlet')
            self.residual_plot.setTitle('Analytical residuals: predicted - measured')
            self.residual_plot.plot(t,np.array(result['upstream_residual_pa'])/unit,
                pen=pg.mkPen('#55c2aa'),name=label)
            outlet_text=(f"Constant outlet: {self.pressure_text(result['outlet_reference_pa'],True)}; "
                         f"measured outlet SD: {self.pressure_text(result['outlet_std_pa'])}\n")
            if method==TAIL_METHOD:
                self.tail_plot.plot(t,result['predicted_log_delta'],pen=pg.mkPen('#ff6868',width=3),name='First-mode regression')
                text=(f"Finite-storage analytical tail — apparent k at outlet: {result['k_apparent_microdarcy']:.6g} µD\n"
                      f"Negligible-storage tail: {result['negligible_storage_microdarcy']:.6g} µD\n")
                if result['conditional_intrinsic_microdarcy'] is not None:
                    text+=(f"Conditional intrinsic k: {result['conditional_intrinsic_microdarcy']:.6g} µD; "
                           f"fixed b: {self.pressure_text(result['fixed_slip_pa'])}\n")
                else:
                    text+='Intrinsic k and b cannot be separated from this tail.\n'
                text+=(f"R²: {result['r_squared']:.6g}; slope: {result['slope_per_s']:.6g} s⁻¹; "
                       f"q₁={result['theta_1']:.6g}; storage factor={result['storage_factor']:.6g}\n"
                       f"Maximum ΔP/(Pout+b): {100*result['max_relative_excess']:.3g}%; samples: {result['samples']}\n")
            else:
                joint=result['slip_fit_mode']==VARIABLE_SLIP
                b=result['fitted_slip_pa'] if joint else result['fixed_slip_pa']
                kind='Jointly fitted intrinsic k' if joint else ('Apparent k (b=0 model)' if b==0 else 'Intrinsic k conditional on entered b')
                text=(f"Quasi-steady analytical fall-off — {kind}: {result['fitted_k_microdarcy']:.6g} µD\n"
                      f"{'Fitted' if joint else 'Fixed'} b: {self.pressure_text(b)}; "
                      f"k_app at outlet: {result['apparent_at_outlet_microdarcy']:.6g} µD\n"
                      f"Initial condition: {result['initial_condition_source']} at {result['initial_condition_time_s']:.6g} s; "
                      f"{self.pressure_text(result['initial_condition_pressure_pa'],True)}\n")
                cosine=result['slip_sensitivity_cosine']
                if joint and cosine is not None:
                    text+=f"Local sensitivity cosine: {cosine:.4f}\n"
            text+=(outlet_text+f"Pore/upstream volume ratio: {result['storage_ratio']:.6g}\n"
                f"Upstream RMSE: {self.pressure_text(result['rmse_upstream_pa'])}; outlet not fitted\n")
        elif result.get('experiment_mode') in DRIVEN_MODES:
            t=result['time_s']
            dynamic=result['dynamic_side'];boundary=result['imposed_side']
            color='#35a7ff' if dynamic=='upstream' else '#f6b44c'
            self.pressure_plot.plot(t,np.array(result[f'simulated_{dynamic}_pa'])/PRESSURE_UNITS[self.pressure_unit],
                pen=pg.mkPen(color,width=3,style=Qt.PenStyle.DashLine),name=dynamic.capitalize()+' FDM')
            a=np.array([np.nan if v is None else v for v in result[f'{dynamic}_residual_pa']])
            self.residual_plot.plot(t,a/PRESSURE_UNITS[self.pressure_unit],pen=pg.mkPen(color),name=dynamic.capitalize(),connect='finite')
            joint=result.get('slip_fit_mode')==VARIABLE_SLIP
            if joint:
                kind='Jointly fitted intrinsic k'
                slip_text=(f"Fitted b: {self.pressure_text(result['fitted_slip_pa'])}; "
                           f"initial b: {self.pressure_text(result['initial_slip_pa'])}")
            else:
                kind='Apparent k (b=0 model)' if result['fixed_slip_pa']==0 else 'Intrinsic k conditional on entered b'
                slip_text=f"Fixed b: {self.pressure_text(result['fixed_slip_pa'])}"
            text=(f"{kind}: {result['fitted_k_microdarcy']:.6g} µD\n"
                  f"{result['experiment_mode']} • measured {boundary} boundary • {result.get('fdm_backend','Adaptive BDF')}\n"
                  f"Thermal model: {result['thermal_model']}\n"
                  f"{slip_text}\n"
                  f"{dynamic.capitalize()} RMSE: {self.pressure_text(result[f'rmse_{dynamic}_pa'])}; {boundary} imposed, not fitted\n"
                  f"Initial core and {dynamic}: {self.pressure_text(result['initial_core_pressure_pa'],True)}\n"
                  f"N={self.settings().cells}; steps={result['steps']:,}; "
                  f"inventory + signed boundary gas closure error={result['max_inventory_error']:.3g}\n")
            if joint:
                cosine=result.get('slip_sensitivity_cosine')
                text+=(f"Local sensitivity cosine: {cosine:.4f} (absolute value near 1 means strong overlap)\n"
                       if cosine is not None else 'Local sensitivity cosine unavailable (insensitive parameter).\n')
            processing=result.get('boundary_processing',{'method':'raw'})
            if processing['method']=='block mean':
                text+=(f"Outlet: {processing['samples_per_block']} samples per block; "
                       f"initial {processing['preserve_raw_s']:g} s raw. "
                       f"RMS boundary change: {self.pressure_text(processing['rms_difference_pa'])}\n")
            else:
                text+='Outlet: raw measured pressure.\n'
        else:
            t = result['time_s']
            for key,color,name in [('simulated_upstream_pa','#35a7ff','Upstream FDM'),
                                   ('simulated_downstream_pa','#f6b44c','Downstream FDM')]:
                self.pressure_plot.plot(t,np.array(result[key])/PRESSURE_UNITS[self.pressure_unit],
                    pen=pg.mkPen(color,width=3,style=Qt.PenStyle.DashLine),name=name)
            for key,color,name in [('upstream_residual_pa','#35a7ff','Upstream'),
                                   ('downstream_residual_pa','#f6b44c','Downstream')]:
                a = np.array([np.nan if v is None else v for v in result[key]])
                self.residual_plot.plot(t,a/PRESSURE_UNITS[self.pressure_unit],pen=pg.mkPen(color),name=name,connect='finite')
            kind = 'Apparent k (b=0 model)' if result['fixed_slip_pa']==0 else 'Intrinsic k conditional on entered b'
            timestep='adaptive' if result['dt_s'] is None else f"{result['dt_s']:.5g} s"
            text = (f"{kind}: {result['fitted_k_microdarcy']:.6g} µD\n"
                    f"Time integrator: {result.get('fdm_backend','Reference explicit')}\n"
                    f"Fixed b: {self.pressure_text(result['fixed_slip_pa'])}; "
                    f"k_app at mean pressure: {result['apparent_at_mean_microdarcy']:.6g} µD\n"
                    f"RMSE upstream/downstream: {self.pressure_text(result['rmse_upstream_pa'])} / "
                    f"{self.pressure_text(result['rmse_downstream_pa'])}\n"
                    f"Continuous predicted equilibrium: {self.pressure_text(result['predicted_continuous_equilibrium_pa'],True)}; "
                    f"selected final mean: {self.pressure_text(result['observed_final_mean_pa'],True)}\n"
                    f"N={self.settings().cells}; dt={timestep}; steps={result['steps']:,}; "
                    f"max inventory drift={result['max_inventory_error']:.3g}\n")
            diagnostics=result.get('adaptive_diagnostics',{})
            if diagnostics:
                text+=(f"BDF RHS calls={diagnostics['nfev']:,}; rtol={diagnostics['rtol']:g}; "
                       f"pressure atol={diagnostics['atol_pa']:g} Pa\n")
            state=result.get('initial_storage')
            if state:
                text+=(f"Initial arrangement: {state['mode']}; pre-opening tank plateau "
                       f"{self.pressure_text(state['tank_plateau_pa'],True)}; "
                       f"FDM mixed upstream {self.pressure_text(state['mixed_upstream_pa'],True)}\n")
            down=result.get('initial_downstream_storage')
            if result.get('experiment_mode')==PREPRESSURIZED_PULSE and down:
                text+=(f"Core initially at {self.pressure_text(down['initial_core_pa'],True)}; "
                       f"vented tank {self.pressure_text(down['tank_plateau_pa'],True)}; "
                       f"VD+DD mixed {self.pressure_text(down['mixed_downstream_pa'],True)}\n")
        self.summary.setPlainText(text+'\nReview:\n'+'\n'.join('• '+w for w in result['warnings']))
        self.status.setText('Result retained in memory. Use Save pulses to persist the session, or export this result.')

    def compare_tests(self):
        """Review independently fitted k across modes, keeping slip/stress explicit."""
        sample=self.pulse.sample_id.strip()
        if not sample:
            QMessageBox.information(self,'Set a Sample ID','Assign the same Sample ID to the tests to compare.')
            return
        dialog=QDialog(self)
        dialog.setWindowTitle(f'Cross-validation — {sample}')
        dialog.resize(1050,430)
        layout=QVBoxLayout(dialog)
        browser=QTextBrowser()
        from html import escape
        lines=['<p>Valid saved numerical and fall-off analytical results for this sample. Compare like-for-like intrinsic or apparent estimates, slip treatments, analysis intervals and effective stress. '
               'The analytical tail and quasi-steady approximations are not full transient matches; outlet pressure is not independently predicted.</p>',
               '<table border="1" cellspacing="0" cellpadding="5"><tr><th>Test</th><th>Mode / method</th><th>k (µD)</th><th>b ('+self.pressure_unit+')</th><th>φ (%)</th><th>Pre-test net stress</th><th>Upstream RMSE</th><th>Downstream RMSE</th></tr>']
        count=0
        for pulse in self.project.pulses:
            if pulse.sample_id.strip()!=sample:continue
            for method in ('fdm',QS_METHOD,TAIL_METHOD):
                entry=self.project.analysis_results.get(pulse.uid,{}).get(method)
                if not entry:continue
                try:
                    s=AnalysisSettings(**entry['settings'])
                    if entry['fingerprint']!=method_fingerprint(self.project,pulse,s,method):continue
                    result=entry['result']
                    if method==TAIL_METHOD:
                        kinf=result['conditional_intrinsic_microdarcy']
                        ktext=(f"{result['k_apparent_microdarcy']:.6g} apparent @ outlet" if kinf is None else
                               f"{kinf:.6g} conditional intrinsic; {result['k_apparent_microdarcy']:.6g} apparent @ outlet")
                        btext='Not identified' if result['fixed_slip_pa'] is None else self.pressure_text(result['fixed_slip_pa'])+' (fixed)'
                        method_label='finite-storage tail'
                    else:
                        joint=result.get('slip_fit_mode')==VARIABLE_SLIP
                        b=result['fitted_slip_pa'] if joint else s.slip_pa
                        ktext=f"{result['fitted_k_microdarcy']:.6g} "+('apparent (b=0)' if not joint and b==0 else 'intrinsic')
                        btext=self.pressure_text(b)+(' (fitted)' if joint else ' (fixed)')
                        method_label='quasi-steady analytical' if method==QS_METHOD else 'FDM'
                    values=(pulse.label,s.experiment_mode+' / '+method_label,ktext,btext,
                            f'{100*s.porosity:.4g}',
                            self.pressure_text(s.pretest_net_stress_pa) if s.pretest_net_stress_pa else 'Unknown',
                            self.pressure_text(result['rmse_upstream_pa']) if result['rmse_upstream_pa'] is not None else 'Imposed',
                            self.pressure_text(result['rmse_downstream_pa']) if result['rmse_downstream_pa'] is not None else 'Imposed')
                    lines.append('<tr>'+''.join('<td>'+escape(v)+'</td>' for v in values)+'</tr>')
                    count+=1
                except (KeyError,ValueError,TypeError):continue
        lines.append('</table>')
        if not count:lines.append('<p>No valid saved numerical or analytical results for this sample yet.</p>')
        browser.setHtml(''.join(lines))
        layout.addWidget(browser)
        close=QPushButton('Close');close.clicked.connect(dialog.accept);layout.addWidget(close)
        dialog.exec()

    def cancel(self):
        if self.worker:
            self.worker.cancel.set()
            self.status.setText('Cancelling after the current bounded forward solve…')

    def closeEvent(self,event):
        if self.worker and self.worker.isRunning():
            self.cancel()
            event.ignore()
        else:
            event.accept()

    def reject(self):
        if self.worker and self.worker.isRunning():
            self.cancel()
        else:
            super().reject()

    def export_result(self):
        if self.result is None:
            QMessageBox.information(self,'No current result','Run an analysis with the current inputs first.')
            return
        method,result,fingerprint = self.result
        settings = self.settings()
        if fingerprint != method_fingerprint(self.project,self.pulse,settings,method):
            QMessageBox.warning(self,'Result is stale','Inputs changed. Recalculate before exporting.')
            return
        filename,_ = QFileDialog.getSaveFileName(self,'Export permeability result','permeability_result.json','JSON (*.json)')
        if not filename:
            return
        trace = extract_trace(self.project,self.pulse,settings)
        snapshot = self.project.snapshots[self.pulse.dataset_id]
        payload = dict(format='pulse-permeability-result',schema_version=1,pulse_uid=self.pulse.uid,
            pulse_label=self.pulse.label,sample_id=self.pulse.sample_id,dataset_id=self.pulse.dataset_id,
            source_sha256=snapshot.source_sha256,fingerprint=fingerprint,settings=asdict(settings),
            method=method,result=result,units='SI unless field explicitly says microdarcy',
            measured=dict(time_s=trace.time_s.tolist(),upstream_pa=_finite_list(trace.upstream_pa),
                          downstream_pa=_finite_list(trace.downstream_pa)))
        if trace.storage_temperature_k is not None:
            payload['thermal_inputs']=dict(dynamic_storage_temperature_k=trace.storage_temperature_k.tolist(),
                core_temperature_k=trace.core_temperature_k.tolist(),
                initial_storage_temperature_k=trace.initial_storage_temperature_k,
                initial_core_temperature_k=trace.initial_core_temperature_k)
        path = Path(filename).with_suffix('.json')
        from .pulse_capture_io import protect
        try:
            protect(self.project,path)
            if self.controller.session_path and path.resolve() == self.controller.session_path.resolve():
                raise ValueError('Choose a separate result file; the open pulse session cannot be overwritten by an analysis export.')
            path.write_text(json.dumps(payload,indent=2,allow_nan=False),encoding='utf-8')
        except Exception as exc:
            QMessageBox.warning(self,'Could not export result',str(exc))
            return
        self.status.setText(f'Exported {path}')

    def klinkenberg(self):
        if not self.pulse.sample_id.strip():
            QMessageBox.information(self,'Set a Sample ID',
                'Enter the same nonempty Sample ID on comparable captured pulses, save the edits, and calculate a late-time fit for each.')
            return
        from .klinkenberg_view import KlinkenbergDialog
        dialog = KlinkenbergDialog(self)
        dialog.exec()

