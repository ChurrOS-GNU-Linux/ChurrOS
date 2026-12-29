// ==========================================
// UpdatePage — actualizaciones de pacman + flatpak
// ==========================================

use adw::prelude::*;

use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::sync::mpsc::TryRecvError;

use crate::services::update::{
    root_space, snapshot_summary, CheckFailed, Migration, Snapshot, SnapshotList, UpdateService,
};
use crate::widgets::combo_row::ComboRow;
use crate::widgets::group::Group;
use crate::widgets::page::Page;
use crate::widgets::row::Row;
use crate::widgets::switch_row::SwitchRow;

const INTERVAL_LABELS: [&str; 3] = ["Cada día", "Cada semana", "Cada mes"];

fn interval_label(id: &str) -> &'static str {
    match id {
        "weekly" => "Cada semana",
        "monthly" => "Cada mes",
        _ => "Cada día",
    }
}

fn interval_id(label: &str) -> Option<&'static str> {
    match label {
        "Cada semana" => Some("weekly"),
        "Cada mes" => Some("monthly"),
        "Cada día" => Some("daily"),
        _ => None,
    }
}

pub fn build(navigator: gtk::Stack) -> Page {
    let page = Page::new(
        Some(navigator),
        "Actualizaciones",
        Some("Mantén ChurrOS al día"),
        None,
    );

    let status: Rc<RefCell<Option<Row>>> = Rc::new(RefCell::new(None));
    let churros_status: Rc<RefCell<Option<Row>>> = Rc::new(RefCell::new(None));
    let log_view: Rc<RefCell<Option<gtk::TextView>>> = Rc::new(RefCell::new(None));
    let update_details = Rc::new(gtk::Label::new(None));
    update_details.set_xalign(0.0);
    update_details.set_wrap(true);
    update_details.set_selectable(true);
    update_details.set_margin_top(8);
    update_details.set_margin_bottom(8);
    update_details.set_margin_start(14);
    update_details.set_margin_end(14);
    let update_expander = Rc::new(gtk::Expander::new(Some("Ver paquetes y versiones")));
    update_expander.set_visible(false);
    update_expander.set_child(Some(update_details.as_ref()));

    // ---------- Reparación pendiente (ISO 1.4/1.5) ----------
    // Oculto salvo que haga falta. La detección lee pacman -Qi y -Sl (sin
    // root) en un hilo: no frena la página.
    let repair_group = Rc::new(RefCell::new(Group::new("Reparación del sistema")));
    repair_group.borrow().widget().set_visible(false);
    page.add(repair_group.borrow().widget());
    show_pending_repair(&repair_group, &log_view);

    // ---------- Migración a ChurrOS 2.0 (Debian) ----------
    // Oculta salvo que el servidor la ofrezca para esta edición y versión
    // (hoy, solo niri). Nunca se instala sola: botón, diálogo y contraseña.
    let migration_group = Rc::new(RefCell::new(Group::new("ChurrOS 2.0")));
    migration_group.borrow().widget().set_visible(false);
    page.add(migration_group.borrow().widget());
    show_migration(&migration_group, &log_view);

    // ---------- Automáticas ----------
    let mut auto_group = Group::new("Avisos de actualización");

    let enabled = UpdateService::enabled();
    auto_group.add(&SwitchRow::new(
        "Avisar de actualizaciones",
        Some("system.svg"),
        Some("Comprueba si hay novedades y te avisa; no instala nada sin ti"),
        enabled,
        Some(Box::new(|active| {
            UpdateService::set_enabled(active);
            UpdateService::apply_timer();
        })),
    ));

    let interval = UpdateService::interval();
    let interval_combo = ComboRow::new(
        "Frecuencia",
        &INTERVAL_LABELS,
        Some(interval_label(&interval)),
        Some("Cada cuánto comprobar"),
        Some("system.svg"),
        Some(Box::new(|label| {
            if let Some(id) = interval_id(label) {
                UpdateService::set_interval(id);
                UpdateService::apply_timer();
            }
        })),
    );
    auto_group.add(&interval_combo);
    page.add(auto_group.widget());

    // ---------- Acciones ----------
    let mut action_group = Group::new("Acciones");

    let status_rc = Rc::clone(&status);
    let churros_rc = Rc::clone(&churros_status);
    let details_rc = Rc::clone(&update_details);
    let expander_rc = Rc::clone(&update_expander);
    action_group.add(&Row::new(
        "Buscar actualizaciones",
        Some("Comprueba pacman, flatpak y utilidades de ChurrOS"),
        Some("system.svg"),
        None,
        None,
        Some(Box::new(move |_| {
            check_updates(&status_rc, &churros_rc, &details_rc, &expander_rc)
        })),
    ));

    let log_rc = Rc::clone(&log_view);
    action_group.add(&Row::new(
        "Actualizar ahora",
        Some("Instala las actualizaciones disponibles; el registro indicará si hace falta reiniciar"),
        Some("system.svg"),
        None,
        None,
        Some(Box::new(move |button| run_update(&log_rc, button))),
    ));

    action_group.add(update_expander.as_ref().upcast_ref::<gtk::Widget>());

    let status_row = Row::new(
        "Estado",
        Some("Sin comprobar"),
        Some("system.svg"),
        None,
        None,
        None,
    );
    *status.borrow_mut() = Some(status_row);
    action_group.add(status.borrow().as_ref().unwrap());

    let installed = UpdateService::installed_churros_version();
    let churros_row = Row::new(
        "Utilidades de ChurrOS",
        Some(&format!("v{installed} instalada")),
        Some("system.svg"),
        None,
        None,
        None,
    );
    *churros_status.borrow_mut() = Some(churros_row);
    action_group.add(churros_status.borrow().as_ref().unwrap());
    page.add(action_group.widget());

    // ---------- Rollback (snapshots btrfs) ----------
    let mut rb_group = Group::new("Rollback (snapshots btrfs)");
    let rollback_note = gtk::Label::new(Some(
        "En Btrfs, ChurrOS crea snapshots automáticos antes de las transacciones de paquetes. Si están disponibles, aparecerán aquí para que puedas revisar o restaurar un punto anterior. En otros sistemas de archivos no hay rollback Btrfs.",
    ));
    rollback_note.set_xalign(0.0);
    rollback_note.set_wrap(true);
    rollback_note.add_css_class("row-subtitle");
    rollback_note.set_margin_top(8);
    rollback_note.set_margin_bottom(8);
    rollback_note.set_margin_start(14);
    rollback_note.set_margin_end(14);
    rb_group.add(rollback_note.upcast_ref::<gtk::Widget>());

    let snap_box: Rc<gtk::Box> = Rc::new(gtk::Box::new(gtk::Orientation::Vertical, 0));
    let snapshot_status = Rc::new(gtk::Label::new(None));
    let snapshot_busy = Rc::new(Cell::new(false));
    snapshot_status.set_xalign(0.0);
    snapshot_status.set_wrap(true);
    snapshot_status.add_css_class("row-subtitle");
    snapshot_status.set_margin_top(8);
    snapshot_status.set_margin_bottom(8);
    snapshot_status.set_margin_start(14);
    snapshot_status.set_margin_end(14);
    snapshot_status.set_visible(false);

    let create_btn = {
        let b = Rc::clone(&snap_box);
        let status = Rc::clone(&snapshot_status);
        let busy = Rc::clone(&snapshot_busy);
        Row::new(
            "Crear snapshot ahora",
            Some("Crea una copia btrfs del sistema antes de cambios importantes"),
            Some("system.svg"),
            None,
            None,
            Some(Box::new(move |button| {
                if busy.get() {
                    return;
                }
                busy.set(true);
                button.set_sensitive(false);
                status.set_text("Creando snapshot…");
                status.set_visible(true);
                let b = Rc::clone(&b);
                let status = Rc::clone(&status);
                let busy = Rc::clone(&busy);
                let button = button.clone();
                let (tx, rx) = std::sync::mpsc::channel::<bool>();
                std::thread::spawn(move || {
                    let _ = tx.send(UpdateService::create_snapshot());
                });
                glib::timeout_add_local(std::time::Duration::from_millis(150), move || {
                    match rx.try_recv() {
                        Ok(created) => {
                            busy.set(false);
                            status.set_text(if created {
                                "Snapshot creado correctamente."
                            } else {
                                "No se pudo crear el snapshot. Comprueba la contraseña de administrador y el espacio disponible."
                            });
                            button.set_sensitive(true);
                            refresh_snapshots(
                                Rc::clone(&b),
                                Rc::clone(&status),
                                Rc::clone(&busy),
                            );
                            glib::ControlFlow::Break
                        }
                        Err(TryRecvError::Empty) => glib::ControlFlow::Continue,
                        Err(TryRecvError::Disconnected) => {
                            busy.set(false);
                            status.set_text("No se pudo completar la creación del snapshot.");
                            button.set_sensitive(true);
                            glib::ControlFlow::Break
                        }
                    }
                });
            })),
        )
    };
    rb_group.add(&create_btn);

    let restore_info = Row::new(
        "Cómo restaurar",
        Some("Si el sistema no arranca, inicia desde el USB de ChurrOS y ejecuta:\n\
              sudo churros-snapshot restore\n\
              Te guía: busca el sistema (abre el disco si está cifrado), \
              enseña los snapshots de abajo con su fecha, explica qué pasará \
              y no toca nada hasta que escribas RESTAURAR. El sistema actual \
              no se borra: queda en @broken-<fecha>. Tus archivos (/home) solo \
              vuelven atrás si lo pides. Necesita un USB 1.5.7 o \
              posterior; con uno anterior: sudo churros-snapshot restore -d \
              /dev/sdXN <stamp> (la partición btrfs, no el disco entero)."),
        Some("system.svg"),
        None,
        None,
        None,
    );
    rb_group.add(&restore_info);

    rb_group.add(snapshot_status.as_ref().upcast_ref::<gtk::Widget>());
    rb_group.add(snap_box.as_ref().upcast_ref::<gtk::Widget>());
    page.add(rb_group.widget());

    let snap_box_rc = Rc::clone(&snap_box);
    let snapshot_status_rc = Rc::clone(&snapshot_status);
    let snapshot_busy_rc = Rc::clone(&snapshot_busy);
    glib::idle_add_local_once(move || {
        refresh_snapshots(snap_box_rc, snapshot_status_rc, snapshot_busy_rc)
    });

    // ---------- Limpieza y almacenamiento ----------
    page.add(build_cleanup_group().widget());

    // ---------- Log ----------
    let mut log_group = Group::new("Registro de actualización");

    let scrolled = gtk::ScrolledWindow::new();
    scrolled.set_min_content_height(260);
    scrolled.set_max_content_height(420);
    scrolled.set_propagate_natural_height(true);

    let text_view = gtk::TextView::new();
    text_view.set_editable(false);
    text_view.set_monospace(true);
    text_view.set_wrap_mode(gtk::WrapMode::Char);
    scrolled.set_child(Some(&text_view));

    *log_view.borrow_mut() = Some(text_view);
    log_group.add(scrolled.upcast_ref::<gtk::Widget>());
    page.add(log_group.widget());

    // Habilitar el timer la primera vez (diferido para no bloquear el arranque).
    glib::idle_add_local_once(|| {
        UpdateService::ensure_timer();
    });

    page
}

