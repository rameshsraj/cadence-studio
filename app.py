import os
from collections import deque
from dataclasses import dataclass
from itertools import islice
from time import monotonic
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter import TclError, filedialog, messagebox

import customtkinter as ui

from downloader import AAC, MUSIC, PROFILES, VIDEO, Clip, clock, convert, download, seconds, video_url

ui.set_appearance_mode('dark')
DARK, PANEL, SOFT, MUTED = '#091124', '#131F38', '#223456', '#C1CEE6'
SKY, LILAC, MINT = '#82DBFF', '#DAC6FF', '#71EBBA'
BLUE, BLUE_HOVER = '#274FBA', '#315ECD'
PRIMARY = dict(fg_color=SKY, text_color=DARK, hover_color='#B7ECFF')
SECONDARY = dict(fg_color='#243F69', text_color='#E0F1FF', hover_color='#315584')
CAUTION = dict(fg_color='#543B17', text_color='#FFE09B', hover_color='#694A1D')
DESTRUCTIVE = dict(fg_color='#54273F', text_color='#FFD0DB', hover_color='#723149')
SUCCESS = dict(fg_color='#114B40', text_color='#A2FFDA', hover_color='#17604E')
TABS = dict(selected_color=BLUE, selected_hover_color=BLUE_HOVER, unselected_color=DARK,
            unselected_hover_color=SOFT, fg_color=DARK, text_color='white')
WEB, LOCAL = 'YouTube URLs', 'Local converter'


@dataclass(frozen=True)
class Job:
    source: str | Path
    profile: str
    folder: Path
    clip: Clip | None = None

    @property
    def name(self):
        return self.source.name if isinstance(self.source, Path) else self.source.split('=')[-1]

    @property
    def display_source(self):
        return compact(self.name, 30) if isinstance(self.source, Path) else f'https://youtu.be/{self.name}'


def label(parent, text, size=14, color='white', bold=False, **kwargs):
    return ui.CTkLabel(parent, text=text, text_color=color, anchor='w', height=size + 8,
                       font=('Segoe UI', size, 'bold' if bold else 'normal'), **kwargs)


def compact(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit - 15] + '…' + text[-14:]


def file_size(size):
    if size >= 1024 ** 3:
        return f'{size / 1024 ** 3:.2f} GB'
    return f'{size / 1024 ** 2:.1f} MB'


