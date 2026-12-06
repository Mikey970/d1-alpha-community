"""Colours, fonts, ttk styles and the few custom widgets the launcher draws itself."""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont, ttk

# Surfaces, darkest to lightest.
SIDEBAR = '#0c0e10'
BG = '#121417'
SURFACE = '#191c20'
FIELD = '#20242a'
HOVER = '#272c33'
LINE = '#2c3138'
# Text.
TEXT = '#ecebe6'
MUTED = '#9ba1a8'
FAINT = '#646b73'
# Accents.
ACCENT = '#d6b86a'
ACCENT_HI = '#e8cf8f'
ACCENT_DIM = '#3a3322'
INK = '#15130d'
RED = '#e0644f'
RED_HI = '#ec7a66'
GREEN = '#7fc98a'
BLUE = '#7db4e0'
AMBER = '#e3a857'

SCALE = 1.0
FONTS = {}


def px(value):
    return int(round(value * SCALE))


def setup(root):
    global SCALE
    SCALE = root.winfo_fpixels('1i') / 96
    families = set(tkfont.families(root))
    body = 'Segoe UI' if 'Segoe UI' in families else 'TkDefaultFont'
    semibold = 'Segoe UI Semibold' if 'Segoe UI Semibold' in families else body
    display = 'Segoe UI Light' if 'Segoe UI Light' in families else body
    mono = 'Consolas' if 'Consolas' in families else 'Courier New'
    for name, family, size, weight in (
            ('brand', semibold, 15, 'normal'), ('display', display, 20, 'normal'), ('heading', semibold, 11, 'normal'),
            ('eyebrow', semibold, 8, 'normal'), ('body', body, 10, 'normal'), ('small', body, 9, 'normal'),
            ('strong', semibold, 10, 'normal'), ('button', semibold, 10, 'normal'), ('nav', semibold, 11, 'normal'),
            ('card', semibold, 11, 'normal'), ('play', semibold, 15, 'normal'), ('key', semibold, 9, 'normal'),
            ('mono', mono, 9, 'normal')):
        FONTS[name] = tkfont.Font(root, family=family, size=size, weight=weight)
    root.option_add('*Font', FONTS['body'])
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('.', background=BG, foreground=TEXT, font=FONTS['body'], bordercolor=LINE,
                    lightcolor=BG, darkcolor=BG, troughcolor=FIELD, focuscolor=ACCENT, borderwidth=1)

    style.configure('TCombobox', fieldbackground=FIELD, background=FIELD, foreground=TEXT, arrowcolor=MUTED,
                    bordercolor=LINE, lightcolor=FIELD, darkcolor=FIELD, arrowsize=px(11), padding=(px(10), px(6)))
    style.map('TCombobox',
              fieldbackground=[('disabled', SURFACE), ('readonly', FIELD)], background=[('disabled', SURFACE), ('readonly', FIELD)],
              foreground=[('disabled', FAINT), ('readonly', TEXT)],
              arrowcolor=[('disabled', FAINT), ('focus', ACCENT), ('hover', TEXT)],
              bordercolor=[('focus', ACCENT), ('hover', '#3a4048'), ('disabled', LINE)],
              selectbackground=[('readonly', FIELD)], selectforeground=[('readonly', TEXT)])
    for option, value in {'background': FIELD, 'foreground': TEXT, 'selectBackground': ACCENT, 'selectForeground': INK,
                          'font': FONTS['body'], 'borderWidth': 0, 'highlightThickness': 0, 'relief': 'flat'}.items():
        root.option_add('*TCombobox*Listbox.' + option, value)

    style.configure('TButton', background=FIELD, foreground=TEXT, bordercolor=LINE, lightcolor=FIELD, darkcolor=FIELD,
                    padding=(px(14), px(7)), font=FONTS['button'], focusthickness=1)
    style.map('TButton', background=[('disabled', SURFACE), ('pressed', LINE), ('active', HOVER)],
              foreground=[('disabled', FAINT)], bordercolor=[('focus', ACCENT), ('active', '#3a4048')],
              lightcolor=[('active', HOVER)], darkcolor=[('active', HOVER)])
    for name, fill, hover, text in (('Play', ACCENT, ACCENT_HI, INK), ('Stop', RED, RED_HI, '#fff7f2')):
        style.configure(f'{name}.TButton', background=fill, foreground=text, bordercolor=fill, lightcolor=fill,
                        darkcolor=fill, font=FONTS['play'], padding=(px(40), px(12)), anchor='center')
        style.map(f'{name}.TButton', background=[('disabled', FIELD), ('pressed', fill), ('active', hover)],
                  foreground=[('disabled', FAINT)], bordercolor=[('disabled', FIELD), ('focus', TEXT), ('active', hover)],
                  lightcolor=[('disabled', FIELD), ('active', hover)], darkcolor=[('disabled', FIELD), ('active', hover)])
    style.configure('Accent.TButton', background=ACCENT, foreground=INK, bordercolor=ACCENT, lightcolor=ACCENT,
                    darkcolor=ACCENT, padding=(px(20), px(8)), font=FONTS['button'])
    style.map('Accent.TButton', background=[('disabled', FIELD), ('active', ACCENT_HI)], foreground=[('disabled', FAINT)],
              bordercolor=[('disabled', FIELD), ('focus', TEXT), ('active', ACCENT_HI)],
              lightcolor=[('disabled', FIELD), ('active', ACCENT_HI)], darkcolor=[('disabled', FIELD), ('active', ACCENT_HI)])
    style.configure('Link.TButton', background=BG, foreground=ACCENT, bordercolor=BG, lightcolor=BG, darkcolor=BG,
                    padding=(0, px(2)), font=FONTS['strong'], width=0)  # width=0: no minimum, so links sit flush left
    style.map('Link.TButton', background=[('active', BG), ('pressed', BG)], foreground=[('active', ACCENT_HI), ('disabled', FAINT)],
              bordercolor=[('focus', BG)], lightcolor=[('active', BG)], darkcolor=[('active', BG)])
    style.configure('Segment.Toolbutton', background=SURFACE, foreground=MUTED, font=FONTS['strong'], padding=(px(16), px(7)),
                    bordercolor=LINE, lightcolor=SURFACE, darkcolor=SURFACE, anchor='center')
    style.map('Segment.Toolbutton', background=[('selected', FIELD), ('active', HOVER)], foreground=[('selected', TEXT), ('active', TEXT)],
              bordercolor=[('selected', ACCENT), ('focus', ACCENT)], lightcolor=[('selected', FIELD)], darkcolor=[('selected', FIELD)])
    style.configure('Key.TButton', background=FIELD, padding=(px(6), px(3)), font=FONTS['key'], width=12, anchor='center')

    for name, back in (('TCheckbutton', BG), ('Surface.TCheckbutton', SURFACE)):
        style.configure(name, background=back, foreground=TEXT, indicatorbackground=FIELD, indicatorforeground=ACCENT,
                        indicatormargin=(0, 0, px(10), 0), indicatorsize=px(15), padding=(0, px(4)), focuscolor=back)
        style.map(name, background=[('active', back)], foreground=[('disabled', FAINT)],
                  indicatorbackground=[('disabled', back), ('selected', ACCENT_DIM), ('pressed', HOVER)])
    style.configure('TProgressbar', background=ACCENT, troughcolor=FIELD, bordercolor=FIELD, lightcolor=ACCENT, darkcolor=ACCENT,
                    thickness=px(6))
    style.configure('TSeparator', background=LINE)
    style.configure('Vertical.TScrollbar', background=FIELD, troughcolor=SURFACE, bordercolor=SURFACE, arrowcolor=MUTED,
                    lightcolor=FIELD, darkcolor=FIELD)
    root.option_add('*Menu.background', FIELD)
    root.option_add('*Menu.foreground', TEXT)
    root.option_add('*Menu.activeBackground', ACCENT)
    root.option_add('*Menu.activeForeground', INK)