/// Ejecuta `work` en un hilo y entrega el resultado a `done` en el hilo de GTK.
fn run_in_background<T, W, D>(work: W, done: D)
where
    T: Send + 'static,
    W: FnOnce() -> T + Send + 'static,
    D: FnOnce(T) + 'static,
{
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let _ = tx.send(work());
    });
    let mut done = Some(done);
    glib::timeout_add_local(std::time::Duration::from_millis(150), move || {
        match rx.try_recv() {
            Ok(value) => {
                if let Some(done) = done.take() {
                    done(value);
                }
                glib::ControlFlow::Break
            }
            Err(TryRecvError::Empty) => glib::ControlFlow::Continue,
            Err(TryRecvError::Disconnected) => glib::ControlFlow::Break,
        }
    });
}

/// Fila informativa (sin botón) con título, subtítulo actualizable y acción.
fn cleanup_row(title: &str, subtitle: &str, action: &gtk::Button) -> (gtk::Box, gtk::Label) {
    let row = gtk::Box::new(gtk::Orientation::Horizontal, 14);
    row.set_margin_top(12);
    row.set_margin_bottom(12);
    row.set_margin_start(14);
    row.set_margin_end(14);

    let icon = gtk::Image::from_file(crate::assets::icon_path("system.svg"));
    icon.set_pixel_size(22);
    row.append(&icon);

    let labels = gtk::Box::new(gtk::Orientation::Vertical, 2);
    labels.set_hexpand(true);
    labels.set_valign(gtk::Align::Center);
    let title_label = gtk::Label::builder().label(title).xalign(0.0).build();
    title_label.add_css_class("row-title");
    labels.append(&title_label);
    let subtitle_label = gtk::Label::builder()
        .label(subtitle)
        .xalign(0.0)
        .wrap(true)
        .wrap_mode(gtk::pango::WrapMode::WordChar)
        .build();
    subtitle_label.add_css_class("row-subtitle");
    labels.append(&subtitle_label);
    row.append(&labels);

    action.set_valign(gtk::Align::Center);
    row.append(action);

    (row, subtitle_label)
}

