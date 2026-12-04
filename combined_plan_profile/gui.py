"""Unified Sierra window for independent and combined drawing output."""
from __future__ import annotations

import json
from dataclasses import asdict
import math
import re
import queue
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import ezdxf

from profile_presets.loader import list_presets, load_preset, load_preset_file
from sierra_project import DRAWING_DEFAULTS, METADATA_DEFAULTS
from standalone_drawing import standalone_jobs


class DrawingOutputWindow(tk.Toplevel):
    def __init__(self, parent, owner=None):
        super().__init__(parent)
        self.owner = owner
        self.title('도면 출력 (DXF)')
        self.geometry('960x800')
        self.minsize(800, 690)
        self.events = queue.Queue()
        self.process = None
        self.running = False
        self._closing = False
        if owner is None:
            self.vars = {key: tk.StringVar(value=value)
                         for key, value in (DRAWING_DEFAULTS | METADATA_DEFAULTS).items()}
            self.use_structures = tk.BooleanVar(value=False)
            self.use_structure_settings = tk.BooleanVar(value=False)
        else:
            self.vars = owner.project_drawing_vars | owner.project_metadata_vars
            self.use_structures, self.use_structure_settings = owner.combined_structure_vars()
        self.vars['profile'] = tk.StringVar(value=str(getattr(owner, 'dxf_path', '') or ''))
        self.export_profile = tk.BooleanVar(value=True)
        self.export_plan = tk.BooleanVar(value=bool(self.vars['plan'].get()))
        self.split_profile = tk.BooleanVar(value=False)
        self.auto_datum = tk.BooleanVar(value=True)
        self.exaggeration = tk.BooleanVar(value=True)
        self.preset_label = tk.StringVar()
        self.scale_label = tk.StringVar()
        self._builtins = {mode: {} for mode in ('cad', 'report')}
        for item in sorted(list_presets(), key=lambda item: (item['horizontal_scale'], item['vertical_scale'])):
            mode = item['mode']
            scales = (item['horizontal_scale'], item['vertical_scale'])
            label = self._preset_name(*scales)
            self._builtins[mode][label] = load_preset(mode, *scales)
        self._build()
        self._preset_traces = []
        for key in ('standalone_mode', 'horizontal_scale', 'vertical_scale', 'structure_label_preset', 'report_preset'):
            variable = self.vars[key]
            self._preset_traces.append((variable, variable.trace_add('write', self._preset_changed)))
        self._preset_changed()
        self.protocol('WM_DELETE_WINDOW', self._close)
        self._poll_id = self.after(100, self._poll)
        self.bind('<Destroy>', self._destroyed)

    def _build(self):
        container = ttk.Frame(self, padding=12)
        container.pack(fill='both', expand=True)
        inputs = ttk.LabelFrame(container, text='입력 도면 및 출력 폴더', padding=8)
        inputs.pack(fill='x')
        self._path_rows(inputs, [
            ('profile', '종단선형 DXF', [('DXF', '*.dxf')]),
            ('plan', '평면선형 DXF', [('DXF', '*.dxf')]),
            ('output_dir', '출력 폴더', None),
        ])

        preset = ttk.LabelFrame(container, text='축척 프리셋', padding=8)
        preset.pack(fill='x', pady=(6, 6))
        self.preset_box = ttk.Combobox(preset, textvariable=self.preset_label, state='readonly', width=33)
        self.preset_box.pack(side='left')
        self.preset_box.bind('<<ComboboxSelected>>', self._choose_builtin)
        ttk.Button(preset, text='커스텀 JSON 불러오기', command=self._choose_custom).pack(side='left', padx=8)
        ttk.Label(preset, textvariable=self.scale_label).pack(side='left', fill='x', expand=True)

        self.tabs = ttk.Notebook(container)
        self.tabs.pack(fill='x')
        self.standalone_tab = ttk.Frame(self.tabs, padding=8)
        self.combined_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(self.standalone_tab, text='독립 도면')
        self.tabs.add(self.combined_tab, text='종평면도')
        self.tabs.bind('<<NotebookTabChanged>>', self._preset_changed)
        self._build_standalone()
        self._build_combined()

        actions = ttk.Frame(container)
        actions.pack(fill='x', pady=6)
        self.run_button = ttk.Button(actions, text='DXF 출력', command=self._start)
        self.run_button.pack(side='left', padx=(0, 8))
        self.preview_button = ttk.Button(actions, text='종평면도 명령 미리보기', command=self._preview)
        if self.owner is not None:
            ttk.Button(actions, text='프로젝트 열기', command=lambda: self.owner.open_project(parent=self)).pack(side='left', padx=4)
            ttk.Button(actions, text='프로젝트 저장', command=lambda: self.owner.save_current_project(
                self.vars['profile'].get().strip(), parent=self)).pack(side='left', padx=4)
        ttk.Button(actions, text='닫기', command=self._close).pack(side='right')
        log_frame = ttk.LabelFrame(container, text='실행 로그', padding=5)
        log_frame.pack(fill='both', expand=True)
        self.log = tk.Text(log_frame, height=8, wrap='word', state='disabled')
        scrollbar = ttk.Scrollbar(log_frame, command=self.log.yview)
        self.log.configure(yscrollcommand=scrollbar.set)
        self.log.pack(side='left', fill='both', expand=True)
        scrollbar.pack(side='right', fill='y')

    def _path_rows(self, frame, rows):
        for row, (key, label, types) in enumerate(rows):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', pady=2)
            ttk.Entry(frame, textvariable=self.vars[key]).grid(row=row, column=1, sticky='ew', padx=8)
            ttk.Button(frame, text='찾아보기', command=lambda key=key, types=types:
                       self._browse(key, 'dir' if types is None else 'file', types)).grid(row=row, column=2)
        frame.columnconfigure(1, weight=1)

    def _fields(self, parent, fields):
        for index, (key, label) in enumerate(fields):
            row, column = divmod(index, 2)
            column *= 2
            ttk.Label(parent, text=label).grid(row=row, column=column, sticky='w', pady=2)
            ttk.Entry(parent, textvariable=self.vars[key], width=18).grid(
                row=row, column=column+1, sticky='ew', padx=(6, 12), pady=2,
            )
        parent.columnconfigure(1, weight=1)
        parent.columnconfigure(3, weight=1)

    def _build_standalone(self):
        tab = self.standalone_tab
        targets = ttk.Frame(tab)
        targets.pack(fill='x')
        ttk.Checkbutton(targets, text='종단면도', variable=self.export_profile).pack(side='left')
        ttk.Checkbutton(targets, text='최종 평면도', variable=self.export_plan).pack(side='left', padx=12)
        mode = ttk.Frame(tab)
        mode.pack(fill='x', pady=3)
        ttk.Radiobutton(mode, text='보고서용', variable=self.vars['standalone_mode'], value='report').pack(side='left')
        ttk.Radiobutton(mode, text='CAD (X=1:1)', variable=self.vars['standalone_mode'], value='cad').pack(side='left', padx=8)
        ttk.Checkbutton(mode, text='수직 과장 (H/V)', variable=self.exaggeration).pack(side='left', padx=8)
        ttk.Checkbutton(mode, text='Datum 표고 자동 적용', variable=self.auto_datum).pack(side='left')
        ttk.Checkbutton(tab, text='종단면도 분할 출력', variable=self.split_profile).pack(anchor='w')
        fields = ttk.Frame(tab)
        fields.pack(fill='x')
        self._fields(fields, [('sheet_length', '분할 길이 (m)'), ('station_origin', '평면 측점 원점 (m)')])

    def _build_combined(self):
        tab = self.combined_tab
        paths = ttk.Frame(tab)
        paths.pack(fill='x')
        self._path_rows(paths, [
            ('template', '도곽 DXF', [('DXF', '*.dxf')]),
            ('titleblock_config', '도곽 설정 JSON', [('JSON', '*.json')]),
            ('structures_csv', '구조물 CSV', [('CSV', '*.csv')]),
            ('structure_settings_json', '구조물 설정 JSON', [('JSON', '*.json')]),
        ])
        fields = ttk.Frame(tab)
        fields.pack(fill='x', pady=3)
        self._fields(fields, [
            ('sheet_length', '시트 길이 (m)'), ('station_origin', '평면 측점 원점 (m)'),
            ('start_sta', '시작 측점 (선택)'), ('end_sta', '종료 측점 (선택)'),
            ('project_name', '사업명'), ('route_name', '노선명'),
            ('left_direction', '좌측 방향'), ('right_direction', '우측 방향'),
        ])
        ttk.Checkbutton(tab, text='구조물 편집기 목록 사용 (수동 CSV보다 우선)', variable=self.use_structures).pack(anchor='w')
        ttk.Checkbutton(tab, text='구조물 편집기 상세 설정 사용 (수동 JSON보다 우선)', variable=self.use_structure_settings).pack(anchor='w')

    def select_output(self, *, combined=False):
        self.tabs.select(self.combined_tab if combined else self.standalone_tab)
        self._preset_changed()

    @property
    def _combined(self):
        return self.tabs.select() == str(self.combined_tab)

    def _mode(self):
        return 'cad' if self._combined else self.vars['standalone_mode'].get()

    def _file_key(self):
        return 'report_preset' if self._mode() == 'report' else 'structure_label_preset'

    @staticmethod
    def _preset_name(horizontal, vertical):
        return f'H{horizontal:g} / V{vertical:g}'

    def _check_preset(self, preset):
        if self._combined and (preset['schema_version'] != 2 or preset['horizontal_scale'] < 1000):
            raise ValueError('종평면도에는 H1000 이상인 CAD 스키마 v2 프리셋이 필요합니다.')

    def _preset_changed(self, *_):
        mode = self._mode()
        choices = self._builtins.get(mode, {})
        if self._combined:
            choices = {k: v for k, v in choices.items()
                       if v['schema_version'] == 2 and v['horizontal_scale'] >= 1000}
            if not self.preview_button.winfo_manager():
                self.preview_button.pack(side='left', after=self.run_button)
        else:
            self.preview_button.pack_forget()
        self.preset_box.configure(values=list(choices))
        path = self.vars[self._file_key()].get().strip()
        h = self.vars['horizontal_scale'].get()
        v = self.vars['vertical_scale'].get()
        if path:
            try:
                preset = load_preset_file(path, expected_mode=mode)
                self._check_preset(preset)
                text = self._preset_name(preset['horizontal_scale'], preset['vertical_scale'])
                detail = f'{mode.upper()} · {text}'
            except (OSError, ValueError):
                detail = f'{mode.upper()} · 프리셋 파일을 확인하세요'
            self.preset_label.set(Path(path).name)
        else:
            try:
                label = self._preset_name(float(h), float(v))
            except ValueError:
                label = ''
            self.preset_label.set(label if label in choices else '프리셋 선택')
            detail = mode.upper()
        self.scale_label.set(detail)

    def _choose_builtin(self, _event):
        preset = self._builtins[self._mode()].get(self.preset_label.get())
        if preset is None:
            return
        self.vars[self._file_key()].set('')
        self.vars['horizontal_scale'].set(str(preset['horizontal_scale']))
        self.vars['vertical_scale'].set(str(preset['vertical_scale']))

    def _choose_custom(self):
        selected = filedialog.askopenfilename(parent=self, title='커스텀 프리셋 불러오기',
                                              filetypes=[('JSON 프리셋', '*.json')])
        if not selected:
            return
        try:
            preset = load_preset_file(selected, expected_mode='cad' if self._combined else None)
            self._check_preset(preset)
        except (OSError, ValueError) as exc:
            messagebox.showerror('프리셋 오류', str(exc), parent=self)
            return
        if not self._combined:
            self.vars['standalone_mode'].set(preset['mode'])
        self.vars['horizontal_scale'].set(str(preset['horizontal_scale']))
        self.vars['vertical_scale'].set(str(preset['vertical_scale']))
        self.vars[self._file_key()].set(selected)

    def _selected_preset(self):
        mode = self._mode()
        path = self.vars[self._file_key()].get().strip()
        if path:
            preset = load_preset_file(path, expected_mode=mode)
        else:
            scales = (float(self.vars['horizontal_scale'].get()), float(self.vars['vertical_scale'].get()))
            preset = load_preset(mode, *scales)
        self._check_preset(preset)
        return preset, path

    def _browse(self, key, kind, types):
        if kind == 'dir':
            value = filedialog.askdirectory(parent=self)
        else:
            value = filedialog.askopenfilename(parent=self, filetypes=types)
        if value:
            self.vars[key].set(value)

    def _inputs(self, *, require_plan):
        values = {k: v.get().strip() for k, v in self.vars.items()}
        if not values['profile'] or not Path(values['profile']).is_file():
            raise ValueError('유효한 종단선형 DXF를 선택하세요.')
        if require_plan or values['plan']:
            if not values['plan'] or not Path(values['plan']).is_file():
                raise ValueError('유효한 평면선형 DXF를 선택하세요.')
            values['plan'] = str(Path(values['plan']).resolve())
        values['profile'] = str(Path(values['profile']).resolve())
        if values['plan'] == values['profile']:
            raise ValueError('평면 DXF와 종단 DXF는 서로 다른 파일이어야 합니다.')
        if not values['output_dir']:
            raise ValueError('출력 폴더를 선택하세요.')
        folder = Path(values['output_dir']).resolve()
        if folder.exists() and not folder.is_dir():
            raise ValueError('출력 경로가 폴더가 아닙니다.')
        values['output_dir'] = str(folder)
        return values

    @staticmethod
    def _validate_stations(values, fields):
        for key in fields:
            if values[key] and not math.isfinite(float(values[key])):
                raise ValueError(f'{key}: 유한한 숫자여야 합니다.')

    @staticmethod
    def _sheet_length(values):
        length = float(values['sheet_length'])
        if not math.isfinite(length) or length <= 0:
            raise ValueError('시트 길이는 0보다 큰 유한한 숫자여야 합니다.')
        return length

    def _values(self):
        values = self._inputs(require_plan=True)
        preset, path = self._selected_preset()
        values.update(horizontal_scale=str(preset['horizontal_scale']), vertical_scale=str(preset['vertical_scale']),
                      structure_label_preset=str(Path(path).resolve()) if path else '')
        for key in ('template', 'titleblock_config', 'structures_csv', 'structure_settings_json', 'structure_label_preset'):
            if values[key]:
                if not Path(values[key]).is_file():
                    raise ValueError(f'{key}: 선택한 파일이 없습니다.')
                values[key] = str(Path(values[key]).resolve())
        if not values['template'] and not Path(__file__).with_name('도각.dxf').is_file():
            raise ValueError('종평면도에 사용할 도곽 DXF를 선택하세요.')
        if values['structure_settings_json'] and not values['structures_csv'] and not self.use_structures.get():
            raise ValueError('구조물 설정 JSON을 사용하려면 구조물 CSV도 지정하세요.')
        self._sheet_length(values)
        self._validate_stations(values, ('station_origin', 'start_sta', 'end_sta'))
        if values['start_sta'] and values['end_sta'] and float(values['start_sta']) >= float(values['end_sta']):
            raise ValueError('종료 측점은 시작 측점보다 커야 합니다.')
        profile = Path(values['profile'])
        folder = Path(values['output_dir'])
        if ((profile.parent == folder and re.fullmatch(r'종평면도\(\d+\)\.dxf', profile.name, re.IGNORECASE))
                or any(path.resolve() == profile for path in folder.glob('종평면도(*).dxf'))):
            raise ValueError('출력 파일이 종단선형 원본과 충돌합니다. 다른 출력 폴더를 선택하세요.')
        vc = self.owner.vertical_curve_lengths_for(values['profile']) if self.owner else {}
        segments = None
        if self.use_structures.get():
            editor = getattr(self.owner, 'structure_editor', None)
            if editor is None:
                raise ValueError('구조물 편집기를 찾을 수 없습니다.')
            segments = list(editor.segments)
            if not segments:
                raise ValueError('구조물 자동 적용이 선택되었지만 현재 구조물 목록이 비어 있습니다.')
            # Auto CSV supersedes the manually selected CSV, but does not change the GUI field.
            values['structures_csv'] = ''
        settings = None
        if self.use_structure_settings.get():
            editor = getattr(self.owner, 'structure_editor', None)
            if editor is None:
                raise ValueError('구조물 상세 설정을 제공할 편집기가 없습니다.')
            if segments is None and not values['structures_csv']:
                raise ValueError('구조물 상세 설정 자동 적용에는 구조물 목록 또는 수동 CSV가 필요합니다.')
            # Validate and snapshot Tk variables on the main GUI thread.
            girder = editor.girder_settings()
            pier = editor.pier_settings()
            label = editor.label_settings()
            plan_label = editor.plan_label_settings()
            tunnel = editor.tunnel_settings()
            if tunnel.portal is None:
                raise ValueError('현재 엔진의 설정 JSON 로더는 갱문 비활성화를 지원하지 않습니다. 자동 설정을 해제하고 수동 JSON을 사용하거나 갱문을 활성화하세요.')
            # G1-2C-4: reuse the existing bridge GUI abutment template.
            # The editor method resolves an empty selection to its built-in DXF.
            abutment_path = Path(editor.bridge_abutment_plan_path()).resolve()
            if not abutment_path.is_file():
                raise ValueError(f'교대 평면 템플릿 DXF 파일이 없습니다: {abutment_path}')
            # G1-2D-1: capture the validated bridge plan section and pier
            # dimensions from the existing StructureEditor. asdict() converts
            # the immutable section tuple data into JSON-compatible lists.
            plan_section = editor.bridge_plan_section()
            plan_section.validate()
            plan_pier = editor.plan_pier_settings()
            # G1-2D-2: preserve the main GUI's portal options, while making
            # custom DXF paths independent of the subprocess working directory.
            portal_config = asdict(tunnel.portal)
            for portal_key, portal_label in (
                ('custom_dxf', '종단 갱문'),
                ('plan_custom_dxf', '평면 갱문'),
            ):
                custom_path = str(portal_config.get(portal_key) or '').strip()
                if custom_path:
                    resolved = Path(custom_path).resolve()
                    if not resolved.is_file():
                        raise ValueError(f'사용자 지정 {portal_label} DXF 파일이 없습니다: {resolved}')
                    portal_config[portal_key] = str(resolved)
            settings = {
                'plan': {
                    'bridge_abutment_plan_dxf': str(abutment_path),
                    'bridge_section': asdict(plan_section),
                    'pier': asdict(plan_pier),
                    'labels_enabled': plan_label is not None,
                    'label': asdict(plan_label) if plan_label is not None else {},
                },
                'girder': asdict(girder),
                'pier': asdict(pier),
                'label': asdict(label),
                'bridge_layer_colors': editor.bridge_layer_colors(),
                'tunnel': {
                    'bottom_offset': tunnel.bottom_offset,
                    'body_height': tunnel.body_height,
                    'sample_step': tunnel.sample_step,
                    'color': tunnel.color,
                    'lining_thickness': tunnel.lining_thickness,
                },
                'portal': portal_config,
            }
            if editor.tunnel_section_mode.get() == 'dxf':
                section_path = editor.tunnel_section_path.get().strip()
                if not section_path or not Path(section_path).is_file():
                    raise ValueError('사용자 터널 단면 DXF 경로를 확인하세요.')
                settings['tunnel']['section_dxf'] = str(Path(section_path).resolve())
            values['structure_settings_json'] = ''
        return values, vc, segments, settings

    @staticmethod
    def _command(values, vc_json=None):
        cmd = [sys.executable, '-u', '-m', 'combined_plan_profile.combined_plan_profile_v1_8a']
        fields = [
            'plan', 'profile', 'output_dir', 'template', 'titleblock_config',
            'structures_csv', 'structure_settings_json', 'structure_label_preset', 'sheet_length',
            'horizontal_scale', 'vertical_scale', 'station_origin', 'start_sta',
            'end_sta', 'project_name', 'route_name', 'left_direction', 'right_direction',
        ]
        for key in fields:
            if values[key]:
                cmd.extend(['--' + key.replace('_', '-'), values[key]])
        if vc_json:
            cmd.extend(['--vertical-curve-sta-json', str(vc_json)])
        return cmd

    def _append(self, line):
        self.log.configure(state='normal')
        self.log.insert('end', line.rstrip('\n') + '\n')
        self.log.see('end')
        self.log.configure(state='disabled')

    def _preview(self):
        try:
            values, vc, segments, settings = self._values()
            if segments is not None:
                values['structures_csv'] = '<현재 GUI 구조물 CSV>'
            if settings is not None:
                values['structure_settings_json'] = '<현재 GUI 구조물 설정 JSON>'
            command = self._command(values, '<현재 GUI 종곡선 JSON>' if vc else None)
            self._append(subprocess.list2cmdline(command))
        except (ValueError, OSError, TypeError, ezdxf.DXFError) as exc:
            messagebox.showerror('입력 오류', str(exc), parent=self)

    def _start(self):
        if self.running:
            return
        try:
            if not self._combined:
                self._start_standalone()
                return
            values, vc, segments, settings = self._values()
        except (ValueError, OSError, TypeError, ezdxf.DXFError) as exc:
            messagebox.showerror('입력 오류', str(exc), parent=self)
            return
        folder = Path(values['output_dir']).resolve()
        if folder.exists() and list(folder.glob('종평면도(*).dxf')):
            if not messagebox.askyesno('기존 결과 확인', '출력 폴더에 기존 종평면도 DXF가 있습니다. 계속하시겠습니까? CAD에서 파일을 닫아주세요.', parent=self):
                return
        self._run_job('종평면도 생성', self._worker, values, vc, segments, settings)

    def _start_standalone(self):
        profile, plan = self.export_profile.get(), self.export_plan.get()
        if not (profile or plan):
            raise ValueError('종단면도 또는 최종 평면도를 선택하세요.')
        values = self._inputs(require_plan=plan)
        preset, _ = self._selected_preset()
        if plan:
            self._validate_stations(values, ('station_origin',))
        split = self._sheet_length(values) if profile and self.split_profile.get() else None
        curves = self.owner.vertical_curve_lengths_for(values['profile']) if profile and self.owner else {}
        targets, jobs = standalone_jobs(
            values, preset, export_profile=profile, export_plan=plan, split_length=split,
            auto_datum=self.auto_datum.get(), exaggeration=self.exaggeration.get(),
            curve_lengths=curves, structure_editor=getattr(self.owner, 'structure_editor', None),
        )
        existing = [str(path) for path in targets if path.exists()]
        if existing and not messagebox.askyesno('기존 결과 확인',
                '다음 DXF를 덮어쓰시겠습니까? CAD에서 파일을 먼저 닫아주세요.\n' + '\n'.join(existing), parent=self):
            return
        self._run_job('독립 도면 출력', self._standalone_worker, Path(values['output_dir']), jobs)

    def _run_job(self, label, worker, *args):
        self.running = True
        self.run_button.configure(state='disabled')
        self._append(f'{label} 시작')
        threading.Thread(target=worker, args=args, daemon=True).start()

    def _standalone_worker(self, folder, jobs):
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.events.put(('error', str(exc)))
            return
        failed = False
        for label, job in jobs:
            try:
                job()
                self.events.put(('log', f'{label} 저장 완료 · {folder}'))
            except Exception as exc:
                failed = True
                self.events.put(('log', f'{label} 저장 실패 · {exc}'))
        self.events.put(('done', int(failed)))

    def _worker(self, values, vc, segments, settings):
        try:
            with tempfile.TemporaryDirectory(prefix='sierra_combined_') as tempdir:
                vc_path = None
                if vc:
                    vc_path = Path(tempdir) / 'vertical_curves.json'
                    vc_path.write_text(json.dumps(vc, ensure_ascii=False, indent=2), encoding='utf-8')
                if segments is not None:
                    from structure_engine import export_csv
                    structure_path = Path(tempdir) / 'structure_segments.csv'
                    export_csv(segments, structure_path)
                    values['structures_csv'] = str(structure_path)
                    self.events.put(('log', f'[G1-2C-2] 구조물 {len(segments)}개 자동 연동 (임시 CSV)'))
                if settings is not None:
                    settings_path = Path(tempdir) / 'structure_settings.json'
                    settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding='utf-8')
                    values['structure_settings_json'] = str(settings_path)
                    self.events.put(('log', '[G1-2D-2] 구조물 상세 설정·교대/터널 DXF 자동 연동 (임시 JSON)'))
                cmd = self._command(values, vc_path)
                Path(values['output_dir']).mkdir(parents=True, exist_ok=True)
                self.events.put(('log', subprocess.list2cmdline(cmd)))
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding='utf-8', errors='replace', bufsize=1,
                                        cwd=str(Path(__file__).resolve().parent.parent))
                self.process = proc
                for line in proc.stdout:
                    self.events.put(('log', line))
                code = proc.wait()
                self.events.put(('done', code))
        except Exception as exc:
            self.events.put(('error', str(exc)))
        finally:
            self.process = None

    def _poll(self):
        if self._closing:
            return
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'log':
                    self._append(value)
                elif kind == 'done':
                    self.running = False
                    self.run_button.configure(state='normal')
                    self._append('생성 완료 (종료 코드 0)' if value == 0 else f'생성 실패 (종료 코드 {value})')
                elif kind == 'error':
                    self.running = False
                    self.run_button.configure(state='normal')
                    self._append('실행 오류: ' + value)
        except queue.Empty:
            pass
        self._poll_id = self.after(100, self._poll)

    def _destroyed(self, event):
        if event.widget is self:
            self.after_cancel(self._poll_id)
            for variable, token in self._preset_traces:
                variable.trace_remove('write', token)

    def _close(self):
        if self.running:
            messagebox.showwarning('생성 중', '도면 생성이 진행 중입니다. 완료 후 창을 닫아주세요.', parent=self)
            return
        self._closing = True
        self.destroy()


CombinedPlanProfileWindow = DrawingOutputWindow


def open_combined_plan_profile_gui(parent, owner=None):
    window = DrawingOutputWindow(parent, owner)
    window.select_output(combined=True)
    return window