def background(widget):
    try:
        return widget['bg']
    except tk.TclError:
        return BG


def label(parent, text='', font='body', color=TEXT, **options):
    options.setdefault('justify', 'left')
    options.setdefault('anchor', 'w')
    return tk.Label(parent, text=text, font=FONTS[font], fg=color, bg=background(parent), bd=0, **options)


def eyebrow(parent, text, color=MUTED):
    """Small upper-case section caption."""
    return label(parent, text.upper(), 'eyebrow', color)


def frame(parent, bg=None, **options):
    return tk.Frame(parent, bg=bg or background(parent), **options)


def panel(parent, padding=16):
    """A raised surface with a hairline border. Returns (outer, inner): pack outer, fill inner."""
    outer = tk.Frame(parent, bg=SURFACE, highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
    inner = tk.Frame(outer, bg=SURFACE)
    inner.pack(fill='both', expand=True, padx=px(padding), pady=px(padding))
    return outer, inner


def combobox(parent, **options):
    box = ttk.Combobox(parent, state='readonly', height=14, **options)
    # The mouse wheel would silently change a closed dropdown while scrolling past it.
    box.bind('<MouseWheel>', lambda _event: 'break')
    return box


def button(parent, text, command, style='TButton', **options):
    widget = ttk.Button(parent, text=text, command=command, style=style, **options)
    widget.bind('<Return>', lambda _event: widget.invoke())
    return widget


class Dot(tk.Canvas):
    """A small filled status circle."""

    def __init__(self, parent, size=9):
        super().__init__(parent, width=px(size), height=px(size), bg=background(parent), highlightthickness=0, bd=0)
        self.oval = self.create_oval(0, 0, px(size) - 1, px(size) - 1, fill=FAINT, outline='')

    def set(self, color):
        self.itemconfigure(self.oval, fill=color)


class NavItem(tk.Frame):
    """Sidebar entry: a label with an accent bar when selected. Focusable; Enter or Space activates."""

    def __init__(self, parent, text, command):
        super().__init__(parent, bg=SIDEBAR, takefocus=1, highlightthickness=1,
                         highlightbackground=SIDEBAR, highlightcolor=ACCENT, cursor='hand2')
        self.command, self.selected, self.hovered = command, False, False
        self.bar = tk.Frame(self, bg=SIDEBAR, width=px(3))
        self.bar.pack(side='left', fill='y')
        self.text = tk.Label(self, text=text, font=FONTS['nav'], fg=MUTED, bg=SIDEBAR, anchor='w',
                             padx=px(18), pady=px(9), cursor='hand2')
        self.text.pack(side='left', fill='x', expand=True)
        for widget in (self, self.text, self.bar):
            widget.bind('<Button-1>', lambda _e: self.command())
            widget.bind('<Enter>', lambda _e: self.hover(True))
            widget.bind('<Leave>', lambda _e: self.hover(False))
        self.bind('<Return>', lambda _e: self.command())
        self.bind('<space>', lambda _e: self.command())

    def hover(self, value):
        self.hovered = value
        self.paint()

    def select(self, value):
        self.selected = value
        self.paint()

    def paint(self):
        fill = SURFACE if self.selected else HOVER if self.hovered else SIDEBAR
        self.configure(bg=fill, highlightbackground=SIDEBAR)
        self.text.configure(bg=fill, fg=TEXT if self.selected or self.hovered else MUTED)
        self.bar.configure(bg=ACCENT if self.selected else fill)


class ChoiceCard(tk.Canvas):
    """A selectable tile with a drawn emblem, a title and a caption; stretches to its grid cell.
    Arrow keys move between sibling cards."""

    def __init__(self, parent, key, emblem, title, caption, command):
        super().__init__(parent, width=px(100), height=px(116), bg=background(parent), highlightthickness=0, bd=0,
                         takefocus=1, cursor='hand2')
        self.key, self.emblem, self.command = key, emblem, command
        self.selected = self.hovered = self.focused = False
        self.enabled = True
        self.title, self.caption = title, caption
        self.bind('<Button-1>', lambda _e: self.activate())
        self.bind('<Return>', lambda _e: self.activate())
        self.bind('<space>', lambda _e: self.activate())
        self.bind('<Enter>', lambda _e: self.set_flag('hovered', True))
        self.bind('<Leave>', lambda _e: self.set_flag('hovered', False))
        self.bind('<FocusIn>', lambda _e: self.set_flag('focused', True))
        self.bind('<FocusOut>', lambda _e: self.set_flag('focused', False))
        self.bind('<Left>', lambda _e: self.move(-1))
        self.bind('<Right>', lambda _e: self.move(1))
        self.bind('<Configure>', lambda _e: self.paint())

    def activate(self):
        if self.enabled:
            self.focus_set()
            self.command(self.key)

    def move(self, step):
        cards = [w for w in self.master.winfo_children() if isinstance(w, ChoiceCard)]
        target = cards[(cards.index(self) + step) % len(cards)]
        target.focus_set()
        return 'break'

    def set_flag(self, name, value):
        setattr(self, name, value)
        self.paint()

    def set_state(self, selected=None, enabled=None, caption=None):
        if selected is not None:
            self.selected = selected
        if enabled is not None:
            self.enabled = enabled
            self.configure(cursor='hand2' if enabled else 'arrow', takefocus=1 if enabled else 0)
        if caption is not None:
            self.caption = caption
        self.paint()

    def paint(self):
        self.delete('all')
        w, h = self.winfo_width(), self.winfo_height()
        if w < 2:
            return
        live = self.enabled
        fill = ACCENT_DIM if self.selected else HOVER if self.hovered and live else SURFACE
        border = ACCENT if self.selected else (TEXT if self.focused else '#3a4048' if self.hovered and live else LINE)
        rounded_rect(self, 1, 1, w - 2, h - 2, px(8), fill=fill, outline=border, width=2 if self.selected or self.focused else 1)
        ink = (ACCENT if self.selected else TEXT) if live else FAINT
        draw_emblem(self, self.emblem, w / 2, px(40), px(17), ink)
        self.create_text(w / 2, px(78), text=self.title, font=FONTS['card'], fill=TEXT if live else FAINT)
        self.create_text(w / 2, px(98), text=self.caption, font=FONTS['small'],
                         fill=(ACCENT if self.selected else MUTED) if live else FAINT)


def rounded_rect(canvas, x1, y1, x2, y2, r, **options):
    points = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
              x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(points, smooth=True, **options)


def draw_emblem(canvas, kind, cx, cy, r, color):
    """Plain geometric class marks (not game artwork): triangle, circle, square, and a test-build badge."""
    width = max(2, px(2))
    if kind == 'hunter':
        canvas.create_polygon(cx, cy - r, cx + r * 0.9, cy + r * 0.75, cx - r * 0.9, cy + r * 0.75,
                              outline=color, fill='', width=width, joinstyle='miter')
        canvas.create_line(cx, cy - r * 0.2, cx, cy + r * 0.45, fill=color, width=width)
    elif kind == 'warlock':
        canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color, width=width)
        canvas.create_oval(cx - r * 0.35, cy - r * 0.35, cx + r * 0.35, cy + r * 0.35, outline='', fill=color)
    elif kind == 'titan':
        canvas.create_rectangle(cx - r * 0.85, cy - r * 0.85, cx + r * 0.85, cy + r * 0.85, outline=color, width=width)
        canvas.create_line(cx - r * 0.85, cy, cx + r * 0.85, cy, fill=color, width=width)
    else:
        canvas.create_text(cx, cy, text='E3', font=FONTS['brand'], fill=color)


def brand_mark(parent, size=22):
    """The launcher's gold diamond, drawn crisp at the current DPI."""
    s = px(size)
    canvas = tk.Canvas(parent, width=s, height=s, bg=background(parent), highlightthickness=0, bd=0)
    canvas.create_polygon(s / 2, 1, s - 1, s / 2, s / 2, s - 1, 1, s / 2, fill=ACCENT, outline='')
    canvas.create_polygon(s / 2, s * 0.3, s * 0.7, s / 2, s / 2, s * 0.7, s * 0.3, s / 2, fill=SIDEBAR, outline='')
    return canvas