fn build_cleanup_group() -> Group {
    let mut group = Group::new("Limpieza y Almacenamiento");

    // Caché de pacman
    let cache_btn = gtk::Button::with_label("Limpiar caché");
    cache_btn.add_css_class("destructive-action");
    cache_btn.set_sensitive(false);
    let (cache_row, cache_label) =
        cleanup_row("Caché de paquetes Pacman", "Calculando…", &cache_btn);
    group.add(cache_row.upcast_ref::<gtk::Widget>());
    refresh_cache(&cache_label, &cache_btn, None);

    {
        let cache_label = cache_label.clone();
        cache_btn.connect_clicked(move |btn| confirm_clean_cache(btn, &cache_label));
    }

    // Residuos de Flatpak
    let flatpak_btn = gtk::Button::with_label("Limpiar residuos");
    let (flatpak_row, flatpak_label) = cleanup_row(
        "Residuos Flatpak",
        "Runtimes y extensiones que ya no usa ninguna aplicación",
        &flatpak_btn,
    );
    if !churros_services::which("flatpak") {
        flatpak_btn.set_sensitive(false);
        flatpak_label.set_label("Flatpak no está instalado");
    }
    flatpak_btn.connect_clicked(move |btn| {
        btn.set_sensitive(false);
        flatpak_label.set_label("Limpiando residuos de Flatpak…");
        let btn = btn.clone();
        let label = flatpak_label.clone();
        run_in_background(UpdateService::clean_unused_flatpaks, move |result| {
            btn.set_sensitive(true);
            label.set_label(&match result {
                Ok(()) => "Residuos de Flatpak eliminados".to_string(),
                Err(e) => format!("No se pudo limpiar: {e}"),
            });
        });
    });
    group.add(flatpak_row.upcast_ref::<gtk::Widget>());

    group
}

/// Recalcula el espacio recuperable. `prefix` (resultado de una limpieza)
/// se muestra delante del nuevo cálculo.
fn refresh_cache(label: &gtk::Label, button: &gtk::Button, prefix: Option<String>) {
    button.set_sensitive(false);
    if prefix.is_none() {
        label.set_label("Calculando…");
    }
    let label = label.clone();
    let button = button.clone();
    run_in_background(UpdateService::check_cache_cleanup, move |summary| {
        let has_candidates = summary.as_deref().is_some_and(|s| !s.starts_with("Caché al día"));
        let text = summary.unwrap_or_else(|| "No se pudo comprobar (¿falta paccache?)".to_string());
        label.set_label(&match prefix {
            Some(p) => format!("{p}. {text}"),
            None => text,
        });
        button.set_sensitive(has_candidates);
    });
}