class App(ui.CTk):
    def __init__(self):
        super().__init__()
        self.title('Cadence Studio  —  Downloads & Media Converter')
        self.geometry('1120x750')
        self.minsize(960, 690)
        self.configure(fg_color=DARK)
        self.events = Queue()
        self.folder = Path.home() / 'Downloads'
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.bind('<Control-Return>', self.submit)
        self.pending = deque()
        self.active = None
        self.clip = None
        self.failed = 0
        self.paused = False
        self.drafts = {WEB: '', LOCAL: ''}
        self.source_type = WEB

        self.count = self.total = 0
        self.recent = deque()
        self.mode = ui.StringVar(value=VIDEO)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        header = ui.CTkFrame(self, fg_color='transparent')
        header.grid(row=0, column=0, columnspan=2, sticky='ew', padx=24, pady=14)
        logo = ui.CTkFrame(header, fg_color=SKY, width=50, height=50, corner_radius=15)
        logo.pack(side='left', padx=(0, 14))
        for i, height in enumerate((10, 21, 32, 16, 24)):
            ui.CTkFrame(logo, width=4, height=height, corner_radius=2, fg_color=DARK).place(
                relx=0.22 + i * 0.14, rely=0.5, anchor='center')
        label(header, 'Cadence Studio', 28, bold=True).pack(side='left')
        label(header, 'Downloads   /   Media converter', 15, MUTED).pack(side='left', padx=18)
        style = dict(height=40, corner_radius=10,
                     font=('Segoe UI', 13, 'bold'))
        ui.CTkButton(header, text='Open folder  ↗', command=lambda: self.open_folder(self.folder),
                 **SECONDARY, **style).pack(side='right')
        self.copy_button = ui.CTkButton(header, text='Copy queue links', command=self.copy_links,
                        text_color_disabled=MUTED, **SECONDARY, **style)
        self.copy_button.pack(side='right', padx=10)

        card = ui.CTkFrame(self, fg_color=PANEL, corner_radius=20)
        card.grid(row=1, column=0, sticky='nsew', padx=(22, 14), pady=(0, 18))
        card.columnconfigure(0, weight=1)
        card.rowconfigure(7, weight=1)
        card.rowconfigure(2, weight=2)
        self.tabs = ui.CTkSegmentedButton(card, values=[WEB, LOCAL], command=self.switch,
            height=40, **TABS, font=('Segoe UI', 14, 'bold'))
        self.tabs.set(WEB)
        self.tabs.grid(row=0, column=0, columnspan=2, sticky='ew', padx=20, pady=(18, 8))
        self.hint = label(card, 'Paste one URL per line', 14, MUTED, True)
        self.hint.grid(row=1, column=0, sticky='w', padx=20)
        self.url = ui.CTkTextbox(card, height=102, fg_color=DARK, border_color='#364359',
                                 border_width=1, wrap='none', font=('Segoe UI', 14))
        self.url.grid(row=2, column=0, columnspan=2, sticky='nsew', padx=20, pady=(6, 10))
        self.url.bind('<Control-Return>', self.submit)
        self.paste_button = ui.CTkButton(card, text='+ Paste', width=90, height=28, command=self.paste,
                                         **SECONDARY)
        self.paste_button.grid(row=1, column=1, padx=(0, 20))
        label(card, 'Export preset', 14, MUTED, True).grid(row=3, column=0, sticky='w', padx=20)
        formats = ui.CTkFrame(card, fg_color='transparent')
        formats.grid(row=4, column=0, columnspan=2, sticky='ew', padx=16, pady=(4, 2))
        self.choices = {}
        for index, name in enumerate(PROFILES):
            col = index % 3
            detail = PROFILES[name][0].upper()
            formats.columnconfigure(col, weight=1, uniform='format')
            choice = ui.CTkButton(formats, text=f'{name}\n{detail}', width=1, height=54, border_width=2,
                                  corner_radius=13, font=('Segoe UI', 14, 'bold'),
                                  command=lambda key=name: self.select(key))
            choice.grid(row=index // 3, column=col, sticky='ew', padx=4, pady=3)
            self.choices[name] = choice
        self.cutter = ui.CTkButton(formats, text='✂  Cutter\nFull length', height=54, width=1,
            fg_color=SOFT, text_color=LILAC, hover_color='#403967', corner_radius=13,
            font=('Segoe UI', 13, 'bold'), command=self.edit_clip)
        self.cutter.grid(row=1, column=2, sticky='ew', padx=4, pady=3)
        self.detail = label(card, '', 13, LILAC, width=1)
        self.detail.grid(row=5, column=0, columnspan=2, sticky='ew', padx=20, pady=(2, 8))
        self.path = label(card, 'Save to  ·  ' + compact(str(self.folder), 34), 13, width=1)
        self.path.grid(row=6, column=0, sticky='ew', padx=(24, 6))
        self.browse = ui.CTkButton(card, text='Browse', width=82, command=self.choose, **SECONDARY, **style)
        self.browse.grid(row=6, column=1, padx=(0, 24))
        self.button = ui.CTkButton(card, height=50, corner_radius=12, **PRIMARY,
            font=('Segoe UI', 16, 'bold'), command=self.start)
        self.button.grid(row=8, column=0, columnspan=2, sticky='ew', padx=20, pady=(8, 4))
        self.select(VIDEO)
        self.status = label(card, 'Ctrl + Enter to queue  ·  Starts automatically', 13, MUTED, width=1)
        self.status.grid(row=9, column=0, columnspan=2, sticky='ew', padx=20, pady=(2, 12))

        side = ui.CTkFrame(self, width=412, fg_color=PANEL, corner_radius=20)
        side.grid(row=1, column=1, sticky='ns', padx=(0, 22), pady=(0, 18))
        side.pack_propagate(False)
        overview = ui.CTkFrame(side, fg_color='transparent', height=30)
        overview.pack(fill='x', padx=18, pady=(16, 10))
        label(overview, 'Session overview', 19, bold=True).pack(side='left')
        self.activity = label(overview, '', 12, SKY, True)
        self.activity.pack(side='right')
        stats = ui.CTkFrame(side, fg_color=DARK, corner_radius=14)
        stats.pack(fill='x', padx=16)
        self.stats = []
        for i, (name, color) in enumerate(zip(('In queue', 'Saved', 'Failed', 'Output'), (LILAC, MINT, '#FFAD93', 'white'))):
            stats.columnconfigure(i, weight=1, uniform='stat')
            label(stats, name, 12, MUTED).grid(row=0, column=i, pady=(10, 0))
            value = label(stats, '0' if i < 3 else '0 MB', 16, color, True)
            value.grid(row=1, column=i, pady=(0, 10))
            self.stats.append(value)
        self.current = label(side, 'Ready for your first batch', 15, bold=True, width=1)
        self.current.pack(fill='x', padx=18, pady=(14, 4))
        self.bar = ui.CTkProgressBar(side, height=8, progress_color=SKY, fg_color=SOFT)
        self.bar.set(0)
        self.bar.pack(fill='x', padx=18, pady=6)
        self.progress = label(side, 'One job at a time  ·  In the order added', 13, MUTED)
        self.progress.pack(anchor='w', padx=18)
        actions = ui.CTkFrame(side, fg_color='transparent')
        actions.pack(fill='x', padx=16, pady=10)
        self.pause = ui.CTkButton(actions, text='Pause after current', width=180, command=self.toggle, **CAUTION, **style)
        self.pause.pack(side='left')
        self.clear_waiting = ui.CTkButton(actions, text='Clear waiting', width=178, command=self.clear,
                           text_color_disabled=MUTED, **DESTRUCTIVE, **style)
        self.clear_waiting.pack(side='right')
        tools = ui.CTkFrame(side, fg_color='transparent')
        tools.pack(fill='x', padx=16, pady=(0, 10))
        self.auto_clear = ui.CTkCheckBox(tools, text='Auto-clear saved', width=134, checkbox_width=18,
            checkbox_height=18, font=('Segoe UI', 12), command=self.clean_saved)
        self.auto_clear.pack(side='left')
        self.retry_button = ui.CTkButton(tools, text='Retry failed', width=96, text_color_disabled=MUTED, **SUCCESS, command=self.retry)
        self.retry_button.pack(side='left', padx=6)
        self.clear_button = ui.CTkButton(tools, text='Clear history', width=112, text_color_disabled=MUTED, **DESTRUCTIVE, command=self.clear_history)
        self.clear_button.pack(side='right')
        self.page = 0
        self.view = ui.CTkSegmentedButton(side, values=['Queue', 'History'], command=lambda _: self.navigate(0),
            **TABS, height=34)
        self.view.pack(fill='x', padx=16)
        self.view.set('Queue')
        self.running = ui.CTkFrame(side, fg_color='#103846', border_color=SKY, border_width=1)
        self.running_percent = label(self.running, '', 14, MINT, True)
        self.running_percent.pack(side='right', padx=(0, 12))
        self.running_source = label(self.running, '', 14, SKY, True, width=1)
        self.running_source.pack(fill='x', padx=12, pady=(5, 0))
        self.running_detail = label(self.running, '', 12)
        self.running_detail.pack(anchor='w', padx=12, pady=(0, 5))
        self.pager = ui.CTkFrame(side, fg_color='transparent')
        self.pager.pack(side='bottom', fill='x', padx=16, pady=(0, 10))
        self.prev = ui.CTkButton(self.pager, text='Previous', width=84, fg_color=SOFT,
                     command=lambda: self.navigate(self.page - 1))
        self.prev.pack(side='left')
        self.next = ui.CTkButton(self.pager, text='Next', width=84, fg_color=SOFT,
                     command=lambda: self.navigate(self.page + 1))
        self.next.pack(side='right')
        self.range = label(self.pager, '', 12, MUTED)
        self.range.pack()
        self.history = ui.CTkScrollableFrame(side, fg_color='transparent')
        self.history.pack(fill='both', expand=True, padx=12, pady=10)
        self.render()

    def edit_clip(self):
        dialog = ui.CTkToplevel(self)
        dialog.title('Cadence Studio  /  Cutter')
        dialog.configure(fg_color=PANEL)
        dialog.geometry('480x410')
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()
        label(dialog, 'Cut a clip', 24, bold=True).pack(anchor='w', padx=24, pady=(20, 4))
        label(dialog, 'Applies to every item in the next batch. Originals stay intact.', 13, MUTED).pack(anchor='w', padx=24)
        fields = ui.CTkFrame(dialog, fg_color='transparent')
        fields.pack(fill='x', padx=24, pady=(16, 6))
        start = ui.StringVar(value=clock(self.clip.start if self.clip else 0))
        end = ui.StringVar(value=clock(self.clip.end) if self.clip and self.clip.end else '')
        for col, (name, var) in enumerate([('Start', start), ('End  ·  blank for remainder', end)]):
            fields.columnconfigure(col, weight=1, uniform='time')
            label(fields, name, 13, MUTED, True).grid(row=0, column=col, sticky='w')
            ui.CTkEntry(fields, textvariable=var, height=42, font=('Consolas', 18), fg_color=DARK).grid(
                row=1, column=col, sticky='ew', padx=(0, 8))
        label(dialog, 'Use MM:SS or HH:MM:SS. Quick lengths start at your Start time.', 13, MUTED).pack(anchor='w', padx=24)
        presets = ui.CTkFrame(dialog, fg_color='transparent')
        presets.pack(fill='x', padx=24, pady=(14, 8))
        summary = label(dialog, '', 14, MINT, True)
        summary.pack(anchor='w', padx=24)

        def read_range():
            first = seconds(start.get().strip() or '0')
            last = seconds(end.get()) if end.get().strip() else None
            return Clip(first, last) if first or last is not None else None

        def preview(*_):
            try:
                clip = read_range()
                text = str(clip) if clip else 'Full length'
                if clip and clip.end:
                    text += '    ·    Duration ' + clock(clip.end - clip.start)
                summary.configure(text=text, text_color=MINT)
            except ValueError as error:
                summary.configure(text=str(error), text_color='#FFAD93')

        def length(value):
            try:
                end.set(clock(seconds(start.get().strip() or '0') + value))
            except ValueError:
                preview()

        def apply(reset=False):
            try:
                self.clip = None if reset else read_range()
            except ValueError:
                preview()
                return
            self.cutter.configure(text=f'✂  Cutter\n{self.clip or "Full length"}',
                                  fg_color='#51468C' if self.clip else SOFT,
                                  text_color='white' if self.clip else LILAC)
            self.select(self.mode.get())
            dialog.destroy()

        for title, value in [('30 sec', 30), ('1 min', 60), ('5 min', 300), ('10 min', 600)]:
            ui.CTkButton(presets, text=title, width=100, height=36, fg_color=SOFT,
                         command=lambda n=value: length(n)).pack(side='left', padx=3)
        for var in (start, end):
            var.trace_add('write', preview)
        preview()
        label(dialog, 'A shorter file stops at its end. Choose Full length to turn off.', 13, MUTED).pack(anchor='w', padx=24, pady=6)
        actions = ui.CTkFrame(dialog, fg_color='transparent')
        actions.pack(fill='x', padx=24, pady=12)
        ui.CTkButton(actions, text='Full length', fg_color=SOFT, height=42, command=lambda: apply(True)).pack(side='left')
        ui.CTkButton(actions, text='Apply to batch', **PRIMARY, height=42, command=apply).pack(side='right')
        dialog.bind('<Escape>', lambda _: dialog.destroy())

    def select(self, mode):
        self.mode.set(mode)
        for name, choice in self.choices.items():
            active = name == mode
            choice.configure(border_color=SKY if active else SOFT, fg_color='#153E66' if active else DARK,
                             text_color=SKY if active else '#E4ECFF', hover_color='#214F79' if active else SOFT)
        self.detail.configure(text=PROFILES[mode][1])
        suffix = f'   ·   {self.clip}' if self.clip else ''
        self.button.configure(text=f'+  Add to queue   ·   {mode}{suffix}')

    def open_folder(self, folder):
        try:
            os.startfile(folder)
        except OSError as error:
            messagebox.showerror('Cannot open folder', str(error), parent=self)

    def navigate(self, page):
        self.page = page
        self.render()

    def queue_links(self):
        if self.active and isinstance(self.active.source, str):
            yield self.active.display_source
        for job in self.pending:
            if isinstance(job.source, str):
                yield job.display_source

    def copy_links(self):
        links = list(self.queue_links())
        if not links:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append('\n'.join(links))
        except TclError:
            self.status.configure(text='Clipboard unavailable. Try again.', text_color='#FFD0DB')
            return
        self.status.configure(text=f'Copied {len(links)} YouTube link(s) in queue order.', text_color=MINT)

    def run_next(self, job):
        self.pending.remove(job)
        self.pending.appendleft(job)
        self.navigate(0)

    def render(self):
        self.activity.configure(text=f'{int(self.active is not None)} running  ·  {len(self.pending)} waiting')
        self.pause.configure(text='Resume queue' if self.paused else 'Pause after current' if self.active else 'Pause queue',
                             **(SUCCESS if self.paused else CAUTION))
        for button, enabled, palette in (
            (self.copy_button, any(self.queue_links()), SECONDARY),
            (self.clear_waiting, bool(self.pending), DESTRUCTIVE),
            (self.clear_button, bool(self.recent), DESTRUCTIVE),
            (self.retry_button, any(isinstance(r, str) for _, r, _ in self.recent), SUCCESS),
        ):
            button.configure(state='normal' if enabled else 'disabled', fg_color=palette['fg_color'] if enabled else SOFT)
        queued = len(self.pending) + int(self.active is not None)
        for widget, value in zip(self.stats, (queued, self.count, self.failed, file_size(self.total))):
            widget.configure(text=str(value))
        for child in self.history.winfo_children():
            child.destroy()
        items = self.pending if self.view.get() == 'Queue' else self.recent
        # Bound widget creation even when a large list is pasted.
        per_page = 10
        last = max(0, (len(items) - 1) // per_page)
        self.page = max(0, min(self.page, last))
        start = self.page * per_page
        visible = islice(items, start, start + per_page)
        self.prev.configure(state='normal' if self.page else 'disabled')
        self.next.configure(state='normal' if self.page < last else 'disabled')
        self.range.configure(text=f'Page {self.page + 1} of {last + 1}' if items else 'No items')
        self.running.pack_forget()
        if self.view.get() == 'Queue':
            if self.active:
                job = self.active
                self.running_source.configure(text=job.display_source)
                self.running_detail.configure(text=f'Running  ·  {job.profile}  ·  {job.clip or "Full length"}')
                self.running.pack(before=self.pager, fill='x', padx=16, pady=(8, 0))
                if not last:
                    waiting = f' · {len(self.pending)} waiting' if self.pending else ''
                    self.range.configure(text='1 running' + waiting)
            if not queued:
                label(self.history, 'Queue empty  ·  Add more anytime', 13, MUTED).pack(pady=18)
            for i, job in enumerate(visible, start + 1):
                row = ui.CTkFrame(self.history, fg_color=SOFT)
                row.pack(fill='x', pady=3)
                controls = ui.CTkFrame(row, fg_color='transparent')
                controls.pack(side='right', padx=7, pady=5)
                if i > 1:
                    ui.CTkButton(controls, text='Run next', width=76, height=25, **PRIMARY,
                                 command=lambda j=job: self.run_next(j)).pack(pady=(0, 4))
                ui.CTkButton(controls, text='Remove', width=76, height=25, **DESTRUCTIVE,
                             command=lambda j=job: self.remove(j)).pack()
                label(row, job.display_source, 13, bold=True).pack(anchor='w', padx=10, pady=(4, 0))
                label(row, f'Waiting #{i}  ·  {job.profile}  ·  {job.clip or compact(job.folder.name, 18)}', 12, MUTED).pack(anchor='w', padx=10)
        else:
            if not self.recent:
                label(self.history, 'No history to show.', 13, MUTED).pack(pady=18)
            for job, result, detail in visible:
                ok = isinstance(result, Path)
                text = compact(result.name if ok else job.name, 30)
                action = 'Open folder' if ok else 'View error'
                ui.CTkButton(self.history, text=f'{text}   ↗\n{job.profile}  ·  {detail}  ·  {action}',
                    anchor='w', height=54, fg_color=SOFT, hover_color='#38435D',
                    text_color=MINT if ok else '#FFAD93',
                    command=lambda r=result: self.show_result(r)).pack(fill='x', pady=3)

    def show_result(self, result):
        if isinstance(result, Path):
            self.open_folder(result.parent)
        else:
            messagebox.showerror('Job failed', result, parent=self)

    def switch(self, source):
        self.drafts[self.source_type] = self.url.get('1.0', 'end-1c')
        self.source_type = source
        self.url.delete('1.0', 'end')
        self.url.insert('1.0', self.drafts[source])
        self.hint.configure(text='Paste one URL per line' if source == WEB else 'Select files or enter one path per line')
        self.paste_button.configure(text='+ Paste' if source == WEB else '+ Files')

    def paste(self):
        if self.source_type == LOCAL:
            text = '\n'.join(filedialog.askopenfilenames(parent=self, title='Select audio or video files'))
        else:
            try:
                text = self.clipboard_get().strip()
            except TclError:
                self.status.configure(text='Copy video links first.')
                return
        if text:
            self.url.insert('end', ('\n' if self.url.get('1.0', 'end-1c') else '') + text)
            self.url.see('end')

    def choose(self):
        folder = filedialog.askdirectory(initialdir=self.folder, parent=self)
        if folder:
            self.folder = Path(folder)
            self.path.configure(text='Save to  ·  ' + compact(str(self.folder), 34))

    def submit(self, event):
        self.start()
        return 'break'

    def remove(self, job):
        self.pending.remove(job)
        self.render()

    def clear(self):
        if self.pending and messagebox.askyesno('Clear waiting jobs?', 'Remove all waiting jobs? The active job will continue.', parent=self):
            self.pending.clear()
            self.render()

    def clean_saved(self):
        if self.auto_clear.get():
            self.recent = deque(item for item in self.recent if isinstance(item[1], str))
            self.render()

    def clear_history(self):
        if self.recent and messagebox.askyesno('Clear history?',
                'Remove saved and failed entries and reset session totals?\nFiles and unfinished jobs will be kept.', parent=self):
            self.recent.clear()
            self.total = self.count = self.failed = 0
            self.view.set('Queue')
            self.navigate(0)

    def retry(self):
        seen = set(self.pending)
        seen.add(self.active)
        for job, result, _ in reversed(self.recent):
            if isinstance(result, str) and job not in seen:
                self.pending.append(job)
                seen.add(job)
        self.recent = deque(item for item in self.recent if isinstance(item[1], Path))
        self.failed = 0
        self.view.set('Queue')
        self.page = 0
        self.advance()

    def toggle(self):
        self.paused = not self.paused
        self.advance()

    def start(self):
        entries = self.url.get('1.0', 'end-1c')
        lines = entries.split() if self.source_type == WEB else entries.splitlines()
        seen = set(self.pending)
        seen.add(self.active)
        invalid = []
        added = duplicates = 0
        for line in lines:
            if not line.strip():
                continue
            try:
                if self.source_type == WEB:
                    source = video_url(line)
                else:
                    source = Path(line.strip().strip('"')).resolve()
                    if not source.is_file():
                        raise ValueError
            except (ValueError, OSError, RuntimeError):
                invalid.append(line)
                continue
            job = Job(source, self.mode.get(), self.folder, self.clip)
            if job in seen:
                duplicates += 1
                continue
            seen.add(job)
            self.pending.append(job)
            added += 1
        self.url.delete('1.0', 'end')
        self.url.insert('1.0', '\n'.join(invalid))
        msg = f'{added} added  ·  {duplicates} duplicates skipped'
        if invalid:
            msg += f'  ·  Fix {len(invalid)} invalid entries above'
        if not entries.strip():
            msg = 'Add one or more links or files first.'
        self.status.configure(text=msg, text_color='#FFAD93' if invalid else MUTED)
        self.view.set('Queue')
        self.page = 0
        self.advance()

    def advance(self):
        if self.active:
            self.render()
            return
        if self.paused or not self.pending:
            self.current.configure(text='Queue paused' if self.paused else 'Queue empty')
            self.bar.set(0)
            self.progress.configure(text='Resume to start waiting jobs' if self.paused else 'Add more items anytime')
            if self.recent and not self.pending:
                self.view.set('History')
                self.page = 0
            self.render()
            return
        self.active = self.pending.popleft()
        self.started = monotonic()
        caption = self.active.display_source
        self.current.configure(text=f'{self.active.profile}  /  {caption}')
        self.bar.set(0)
        self.running_percent.configure(text='…')
        self.progress.configure(text='Preparing media…')
        self.render()
        Thread(target=self.worker, args=(self.active,)).start()
        self.after(100, self.poll)

    def worker(self, job):
        def report(msg, value):
            self.events.put(('progress', msg, value))

        try:
            if isinstance(job.source, Path):
                path = convert(job.source, job.folder, job.profile, report, clip=job.clip)
            else:
                path = download(job.source, job.folder, job.profile in (MUSIC, AAC), report, profile=job.profile, clip=job.clip)
            self.events.put(('done', path, 1))
        except Exception as error:
            self.events.put(('error', str(error), 0))

    def poll(self):
        try:
            while True:
                event = self.events.get_nowait()
                if self.events.empty():
                    break
        except Empty:
            self.after(100, self.poll)
            return
        kind, text, value = event
        self.bar.set(value)
        if kind == 'progress':
            self.progress.configure(text=text)
            self.running_percent.configure(text=f'{value:.0%}' if value else '…')
            self.after(100, self.poll)
            return
        elapsed = int(monotonic() - self.started)
        if kind == 'error':
            self.failed += 1
            detail = 'Failed'
        else:
            self.count += 1
            try:
                size = text.stat().st_size
                self.total += size
                detail = f'{file_size(size)}  ·  {elapsed}s'
            except OSError:
                detail = 'Moved'
        if kind == 'error' or not self.auto_clear.get():
            self.recent.appendleft((self.active, text, detail))
        self.active = None
        self.advance()
        if not self.active and not self.paused and kind == 'done':
            self.progress.configure(text=f'Saved: {text.name}')

    def close(self):
        if self.active:
            messagebox.showinfo('Job in progress', 'Pause the queue and wait for the active job to finish.')
            return
        if self.pending and not messagebox.askyesno('Exit Cadence?', 'Discard the waiting jobs?', parent=self):
            return
        self.destroy()


if __name__ == '__main__':
    App().mainloop()