"""The desktop app's controls as a small window, for Linux desktops that
show no tray icons, and what is needed to tell whether one does. GTK is
imported when used: the packaged app carries it, other installs may not
have it.
"""

import logging

logger = logging.getLogger("researchshelf.desktop")

_WATCHER = "org.kde.StatusNotifierWatcher"


def _gtk():
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    if not Gtk.init_check()[0]:
        raise RuntimeError("no display")
    return Gtk, GLib


def _status_notifier_host() -> bool:
    """A desktop that takes icons over D-Bus (KDE, GNOME with the
    AppIndicator extension, most others today)."""
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        answer = bus.call_sync(
            _WATCHER, "/StatusNotifierWatcher", "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (_WATCHER, "IsStatusNotifierHostRegistered")),
            GLib.VariantType("(v)"), Gio.DBusCallFlags.NO_AUTO_START, 2000, None,
        )
        return bool(answer.unpack()[0])
    except Exception as exc:
        logger.debug("no status notifier host: %s", exc)
        return False


def _xembed_tray() -> bool:
    """An older tray, which owns a well-known X11 selection."""
    try:
        from Xlib import X, display

        screen = display.Display()
        try:
            atom = screen.intern_atom(f"_NET_SYSTEM_TRAY_S{screen.get_default_screen()}")
            return screen.get_selection_owner(atom) != X.NONE
        finally:
            screen.close()
    except Exception as exc:
        logger.debug("no X11 tray: %s", exc)
        return False


def tray_host() -> bool:
    """Whether something on this desktop shows tray icons right now."""
    return _status_notifier_host() or _xembed_tray()


def show_message(title: str, message: str) -> None:
    gtk, _ = _gtk()
    dialog = gtk.MessageDialog(message_type=gtk.MessageType.INFO, buttons=gtk.ButtonsType.OK,
                               text=title, secondary_text=message)
    dialog.run()
    dialog.destroy()
    while gtk.events_pending():
        gtk.main_iteration()


def run(app, minimized: bool = False) -> bool:
    """Show the window and block until the app quits."""
    from .desktop import APP_NAME, _icon_image, autostart_enabled

    gtk, glib = _gtk()
    window = gtk.Window(title=APP_NAME, resizable=False)
    window.set_position(gtk.WindowPosition.CENTER)
    try:
        import io

        from gi.repository import GdkPixbuf

        png = io.BytesIO()
        _icon_image().save(png, "PNG")
        loader = GdkPixbuf.PixbufLoader()
        loader.write(png.getvalue())
        loader.close()
        window.set_icon(loader.get_pixbuf())
    except Exception as exc:
        logger.debug("no window icon: %s", exc)

    box = gtk.Box(orientation=gtk.Orientation.VERTICAL, spacing=12, margin=20)
    window.add(box)
    status = gtk.Label(label=app.status_line(), xalign=0)
    box.pack_start(status, False, False, 0)
    open_button = gtk.Button(label="Open ResearchShelf")
    open_button.get_style_context().add_class("suggested-action")
    open_button.connect("clicked", lambda _: app.open())
    box.pack_start(open_button, False, False, 0)

    share = gtk.CheckButton(label="Share on this network", active=app.config["network"])
    address = gtk.Label(xalign=0, selectable=True, no_show_all=True, margin_start=26)
    login = gtk.CheckButton(label="Start at login", active=autostart_enabled())

    def show_address() -> None:
        url = app.share_url()
        address.set_text(url or "")
        address.set_visible(bool(url))

    def toggled_share(button) -> None:
        if button.get_active() != app.config["network"]:
            app.set_network(button.get_active())
            button.set_active(app.config["network"])
            show_address()

    def toggled_login(button) -> None:
        if button.get_active() != autostart_enabled():
            app.set_autostart(button.get_active())
            button.set_active(autostart_enabled())

    share.connect("toggled", toggled_share)
    login.connect("toggled", toggled_login)
    for widget in (share, address, login):
        box.pack_start(widget, False, False, 0)

    buttons = gtk.Box(spacing=8, homogeneous=True)
    for label, action in (("Open data folder", app.open_data_folder), ("Quit", app.quit)):
        button = gtk.Button(label=label)
        button.connect("clicked", lambda _, run=action: run())
        buttons.pack_start(button, True, True, 0)
    box.pack_start(buttons, False, False, 0)
    note = gtk.Label(label="Closing this window stops ResearchShelf.", xalign=0)
    note.get_style_context().add_class("dim-label")
    box.pack_start(note, False, False, 0)

    def closed(*_) -> bool:
        app.quit()
        return True

    window.connect("delete-event", closed)
    window.show_all()
    show_address()
    if minimized:
        window.iconify()
    # Requests arrive on other threads; GTK is only touched on this one.
    app.show = lambda: glib.idle_add(lambda: window.present() and False)
    glib.idle_add(lambda: app.attach(lambda: glib.idle_add(gtk.main_quit)) and False)
    gtk.main()
    app.show = None
    window.destroy()
    return True
