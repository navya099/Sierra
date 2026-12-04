"""Project business and title-block metadata editor."""
import tkinter as tk
from tkinter import messagebox, ttk

from combined_plan_profile.titleblock_attributes_v1_9a import DEFAULT_DRAWING_TITLE, validate_titleblock_config
from sierra_project import TITLEBLOCK_METADATA_TAGS


BUSINESS_FIELDS = (
    ('project_name', '사업명'), ('route_name', '노선명'),
    ('left_direction', '좌측방향'), ('right_direction', '우측방향'),
)
TITLEBLOCK_FIELDS = (
    ('TD_DNAME', '설계명'), ('TD_DNAME_TOP', '상단 설계명'),
    ('TD_DCOMP', '설계사'), ('TD_DSCCOMP', '설계 감리사'),
    ('TD_CCOMP', '시공사'), ('TD_CSCOMP', '시공 감리사'),
    ('TD_FIELD', '분야'), ('TD_CSTEP', '설계 단계'),
    ('TD_DIRCODE', '상·하선 구분'), ('TD_RLCLASS', '철도 구분'),
    ('TD_RLSECT', '노선 구간'), ('TD_CSECT', '공구'),
)


def edit_project_metadata(parent, metadata, titleblock, on_apply):
    window = tk.Toplevel(parent)
    window.title('사업 정보')
    window.transient(parent)
    frame = ttk.Frame(window, padding=12)
    frame.pack(fill='both', expand=True)
    tabs = ttk.Notebook(frame)
    tabs.pack(fill='both', expand=True)
    general = ttk.Frame(tabs, padding=10)
    drawing = ttk.Frame(tabs, padding=10)
    tabs.add(general, text='기본 정보')
    tabs.add(drawing, text='도각 속성')

    def edit_fields(container, spec, values, *, per_row=1, width=30):
        fields = {}
        for i, (key, label) in enumerate(spec):
            row, column = divmod(i, per_row)
            column *= 2
            ttk.Label(container, text=label).grid(row=row, column=column, sticky='w', padx=(0, 8), pady=3)
            entry = ttk.Entry(container, width=width)
            entry.insert(0, values.get(key, ''))
            entry.grid(row=row, column=column+1, sticky='ew', padx=(0, 12), pady=3)
            container.columnconfigure(column+1, weight=1)
            fields[key] = entry
        return fields

    business = edit_fields(general, BUSINESS_FIELDS, metadata)
    title_frame = ttk.Frame(drawing)
    title_frame.pack(fill='x')
    title = edit_fields(title_frame, [('drawing_title', '도면 제목')], titleblock)['drawing_title']

    ttk.Label(drawing, text='빈 항목은 도곽 원본 값을 사용합니다. 사업명·노선명은 기본 정보에서 편집합니다.').pack(
        anchor='w', pady=(4, 6),
    )
    attributes = titleblock['attributes']
    standard_frame = ttk.Frame(drawing)
    standard_frame.pack(fill='x')
    standard = edit_fields(standard_frame, TITLEBLOCK_FIELDS, attributes, per_row=2, width=23)
    ttk.Label(drawing, text='추가 도곽 태그 (한 줄에 태그=값)').pack(anchor='w', pady=(8, 3))
    extra_frame = ttk.Frame(drawing)
    extra_frame.pack(fill='both', expand=True)
    extra = tk.Text(extra_frame, height=4, width=48, wrap='none')
    scrollbar = ttk.Scrollbar(extra_frame, command=extra.yview)
    extra.configure(yscrollcommand=scrollbar.set)
    extra.pack(side='left', fill='both', expand=True)
    scrollbar.pack(side='right', fill='y')
    extra.insert('1.0', '\n'.join(f'{key}={value}' for key, value in attributes.items() if key not in standard))

    def apply():
        values = {tag: entry.get().strip() for tag, entry in standard.items()}
        try:
            for row, line in enumerate(extra.get('1.0', 'end-1c').splitlines(), 1):
                if not line.strip():
                    continue
                name, separator, value = line.partition('=')
                tag = name.strip().upper()
                if not separator or not tag:
                    raise ValueError(f'추가 도곽 태그 {row}행을 태그=값 형식으로 입력하세요.')
                if tag in values or tag in TITLEBLOCK_METADATA_TAGS.values():
                    raise ValueError(f'도곽 태그 {tag}가 다른 항목과 중복됩니다.')
                values[tag] = value.strip()
            config = validate_titleblock_config({
                'drawing_title': title.get().strip() or DEFAULT_DRAWING_TITLE, 'attributes': values,
            })
        except ValueError as exc:
            tabs.select(drawing)
            messagebox.showerror('도각 속성 오류', str(exc), parent=window)
            return
        on_apply({key: entry.get().strip() for key, entry in business.items()}, config)
        window.destroy()

    buttons = ttk.Frame(frame)
    buttons.pack(anchor='e', pady=(8, 0))
    ttk.Button(buttons, text='적용', command=apply).pack(side='left', padx=5)
    ttk.Button(buttons, text='취소', command=window.destroy).pack(side='left')

    def apply_on_return(event):
        if event.widget is not extra:
            apply()
            return 'break'

    window.bind('<Return>', apply_on_return)
    window.bind('<Escape>', lambda event: window.destroy())
    window.grab_set()
    business['project_name'].focus_set()
    return window