fn confirm_clean_cache(button: &gtk::Button, label: &gtk::Label) {
    let dialog = adw::AlertDialog::new(
        Some("¿Limpiar la caché de paquetes?"),
        Some(
            "Solo se borrarán las versiones obsoletas de los paquetes descargados; \
             se conserva la más reciente de cada uno. Las aplicaciones instaladas \
             no se ven afectadas, pero no podrás volver a una versión anterior \
             desde la caché. Se pedirá la contraseña de administrador.",
        ),
    );
    dialog.add_responses(&[("cancel", "Cancelar"), ("clean", "Limpiar caché")]);
    dialog.set_response_appearance("clean", adw::ResponseAppearance::Destructive);
    dialog.set_default_response(Some("cancel"));
    dialog.set_close_response("cancel");

    let button_c = button.clone();
    let label = label.clone();
    dialog.connect_response(None, move |_, response| {
        if response != "clean" {
            return;
        }
        button_c.set_sensitive(false);
        label.set_label("Limpiando caché…");
        let button = button_c.clone();
        let label = label.clone();
        run_in_background(UpdateService::clean_cache, move |result| {
            let prefix = match result {
                Ok(msg) => msg,
                Err(e) => format!("No se pudo limpiar: {e}"),
            };
            refresh_cache(&label, &button, Some(prefix));
        });
    });

    dialog.present(Some(button));
}

/// Recuento de una comprobación, o el aviso de que no se pudo hacer: un error
/// no es "0 actualizaciones" (#137).
fn count_label(count: Result<usize, CheckFailed>) -> String {
    match count {
        Ok(n) => format!("{n} actualizaciones"),
        Err(CheckFailed) => "no se pudo comprobar".to_string(),
    }
}

fn packages_summary(
    pacman: Result<usize, CheckFailed>,
    flatpak: Result<usize, CheckFailed>,
) -> String {
    format!(
        "{} (pacman) · {} (flatpak)",
        count_label(pacman),
        count_label(flatpak)
    )
}

fn churros_summary(check: Result<Option<String>, CheckFailed>, installed: &str) -> String {
    match check {
        Ok(Some(avail)) => format!("v{installed} instalada · v{avail} disponible"),
        Ok(None) => format!("al día (v{installed})"),
        Err(CheckFailed) => {
            format!(
                "v{installed} instalada · no se pudo comprobar (sin conexión o error del servidor)"
            )
        }
    }
}

type CheckResults = (
    Result<Vec<String>, CheckFailed>,
    Result<Vec<String>, CheckFailed>,
    Result<Option<String>, CheckFailed>,
);

fn update_details_text(
    pacman: &Result<Vec<String>, CheckFailed>,
    flatpak: &Result<Vec<String>, CheckFailed>,
    churros: &Result<Option<String>, CheckFailed>,
    installed_churros: &str,
) -> String {
    fn append_section(out: &mut String, title: &str, result: &Result<Vec<String>, CheckFailed>) {
        if !out.is_empty() {
            out.push('\n');
        }
        out.push_str(title);
        out.push_str(":\n");
        match result {
            Err(CheckFailed) => out.push_str("No se pudo comprobar.\n"),
            Ok(items) if items.is_empty() => out.push_str("Sin actualizaciones disponibles.\n"),
            Ok(items) => {
                for item in items.iter().take(80) {
                    out.push_str("• ");
                    out.push_str(item);
                    out.push('\n');
                }
                if items.len() > 80 {
                    out.push_str(&format!("… y {} más.\n", items.len() - 80));
                }
            }
        }
    }

    let mut out = String::new();
    append_section(&mut out, "Pacman (paquetes y versiones)", pacman);
    append_section(&mut out, "Flatpak", flatpak);
    out.push('\n');
    out.push_str("Utilidades de ChurrOS:\n");
    match churros.as_ref() {
        Err(_) => out.push_str("No se pudo comprobar.\n"),
        Ok(None) => out.push_str(&format!("Al día (v{installed_churros}).\n")),
        Ok(Some(version)) => out.push_str(&format!("v{installed_churros} → v{version} disponible.\n")),
    }
    out
}

fn kernel_update_line(line: &str) -> bool {
    const KERNEL_PACKAGES: &[&str] = &[
        "linux",
        "linux-lts",
        "linux-zen",
        "linux-hardened",
        "linux-cachyos",
        "linux-cachyos-lts",
        "linux-churrosvyper",
    ];
    let tokens: Vec<&str> = line
        .split(|c: char| !c.is_ascii_alphanumeric() && c != '-' && c != '_')
        .filter(|token| !token.is_empty())
        .collect();
    let package_action = tokens.iter().any(|token| {
        matches!(
            *token,
            "upgraded"
                | "upgrading"
                | "installed"
                | "installing"
                | "reinstalled"
                | "actualizado"
                | "actualizando"
                | "instalado"
                | "instalando"
                | "reinstalado"
        )
    });
    package_action && tokens.iter().any(|token| KERNEL_PACKAGES.contains(token))
}

fn check_updates(
    status: &Rc<RefCell<Option<Row>>>,
    churros_status: &Rc<RefCell<Option<Row>>>,
    details: &Rc<gtk::Label>,
    expander: &Rc<gtk::Expander>,
) {
    if let Some(row) = status.borrow().as_ref() {
        row.set_subtitle("Comprobando...");
    }
    if let Some(row) = churros_status.borrow().as_ref() {
        row.set_subtitle("Comprobando...");
    }

    let (tx, rx) = std::sync::mpsc::channel::<CheckResults>();
    std::thread::spawn(move || {
        let p = UpdateService::check_pacman();
        let f = UpdateService::check_flatpak();
        let c = UpdateService::check_churros().map(|u| u.map(|u| u.version));
        let _ = tx.send((p, f, c));
    });

    let status_rc = Rc::clone(status);
    let churros_rc = Rc::clone(churros_status);
    let details_rc = Rc::clone(details);
    let expander_rc = Rc::clone(expander);
    glib::timeout_add_local(std::time::Duration::from_millis(150), move || {
        match rx.try_recv() {
            Ok((p, f, c)) => {
                let pacman_count = p.as_ref().map(Vec::len).map_err(|_| CheckFailed);
                let flatpak_count = f.as_ref().map(Vec::len).map_err(|_| CheckFailed);
                if let Some(row) = status_rc.borrow().as_ref() {
                    row.set_subtitle(&packages_summary(pacman_count, flatpak_count));
                }
                let installed = UpdateService::installed_churros_version();
                details_rc.set_text(&update_details_text(&p, &f, &c, &installed));
                expander_rc.set_visible(true);
                expander_rc.set_expanded(true);
                if let Some(row) = churros_rc.borrow().as_ref() {
                    row.set_subtitle(&churros_summary(c, &installed));
                }
                glib::ControlFlow::Break
            }
            Err(TryRecvError::Empty) => glib::ControlFlow::Continue,
            Err(TryRecvError::Disconnected) => glib::ControlFlow::Break,
        }
    });
}

