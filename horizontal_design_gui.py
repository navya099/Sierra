"""Project editor for single-track horizontal alignment inputs."""
import re
import tkinter as tk
from tkinter import messagebox, ttk

from horizontal_design import CURVE_TYPES, HorizontalDesign, load_horizontal_design


def edit_horizontal_design(parent, design, on_apply):
    current = design or HorizontalDesign(())
    window = tk.Toplevel(parent)
    window.title('단선 평면선형 설계')
    window.transient(parent)
    frame = ttk.Frame(window, padding=12)
    frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='행마다 E, N, R(m)을 입력하세요. BP와 EP의 R은 0입니다.').pack(anchor='w')
    ttk.Label(frame, text='IP의 네 번째 칸에 단곡선 또는 완화곡선을 지정할 수 있습니다. 생략하면 자동 계산합니다.').pack(anchor='w')
    ttk.Label(frame, text='쉼표, 공백 또는 탭으로 구분합니다.').pack(anchor='w')
    coordinates = tk.Text(frame, width=56, height=10, wrap='none', undo=True)
    coordinates.pack(fill='both', expand=True, pady=(4, 8))
    labels = {kind: label for label, kind in CURVE_TYPES.items()}
    overrides = dict(current.curve_types)
    lines = []
    for index, row in enumerate(current.ip_rows):
        line = ', '.join(str(value) for value in row)
        if index in overrides:
            line += ', ' + labels[overrides[index]]
        lines.append(line)
    coordinates.insert('1.0', '\n'.join(lines))

    settings = ttk.Frame(frame)
    settings.pack(fill='x')
    fields = {}
    for row, (key, label) in enumerate((('start_sta', '시작 측점 (m)'), ('design_speed', '설계속도 (km/h)'),
                                      ('station_interval', '측점 간격 (m)'), ('ballast', '도상'))):
        var = fields[key] = tk.StringVar(window, value=getattr(current, key))
        ttk.Label(settings, text=label).grid(row=row, column=0, sticky='w', pady=2)
        if key == 'ballast':
            field = ttk.Combobox(settings, textvariable=var, state='readonly', values=('자갈도상', '콘크리트도상'))
        else:
            field = ttk.Entry(settings, textvariable=var)
        field.grid(row=row, column=1, sticky='ew', padx=(8, 0), pady=2)
    settings.columnconfigure(1, weight=1)

    def apply():
        raw = coordinates.get('1.0', 'end-1c').strip()
        try:
            if raw:
                rows = []
                curve_types = []
                for line in raw.splitlines():
                    if not line.strip():
                        continue
                    row = re.split(r'\s*,\s*|\s+', line.strip())
                    if len(row) == 4:
                        label = row.pop()
                        if label not in CURVE_TYPES:
                            raise ValueError(f'{len(rows) + 1}행: 곡선 형식은 단곡선 또는 완화곡선을 입력하세요.')
                        curve_types.append((len(rows), CURVE_TYPES[label]))
                    rows.append(row)
                result = load_horizontal_design({key: var.get() for key, var in fields.items()} | {
                    'ip_rows': rows, 'curve_types': curve_types,
                })
            elif design is not None:
                if not messagebox.askyesno('평면선형 입력 삭제', '프로젝트의 평면선형 설계 입력을 삭제할까요?', parent=window):
                    return
                result = None
            else:
                raise ValueError('BP·IP·EP 좌표를 입력하세요.')
        except ValueError as exc:
            messagebox.showerror('평면선형 입력 오류', str(exc), parent=window)
            return
        on_apply(result)
        window.destroy()

    buttons = ttk.Frame(frame)
    buttons.pack(fill='x', pady=(8, 0))
    ttk.Button(buttons, text='적용', command=apply).pack(side='right')
    ttk.Button(buttons, text='취소', command=window.destroy).pack(side='right', padx=6)
    window.bind('<Escape>', lambda event: window.destroy())
    window.wait_visibility()
    window.grab_set()
    coordinates.focus_set()
    return window
