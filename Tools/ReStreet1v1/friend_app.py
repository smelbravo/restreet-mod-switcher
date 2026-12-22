"""Portable Windows interface for the ReStreet private 1v1 playtest."""

import asyncio
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk
from types import SimpleNamespace

import friend_test as session
from connection import available_interfaces, direct_parameters
from profiles import installed_profiles
from world_tour import find_world_tour, profile_saves_root, WorldTourSave


BG, SURFACE, FIELD = "#10181e", "#17232c", "#101a22"
BORDER, TEXT, MUTED = "#354957", "#f4f3ef", "#afc0cc"
YELLOW, SUCCESS, ERROR = "#ffca37", "#9cdaa8", "#ff9d9a"
FONT = "Segoe UI"


def field(parent, value, *, readonly=False):
    return tk.Entry(
        parent, textvariable=value, state="readonly" if readonly else "normal",
        font=(FONT, 10), bg=FIELD, fg=TEXT, readonlybackground=FIELD,
        disabledbackground=FIELD, disabledforeground=MUTED, insertbackground=TEXT,
        selectbackground=YELLOW, selectforeground=BG, relief="flat", borderwidth=8,
        highlightthickness=1, highlightbackground=BORDER, highlightcolor=YELLOW,
    )


def button(parent, label, action, *, primary=False, compact=False):
    return tk.Button(
        parent, text=label, command=action, font=(FONT, 10, "bold"),
        bg=YELLOW if primary else "#223543", fg=BG if primary else TEXT,
        activebackground="#ffe185" if primary else BORDER, activeforeground=BG if primary else TEXT,
        disabledforeground="#71838e", relief="flat", borderwidth=0,
        padx=14, pady=4 if compact else 8, cursor="hand2", highlightthickness=1,
        highlightbackground=BORDER, highlightcolor=TEXT,
    )


def label(parent, text, *, color=TEXT, size=10, bold=False, background=SURFACE):
    return tk.Label(parent, text=text, bg=background, fg=color, anchor="w",
                    font=(FONT, size, "bold" if bold else "normal"))


def card(parent):
    return tk.Frame(parent, bg=SURFACE, padx=14, pady=10,
                    highlightthickness=1, highlightbackground=BORDER)


