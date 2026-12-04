"""Edit project station centre points before drawing."""
from dataclasses import asdict
import tkinter as tk
from tkinter import messagebox, ttk

from station_markers import StationMarker, load_station_markers


def edit_station_markers(parent, markers, on_apply):
    window = tk.Toplevel(parent)
    window.title('정거장 위치')
    window.transient(parent)
    frame = ttk.Frame(window, padding=12)
    frame.pack(fill='both', expand=True)
    table = ttk.Treeview(frame, columns=('name', 'sta'), show='headings', selectmode='browse', height=8)
    table.heading('name', text='정거장명')
    table.heading('sta', text='중심 측점 (m)')
    table.column('name', width=210)
    table.column('sta', width=130, anchor='e')
    scrollbar = ttk.Scrollbar(frame, orient='vertical', command=table.yview)
    table.configure(yscrollcommand=scrollbar.set)
    table.grid(row=0, column=0, sticky='nsew')
    scrollbar.grid(row=0, column=1, sticky='ns')
    frame.rowconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)

    rows = {}
    for marker in markers:
        row = table.insert('', 'end', values=(marker.name, repr(marker.sta)))
        rows[row] = marker

    editor = ttk.Frame(frame)
    editor.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(8, 0))
    name, sta = tk.StringVar(window), tk.StringVar(window)
    ttk.Label(editor, text='정거장명').grid(row=0, column=0, sticky='w')
    name_entry = ttk.Entry(editor, textvariable=name)
    name_entry.grid(row=0, column=1, sticky='ew', padx=(8, 0), pady=2)
    ttk.Label(editor, text='중심 측점 (m)').grid(row=1, column=0, sticky='w')
    ttk.Entry(editor, textvariable=sta).grid(row=1, column=1, sticky='ew', padx=(8, 0), pady=2)
    editor.columnconfigure(1, weight=1)

    def load_selection(_event):
        selected = table.selection()
        if selected:
            marker = rows[selected[0]]
            name.set(marker.name)
            sta.set(repr(marker.sta))

    def store(update=False):
        selected = table.selection()
        if update and not selected:
            return
        row = selected[0] if update else None
        try:
            try:
                metres = float(sta.get())
            except ValueError as exc:
                raise ValueError('정거장 중심 측점을 미터 단위 숫자로 입력하세요.') from exc
            marker = StationMarker(name.get(), metres)
            if any(other.sta == marker.sta for key, other in rows.items() if key != row):
                raise ValueError(f'정거장 측점이 중복됩니다: {marker.sta:g}m')
        except ValueError as exc:
            messagebox.showerror('정거장 입력 오류', str(exc), parent=window)
            return
        if row is None:
            row = table.insert('', 'end', values=(marker.name, repr(marker.sta)))
        else:
            table.item(row, values=(marker.name, repr(marker.sta)))
        rows[row] = marker
        table.selection_set(row)
        table.see(row)
        name.set(marker.name)
        sta.set(repr(marker.sta))

    def remove():
        for row in table.selection():
            table.delete(row)
            del rows[row]
        name.set('')
        sta.set('')

    def apply():
        selected = table.selection()
        marker = rows[selected[0]] if selected else None
        if (name.get().strip() or sta.get().strip()) and (
                marker is None or name.get().strip() != marker.name or sta.get().strip() != repr(marker.sta)):
            messagebox.showwarning('정거장 위치', '입력한 내용을 추가하거나 선택한 정거장에 수정한 후 적용하세요.',
                                   parent=window)
            return
        on_apply(load_station_markers([asdict(marker) for marker in rows.values()]))
        window.destroy()

    actions = ttk.Frame(frame)
    actions.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(8, 0))
    ttk.Button(actions, text='추가', command=store).pack(side='left')
    ttk.Button(actions, text='수정', command=lambda: store(update=True)).pack(side='left', padx=4)
    ttk.Button(actions, text='삭제', command=remove).pack(side='left')
    ttk.Button(actions, text='적용', command=apply).pack(side='right')
    ttk.Button(actions, text='취소', command=window.destroy).pack(side='right', padx=4)
    table.bind('<<TreeviewSelect>>', load_selection)
    window.bind('<Escape>', lambda _event: window.destroy())
    window.wait_visibility()
    window.grab_set()
    name_entry.focus_set()
    return window
