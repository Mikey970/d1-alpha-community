"""Main window: Play, Settings, Setup and Help over one session model."""
from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from . import config, model, ui
from .session import Session, StartRequest, State
from .ui import px

TITLE = 'D1 Alpha'  # community-launcher.pyw finds an open launcher by this window title
PAGES = (('play', 'Play'), ('settings', 'Settings'), ('setup', 'Setup'), ('help', 'Help'))
KEEP = 'Keep saved weapon'
ASK = 'Ask when the game starts'
SLOTS = ((7, 'Primary'), (8, 'Special'), (9, 'Heavy'))
LIMITS = {0: 'No limit', 30: '30 minutes', 60: '1 hour', 120: '2 hours'}
SCALES = {1: '1× (fastest)', 2: '2×', 3: '3× (needs a fast GPU)'}
VISUAL_CHOICES = {
    'anisotropic_override': ('Texture filtering', 'Sharper textures at an angle.', {
        -1: 'Original', 3: '4×', 4: '8×', 5: '16× (recommended)',
    }),
    'postprocess_antialiasing': ('Anti-aliasing', 'Smooths jagged edges.', {
        '': 'Off', 'none': 'Off', 'fxaa': 'FXAA (recommended)', 'fxaa_extreme': 'FXAA Extreme',
    }),
    'postprocess_scaling_and_sharpening': ('Sharpening', 'Sharpens or upscales the final image.', {
        '': 'Off', 'bilinear': 'Off', 'cas': 'CAS sharpening (recommended)', 'fsr': 'FSR upscaling (best at 1×)',
    }),
}
STATUS = {
    State.UNINSTALLED: ('Not installed', ui.FAINT), State.INSTALLING: ('Installing', ui.AMBER),
    State.CHECKING: ('Checking', ui.AMBER), State.READY: ('Ready', ui.GREEN), State.FAILED: ('Needs attention', ui.RED),
    State.STARTING: ('Starting', ui.AMBER), State.RUNNING: ('In game', ui.BLUE), State.STOPPING: ('Stopping', ui.AMBER),
}
LOCKED = (State.STARTING, State.RUNNING, State.STOPPING, State.INSTALLING)
E3 = 'e3'


def save_groups():
    """The class saves as cards, plus one card standing for every E3 test character."""
    cards = [(save.id, save.glyph, save.title, save.subtitle) for save in model.SAVES if save.glyph != E3]
    return cards + [(E3, E3, 'E3 demo', 'Test characters')]