/// Si la ISO 1.4/1.5 dejó paquetes de CachyOS que ya no se actualizan, lo
/// dice y ofrece repararlo: la reparación la hace churros-update-utils (root)
/// dentro de «Actualizar ahora». Nada ocurre sin que el usuario lo pulse.
fn show_pending_repair(group: &Rc<RefCell<Group>>, log_view: &Rc<RefCell<Option<gtk::TextView>>>) {
    let (tx, rx) = std::sync::mpsc::channel::<(Option<Vec<String>>, bool)>();
    std::thread::spawn(move || {
        let _ = tx.send((UpdateService::repair_pending(), UpdateService::live_keyring_pending()));
    });
    let group = Rc::clone(group);
    let log_view = Rc::clone(log_view);
    glib::timeout_add_local(std::time::Duration::from_millis(200), move || match rx.try_recv() {
        Ok((pending, keyring)) => {
            // None = pacman no pudo responder (base bloqueada, timeout). No es
            // "no hay nada que reparar": se dice que no se pudo comprobar
            // (auditoría V6).
            let pending_unknown = pending.is_none();
            let pending = pending.unwrap_or_default();
            if !pending.is_empty() || keyring || pending_unknown {
                let mut g = group.borrow_mut();
                if pending_unknown {
                    g.add(&Row::new(
                        "No se pudo comprobar el estado de los paquetes",
                        Some("pacman no respondió (base de datos bloqueada por otra operación o sin red). \
                              Vuelve a abrir esta página cuando termine."),
                        Some("system.svg"),
                        None,
                        None,
                        None,
                    ));
                }
                if keyring {
                    g.add(&Row::new(
                        "El llavero de pacman se borra en cada arranque",
                        Some("Un servicio de la sesión en vivo se quedó en el sistema: hasta que termina de \
                              regenerarlo, las actualizaciones pueden fallar por firmas. Se arregla al actualizar."),
                        Some("system.svg"),
                        None,
                        None,
                        None,
                    ));
                }
                let examples: Vec<&str> = pending.iter().take(3).map(String::as_str).collect();
                let more = if pending.len() > 3 { "…" } else { "" };
                if !pending.is_empty() {
                    g.add(&Row::new(
                        &format!("{} paquetes del sistema no se actualizan", pending.len()),
                        Some(&format!(
                            "La ISO los instaló desde CachyOS ({}{more}). Al actualizar se cambian por los de Arch \
                             y, con el kernel de CachyOS, se activa su repositorio. Antes se hace un snapshot; \
                             al terminar, reinicia.",
                            examples.join(", ")
                        )),
                        Some("system.svg"),
                        None,
                        None,
                        None,
                    ));
                }
                let log = Rc::clone(&log_view);
                g.add(&Row::new(
                    "Reparar y actualizar ahora",
                    Some("Pide la contraseña de administrador; puede tardar unos minutos"),
                    Some("system.svg"),
                    None,
                    None,
                    Some(Box::new(move |button| run_update(&log, button))),
                ));
                g.widget().set_visible(true);
            }
            glib::ControlFlow::Break
        }
        Err(std::sync::mpsc::TryRecvError::Empty) => glib::ControlFlow::Continue,
        Err(std::sync::mpsc::TryRecvError::Disconnected) => glib::ControlFlow::Break,
    });
}

fn migration_row(title: &str, subtitle: &str, callback: Option<Box<dyn Fn(&gtk::Button)>>) -> Row {
    Row::new(title, Some(subtitle), Some("system.svg"), None, None, callback)
}

fn reboot_row() -> Row {
    migration_row(
        "Reiniciar ahora",
        "Al arrancar, ChurrOS 2.0 termina la actualización (un par de minutos)",
        Some(Box::new(|_| churros_services::power::restart())),
    )
}