class PlaytestApp:
    def __init__(self, root, folder):
        self.root = root
        self.folder = folder
        self.settings = folder / "instalacao.txt"
        self.path = tk.StringVar(value=session.saved_install(self.settings))
        self.version = tk.StringVar(value="Seleciona a pasta que contém o jogo base.")
        self.profile_choice = tk.StringVar(value="Vanilla")
        self.profiles = {}
        self.matchup = tk.StringVar(value="Seleciona a instalação.")
        self.world_tour = tk.BooleanVar(value=False)
        self.save_hint = tk.StringVar(value="")
        self.save_override = None
        self.save_profile = None
        self.validated_install = None
        self.host_invite = tk.StringVar()
        self.guest_invite = tk.StringVar()
        self.status = tk.StringVar(value="Seleciona a pasta do ReStreet para começar.")
        self.log_paths = {name: tk.StringVar() for name in ("teste.log", "game.log")}
        self.log_buttons = {}
        self.events = SimpleQueue()
        self.worker = None
        self.stop_requested = None
        self.closing = False
        self.role = None
        self.method = tk.StringVar(value="Ligação direta / LAN / VPN")
        addresses = available_interfaces()
        self.interfaces = [f"{name} | {ip}" for name, ip in addresses]
        self.bind_ip = tk.StringVar(value=self.interfaces[0] if len(self.interfaces) == 1 else "")
        self.advertise = tk.StringVar()
        self.port = tk.StringVar(value="29817")

        root.title("ReStreet 1v1")
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        layout = self.layout()
        root.update_idletasks()
        height = layout.winfo_reqheight()
        root.geometry(f"800x{height + 10}")
        root.minsize(700, height)
        if self.path.get():
            self.validate_install(save=False)
        root.after(100, self.poll_events)

    def layout(self):
        layout = tk.Frame(self.root, bg=BG, padx=22, pady=13)
        layout.pack(fill="both", expand=True)
        layout.columnconfigure(0, weight=1, uniform="partida")
        layout.columnconfigure(1, weight=1, uniform="partida")

        header = tk.Frame(layout, bg=BG)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        label(header, "ReStreet 1v1", background=BG, size=26, bold=True).pack(anchor="w")
        label(header, "Teste privado · Vanilla e Mods · v8", background=BG, color=YELLOW, bold=True).pack(anchor="w")

        install = card(layout)
        install.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        install.columnconfigure(0, weight=1)
        label(install, "Pasta do jogo", size=12, bold=True).grid(row=0, column=0, sticky="w", pady=(0, 7))
        self.path_input = field(install, self.path)
        self.path_input.grid(row=1, column=0, sticky="ew", padx=(0, 7))
        self.path_input.bind("<Return>", lambda _: self.validate_install())
        self.browse_button = button(install, "Escolher…", self.browse)
        self.browse_button.grid(row=1, column=1, padx=(0, 7))
        self.save_button = button(install, "Guardar", self.validate_install)
        self.save_button.grid(row=1, column=2)
        version = label(install, "", color=MUTED, size=9)
        version.configure(textvariable=self.version)
        version.grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        profile_row = tk.Frame(install, bg=SURFACE)
        profile_row.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        label(profile_row, "Perfil", bold=True).pack(side="left", padx=(0, 8))
        self.profile_box = ttk.Combobox(profile_row, textvariable=self.profile_choice,
                                        state="readonly", values=(), width=29)
        self.profile_box.pack(side="left")
        self.profile_box.bind("<<ComboboxSelected>>", lambda _: self.update_matchup())
        match = label(profile_row, "", color=MUTED, size=9)
        match.configure(textvariable=self.matchup)
        match.pack(side="left", padx=(9, 0))
        world_tour_row = tk.Frame(install, bg=SURFACE)
        world_tour_row.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.world_tour_box = tk.Checkbutton(world_tour_row, text="World Tour vs World Tour",
                                             variable=self.world_tour, command=self.update_matchup,
                                             bg=SURFACE, fg=TEXT, activebackground=SURFACE,
                                             activeforeground=TEXT, selectcolor=FIELD, font=(FONT, 10))
        self.world_tour_box.pack(side="left", padx=(0, 6))
        self.choose_save_button = button(world_tour_row, "Escolher save…", self.browse_save, compact=True)
        self.choose_save_button.pack(side="left", padx=(0, 8))
        self.choose_save_button.configure(state="disabled")
        save_label = label(world_tour_row, "", color=MUTED, size=9)
        save_label.configure(textvariable=self.save_hint)
        save_label.pack(side="left", fill="x", expand=True)

        transport = card(layout)
        transport.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        transport.columnconfigure(1, weight=1)
        label(transport, "Ligação do anfitrião", bold=True).grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.method_box = ttk.Combobox(transport, textvariable=self.method, state="readonly",
                                       values=("Ligação direta / LAN / VPN", "Cloudflare"))
        self.method_box.grid(row=0, column=1, columnspan=2, sticky="ew")
        label(transport, "Interface / IP local").grid(row=1, column=0, sticky="w", pady=(6, 0), padx=(0, 8))
        self.bind_box = ttk.Combobox(transport, textvariable=self.bind_ip, values=self.interfaces)
        self.bind_box.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(6, 0))
        label(transport, "IP anunciado (opcional)").grid(row=2, column=0, sticky="w", pady=(6, 0), padx=(0, 8))
        self.advertise_box = field(transport, self.advertise)
        self.advertise_box.grid(row=2, column=1, sticky="ew", pady=(6, 0), padx=(0, 6))
        self.port_box = field(transport, self.port)
        self.port_box.configure(width=7)
        self.port_box.grid(row=2, column=2, sticky="ew", pady=(6, 0))
        label(transport, "O convite direto partilha o teu IP. Porta TCP no último campo.",
              color=MUTED, size=9).grid(row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))

        host = card(layout)
        host.grid(row=3, column=0, sticky="nsew", padx=(0, 5))
        label(host, "Criar partida", size=12, bold=True).pack(fill="x")
        label(host, "Convite para o outro jogador", color=MUTED, size=9).pack(fill="x", pady=(5, 3))
        field(host, self.host_invite, readonly=True).pack(fill="x")
        host_actions = tk.Frame(host, bg=SURFACE)
        host_actions.pack(fill="x", pady=(8, 0))
        self.host_button = button(host_actions, "Criar convite", lambda: self.start("host"), primary=True)
        self.host_button.pack(side="left")
        self.copy_button = button(host_actions, "Copiar convite", self.copy_invite)
        self.copy_button.pack(side="left", padx=(7, 0))
        self.copy_button.configure(state="disabled")

        guest = card(layout)
        guest.grid(row=3, column=1, sticky="nsew", padx=(5, 0))
        label(guest, "Entrar numa partida", size=12, bold=True).pack(fill="x")
        label(guest, "Cola o convite do anfitrião", color=MUTED, size=9).pack(fill="x", pady=(5, 3))
        self.invite_input = field(guest, self.guest_invite)
        self.invite_input.pack(fill="x")
        self.invite_input.bind("<Return>", lambda _: self.start("guest"))
        self.guest_button = button(guest, "Entrar", lambda: self.start("guest"), primary=True)
        self.guest_button.pack(anchor="w", pady=(8, 0))

        logs = card(layout)
        logs.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        logs.columnconfigure(1, weight=1)
        label(logs, "Registos da sessão", size=12, bold=True).grid(row=0, column=0, columnspan=3, sticky="w")
        for row, (name, value) in enumerate(self.log_paths.items(), start=1):
            label(logs, name, size=9, bold=True).grid(row=row, column=0, sticky="w", padx=(0, 10), pady=(5, 0))
            field(logs, value, readonly=True).grid(row=row, column=1, sticky="ew", padx=(0, 7), pady=(5, 0))
            control = button(logs, "Abrir", lambda name=name: self.open_log(name), compact=True)
            control.grid(row=row, column=2, pady=(5, 0))
            control.configure(state="disabled")
            self.log_buttons[name] = control

        footer = tk.Frame(layout, bg=BG)
        footer.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        footer.columnconfigure(0, weight=1)
        self.status_label = label(footer, "", background=BG, color=MUTED)
        self.status_label.configure(textvariable=self.status, justify="left", height=2)
        self.status_label.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.status_label.bind("<Configure>", lambda event: self.status_label.configure(wraplength=event.width))
        self.stop_button = button(footer, "Terminar sessão", self.stop)
        self.stop_button.grid(row=0, column=1, sticky="e")
        self.stop_button.configure(state="disabled")
        return layout

    def show(self, text, color=MUTED):
        self.status.set(text)
        self.status_label.configure(fg=color)

    def validate_install(self, save=True):
        token = session.SESSION_EVENTS.set(lambda *_: None)
        try:
            if save:
                install, fingerprint = session.selected_install(self.settings, self.path.get())
            else:
                install = session.find_install(self.path.get())
                fingerprint = session.build_id(*install[1:])
        except (OSError, ValueError) as error:
            self.version.set("Instalação por verificar.")
            self.profiles.clear()
            self.validated_install = None
            self.profile_box.configure(values=())
            self.profile_choice.set("")
            self.update_matchup()
            self.show(str(error), ERROR)
            return None
        finally:
            session.SESSION_EVENTS.reset(token)
        self.validated_install = install
        self.path.set(str(install[0]))
        self.profiles = {profile.label: profile for profile in installed_profiles(install)}
        self.profile_box.configure(values=list(self.profiles))
        if self.profile_choice.get() not in self.profiles:
            self.profile_choice.set("Vanilla")
        self.update_matchup()
        self.version.set(f"Versão do jogo · {fingerprint[:12]}")
        self.show("Pasta guardada." if save else "Instalação guardada. Podes criar ou aceitar um convite.", SUCCESS)
        return install, fingerprint

    def update_matchup(self):
        profile = self.profiles.get(self.profile_choice.get())
        key = (profile.id, profile.data) if profile else None
        if key != self.save_profile:
            self.save_override = None
            self.save_profile = key
        active = self.world_tour.get() and profile is not None
        self.choose_save_button.configure(state="normal" if active else "disabled")
        if not active:
            self.matchup.set(profile.matchup if profile else "Seleciona a instalação.")
            self.save_hint.set("")
            return
        self.matchup.set("World Tour vs World Tour")
        try:
            save = find_world_tour(self.validated_install, profile, self.save_override)
            self.save_hint.set(f"Save: {save.file.name}")
        except (ValueError, OSError):
            self.save_hint.set("Escolhe ou cria um save deste perfil.")

    def browse_save(self):
        profile = self.profiles.get(self.profile_choice.get())
        if profile is None:
            return
        root = profile_saves_root(self.validated_install, profile)
        path = filedialog.askopenfilename(parent=self.root, title="Seleciona o ficheiro Settings do World Tour",
                                          initialdir=str(root) if root.is_dir() else str(self.folder),
                                          filetypes=(("Save World Tour", "Settings *"), ("Todos os ficheiros", "*")))
        if path:
            try:
                self.save_override = WorldTourSave.from_file(path).file
            except (OSError, ValueError) as error:
                self.show(str(error), ERROR)
                return
            self.update_matchup()

    def browse(self):
        path = filedialog.askdirectory(parent=self.root, title="Pasta da instalação do ReStreet",
                                       initialdir=self.path.get() or str(self.folder), mustexist=True)
        if path:
            self.path.set(path)
            self.validate_install()

    def set_busy(self, busy):
        for widget in (self.path_input, self.browse_button, self.save_button, self.invite_input,
                       self.host_button, self.guest_button):
            widget.configure(state="disabled" if busy else "normal")
        self.method_box.configure(state="disabled" if busy else "readonly")
        self.profile_box.configure(state="disabled" if busy else "readonly")
        self.world_tour_box.configure(state="disabled" if busy else "normal")
        self.choose_save_button.configure(state="normal" if not busy and self.world_tour.get() else "disabled")
        for widget in (self.bind_box, self.advertise_box, self.port_box):
            widget.configure(state="disabled" if busy else "normal")
        self.stop_button.configure(state="normal" if busy else "disabled")
        self.copy_button.configure(state="normal" if busy and self.host_invite.get() else "disabled")

    def start(self, role):
        if self.worker is not None:
            return
        previous_profile = self.profile_choice.get()
        install_and_build = self.validate_install()
        if install_and_build is None:
            return
        if previous_profile and previous_profile != self.profile_choice.get():
            self.show("O perfil anterior deixou de estar disponível. Seleciona o perfil e tenta novamente.", ERROR)
            return
        profile = self.profiles[self.profile_choice.get()]
        save_file = None
        if self.world_tour.get():
            try:
                save_file = find_world_tour(install_and_build[0], profile, self.save_override).file
            except (OSError, ValueError) as error:
                self.show(str(error), ERROR)
                return
        invite = self.guest_invite.get().strip() if role == "guest" else None
        if role == "guest":
            try:
                session.parse_invite(invite, False)
            except ValueError as error:
                self.show(str(error), ERROR)
                self.invite_input.focus_set()
                return
        drive_temp = Path(r"E:\Temp")
        scratch = drive_temp / "ReStreet-1v1-partida" if drive_temp.is_dir() else self.folder / "Testes"
        try:
            runtime_temp = scratch / "Temp"
            runtime_temp.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self.show(str(error), ERROR)
            return
        os.environ.update(TEMP=str(runtime_temp), TMP=str(runtime_temp))
        method = "cloudflare" if self.method.get() == "Cloudflare" else "direct"
        bind = self.bind_ip.get().split(" | ")[-1].strip()
        advertised = self.advertise.get().strip()
        try:
            port = int(self.port.get()) if role == "host" and method == "direct" else 29817
            if role == "host" and method == "direct":
                direct_parameters(bind, advertised, port)
        except ValueError as error:
            self.show(str(error), ERROR)
            return
        args = SimpleNamespace(local=False, invite=invite, cloudflared=None, scratch_dir=scratch,
                               method=method, bind=bind, advertise=advertised, port=port,
                               tunnel_timeout=75, public_timeout=180, profile_id=profile.id,
                               world_tour=self.world_tour.get(), save_file=save_file)
        self.role = role
        self.host_invite.set("")
        self.copy_button.configure(text="Copiar convite")
        for path in self.log_paths.values():
            path.set("")
        self.stop_requested = threading.Event()
        self.set_busy(True)
        self.show("A preparar o teste…" if role == "host" else "A entrar na partida…")
        self.worker = threading.Thread(target=self.run, args=(role, args, install_and_build))
        self.worker.start()

    def run(self, role, args, install_and_build):
        async def supervise():
            task = asyncio.create_task(session.start_session(role, args, self.folder, *install_and_build))
            while not task.done():
                if self.stop_requested.is_set():
                    task.cancel()
                    break
                await asyncio.wait((task,), timeout=.1)
            await task

        token = session.SESSION_EVENTS.set(lambda kind, message: self.events.put((kind, message)))
        error = None
        try:
            asyncio.run(supervise())
        except asyncio.CancelledError:
            pass
        except Exception as failure:
            error = session.error_message(failure)
        finally:
            session.SESSION_EVENTS.reset(token)
            self.events.put(("done", error))

    def poll_events(self):
        while True:
            try:
                kind, message = self.events.get_nowait()
            except Empty:
                break
            if kind == "done":
                if self.closing:
                    self.root.destroy()
                    return
                self.worker = None
                self.host_invite.set("")
                self.set_busy(False)
                self.show(message or "Sessão terminada.", ERROR if message else MUTED)
            elif kind == "logs":
                folder = Path(message)
                self.log_paths["teste.log"].set(str(folder / "teste.log"))
                player = "A" if self.role == "host" else "B"
                self.log_paths["game.log"].set(str(folder / player / "game.log"))
            elif not self.stop_requested.is_set():
                if kind == "invite":
                    self.host_invite.set(message)
                    self.copy_button.configure(state="normal")
                    self.show("Convite pronto. À espera do outro jogador.", SUCCESS)
                else:
                    self.show(message)
        for name, value in self.log_paths.items():
            path = value.get()
            enabled = bool(path) and Path(path).is_file()
            self.log_buttons[name].configure(state="normal" if enabled else "disabled")
        self.root.after(100, self.poll_events)

    def copy_invite(self):
        invite = self.host_invite.get()
        if invite:
            self.root.clipboard_clear()
            self.root.clipboard_append(invite)
            self.copy_button.configure(text="Copiado")

    def open_log(self, name):
        try:
            os.startfile(self.log_paths[name].get())
        except OSError as error:
            self.show(str(error), ERROR)

    def stop(self):
        if self.worker is not None:
            self.stop_requested.set()
            self.copy_button.configure(state="disabled")
            self.stop_button.configure(state="disabled")
            self.show("A terminar a sessão…")

    def close(self):
        if self.worker is None:
            self.root.destroy()
        else:
            self.closing = True
            self.stop()


def main():
    packaged = getattr(sys, "frozen", False)
    folder = Path(sys.executable if packaged else __file__).resolve().parent
    assets = Path(sys._MEIPASS) if packaged else folder.parents[1] / "Launcher" / "FifaStreetLauncher"
    root = tk.Tk()
    if (icon := assets / "switcher.ico").is_file() and os.name == "nt":
        root.iconbitmap(str(icon))
    PlaytestApp(root, folder)
    root.mainloop()


if __name__ == "__main__":
    main()