class App(tk.Tk):
    def __init__(self, page=None):
        super().__init__(className='D1Alpha')
        self.withdraw()
        ui.setup(self)
        self.title(TITLE)
        self.configure(bg=ui.BG)
        self.geometry(f'{px(1060)}x{px(680)}')
        self.minsize(px(1040), px(640))
        self.icon = make_icon(self)
        self.iconphoto(True, self.icon)
        self.events = queue.SimpleQueue()
        self.setup_tool = model.load_module('community_setup', 'community-setup.py')
        self.prefs = model.load_preferences()
        self.session = Session(self.post)
        self.session.subscribe(self.refresh)
        self.catalog = None
        self.catalog_token = 0
        self.catalog_loading = False
        self.catalog_error = None
        self.profiles = []
        self.config_state = None
        self.config_error = None
        self.draft = {}
        self.loading_draft = False
        self.e3_saves = {f'Test character {save.subtitle}': save.id for save in model.SAVES if save.glyph == E3}
        self.save_id = self.prefs.get('save') if self.prefs.get('save') in model.SAVE_IDS else 'hunter-arc'
        # New key: earlier versions saved a forced 1-hour default under 'minutes'.
        self.minutes = self.prefs.get('sessionMinutes') if self.prefs.get('sessionMinutes') in LIMITS else 0
        self.allowance = self.prefs.get('allowance') is True

        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self.build_sidebar()
        self.body = ui.frame(self, bg=ui.BG)
        self.body.grid(row=0, column=1, sticky='nsew', padx=px(32), pady=(px(26), px(22)))
        self.pages = {name: ui.frame(self.body) for name, _ in PAGES}
        self.page = None
        self.build_play(self.pages['play'])
        self.build_settings(self.pages['settings'])
        self.build_setup(self.pages['setup'])
        self.build_help(self.pages['help'])
        self.bind('<Activate>', self.on_activate)
        for index, (name, _) in enumerate(PAGES, 1):
            self.bind(f'<Control-Key-{index}>', lambda _e, n=name: self.show(n))
        self.protocol('WM_DELETE_WINDOW', self.close)

        self.reload_config()
        self.reload_profiles()
        self.show(page if page in self.pages else ('play' if model.is_installed() else 'setup'))
        self.refresh()
        self.deiconify()
        self.after(15, self.pump)
        self.after(1, self.session.startup)
        self.after(1, self.load_catalog)
        self.after(500, self.tick)

    # ---------------------------------------------------------------- plumbing
    def post(self, callback):
        self.events.put(callback)

    def pump(self):
        # Reschedule first: one failing callback must not stop later worker results from arriving.
        self.after(15, self.pump)
        while True:
            try:
                callback = self.events.get_nowait()
            except queue.Empty:
                return
            try:
                callback()
            except Exception:
                self.report_callback_exception(*sys.exc_info())

    def tick(self):
        self.after(500, self.tick)
        self.session.tick()
        if self.session.state is State.RUNNING:
            self.update_status()

    def on_activate(self, event):
        if event.widget is not self:
            return
        self.session.rescan()
        self.reload_profiles()
        if not self.settings_dirty():
            self.reload_config()

    def remember(self, **values):
        self.prefs.update(values)
        try:
            model.save_preferences(self.prefs)
        except OSError:
            pass

    def close(self):
        if self.session.state is State.INSTALLING:
            self.session.cancel_install()
            self.setup_status.configure(text='Stopping after the current file…')
            self.after(300, self.close)
            return
        self.destroy()

    def show(self, page):
        if page == self.page:
            return
        if self.page:
            self.pages[self.page].pack_forget()
        self.page = page
        for name, item in self.nav.items():
            item.select(name == page)
        self.pages[page].pack(fill='both', expand=True)
        if page == 'settings' and not self.settings_dirty():
            self.reload_config()
        if page == 'help':
            self.fill_keys()
        self.remember(page=page)

    # ---------------------------------------------------------------- sidebar
    def build_sidebar(self):
        side = tk.Frame(self, bg=ui.SIDEBAR, width=px(212))
        side.grid(row=0, column=0, sticky='ns')
        side.pack_propagate(False)
        brand = ui.frame(side)
        brand.pack(fill='x', padx=px(22), pady=(px(26), 0))
        ui.brand_mark(brand).pack(side='left')
        ui.label(brand, 'D1 Alpha', 'brand').pack(side='left', padx=(px(10), 0))
        ui.label(side, model.release_label(), 'small', ui.FAINT).pack(fill='x', padx=px(22), pady=(px(6), px(26)))

        self.nav = {}
        for name, text in PAGES:
            item = ui.NavItem(side, text, lambda n=name: self.show(n))
            item.pack(fill='x')
            self.nav[name] = item

        footer = ui.frame(side)
        footer.pack(side='bottom', fill='x', padx=px(22), pady=(0, px(22)))
        ttk.Separator(side).pack(side='bottom', fill='x', padx=px(22), pady=(0, px(16)))
        line = ui.frame(footer)
        line.pack(fill='x')
        self.status_dot = ui.Dot(line)
        self.status_dot.pack(side='left', pady=(px(2), 0))
        self.status = ui.label(line, '', 'strong')
        self.status.pack(side='left', padx=(px(8), 0))
        self.status_detail = ui.label(footer, '', 'small', ui.FAINT, wraplength=px(170))
        self.status_detail.pack(fill='x', pady=(px(3), 0))

    def update_status(self):
        text, color = STATUS[self.session.state]
        self.status.configure(text=text)
        self.status_dot.set(color)
        remaining = self.session.remaining()
        if remaining is not None:
            detail = f'{format_remaining(remaining)} left in this session'
        elif self.session.state in (State.READY, State.FAILED):
            limit = f'Session limit {LIMITS[self.minutes]}' if self.minutes else 'No session limit'
            detail = limit + (' · test currency on' if self.allowance else '')
        else:
            detail = ''
        self.status_detail.configure(text=detail)

    # ---------------------------------------------------------------- page scaffolding
    def page_header(self, page, title, subtitle=''):
        header = ui.frame(page)
        header.pack(fill='x', pady=(0, px(20)))
        ui.label(header, title, 'display').pack(anchor='w')
        if subtitle:
            ui.label(header, subtitle, 'body', ui.MUTED).pack(anchor='w', pady=(px(2), 0))
        return header

    # ---------------------------------------------------------------- play
    def build_play(self, page):
        self.page_header(page, 'Choose your Guardian', 'Pick a save and loadout, then press Play. You choose destinations in the game.')

        cards = ui.frame(page)
        cards.pack(fill='x')
        self.save_cards = {}
        for index, (key, emblem, title, caption) in enumerate(save_groups()):
            if index:  # fixed gutters keep every card the same width
                cards.columnconfigure(index * 2 - 1, minsize=px(10))
            cards.columnconfigure(index * 2, weight=1, uniform='card')
            card = ui.ChoiceCard(cards, key, emblem, title, caption, self.card_chosen)
            card.grid(row=0, column=index * 2, sticky='ew')
            self.save_cards[key] = card

        outer, loadout = ui.panel(page, padding=18)
        outer.pack(fill='x', pady=(px(20), 0))
        for column in range(3):
            loadout.columnconfigure(column, weight=1, uniform='slot')
        self.character_label = ui.eyebrow(loadout, 'Character')
        self.character_label.grid(row=0, column=0, columnspan=3, sticky='w')
        self.character_box = ui.combobox(loadout)
        self.character_box.grid(row=1, column=0, columnspan=3, sticky='ew')
        self.character_box.bind('<<ComboboxSelected>>', lambda _e: self.character_changed())
        self.e3_label = ui.eyebrow(loadout, 'E3 test character')
        self.e3_box = ui.combobox(loadout, values=list(self.e3_saves))
        self.e3_box.bind('<<ComboboxSelected>>', lambda _e: self.e3_chosen())
        self.weapon_boxes = {}
        for column, (slot, name) in enumerate(SLOTS):
            ui.eyebrow(loadout, name).grid(row=2, column=column, sticky='w', pady=(px(14), 0))
            box = ui.combobox(loadout)
            box.grid(row=3, column=column, sticky='ew', padx=(0, px(12) if column < 2 else 0))
            self.weapon_boxes[slot] = box
        self.form_note = ui.label(loadout, '', 'small', ui.FAINT)
        self.form_note.grid(row=4, column=0, columnspan=3, sticky='w', pady=(px(12), 0))

        self.banner = tk.Frame(page, bg=ui.SURFACE)
        tk.Frame(self.banner, bg=ui.ACCENT, width=px(3)).pack(side='left', fill='y')
        self.tip = ui.label(self.banner, '', 'body', ui.TEXT, wraplength=px(560))
        self.tip.pack(side='left', fill='x', expand=True, padx=px(14), pady=px(10))
        self.offer = ui.button(self.banner, 'Turn on', self.accept_offer)

        bar = ui.frame(page)
        bar.pack(fill='x', side='bottom')
        ttk.Separator(page).pack(fill='x', side='bottom', pady=(0, px(16)))
        self.play_button = ui.button(bar, 'Play', self.primary_action, 'Play.TButton', width=9)
        self.play_button.pack(side='right')
        notice = ui.frame(bar)
        notice.pack(side='left', fill='x', expand=True, padx=(0, px(24)))
        self.notice_title = ui.label(notice, '', 'heading')
        self.notice_title.pack(fill='x')
        self.notice_detail = ui.label(notice, '', 'small', ui.MUTED, wraplength=px(500))
        self.notice_detail.pack(fill='x', pady=(px(2), 0))
        self.links = ui.frame(notice)
        self.links.pack(fill='x', pady=(px(4), 0))
        self.link_buttons = {key: ui.button(self.links, text, lambda k=key: self.notice_action(k), 'Link.TButton')
                             for key, text in (('logs', 'Open logs'), ('check', 'Check setup'), ('setup', 'Open Setup'))}

    def card_chosen(self, key):
        if key == E3:
            remembered = self.prefs.get('e3_save')
            save_id = self.save_id if self.save_id.startswith('e3-') else remembered if remembered in self.e3_saves.values() else 'e3-18'
        else:
            save_id = key
        self.select_save(save_id)

    def e3_chosen(self):
        save_id = self.e3_saves.get(self.e3_box.get())
        if save_id:
            self.select_save(save_id)

    def select_save(self, save_id):
        if save_id != self.save_id:
            self.save_id = save_id
            self.remember(save=save_id, **({'e3_save': save_id} if save_id.startswith('e3-') else {}))
            self.catalog = None
            self.load_catalog()
        self.refresh_form()

    def character_changed(self):
        if self.catalog:
            soid = dict(self.catalog['roster']).get(self.character_box.get())
            characters = dict(self.prefs.get('characters') or {})
            characters[self.save_id] = soid
            self.remember(characters=characters)
            self.load_catalog(soid)

    def saved_character(self):
        value = (self.prefs.get('characters') or {}).get(self.save_id)
        return value if isinstance(value, str) and len(value) == 16 else model.ORIGINAL_CHARACTER

    def load_catalog(self, character=None):
        if not model.is_installed():
            self.fill_catalog(None)
            return
        self.catalog_token += 1
        token, save_id, character = self.catalog_token, self.save_id, character or self.saved_character()
        self.catalog_loading = True
        self.catalog_error = None
        self.refresh_form()

        def work():
            try:
                result, error = model.read_catalog(save_id, character), None
            except ValueError as exc:
                # A remembered character may have been deleted in game; fall back to the original one.
                result, error = None, exc
                if character != model.ORIGINAL_CHARACTER and 'Unknown saved character' in str(exc):
                    try:
                        result, error = model.read_catalog(save_id), None
                    except Exception as retry:
                        error = retry
            except Exception as exc:
                result, error = None, exc
            self.post(lambda: self.catalog_loaded(token, result, error))
        threading.Thread(target=work, daemon=True).start()

    def catalog_loaded(self, token, result, error):
        if token != self.catalog_token:
            return
        self.catalog_loading = False
        self.catalog = result
        self.catalog_error = error
        self.fill_catalog(result)

    def fill_catalog(self, catalog):
        if not catalog:
            self.character_box.configure(values=[])
            self.character_box.set('')
            for box in self.weapon_boxes.values():
                box.configure(values=[KEEP])
                box.set(KEEP)
        else:
            roster = catalog['roster']
            self.character_box.configure(values=[name for name, _ in roster])
            self.character_box.set(next((name for name, soid in roster if soid == catalog['character']), roster[0][0]))
            for slot, box in self.weapon_boxes.items():
                owned = catalog['weapons'][slot]
                equipped = next((name for name, soid in owned if soid == catalog['selected'].get(slot)), None)
                keep = f'Keep {equipped}' if equipped else KEEP
                box.configure(values=[keep, *[name for name, _ in owned if name != equipped]])
                box.set(keep)
        self.refresh_form()

    def selected_loadout(self):
        if not self.catalog:
            return {}
        chosen = {}
        for slot, box in self.weapon_boxes.items():
            soid = dict(self.catalog['weapons'][slot]).get(box.get())
            if soid and soid != self.catalog['selected'].get(slot):
                chosen[slot] = soid
        return chosen

    def refresh_form(self):
        editable = self.session.state in (State.READY, State.FAILED) and model.is_installed()
        group = E3 if self.save_id.startswith('e3-') else self.save_id
        for key, card in self.save_cards.items():
            card.set_state(selected=key == group, enabled=editable)
        if group == E3:
            self.character_label.grid_configure(columnspan=2)
            self.character_box.grid_configure(columnspan=2, padx=(0, px(12)))
            self.e3_label.grid(row=0, column=2, sticky='w')
            self.e3_box.grid(row=1, column=2, sticky='ew')
            self.e3_box.set(next(text for text, save_id in self.e3_saves.items() if save_id == self.save_id))
            self.e3_box.configure(state='readonly' if editable else 'disabled')
        else:
            self.e3_label.grid_remove()
            self.e3_box.grid_remove()
            self.character_label.grid_configure(columnspan=3)
            self.character_box.grid_configure(columnspan=3, padx=0)
        loaded = 'readonly' if editable and self.catalog and not self.catalog_loading else 'disabled'
        for box in (self.character_box, *self.weapon_boxes.values()):
            box.configure(state=loaded)
        if self.catalog_loading:
            note, color = 'Reading save…', ui.FAINT
        elif self.catalog_error:
            note, color = f'This save could not be read: {self.catalog_error}', ui.RED
        elif not model.is_installed():
            note, color = 'Install the game to choose a loadout.', ui.FAINT
        else:
            note, color = 'Weapons you change here are equipped when the game starts.', ui.FAINT
        self.form_note.configure(text=note, fg=color)

    def primary_action(self):
        state = self.session.state
        if state in (State.RUNNING, State.STARTING):
            self.session.stop()
        elif state is State.UNINSTALLED:
            self.show('setup')
        elif self.session.can_play:
            character = dict(self.catalog['roster']).get(self.character_box.get()) if self.catalog else None
            self.session.play(StartRequest(self.save_id, character or model.ORIGINAL_CHARACTER, self.selected_loadout(),
                                           self.minutes, self.allowance))

    def notice_action(self, key):
        if key == 'logs':
            self.open_logs()
        elif key == 'check':
            self.show('setup')
            self.run_check()
        elif key == 'setup':
            self.show('setup')

    def refresh_play(self):
        s, state = self.session, self.session.state
        defaults = {
            State.UNINSTALLED: ('Not installed yet', 'Setup imports the game from your original Dec 3, 2013 prototype download.'),
            State.INSTALLING: ('Installing…', 'Progress is shown on the Setup page.'),
            State.CHECKING: ('Checking…', ''),
            State.READY: ('Ready to play', 'The local servers and the game start together.'),
            State.FAILED: ('Something went wrong', ''),
            State.STARTING: ('Starting…', 'Starting the local servers and the game.'),
            State.RUNNING: ('The game is running', 'Close the game or press Stop when you are done.'),
            State.STOPPING: ('Stopping…', ''),
        }
        title, detail = defaults[state]
        color = ui.TEXT
        if s.notice:
            title, detail = s.notice.text, s.notice.detail or detail
            color = ui.RED if s.notice.level == 'error' else ui.TEXT
        self.notice_title.configure(text=title, fg=color)
        self.notice_detail.configure(text=detail)
        if state is State.RUNNING:
            self.play_button.configure(text='Stop', style='Stop.TButton', state='normal')
        elif state is State.STARTING:
            self.play_button.configure(text='Cancel' if s.can_stop else 'Cancelling…', style='Stop.TButton',
                                       state='normal' if s.can_stop else 'disabled')
        elif state is State.STOPPING:
            self.play_button.configure(text='Stopping…', style='Stop.TButton', state='disabled')
        elif state is State.UNINSTALLED:
            self.play_button.configure(text='Install', style='Play.TButton', state='normal')
        else:
            self.play_button.configure(text='Play', style='Play.TButton', state='normal' if s.can_play else 'disabled')
        wanted = set(s.notice.actions) if s.notice else set()
        if state is State.RUNNING:
            wanted.add('logs')
        for key, link in self.link_buttons.items():
            link.pack_forget()
            if key in wanted:
                link.pack(side='left', padx=(0, px(16)))
        self.refresh_tip()

    def refresh_tip(self, error=None):
        self.offer.pack_forget()
        state = self.session.state
        signin = self.config_state['values']['signin'] if self.config_state else ''
        tip, color = '', ui.TEXT
        if error:
            tip, color = error, ui.RED
        elif state is State.UNINSTALLED:
            tip = ''
        elif not self.profiles:
            tip = ('No profile yet: create one when the game asks. On the character screen, move the cursor '
                   'onto a character before confirming. If the game says Signed Out, press Stop and then Play again.')
        elif state in (State.STARTING, State.RUNNING):
            tip = 'Move the cursor onto a character before confirming. If the game says Signed Out, press Stop and Play again.'
        elif not signin and state in (State.READY, State.FAILED):
            tip = f'Sign in as {model.profile_label(self.profiles[-1].xuid)} automatically, so the game skips the profile prompt?'
            self.offer.pack(side='right', padx=(0, px(12)))
        self.tip.configure(text=tip, fg=color)
        if tip:
            self.banner.pack(fill='x', pady=(px(16), 0))
        else:
            self.banner.pack_forget()

    def accept_offer(self):
        if self.profiles:
            self.write_signin(self.profiles[-1].xuid)

    # ---------------------------------------------------------------- config and sign-in
    def reload_config(self):
        try:
            original, text, data = config.read_config(model.CONFIG)
            self.config_state = {'original': original, 'text': text, 'values': config.settings_from(data)}
            self.config_error = None
        except (OSError, ValueError, KeyError) as exc:
            self.config_state, self.config_error = None, str(exc)
        self.fill_signin()
        self.load_draft()

    def reload_profiles(self):
        self.profiles = model.xenia_profiles()
        self.fill_signin()
        self.refresh_tip()

    def signin_options(self):
        options = {ASK: ''}
        options.update({model.profile_label(p.xuid): p.xuid for p in self.profiles})
        current = self.config_state['values']['signin'] if self.config_state else ''
        if current:
            options.setdefault(model.profile_label(current), current)
        return options

    def fill_signin(self):
        if not hasattr(self, 'signin_box'):
            return
        current = self.config_state['values']['signin'] if self.config_state else ''
        self.signin_box.configure(values=list(self.signin_options()))
        self.signin_box.set(model.profile_label(current) if current else ASK)

    def signin_xuid(self, text):
        return self.signin_options().get(text, '')

    def write_signin(self, xuid):
        if not self.config_state or self.session.state in LOCKED:
            return
        before = self.config_state['values']
        try:
            config.save_config(model.CONFIG, self.config_state['original'], self.config_state['text'],
                               config.changes_between(before, dict(before, signin=xuid)))
        except (OSError, ValueError) as exc:
            self.reload_config()
            self.refresh_tip(str(exc))
            return
        self.reload_config()
        self.refresh_tip()

    # ---------------------------------------------------------------- settings
    def build_settings(self, page):
        header = self.page_header(page, 'Settings', 'Changes apply the next time you press Play.')
        switch = ui.frame(header)
        switch.place(relx=1.0, rely=0.5, anchor='e')
        self.settings_var = tk.StringVar(value='general')
        for name in ('general', 'display', 'controls'):
            ttk.Radiobutton(switch, text=name.capitalize(), value=name, variable=self.settings_var,
                            style='Segment.Toolbutton', command=self.show_settings_part).pack(side='left')
        self.settings_parts = {name: ui.frame(page) for name in ('general', 'display', 'controls')}
        self.setting_widgets = []
        self.flags = {name: tk.BooleanVar() for name in ('fullscreen', 'vsync', 'mute')}
        self.allowance_var = tk.BooleanVar(value=self.allowance)

        def group(part, title):
            ui.eyebrow(part, title).pack(anchor='w', pady=(0, px(6)))
            outer, inner = ui.panel(part, padding=0)
            outer.pack(fill='x', pady=(0, px(16)))
            inner.columnconfigure(0, weight=1)
            return inner

        def row(panel, title, description, make):
            index = len(panel.grid_slaves(column=0))
            if index:
                tk.Frame(panel, bg=ui.LINE, height=1).grid(row=index * 2 - 1, column=0, columnspan=2, sticky='ew')
            text = ui.frame(panel)
            text.grid(row=index * 2, column=0, sticky='w', padx=px(16), pady=px(10))
            caption = ui.label(text, title, 'strong')
            caption.pack(anchor='w')
            if description:
                ui.label(text, description, 'small', ui.MUTED).pack(anchor='w')
            widget = make(panel)
            widget.grid(row=index * 2, column=1, sticky='e', padx=px(16))
            self.setting_widgets.append(widget)
            return caption, widget

        def check(panel, title, description, variable):
            caption, widget = row(panel, title, description, lambda parent: ttk.Checkbutton(
                parent, variable=variable, command=self.settings_changed, style='Surface.TCheckbutton'))
            caption.bind('<Button-1>', lambda _e: widget.invoke())
            return widget

        def choice(panel, title, description, values):
            _, box = row(panel, title, description, lambda parent: ui.combobox(parent, values=values, width=30))
            box.bind('<<ComboboxSelected>>', lambda _e: self.settings_changed())
            return box

        general = self.settings_parts['general']
        audio = group(general, 'Audio')
        check(audio, 'Mute game audio', '', self.flags['mute'])
        session = group(general, 'Session')
        self.limit_box = choice(session, 'Session length', 'Optionally stop the game and local servers after a set time.', list(LIMITS.values()))
        check(session, 'Test currency', 'Gives vendor currency for testing. Changes the selected save.', self.allowance_var)
        self.signin_box = choice(session, 'Sign-in profile', 'Sign in automatically so the game skips the profile prompt.', [ASK])

        display = self.settings_parts['display']
        window = group(display, 'Window')
        check(window, 'Start in fullscreen', '', self.flags['fullscreen'])
        check(window, 'VSync', 'Caps the frame rate to your display and removes tearing.', self.flags['vsync'])
        self.window_box = choice(window, 'Window size', '', [f'{w} × {h}' for w, h in config.WINDOW_SIZES])
        quality = group(display, 'Quality')
        self.scale_box = choice(quality, 'Render resolution', 'Higher is sharper but much harder on the GPU.', list(SCALES.values()))
        self.visual_boxes = {key: choice(quality, title, description, list(dict.fromkeys(options.values())))
                             for key, (title, description, options) in VISUAL_CHOICES.items()}

        controls = self.settings_parts['controls']
        top = ui.frame(controls)
        top.pack(fill='x', pady=(0, px(10)))
        ui.label(top, 'Click a key, then press the new one. Esc cancels. Controllers work without setup.', 'small', ui.MUTED).pack(side='left')
        ui.button(top, 'Reset to defaults', self.reset_bindings).pack(side='right')
        grid = ui.frame(controls)
        grid.pack(fill='both', expand=True)
        groups = {}
        for name, text, part in config.BINDINGS:
            groups.setdefault(part, []).append((name, text))
        self.key_rows = {}
        for column, part in enumerate(('Movement', 'Combat', 'Menus')):
            grid.columnconfigure(column, weight=1, uniform='keys')
            outer, inner = ui.panel(grid, padding=12)
            outer.grid(row=0, column=column, sticky='nsew', padx=(0 if column == 0 else px(12), 0))
            ui.eyebrow(inner, part).pack(anchor='w', pady=(0, px(6)))
            for name, text in groups[part]:
                line = ui.frame(inner)
                line.pack(fill='x', pady=px(2))
                caption = ui.label(line, text, 'small')
                caption.pack(side='left')
                key = KeyButton(line, self, name)
                key.pack(side='right')
                self.key_rows[name] = (caption, key)
        self.conflict_note = ui.label(controls, '', 'small', ui.AMBER)
        self.conflict_note.pack(fill='x', pady=(px(8), 0))

        bar = ui.frame(page)
        bar.pack(fill='x', side='bottom')
        self.save_button = ui.button(bar, 'Save changes', self.save_settings, 'Accent.TButton')
        self.save_button.pack(side='right')
        self.revert_button = ui.button(bar, 'Revert', self.reload_config)
        self.revert_button.pack(side='right', padx=(0, px(8)))
        self.settings_status = ui.label(bar, '', 'small', ui.MUTED)
        self.settings_status.pack(side='left')
        ttk.Separator(page).pack(fill='x', side='bottom', pady=(0, px(14)))
        self.show_settings_part()

    def show_settings_part(self):
        for part in self.settings_parts.values():
            part.pack_forget()
        self.settings_parts[self.settings_var.get()].pack(fill='both', expand=True)

    def load_draft(self):
        if not hasattr(self, 'flags') or not self.config_state:
            return
        values = self.config_state['values']
        self.loading_draft = True
        self.draft = {'bindings': dict(values['bindings'])}
        for name, var in self.flags.items():
            var.set(values[name])
        sx, sy = values['scale']
        self.scale_box.set(SCALES[sx] if sx == sy and sx in SCALES else f'Custom ({sx} × {sy})')
        self.window_box.set('%d × %d' % values['window'])
        for key, box in self.visual_boxes.items():
            box.set(VISUAL_CHOICES[key][2].get(values[key], f'Custom ({values[key]})'))
        self.limit_box.set(LIMITS[self.minutes])
        self.allowance_var.set(self.allowance)
        self.loading_draft = False
        self.settings_changed()

    def draft_values(self):
        before = self.config_state['values']
        scale = next((value for value, text in SCALES.items() if text == self.scale_box.get()), None)
        try:
            window = tuple(int(part) for part in self.window_box.get().split(' × '))
        except ValueError:
            window = before['window']
        visual = {}
        for key, box in self.visual_boxes.items():
            options = VISUAL_CHOICES[key][2]
            selected = box.get()
            if selected != options.get(before[key]):
                visual[key] = next((value for value, text in options.items() if text == selected), before[key])
        return dict(before, fullscreen=self.flags['fullscreen'].get(), vsync=self.flags['vsync'].get(),
                    mute=self.flags['mute'].get(), scale=(scale, scale) if scale else before['scale'], window=window,
                    signin=self.signin_xuid(self.signin_box.get()),
                    bindings=dict(self.draft.get('bindings', before['bindings'])), **visual)

    def session_draft(self):
        minutes = next((value for value, text in LIMITS.items() if text == self.limit_box.get()), self.minutes)
        return minutes, self.allowance_var.get()

    def settings_dirty(self):
        if not self.config_state or not hasattr(self, 'flags'):
            return False
        return bool(config.changes_between(self.config_state['values'], self.draft_values())) or \
            self.session_draft() != (self.minutes, self.allowance)

    def settings_changed(self):
        if self.loading_draft or not hasattr(self, 'save_button'):
            return
        locked = self.session.state in LOCKED
        dirty = self.settings_dirty()
        clashing = config.conflicts(self.draft.get('bindings', {})) if self.draft else set()
        self.save_button.configure(state='normal' if dirty and not locked and not clashing and self.config_state else 'disabled')
        self.revert_button.configure(state='normal' if dirty else 'disabled')
        for name, (caption, key) in self.key_rows.items():
            caption.configure(fg=ui.AMBER if name in clashing else ui.TEXT)
            key.update_text()
            key.configure(state='disabled' if locked else 'normal')
        self.conflict_note.configure(text='Highlighted actions share a key.' if clashing else '')
        for widget in self.setting_widgets:
            if isinstance(widget, ttk.Combobox):
                widget.configure(state='disabled' if locked else 'readonly')
            else:
                widget.configure(state='disabled' if locked else 'normal')
        if self.config_error:
            self.settings_status.configure(text=f'Emulator settings could not be read: {self.config_error}', fg=ui.RED)
        elif locked:
            self.settings_status.configure(text='Stop the game to change settings.', fg=ui.AMBER)
        elif dirty:
            self.settings_status.configure(text='Unsaved changes', fg=ui.AMBER)
        elif self.settings_status.cget('fg') != ui.GREEN:
            self.settings_status.configure(text='', fg=ui.MUTED)

    def save_settings(self):
        if not self.config_state or self.session.state in LOCKED:
            return
        try:
            config.save_config(model.CONFIG, self.config_state['original'], self.config_state['text'],
                               config.changes_between(self.config_state['values'], self.draft_values()))
        except (OSError, ValueError) as exc:
            self.settings_status.configure(text=str(exc), fg=ui.RED)
            return
        self.minutes, self.allowance = self.session_draft()
        self.remember(sessionMinutes=self.minutes, allowance=self.allowance)
        self.settings_status.configure(text='Saved', fg=ui.GREEN)
        self.reload_config()
        self.refresh_form()
        self.refresh_tip()
        self.update_status()

    def reset_bindings(self):
        if self.draft:
            self.draft['bindings'] = dict(config.DEFAULT_BINDINGS)
            self.settings_changed()

    # ---------------------------------------------------------------- setup
    def build_setup(self, page):
        header = self.page_header(page, 'Setup')
        self.setup_heading = header.winfo_children()[0]
        self.setup_intro = ui.label(header, '', 'body', ui.MUTED, wraplength=px(720))
        self.setup_intro.pack(anchor='w', pady=(px(2), 0))
        self.setup_buttons = ui.frame(page)
        self.setup_buttons.pack(anchor='w')
        self.archive_button = ui.button(self.setup_buttons, 'Choose download (.rar)…', lambda: self.choose_source(False), 'Accent.TButton')
        self.folder_button = ui.button(self.setup_buttons, 'Use extracted folder…', lambda: self.choose_source(True))
        self.check_button = ui.button(self.setup_buttons, 'Check setup', self.run_check, 'Accent.TButton')
        self.cancel_button = ui.button(self.setup_buttons, 'Cancel', self.session.cancel_install)
        self.progress_area = status = ui.frame(page)
        self.setup_status = ui.label(status, '', 'body')
        self.setup_status.pack(side='left')
        self.setup_percent = ui.label(status, '', 'body', ui.MUTED)
        self.setup_percent.pack(side='right')
        self.setup_progress = ttk.Progressbar(status, maximum=1.0)
        self.setup_progress.pack(side='bottom', fill='x', pady=(px(6), 0))

        outer, checks = ui.panel(page, padding=0)
        outer.pack(fill='x', pady=(px(20), 0))
        checks.columnconfigure(1, weight=1)
        self.check_rows = {}
        for row, (key, text) in enumerate((('machine', 'This PC and bundled tools'), ('package', 'Package files'),
                                           ('game', 'Game files'), ('launch', 'Ready to launch'))):
            if row:
                tk.Frame(checks, bg=ui.LINE, height=1).grid(row=row * 2 - 1, column=0, columnspan=2, sticky='ew')
            mark = ui.label(checks, '', 'heading', ui.FAINT, width=2, anchor='center')
            mark.grid(row=row * 2, column=0, sticky='nw', padx=(px(14), px(6)), pady=px(10))
            cell = ui.frame(checks)
            cell.grid(row=row * 2, column=1, sticky='ew', padx=(0, px(16)), pady=px(10))
            ui.label(cell, text, 'strong').pack(anchor='w')
            detail = ui.label(cell, '', 'small', ui.MUTED, wraplength=px(620))
            detail.pack(anchor='w')
            self.check_rows[key] = (mark, detail)
            self.set_check(key, 'idle', 'Not checked yet.')
        self.log_area = log = tk.Frame(page, bg=ui.SURFACE, highlightthickness=1, highlightbackground=ui.LINE)
        self.setup_log = tk.Text(log, height=5, bg=ui.SURFACE, fg=ui.MUTED, font=ui.FONTS['mono'], bd=0, wrap='word',
                                 state='disabled', padx=px(12), pady=px(10), highlightthickness=0, selectbackground=ui.LINE)
        self.setup_log.pack(fill='both', expand=True)

    def refresh_setup(self):
        state = self.session.state
        for widget in self.setup_buttons.winfo_children():
            widget.pack_forget()
        if state is State.INSTALLING:
            self.setup_heading.configure(text='Installing')
            self.setup_intro.configure(text='You can cancel. Files already verified are reused next time.')
            self.cancel_button.pack(side='left')
        elif not model.is_installed():
            self.setup_heading.configure(text='Install the game')
            self.setup_intro.configure(text='Choose the untouched "Destiny (Dec 3, 2013 prototype).rar", or a folder extracted from it. '
                                            'Setup checks the files, copies them here and applies the included patches. '
                                            'Your download is not changed.')
            enabled = 'normal' if state in (State.UNINSTALLED, State.FAILED) else 'disabled'
            self.archive_button.configure(state=enabled)
            self.folder_button.configure(state=enabled)
            self.archive_button.pack(side='left')
            self.folder_button.pack(side='left', padx=(px(10), 0))
        else:
            self.setup_heading.configure(text='Installed')
            self.setup_intro.configure(text='Check setup verifies this PC, the package and the imported game. '
                                            'Saves and settings are not touched.')
            self.check_button.configure(state='normal' if state in (State.READY, State.FAILED) else 'disabled')
            self.check_button.pack(side='left')
        if state not in (State.INSTALLING, State.CHECKING):
            self.setup_progress.stop()
            self.setup_progress.configure(mode='determinate')

    def begin_progress(self, text):
        self.progress_area.pack(fill='x', pady=(px(20), 0), after=self.setup_buttons)
        self.log_area.pack(fill='both', expand=True, pady=(px(16), 0))
        self.setup_log.configure(state='normal')
        self.setup_log.delete('1.0', 'end')
        self.setup_log.configure(state='disabled')
        for key in self.check_rows:
            self.set_check(key, 'idle')
        self.setup_status.configure(text=text, fg=ui.TEXT)
        self.setup_percent.configure(text='')
        self.setup_progress.configure(mode='indeterminate', value=0)
        self.setup_progress.start(12)

    def set_fraction(self, fraction):
        self.setup_progress.stop()
        self.setup_progress.configure(mode='determinate', value=fraction)
        self.setup_percent.configure(text=f'{fraction * 100:.0f}%')

    def choose_source(self, folder):
        if folder:
            source = filedialog.askdirectory(title='Choose the extracted prototype folder', parent=self)
        else:
            source = filedialog.askopenfilename(title='Choose the original prototype download', parent=self,
                                                filetypes=[('Game download', '*.rar *.zip *.7z'), ('All files', '*.*')])
        if source:
            self.begin_progress('Starting…')
            self.session.install(self.setup_tool, source, self.install_report, self.set_fraction)

    def install_report(self, text):
        self.setup_status.configure(text=text)
        self.append_log(text)

    def run_check(self):
        if self.session.state in (State.READY, State.FAILED, State.UNINSTALLED):
            self.begin_progress('Checking…')
            self.session.check(self.setup_tool, self.check_step)

    def check_step(self, step, status, detail, fraction):
        self.set_check(step, status, detail)
        if status == 'running' and fraction is not None:
            self.set_fraction(fraction)
        if status in ('ok', 'failed') and detail:
            self.append_log(f'{step}: {detail}')
        if status == 'failed':
            self.setup_status.configure(text='Setup check found a problem.', fg=ui.RED)
        if step == 'launch' and status in ('ok', 'skipped') and self.setup_status.cget('fg') != ui.RED:
            self.set_fraction(1)
            self.setup_percent.configure(text='')
            self.setup_status.configure(text='Setup check passed.', fg=ui.GREEN)
        if step == 'launch' and status != 'running':
            self.setup_progress.stop()

    def set_check(self, key, status, detail=''):
        mark, text = self.check_rows[key]
        symbol, color = {'idle': ('○', ui.FAINT), 'running': ('…', ui.AMBER), 'ok': ('✓', ui.GREEN),
                         'failed': ('✕', ui.RED), 'skipped': ('–', ui.FAINT)}[status]
        mark.configure(text=symbol, fg=color)
        if detail or status == 'idle':
            text.configure(text=detail, fg=ui.RED if status == 'failed' else ui.MUTED)

    def append_log(self, text):
        self.setup_log.configure(state='normal')
        self.setup_log.insert('end', text + '\n')
        self.setup_log.see('end')
        self.setup_log.configure(state='disabled')

    # ---------------------------------------------------------------- help
    def build_help(self, page):
        self.page_header(page, 'Help')
        columns = ui.frame(page)
        columns.pack(fill='both', expand=True)
        columns.columnconfigure((0, 1), weight=1, uniform='help')
        left = ui.frame(columns)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, px(16)))
        right = ui.frame(columns)
        right.grid(row=0, column=1, sticky='nsew')

        ui.eyebrow(left, 'Getting started').pack(anchor='w', pady=(0, px(6)))
        outer, steps = ui.panel(left, padding=14)
        outer.pack(fill='x')
        for number, text in enumerate((
                'Install the game from the Setup page.',
                'Pick a Guardian and, if you like, other weapons.',
                'Press Play. Setup already made a profile that signs in for you.',
                'Move the cursor onto a character, then confirm.',
                'Pick a destination in the Director.',
                'Close the game or press Stop when you are done.'), 1):
            line = ui.frame(steps)
            line.pack(fill='x', pady=px(3))
            badge = tk.Canvas(line, width=px(20), height=px(20), bg=ui.SURFACE, highlightthickness=0)
            badge.create_oval(1, 1, px(20) - 1, px(20) - 1, fill=ui.ACCENT_DIM, outline=ui.ACCENT)
            badge.create_text(px(10), px(10), text=str(number), fill=ui.ACCENT, font=ui.FONTS['key'])
            badge.pack(side='left')
            ui.label(line, text).pack(side='left', padx=(px(10), 0))

        ui.eyebrow(left, 'If something goes wrong').pack(anchor='w', pady=(px(16), px(6)))
        outer, trouble = ui.panel(left, padding=14)
        outer.pack(fill='x')
        for problem, fix in (('Signed Out on first launch', 'Press Stop, then Play again.'),
                             ('Ports in use', 'Close the program holding them, or restart the PC.'),
                             ('Slow or black screen', 'Update your graphics driver and try 1× resolution.'),
                             ('Anything else', 'Run Check setup, then send the logs with your report.')):
            ui.label(trouble, problem, 'strong').pack(anchor='w')
            ui.label(trouble, fix, 'small', ui.MUTED, wraplength=px(330)).pack(anchor='w', pady=(0, px(6)))

        ui.eyebrow(right, 'Keyboard').pack(anchor='w', pady=(0, px(6)))
        outer, self.keys_help = ui.panel(right, padding=14)
        outer.pack(fill='x')
        self.keys_help.columnconfigure(1, weight=1)
        ui.label(right, 'Change keys in Settings → Controls. An Xbox controller works without setup.', 'small', ui.FAINT,
                 wraplength=px(340)).pack(anchor='w', pady=(px(8), 0))
        links = ui.frame(right)
        links.pack(anchor='w', pady=(px(16), 0))
        for text, command in (('Open logs', self.open_logs), ('Install folder', lambda: model.open_path(model.ROOT)),
                              ('Read me', self.open_readme)):
            ui.button(links, text, command).pack(side='left', padx=(0, px(8)))

    def fill_keys(self):
        for child in self.keys_help.winfo_children():
            child.destroy()
        bindings = self.config_state['values']['bindings'] if self.config_state else config.DEFAULT_BINDINGS

        def first(name):
            return config.key_name(bindings[name].split()[0]) if bindings.get(name) else '–'
        look = ('right_thumb_up', 'right_thumb_left', 'right_thumb_down', 'right_thumb_right')
        rows = [('Move', ' '.join(first(n) for n in ('left_thumb_up', 'left_thumb_left', 'left_thumb_down', 'left_thumb_right'))),
                ('Look', 'Arrow keys' if all(bindings.get(n) == config.DEFAULT_BINDINGS[n] for n in look) else ' '.join(first(n) for n in look)),
                ('Fire', config.binding_label(bindings.get('right_trigger', ''))),
                ('Aim', config.binding_label(bindings.get('left_trigger', ''))),
                ('Reload / interact', first('x')), ('Switch weapon', first('y')), ('Jump / confirm', first('a')),
                ('Crouch / back', first('b')), ('Grenade', first('left_shoulder')), ('Ability', first('right_shoulder')),
                ('Sprint', first('left_thumb')), ('Melee', first('right_thumb')), ('Ghost', first('back')),
                ('Menu', first('start')), ('Return to Orbit', f'hold {first("y")} with Ghost open')]
        for row, (action, keys) in enumerate(rows):
            ui.label(self.keys_help, action, 'small', ui.MUTED).grid(row=row, column=0, sticky='w', padx=(0, px(20)), pady=px(1))
            ui.label(self.keys_help, keys, 'key').grid(row=row, column=1, sticky='w', pady=px(1))

    def open_logs(self):
        if self.session.run:
            target = self.session.run.root
        elif self.session.last_log and self.session.last_log.exists():
            target = self.session.last_log.parent
        else:
            target = model.LOGS if model.LOGS.exists() else model.CANDIDATE
        model.open_path(target)

    def open_readme(self):
        for path in (model.ROOT / 'README.txt', model.ROOT / 'restoration/COMMUNITY-README.md'):
            if model.open_path(path):
                return

    # ---------------------------------------------------------------- state → view
    def refresh(self):
        self.update_status()
        self.refresh_play()
        self.refresh_form()
        self.refresh_setup()
        self.settings_changed()
        if self.session.state in (State.READY, State.FAILED) and self.catalog is None and not self.catalog_loading \
                and model.is_installed():
            self.load_catalog()
        if self.session.notice and self.session.notice.text == 'Installation complete.':
            self.reload_config()
            self.reload_profiles()