/// Ofrece la migración a ChurrOS 2.0 si `churros-update-utils migrate-check`
/// la da por disponible. Un fallo de la comprobación no enseña nada.
fn show_migration(group: &Rc<RefCell<Group>>, log_view: &Rc<RefCell<Option<gtk::TextView>>>) {
    let (tx, rx) = std::sync::mpsc::channel::<Result<Migration, CheckFailed>>();
    std::thread::spawn(move || {
        let _ = tx.send(UpdateService::check_migration());
    });
    let group = Rc::clone(group);
    let log_view = Rc::clone(log_view);
    glib::timeout_add_local(std::time::Duration::from_millis(250), move || match rx.try_recv() {
        Ok(Ok(Migration::Available { to, bytes, blockers })) => {
            let mut g = group.borrow_mut();
            g.add(&migration_row(
                &format!("ChurrOS {to} disponible"),
                &format!(
                    "La nueva base de ChurrOS, sobre Debian. Se conservan tus archivos, tu usuario y \
                     contraseña, el Wi-Fi y los ajustes de tus aplicaciones; el escritorio pasa a la \
                     configuración de ChurrOS {to} y la tuya queda guardada en ~/.arch-old. \
                     Descarga {} MB.",
                    bytes / 1_048_576
                ),
                None,
            ));
            if blockers.is_empty() {
                let log = Rc::clone(&log_view);
                let group_c = Rc::clone(&group);
                let to_c = to.clone();
                g.add(&migration_row(
                    &format!("Actualizar a ChurrOS {to}"),
                    "Pide la contraseña de administrador; mientras se prepara puedes seguir usando el equipo",
                    Some(Box::new(move |button| confirm_migration(&to_c, button, &log, &group_c))),
                ));
            } else {
                for blocker in &blockers {
                    g.add(&migration_row("Todavía no se puede actualizar este equipo", blocker, None));
                }
            }
            g.widget().set_visible(true);
            glib::ControlFlow::Break
        }
        Ok(Ok(Migration::Prepared { to })) => {
            let mut g = group.borrow_mut();
            g.add(&migration_row(
                &format!("ChurrOS {to} está listo"),
                "Reinicia para terminar la actualización. Si algo falla al arrancar, el equipo vuelve solo al sistema actual.",
                None,
            ));
            g.add(&reboot_row());
            let log = Rc::clone(&log_view);
            g.add(&migration_row(
                &format!("Cancelar la actualización a ChurrOS {to}"),
                "Borra el sistema nuevo preparado; el actual no se ha tocado",
                Some(Box::new(move |button| run_migration_step(button, &log, None, true))),
            ));
            g.widget().set_visible(true);
            glib::ControlFlow::Break
        }
        Ok(Ok(Migration::NotAvailable)) | Ok(Err(_)) => glib::ControlFlow::Break,
        Err(TryRecvError::Empty) => glib::ControlFlow::Continue,
        Err(TryRecvError::Disconnected) => glib::ControlFlow::Break,
    });
}

fn confirm_migration(
    to: &str,
    button: &gtk::Button,
    log_view: &Rc<RefCell<Option<gtk::TextView>>>,
    group: &Rc<RefCell<Group>>,
) {
    let dialog = adw::AlertDialog::new(
        Some(&format!("¿Actualizar a ChurrOS {to}?")),
        Some(&format!(
            "ChurrOS {to} cambia la base del sistema de Arch a Debian. Tus archivos, tu usuario, el \
             Wi-Fi y los ajustes de tus aplicaciones se conservan; los programas instalados con \
             pacman o yay no pasan (la lista queda en ~/.arch-old). Antes se hace un snapshot de \
             /home y el sistema actual se queda en el disco: si el nuevo no arranca, el equipo \
             vuelve solo a él. Se pedirá la contraseña de administrador y, al terminar, tendrás \
             que reiniciar."
        )),
    );
    dialog.add_responses(&[("cancel", "Ahora no"), ("migrate", "Actualizar")]);
    dialog.set_response_appearance("migrate", adw::ResponseAppearance::Suggested);
    dialog.set_default_response(Some("cancel"));
    dialog.set_close_response("cancel");
    let button_c = button.clone();
    let log = Rc::clone(log_view);
    let group = Rc::clone(group);
    dialog.connect_response(None, move |_, response| {
        if response == "migrate" {
            run_migration_step(&button_c, &log, Some(Rc::clone(&group)), false);
        }
    });
    dialog.present(Some(button));
}

/// `migrate` (o `migrate-cancel`) con el registro de la página. Al terminar
/// bien la migración, añade «Reiniciar ahora».
fn run_migration_step(
    button: &gtk::Button,
    log_view: &Rc<RefCell<Option<gtk::TextView>>>,
    group: Option<Rc<RefCell<Group>>>,
    cancel: bool,
) {
    // Un segundo clic mientras corre no lanza otra migración.
    if !button.is_sensitive() {
        return;
    }
    button.set_sensitive(false);
    set_log(log_view, if cancel { "Cancelando...\n" } else { "Preparando ChurrOS 2.0...\n" });
    let (tx, rx) = std::sync::mpsc::sync_channel::<(String, Option<bool>)>(256);
    std::thread::spawn(move || {
        let send = |line: &str| {
            let _ = tx.send((line.to_string(), None));
        };
        let ok = if cancel {
            UpdateService::cancel_migration(&send)
        } else {
            UpdateService::run_migration(&send)
        };
        let _ = tx.send((String::new(), Some(ok)));
    });
    let lv = Rc::clone(log_view);
    let button = button.clone();
    glib::timeout_add_local(std::time::Duration::from_millis(120), move || loop {
        match rx.try_recv() {
            Ok((line, None)) => append_log(&lv, &line),
            Ok((_, Some(ok))) => {
                let summary = match (ok, cancel) {
                    (true, false) => "\n[COMPLETADO] Todo listo. Reinicia el equipo para terminar la actualización.\n",
                    (true, true) => "\n[COMPLETADO] Actualización cancelada. Vuelve a abrir Ajustes para ofrecerla otra vez.\n",
                    (false, _) => "\n[ERROR] No se completó y el sistema actual sigue como estaba. Si aparece \
                                   \"Request dismissed\" o \"Not authorized\", se canceló o no se aceptó la contraseña.\n",
                };
                append_log(&lv, summary);
                if ok && !cancel {
                    if let Some(group) = &group {
                        group.borrow_mut().add(&reboot_row());
                    }
                } else {
                    button.set_sensitive(!ok);
                }
                return glib::ControlFlow::Break;
            }
            Err(TryRecvError::Empty) => return glib::ControlFlow::Continue,
            Err(TryRecvError::Disconnected) => {
                button.set_sensitive(true);
                return glib::ControlFlow::Break;
            }
        }
    });
}

