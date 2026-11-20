"""
Облік робочих днів — офлайн-застосунок для Android (Kivy + SQLite).
Валюта: гривня (грн). Мова: українська.
"""
import os
import csv
import shutil
import sqlite3
import calendar
from datetime import date, datetime, timedelta

from kivy.app import App
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.graphics import Color, Rectangle
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.textinput import TextInput
from kivy.uix.popup import Popup
from kivy.uix.screenmanager import ScreenManager, Screen
from kivy.uix.scrollview import ScrollView

try:
    from android.permissions import request_permissions, Permission
    from android.storage import primary_external_storage_path
    ON_ANDROID = True
except ImportError:
    ON_ANDROID = False


# ---------- Константи ----------
MONTHS = ["Січень", "Лютий", "Березень", "Квітень", "Травень", "Червень",
          "Липень", "Серпень", "Вересень", "Жовтень", "Листопад", "Грудень"]
MONTHS_GEN = ["січня", "лютого", "березня", "квітня", "травня", "червня",
              "липня", "серпня", "вересня", "жовтня", "листопада", "грудня"]
WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]
WEEKDAYS_FULL = ["понеділок", "вівторок", "середа", "четвер",
                 "п'ятниця", "субота", "неділя"]

WORK, OFF, ABSENT = "work", "off", "absent"
STATUS_NAME = {WORK: "Робочий день", OFF: "Вихідний",
               ABSENT: "День без роботи", None: "Не відзначено"}
STATUS_COLOR = {WORK: (0.18, 0.68, 0.36, 1),
                OFF: (0.55, 0.60, 0.78, 1),
                ABSENT: (0.95, 0.55, 0.20, 1)}
PAYMENT_COLOR = (0.60, 0.35, 0.90, 1)
SELECT_COLOR = (0.20, 0.45, 0.90, 1)

THEMES = {
    "light": dict(bg=(0.97, 0.97, 0.98, 1), text=(0.10, 0.10, 0.12, 1),
                  sub=(0.45, 0.45, 0.50, 1), card=(0.90, 0.90, 0.93, 1),
                  accent=(0.20, 0.45, 0.90, 1), empty=(1, 1, 1, 1)),
    "dark": dict(bg=(0.09, 0.09, 0.11, 1), text=(0.93, 0.93, 0.95, 1),
                 sub=(0.60, 0.60, 0.66, 1), card=(0.18, 0.18, 0.22, 1),
                 accent=(0.35, 0.60, 1.00, 1), empty=(0.15, 0.15, 0.18, 1)),
}
ALL_S, ALL_E = "0001-01-01", "9999-12-31"

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS days(d TEXT PRIMARY KEY, status TEXT NOT NULL,
                                amount REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY AUTOINCREMENT,
                                    d TEXT NOT NULL, amount REAL NOT NULL);