class KeyButton(ttk.Button):
    """Shows a binding's keys. Click, then press a key to replace the first one; Esc cancels."""

    def __init__(self, parent, app, name):
        super().__init__(parent, style='Key.TButton', command=self.listen)
        self.app, self.name, self.listening = app, name, False
        self.bind('<KeyPress>', self.key)
        self.bind('<FocusOut>', lambda _e: self.stop_listening())

    def update_text(self):
        value = self.app.draft.get('bindings', {}).get(self.name, '') if self.app.draft else ''
        self.configure(text='Press a key…' if self.listening else (config.binding_label(value) or '–'))

    def listen(self):
        self.listening = True
        self.focus_set()
        self.update_text()

    def stop_listening(self):
        if self.listening:
            self.listening = False
            self.update_text()

    def key(self, event):
        if not self.listening:
            return None
        if event.keycode != 0x1B:
            tokens = self.app.draft['bindings'][self.name].split()
            token = config.token_for_key(event.keycode, config.binding_prefix(self.name))
            self.app.draft['bindings'][self.name] = ' '.join([token] + [t for t in tokens[1:] if t != token])
        self.listening = False
        self.app.settings_changed()
        return 'break'


def format_remaining(delta):
    seconds = int(delta.total_seconds())
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f'{hours}:{minutes:02d}:{seconds:02d}' if hours else f'{minutes}:{seconds:02d}'


def make_icon(root):
    """Window icon: the gold diamond with a dark core."""
    size = 32
    rows = []
    for y in range(size):
        cells = []
        for x in range(size):
            distance = abs(x - 15.5) + abs(y - 15.5)
            cells.append(ui.ACCENT if 5 < distance <= 15 else ui.SIDEBAR)
        rows.append('{' + ' '.join(cells) + '}')
    image = tk.PhotoImage(master=root, width=size, height=size)
    image.put(' '.join(rows))
    return image