fn run_update(log_view: &Rc<RefCell<Option<gtk::TextView>>>, button: &gtk::Button) {
    if !button.is_sensitive() {
        return;
    }
    button.set_sensitive(false);
    set_log(log_view, "");
    append_log(log_view, "Iniciando actualización...\n");

    let (tx, rx) = std::sync::mpsc::sync_channel::<String>(256);
    std::thread::spawn(move || {
        let kernel_updated = std::cell::Cell::new(false);
        let ok_pac = {
            let tx_p = tx.clone();
            let kernel_updated_ref = &kernel_updated;
            UpdateService::update_pacman(&move |line| {
                if kernel_update_line(line) {
                    kernel_updated_ref.set(true);
                }
                let _ = tx_p.send(line.to_string());
            })
        };
        let _ = tx.send("\n--- Flatpak ---\n".to_string());
        let ok_flat = {
            let tx_f = tx.clone();
            UpdateService::update_flatpak(&move |line| {
                let _ = tx_f.send(line.to_string());
            })
        };
        let _ = tx.send("\n--- Utilidades de ChurrOS ---\n".to_string());
        let ok_churros = {
            let tx_c = tx.clone();
            UpdateService::update_churros(&move |line| {
                let _ = tx_c.send(line.to_string());
            })
        };
        let summary = if ok_pac && ok_flat && ok_churros {
            "\n[COMPLETADO] Sistema actualizado correctamente.\n"
        } else {
            "\n[ERROR] La actualización no se completó. Si aparece \
             \"Request dismissed\" o \"Not authorized\", se canceló o no se \
             aceptó la contraseña de administrador que pide pkexec.\n"
        };
        let _ = tx.send(summary.to_string());
        if kernel_updated.get() {
            let _ = tx.send(
                "\n[REINICIO NECESARIO] Se actualizó el kernel. Reinicia el equipo para cargar la versión nueva.\n"
                    .to_string(),
            );
        }
    });

    let lv = Rc::clone(log_view);
    let button = button.clone();
    glib::timeout_add_local(std::time::Duration::from_millis(120), move || {
        loop {
            match rx.try_recv() {
                Ok(line) => append_log(&lv, &line),
                Err(TryRecvError::Empty) => return glib::ControlFlow::Continue,
                Err(TryRecvError::Disconnected) => {
                    button.set_sensitive(true);
                    return glib::ControlFlow::Break;
                }
            }
        }
    });
}

fn set_log(log_view: &Rc<RefCell<Option<gtk::TextView>>>, text: &str) {
    if let Some(view) = log_view.borrow().as_ref() {
        view.buffer().set_text(text);
    }
}

fn append_log(log_view: &Rc<RefCell<Option<gtk::TextView>>>, text: &str) {
    if let Some(view) = log_view.borrow().as_ref() {
        let buffer = view.buffer();
        let mut end = buffer.end_iter();
        buffer.insert(&mut end, text);
        let mut end = buffer.end_iter();
        let _ = view.scroll_to_iter(&mut end, 0.0, false, 0.0, 1.0);
    }
}

// ------------------------------------------------------------ rollback UI

fn refresh_snapshots(
    snap_box: Rc<gtk::Box>,
    status: Rc<gtk::Label>,
    busy: Rc<Cell<bool>>,
) {
    let (tx, rx) = std::sync::mpsc::channel::<(SnapshotList, Option<(u64, u64)>)>();
    std::thread::spawn(move || {
        let list = UpdateService::list_snapshots();
        let _ = tx.send((list, root_space()));
    });

    glib::timeout_add_local(std::time::Duration::from_millis(150), move || {
        match rx.try_recv() {
            Ok((result, space)) => {
                while let Some(child) = snap_box.first_child() {
                    snap_box.remove(&child);
                }
                let note = |text: &str| {
                    let label = gtk::Label::new(Some(text));
                    label.add_css_class("row-subtitle");
                    label.set_xalign(0.0);
                    label.set_wrap(true);
                    label.set_margin_top(10);
                    label.set_margin_bottom(10);
                    label.set_margin_start(14);
                    label.set_margin_end(14);
                    label
                };
                match result {
                    SnapshotList::NotBtrfs => snap_box.append(&note(
                        "Este sistema no está instalado en btrfs: no hay snapshots ni vuelta atrás.",
                    )),
                    SnapshotList::Failed => snap_box.append(&note(
                        "No se pudo leer la lista de snapshots (¿se canceló la contraseña?). \
                         Vuelve a abrir esta página para intentarlo.",
                    )),
                    SnapshotList::Ready(list) => {
                        let summary = Row::new(
                            "Espacio y antigüedad",
                            Some(&snapshot_summary(&list, space)),
                            Some("system.svg"),
                            None,
                            None,
                            None,
                        );
                        snap_box.append(summary.widget());
                        for snap in &list {
                            let row = build_snapshot_row(
                                snap,
                                Rc::clone(&snap_box),
                                Rc::clone(&status),
                                Rc::clone(&busy),
                            );
                            snap_box.append(row.widget());
                        }
                    }
                }
                glib::ControlFlow::Break
            }
            Err(TryRecvError::Empty) => glib::ControlFlow::Continue,
            Err(TryRecvError::Disconnected) => glib::ControlFlow::Break,
        }
    });
}