"""


# ---------- Допоміжні функції ----------
def P():
    return THEMES[App.get_running_app().theme]


def fmt(v):
    s = f"{v:,.2f}"
    return s.replace(",", " ").replace(".", ",") + " грн"


def parse_amount(text):
    v = float(text.replace(",", ".").replace(" ", ""))
    if v < 0:
        raise ValueError
    return round(v, 2)


def shift_month(y, m, n):
    m += n
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return y, m


def month_range(y, m):
    last = calendar.monthrange(y, m)[1]
    return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last:02d}"


def lbl(text, size=16, bold=False, color="text", halign="left", h=None):
    c = P()[color] if isinstance(color, str) else color
    l = Label(text=text, font_size=dp(size), bold=bold, color=c,
              halign=halign, valign="middle", size_hint_y=None)
    l.bind(width=lambda w, _: setattr(w, "text_size", (w.width, None)))
    l.height = h or dp(size * 2)
    return l


def btn(text, cb, h=None, bg=None, fg=(1, 1, 1, 1), **kw):
    b = Button(text=text, size_hint_y=None, height=h or dp(46),
               background_normal="", background_color=bg or P()["accent"],
               color=fg, font_size=dp(15), **kw)
    b.bind(on_release=lambda *_: cb())
    return b


def inp(text="", hint="", flt=None):
    return TextInput(text=text, hint_text=hint, multiline=False,
                     input_filter=flt, size_hint_y=None, height=dp(46),
                     font_size=dp(16), foreground_color=P()["text"],
                     background_color=P()["card"])


def show_popup(title, content, size_y=0.6):
    p = Popup(title=title, content=content, size_hint=(0.92, size_y))
    p.open()
    return p


def msg(title, text):
    show_popup(title, lbl(text, 15, h=dp(120)), 0.35)


def legend():
    def hx(c):
        return "".join(f"{int(x * 255):02x}" for x in c[:3])
    items = [(STATUS_COLOR[WORK], "Робочий"), (STATUS_COLOR[OFF], "Вихідний"),
             (STATUS_COLOR[ABSENT], "Без роботи"), (PAYMENT_COLOR, "Виплата")]
    txt = "   ".join(f"[color={hx(c)}]■[/color] {n}" for c, n in items)
    l = Label(text=txt, markup=True, font_size=dp(12), color=P()["sub"],
              size_hint_y=None, height=dp(24), halign="center")
    l.bind(width=lambda w, _: setattr(w, "text_size", (w.width, None)))
    return l


# ---------- База даних ----------
class DB:
    def __init__(self, path):
        self.path = path
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def get_setting(self, key, default=None):
        r = self.conn.execute("SELECT value FROM settings WHERE key=?",
                              (key,)).fetchone()
        return r["value"] if r else default

    def set_setting(self, key, value):
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",
                              (key, str(value)))

    def get_mark(self, d):
        r = self.conn.execute("SELECT status, amount FROM days WHERE d=?",
                              (d,)).fetchone()
        return (r["status"], r["amount"]) if r else (None, 0)

    def marks_between(self, s, e):
        rows = self.conn.execute(
            "SELECT d, status, amount FROM days WHERE d BETWEEN ? AND ?",
            (s, e)).fetchall()
        return {r["d"]: (r["status"], r["amount"]) for r in rows}

    def set_mark(self, d, status, amount=0):
        with self.conn:
            if status is None:
                self.conn.execute("DELETE FROM days WHERE d=?", (d,))
            else:
                self.conn.execute("INSERT OR REPLACE INTO days VALUES(?,?,?)",
                                  (d, status, amount))

    def all_days(self):
        return self.conn.execute(
            "SELECT d, status, amount FROM days ORDER BY d").fetchall()

    def sum_earned(self, s, e):
        r = self.conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS total, COUNT(*) AS cnt "
            "FROM days WHERE status=? AND d BETWEEN ? AND ?",
            (WORK, s, e)).fetchone()
        return r["total"], r["cnt"]

    def sum_payments(self, s, e):
        r = self.conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS total FROM payments "
            "WHERE d BETWEEN ? AND ?", (s, e)).fetchone()
        return r["total"]

    def payment_dates(self, s, e):
        rows = self.conn.execute(
            "SELECT DISTINCT d FROM payments WHERE d BETWEEN ? AND ?",
            (s, e)).fetchall()
        return {r["d"] for r in rows}

    def payments_between(self, s, e):
        return self.conn.execute(
            "SELECT id, d, amount FROM payments WHERE d BETWEEN ? AND ? "
            "ORDER BY d DESC, id DESC", (s, e)).fetchall()

    def add_payment(self, d, amount):
        with self.conn:
            self.conn.execute("INSERT INTO payments(d, amount) VALUES(?,?)",
                              (d, amount))

    def delete_payment(self, pid):
        with self.conn:
            self.conn.execute("DELETE FROM payments WHERE id=?", (pid,))

    def totals(self):
        earned, days = self.sum_earned(ALL_S, ALL_E)
        received = self.sum_payments(ALL_S, ALL_E)
        return earned, received, earned - received, days


# ---------- Базовий екран ----------
class Base(Screen):
    def __init__(self, **kw):
        super().__init__(**kw)
        with self.canvas.before:
            self._bg_c = Color(*P()["bg"])
            self._bg = Rectangle()
        self.bind(pos=self._place, size=self._place)

    def _place(self, *a):
        self._bg.pos = self.pos
        self._bg.size = self.size

    def page(self, spacing=8):
        self.clear_widgets()
        box = BoxLayout(orientation="vertical", padding=dp(10),
                        spacing=dp(spacing))
        self.add_widget(box)
        return box

    def goto(self, name):
        self.manager.current = name

    def apply_theme(self):
        self._bg_c.rgba = P()["bg"]
        self.build()

    def on_pre_enter(self, *a):
        self.build()

    def build(self):
        pass


# ---------- Календар ----------
class CalendarScreen(Base):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.multi_mode = False
        self.selected = set()

    def build(self):
        app = App.get_running_app()
        y, m = app.view_year, app.view_month
        box = self.page(6)

        head = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(4))
        head.add_widget(btn("‹", lambda: self.shift(-1),
                            size_hint_x=None, width=dp(56)))
        head.add_widget(lbl(f"{MONTHS[m - 1]} {y}", 20, True, halign="center",
                            h=dp(48)))
        head.add_widget(btn("›", lambda: self.shift(1),
                            size_hint_x=None, width=dp(56)))
        box.add_widget(head)

        s, e = month_range(y, m)
        earned_m, _ = app.db.sum_earned(s, e)
        _, _, debt, _ = app.db.totals()
        box.add_widget(lbl(f"За місяць: {fmt(earned_m)}   Борг: {fmt(debt)}",
                           13, color="sub", halign="center", h=dp(24)))

        wh = GridLayout(cols=7, size_hint_y=None, height=dp(24))
        for w in WEEKDAYS:
            wh.add_widget(lbl(w, 13, True, "sub", "center", dp(24)))
        box.add_widget(wh)

        grid = GridLayout(cols=7, spacing=dp(3))
        marks = app.db.marks_between(s, e)
        pays = app.db.payment_dates(s, e)
        today = date.today()
        for week in calendar.Calendar(0).monthdatescalendar(y, m):
            for d in week:
                grid.add_widget(self.day_button(d, m, marks, pays, today))
        box.add_widget(grid)

        if self.multi_mode:
            bulk = GridLayout(cols=4, spacing=dp(4), size_hint_y=None,
                              height=dp(42))
            bulk.add_widget(btn("Робочі", lambda: self.bulk(WORK), h=dp(42),
                                font_size=dp(13)))
            bulk.add_widget(btn("Вихідні", lambda: self.bulk(OFF), h=dp(42),
                                font_size=dp(13)))
            bulk.add_widget(btn("Без роботи", lambda: self.bulk(ABSENT),
                                h=dp(42), font_size=dp(13)))
            bulk.add_widget(btn("Очистити", lambda: self.bulk(None),
                                h=dp(42), font_size=dp(13), bg=(0.8, 0.3, 0.3, 1)))
            box.add_widget(bulk)

        box.add_widget(legend())
        sel_text = (f"Готово (вибрано: {len(self.selected)})"
                    if self.multi_mode else "Вибір декількох днів")
        box.add_widget(btn(sel_text, self.toggle_multi, h=dp(40)))

        nav = GridLayout(cols=3, spacing=dp(6), size_hint_y=None, height=dp(46))
        nav.add_widget(btn("Статистика", lambda: self.goto("stats")))
        nav.add_widget(btn("Виплати", lambda: self.goto("payments")))
        nav.add_widget(btn("Налаштування", lambda: self.goto("settings")))
        box.add_widget(nav)

    def day_button(self, d, m, marks, pays, today):
        key = d.isoformat()
        status, amount = marks.get(key, (None, 0))
        weekend = d.weekday() >= 5
        if key in self.selected:
            bg, filled = SELECT_COLOR, True
        elif key in pays:
            bg, filled = PAYMENT_COLOR, True
        elif status:
            bg, filled = STATUS_COLOR[status], True
        elif weekend:
            bg, filled = STATUS_COLOR[OFF], True
        else:
            bg, filled = P()["empty"], False
        alpha = 1 if d.month == m else 0.35
        bg = tuple(bg[:3]) + (alpha,)
        fg = (1, 1, 1, 1) if filled else P()["text"]

        txt = f"[b]{d.day}[/b]"
        if d == today:
            txt = f"[u]{txt}[/u]"
        if status == WORK:
            txt += f"\n[size={int(dp(10))}]{int(amount)}[/size]"

        b = Button(text=txt, markup=True, font_size=dp(15),
                   background_normal="", background_color=bg, color=fg)
        b.bind(on_release=lambda *_: self.on_day(d))
        return b

    def on_day(self, d):
        if self.multi_mode:
            k = d.isoformat()
            self.selected.symmetric_difference_update({k})
            self.build()
        else:
            self.open_day(d)

    def toggle_multi(self):
        self.multi_mode = not self.multi_mode
        self.selected.clear()
        self.build()

    def bulk(self, status):
        app = App.get_running_app()
        if not self.selected:
            return
        for k in self.selected:
            if status == WORK:
                cur_status, cur_amount = app.db.get_mark(k)
                # Уже відмічені робочі дні зберігають свою суму
                amount = cur_amount if cur_status == WORK else app.rate
            else:
                amount = 0
            app.db.set_mark(k, status, amount)
        self.selected.clear()
        self.build()

    def shift(self, n):
        app = App.get_running_app()
        app.view_year, app.view_month = shift_month(
            app.view_year, app.view_month, n)
        self.selected.clear()
        self.build()

    def open_day(self, d):
        app = App.get_running_app()
        key = d.isoformat()
        status, amount = app.db.get_mark(key)
        paid = app.db.sum_payments(key, key)

        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(6))
        box.add_widget(lbl(f"{d.day} {MONTHS_GEN[d.month - 1]} {d.year}",
                           20, True, h=dp(34)))
        box.add_widget(lbl(WEEKDAYS_FULL[d.weekday()].capitalize(), 14,
                           color="sub", h=dp(24)))
        box.add_widget(lbl(f"Статус: {STATUS_NAME[status]}", h=dp(30)))
        earned = amount if status == WORK else 0
        box.add_widget(lbl(f"Зароблено: {fmt(earned)}", h=dp(30)))
        box.add_widget(lbl(f"Виплачено в цей день: {fmt(paid)}", h=dp(30)))
        box.add_widget(lbl("Сума за робочий день, грн:", 14, color="sub",
                           h=dp(24)))
        start_val = amount if status == WORK else app.rate
        amt = inp(text=f"{start_val:g}", flt="float")
        box.add_widget(amt)

        def mark(st):
            try:
                a = parse_amount(amt.text) if st == WORK else 0
            except ValueError:
                amt.background_color = (1, 0.6, 0.6, 1)
                return
            app.db.set_mark(key, st, a)
            p.dismiss()
            self.build()

        def clear():
            app.db.set_mark(key, None)
            p.dismiss()
            self.build()

        grid = GridLayout(cols=2, spacing=dp(6), size_hint_y=None)
        grid.bind(minimum_height=grid.setter("height"))
        grid.add_widget(btn("Робочий день", lambda: mark(WORK),
                            bg=STATUS_COLOR[WORK]))
        grid.add_widget(btn("Вихідний", lambda: mark(OFF),
                            bg=STATUS_COLOR[OFF]))
        grid.add_widget(btn("Без роботи", lambda: mark(ABSENT),
                            bg=STATUS_COLOR[ABSENT]))
        grid.add_widget(btn("Скасувати відмітку", clear,
                            bg=(0.7, 0.3, 0.3, 1)))
        box.add_widget(grid)
        box.add_widget(btn("Закрити", lambda: p.dismiss(),
                           bg=P()["card"], fg=P()["text"]))
        p = show_popup("Відмітка дня", box, 0.8)


# ---------- Виплати ----------
class PaymentsScreen(Base):
    def build(self):
        app = App.get_running_app()
        box = self.page(6)
        earned, received, debt, _ = app.db.totals()
        box.add_widget(lbl("Виплати", 22, True, h=dp(36)))
        box.add_widget(lbl(f"Зароблено: {fmt(earned)}", h=dp(26)))
        box.add_widget(lbl(f"Отримано: {fmt(received)}", h=dp(26)))
        box.add_widget(lbl(f"Заборгованість: {fmt(debt)}", 17, True,
                           "accent", h=dp(30)))
        box.add_widget(lbl("Нова виплата", 15, True, "sub", h=dp(28)))

        d_in = inp(text=date.today().isoformat(), hint="РРРР-ММ-ДД")
        a_in = inp(hint="Сума, грн", flt="float")
        box.add_widget(d_in)
        box.add_widget(a_in)
        box.add_widget(btn("Додати виплату", lambda: self.add(d_in, a_in)))

        box.add_widget(lbl("Історія виплат", 15, True, "sub", h=dp(28)))
        sv = ScrollView()
        lst = GridLayout(cols=1, size_hint_y=None, spacing=dp(4))
        lst.bind(minimum_height=lst.setter("height"))
        rows = app.db.payments_between(ALL_S, ALL_E)
        if not rows:
            lst.add_widget(lbl("Виплат ще немає", color="sub", h=dp(40)))
        for r in rows:
            text = f"{r['d']}    {fmt(r['amount'])}"
            lst.add_widget(btn(text,
                               lambda pid=r["id"], t=text: self.confirm_delete(pid, t),
                               bg=P()["card"], fg=P()["text"]))
        sv.add_widget(lst)
        box.add_widget(sv)
        box.add_widget(btn("← До календаря", lambda: self.goto("calendar"),
                           bg=P()["card"], fg=P()["text"]))

    def add(self, d_in, a_in):
        app = App.get_running_app()
        try:
            d = datetime.strptime(d_in.text.strip(), "%Y-%m-%d").date()
            a = parse_amount(a_in.text)
            if a <= 0:
                raise ValueError
        except ValueError:
            msg("Помилка", "Перевірте дату (РРРР-ММ-ДД) та суму.")
            return
        app.db.add_payment(d.isoformat(), a)
        self.build()

    def confirm_delete(self, pid, text):
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(10))
        box.add_widget(lbl(f"Видалити виплату?\n{text}", h=dp(60)))
        row = GridLayout(cols=2, spacing=dp(8), size_hint_y=None, height=dp(46))

        def do_delete():
            App.get_running_app().db.delete_payment(pid)
            p.dismiss()
            self.build()

        row.add_widget(btn("Видалити", do_delete, bg=(0.85, 0.25, 0.25, 1)))
        row.add_widget(btn("Скасувати", lambda: p.dismiss(),
                           bg=P()["card"], fg=P()["text"]))
        box.add_widget(row)
        p = show_popup("Підтвердження", box, 0.4)


# ---------- Статистика ----------
class StatsScreen(Base):
    def build(self):
        app = App.get_running_app()
        y, m = app.view_year, app.view_month
        box = self.page(8)
        box.add_widget(lbl("Статистика", 22, True, h=dp(36)))
        box.add_widget(lbl(f"{MONTHS[m - 1]} {y}", 15, color="sub", h=dp(26)))

        t = date.today()
        ws = t - timedelta(days=t.weekday())
        we = ws + timedelta(days=6)
        ms, me = month_range(y, m)

        earned_all, received_all, debt, days_all = app.db.totals()
        w_earned, _ = app.db.sum_earned(ws.isoformat(), we.isoformat())
        m_earned, m_days = app.db.sum_earned(ms, me)
        avg = earned_all / days_all if days_all else 0

        rows = [
            ("Відпрацьовано днів (усього)", str(days_all)),
            ("Загальний заробіток", fmt(earned_all)),
            ("Середній заробіток за день", fmt(avg)),
            ("Заробіток за поточний тиждень", fmt(w_earned)),
            ("Заробіток за місяць", fmt(m_earned)),
            ("Робочих днів у місяці", str(m_days)),
            ("Загальна сума отриманих коштів", fmt(received_all)),
            ("Поточна заборгованість", fmt(debt)),
        ]
        g = GridLayout(cols=2, spacing=dp(6), size_hint_y=None)
        g.bind(minimum_height=g.setter("height"))
        for k, v in rows:
            g.add_widget(lbl(k, 15, h=dp(48)))
            g.add_widget(lbl(v, 15, True, "accent", "right", dp(48)))
        sv = ScrollView()
        sv.add_widget(g)
        box.add_widget(sv)
        box.add_widget(btn("← До календаря", lambda: self.goto("calendar"),
                           bg=P()["card"], fg=P()["text"]))


# ---------- Налаштування ----------
class SettingsScreen(Base):
    def build(self):
        app = App.get_running_app()
        box = self.page(8)
        box.add_widget(lbl("Налаштування", 22, True, h=dp(36)))

        box.add_widget(lbl("Стандартна денна ставка, грн", 15, color="sub",
                           h=dp(26)))
        rate_in = inp(text=f"{app.rate:g}", flt="float")
        box.add_widget(rate_in)
        box.add_widget(btn("Зберегти ставку", lambda: self.save_rate(rate_in)))
        box.add_widget(lbl("Нова ставка діє лише для нових відміток. "
                           "Старі записи не змінюються.", 13, color="sub",
                           h=dp(46)))

        dark = app.theme == "dark"
        box.add_widget(btn(f"Темна тема: {'увімкнено' if dark else 'вимкнено'}",
                           app.toggle_theme))

        box.add_widget(lbl("Дані", 15, True, "sub", h=dp(28)))
        box.add_widget(btn("Створити резервну копію", self.do_backup))
        box.add_widget(btn("Відновити з резервної копії", self.do_restore))
        box.add_widget(btn("Експорт даних у CSV", self.do_export))
        box.add_widget(lbl("Валюта: гривня (грн)", 13, color="sub", h=dp(26)))
        box.add_widget(btn("← До календаря", lambda: self.goto("calendar"),
                           bg=P()["card"], fg=P()["text"]))

    def save_rate(self, field):
        try:
            v = parse_amount(field.text)
            if v <= 0:
                raise ValueError
        except ValueError:
            msg("Помилка", "Введіть коректну суму.")
            return
        App.get_running_app().set_rate(v)
        msg("Готово", f"Ставку змінено на {fmt(v)}")

    def do_backup(self):
        try:
            path = App.get_running_app().backup()
            msg("Резервну копію створено", path)
        except OSError as e:
            msg("Помилка", f"Не вдалося створити копію: {e}")

    def do_export(self):
        try:
            folder = App.get_running_app().export_csv()
            msg("CSV збережено", folder)
        except OSError as e:
            msg("Помилка", f"Не вдалося експортувати: {e}")

    def do_restore(self):
        app = App.get_running_app()
        try:
            folder = app.work_dir("backups")
        except OSError as e:
            msg("Помилка", str(e))
            return
        files = sorted((f for f in os.listdir(folder) if f.endswith(".db")),
                       reverse=True)
        if not files:
            msg("Резервні копії", "Резервних копій не знайдено.")
            return

        box = BoxLayout(orientation="vertical", padding=dp(10), spacing=dp(6))
        box.add_widget(lbl("Поточні дані буде замінено. Оберіть копію:",
                           14, h=dp(44)))
        sv = ScrollView()
        lst = GridLayout(cols=1, size_hint_y=None, spacing=dp(6))
        lst.bind(minimum_height=lst.setter("height"))

        def pick(fn):
            try:
                app.restore(os.path.join(folder, fn))
            except (OSError, sqlite3.Error) as e:
                msg("Помилка", f"Відновлення не вдалося: {e}")
                return
            p.dismiss()
            self.build()

        for f in files:
            lst.add_widget(btn(f, lambda fn=f: pick(fn),
                               bg=P()["card"], fg=P()["text"]))
        sv.add_widget(lst)
        box.add_widget(sv)
        p = show_popup("Відновлення", box, 0.7)


# ---------- Застосунок ----------
class WorkTrackerApp(App):
    title = "Облік робочих днів"

    def build(self):
        if ON_ANDROID:
            request_permissions([Permission.READ_EXTERNAL_STORAGE,
                                 Permission.WRITE_EXTERNAL_STORAGE])
        self.db = DB(os.path.join(self.user_data_dir, "worktracker.db"))
        self.rate = 500.0
        self.theme = "light"
        self.load_settings()

        t = date.today()
        self.view_year, self.view_month = t.year, t.month

        self.sm = ScreenManager()
        for cls, name in [(CalendarScreen, "calendar"),
                          (StatsScreen, "stats"),
                          (PaymentsScreen, "payments"),
                          (SettingsScreen, "settings")]:
            self.sm.add_widget(cls(name=name))

        Window.clearcolor = P()["bg"]
        for s in self.sm.screens:
            s.build()
        return self.sm

    # --- Налаштування ---
    def load_settings(self):
        self.rate = float(self.db.get_setting("rate", 500))
        self.theme = self.db.get_setting("theme", "light")

    def set_rate(self, value):
        self.rate = value
        self.db.set_setting("rate", value)

    def toggle_theme(self):
        self.theme = "dark" if self.theme == "light" else "light"
        self.db.set_setting("theme", self.theme)
        self.refresh_all()

    def refresh_all(self):
        Window.clearcolor = P()["bg"]
        for s in self.sm.screens:
            s.apply_theme()

    # --- Файли ---
    def work_dir(self, sub=""):
        bases = []
        if ON_ANDROID:
            try:
                bases.append(os.path.join(primary_external_storage_path(),
                                          "Download"))
            except Exception:
                pass
        bases.append(self.user_data_dir)
        for base in bases:
            try:
                path = os.path.join(base, "WorkTracker", sub)
                os.makedirs(path, exist_ok=True)
                return path
            except OSError:
                continue
        raise OSError("Немає доступу до папки для збереження")

    def backup(self):
        path = os.path.join(self.work_dir("backups"),
                            f"backup_{datetime.now():%Y%m%d_%H%M%S}.db")
        shutil.copy2(self.db.path, path)
        return path

    def restore(self, src):
        self.db.conn.close()
        shutil.copy2(src, self.db.path)
        self.db = DB(self.db.path)
        self.load_settings()
        self.refresh_all()

    def export_csv(self):
        folder = self.work_dir("export")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        names = {WORK: "Робочий день", OFF: "Вихідний", ABSENT: "День без роботи"}

        p1 = os.path.join(folder, f"workdays_{stamp}.csv")
        with open(p1, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Дата", "Статус", "Зароблено, грн"])
            for r in self.db.all_days():
                earned = f"{r['amount']:.2f}".replace(".", ",") \
                    if r["status"] == WORK else ""
                w.writerow([r["d"], names[r["status"]], earned])

        p2 = os.path.join(folder, f"payments_{stamp}.csv")
        with open(p2, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Дата", "Сума виплати, грн"])
            for r in self.db.payments_between(ALL_S, ALL_E)[::-1]:
                w.writerow([r["d"], f"{r['amount']:.2f}".replace(".", ",")])
        return folder


if __name__ == "__main__":
    WorkTrackerApp().run()