fn build_snapshot_row(
    snap: &Snapshot,
    snap_box: Rc<gtk::Box>,
    status: Rc<gtk::Label>,
    busy: Rc<Cell<bool>>,
) -> Row {
    let delete = gtk::Button::with_label("Eliminar");
    delete.add_css_class("flat");
    delete.add_css_class("destructive-action");
    delete.set_halign(gtk::Align::End);

    let stamp = snap.stamp.clone();
    let b = Rc::clone(&snap_box);
    delete.connect_clicked(move |button| {
        if busy.get() {
            return;
        }
        let confirm = gtk::AlertDialog::builder()
            .message(format!(
                "Se eliminará el snapshot {stamp}. No podrás restaurar el sistema a este punto. ¿Continuar?"
            ))
            .modal(true)
            .buttons(["Cancelar", "Eliminar"])
            .build();
        let window = button.root().and_downcast::<gtk::Window>();
        let button = button.clone();
        let b = Rc::clone(&b);
        let status = Rc::clone(&status);
        let busy = Rc::clone(&busy);
        let s = stamp.clone();
        confirm.choose(window.as_ref(), None::<&gio::Cancellable>, move |result| {
            let Ok(response) = result else {
                return;
            };
            if response != 1 || busy.get() {
                return;
            }
            busy.set(true);

            status.set_text("Eliminando snapshot…");
            status.set_visible(true);
            button.set_sensitive(false);
            let b = Rc::clone(&b);
            let status = Rc::clone(&status);
            let busy = Rc::clone(&busy);
            let button = button.clone();
            let (tx, rx) = std::sync::mpsc::channel::<bool>();
            std::thread::spawn(move || {
                let _ = tx.send(UpdateService::delete_snapshot(&s));
            });
            glib::timeout_add_local(std::time::Duration::from_millis(150), move || {
                match rx.try_recv() {
                    Ok(deleted) => {
                        busy.set(false);
                        status.set_text(if deleted {
                            "Snapshot eliminado."
                        } else {
                            "No se pudo eliminar el snapshot. Comprueba la contraseña de administrador e inténtalo de nuevo."
                        });
                        button.set_sensitive(true);
                        refresh_snapshots(
                            Rc::clone(&b),
                            Rc::clone(&status),
                            Rc::clone(&busy),
                        );
                        glib::ControlFlow::Break
                    }
                    Err(TryRecvError::Empty) => glib::ControlFlow::Continue,
                    Err(TryRecvError::Disconnected) => {
                        busy.set(false);
                        status.set_text("No se pudo completar la eliminación del snapshot.");
                        button.set_sensitive(true);
                        glib::ControlFlow::Break
                    }
                }
            });
        });
    });

    let subtitle = if snap.date.is_empty() {
        snap.reason.clone()
    } else {
        format!("{} · {}", snap.reason, snap.date)
    };

    Row::new(
        &snap.stamp,
        Some(&subtitle),
        Some("system.svg"),
        None,
        Some(&delete.upcast_ref::<gtk::Widget>()),
        None,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_failed_check_is_not_zero_updates() {
        assert_eq!(
            packages_summary(Ok(3), Ok(0)),
            "3 actualizaciones (pacman) · 0 actualizaciones (flatpak)"
        );
        assert_eq!(
            packages_summary(Err(CheckFailed), Ok(2)),
            "no se pudo comprobar (pacman) · 2 actualizaciones (flatpak)"
        );
    }

    #[test]
    fn a_failed_churros_check_is_not_up_to_date() {
        assert_eq!(churros_summary(Ok(None), "1.2"), "al día (v1.2)");
        assert_eq!(
            churros_summary(Ok(Some("1.3".to_string())), "1.2"),
            "v1.2 instalada · v1.3 disponible"
        );
        assert!(!churros_summary(Err(CheckFailed), "1.2").contains("al día"));
    }

    #[test]
    fn update_preview_shows_versions_and_does_not_turn_errors_into_zero() {
        let pacman = Ok(vec!["linux-cachyos 7.2.9-2 -> 7.2.10-1".to_string()]);
        let flatpak: Result<Vec<String>, CheckFailed> = Err(CheckFailed);
        let churros = Ok(Some("1.3".to_string()));
        let details = update_details_text(&pacman, &flatpak, &churros, "1.2");
        assert!(details.contains("linux-cachyos 7.2.9-2 -> 7.2.10-1"));
        assert!(details.contains("Flatpak:\nNo se pudo comprobar."));
        assert!(!details.contains("Flatpak:\nSin actualizaciones"));
        assert!(details.contains("Utilidades de ChurrOS:\nv1.2 → v1.3 disponible."));
        let current = update_details_text(&pacman, &flatpak, &Ok(None), "1.3");
        assert!(current.contains("Al día (v1.3)."));
    }

    #[test]
    fn reboot_notice_only_matches_an_installed_or_upgraded_kernel_package() {
        assert!(kernel_update_line("[ALPM] upgraded linux-cachyos (7.2.9-2 -> 7.2.10-1)"));
        assert!(kernel_update_line("[ALPM] installed linux-lts (6.12.1-1)"));
        assert!(kernel_update_line("[ALPM] actualizado linux-cachyos (7.2.9-2 -> 7.2.10-1)"));
        assert!(!kernel_update_line("[ALPM] upgraded linux-firmware (2026.12-1)"));
        assert!(!kernel_update_line("[ALPM] upgraded firefox (143.0-1)"));
        assert!(!kernel_update_line("[ALPM] upgraded linux-cachyos-headers (7.2.9-2 -> 7.2.10-1)"));
    }
}
