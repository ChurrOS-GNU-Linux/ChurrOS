// ==========================================
// BackupPage — exportar/importar/restablecer configuracion
// (equivalente a pages/backup.py)
// ==========================================

use gtk::prelude::*;

use std::cell::Cell;
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::mpsc::TryRecvError;

use crate::services::backup_service::BackupService;
use crate::widgets::group::Group;
use crate::widgets::page::Page;
use crate::widgets::row::Row;

struct WLabel(gtk::Label);
impl crate::widgets::AsWidget for WLabel {
    fn widget(&self) -> &gtk::Widget {
        self.0.upcast_ref()
    }
}

pub fn build(navigator: gtk::Stack) -> Page {
    let page = Page::new(
        Some(navigator),
        "Copia de seguridad",
        Some("Exporta, importa o restablece la configuracion de ChurrOS"),
        Some("system".to_string()),
    );

    let status_label = gtk::Label::new(Some("Listo."));
    status_label.set_xalign(0.0);
    status_label.set_wrap(true);
    status_label.add_css_class("row-subtitle");
    status_label.set_margin_start(14);
    status_label.set_margin_end(14);
    status_label.set_margin_top(10);
    status_label.set_margin_bottom(10);
    let busy = Rc::new(Cell::new(false));

    // ---------- Exportar ----------
    let mut export_group = Group::new("Exportar");

    let export_status = status_label.clone();
    let export_busy = Rc::clone(&busy);
    export_group.add(&Row::new(
        "Exportar configuracion",
        Some("Empaqueta ajustes y dotfiles en un archivo .tar.zst comprimido"),
        Some("backup.svg"),
        None,
        None,
        Some(Box::new(move |button| {
            on_export(button, export_status.clone(), Rc::clone(&export_busy));
        })),
    ));

    page.add(export_group.widget());

    // ---------- Importar ----------
    let mut import_group = Group::new("Importar");

    let import_status = status_label.clone();
    let import_busy = Rc::clone(&busy);
    import_group.add(&Row::new(
        "Importar configuracion",
        Some("Restaurar desde un backup de ChurrOS (.tar.zst o .tar)"),
        Some("backup.svg"),
        None,
        None,
        Some(Box::new(move |button| {
            on_import(button, import_status.clone(), Rc::clone(&import_busy));
        })),
    ));

    page.add(import_group.widget());

    // ---------- Restablecer ----------
    let mut reset_group = Group::new("Restablecer");

    let reset_status = status_label.clone();
    let reset_busy = Rc::clone(&busy);
    reset_group.add(&Row::new(
        "Restablecer a valores de fabrica",
        Some("Borra tus cambios y restaura los defaults de ChurrOS"),
        Some("backup.svg"),
        None,
        None,
        Some(Box::new(move |button| {
            on_reset(button, reset_status.clone(), Rc::clone(&reset_busy));
        })),
    ));

    page.add(reset_group.widget());

    // ---------- Estado ----------
    let mut status_group = Group::new("Estado");

    status_group.add(&WLabel(status_label));
    page.add(status_group.widget());

    page
}

/// Filtro de archivos tar (equivalente al Gtk.FileFilter del Python).
fn tar_filter() -> gtk::FileFilter {
    let filter = gtk::FileFilter::new();
    filter.set_name(Some("Backup de ChurrOS (.tar.zst o .tar)"));
    filter.add_pattern("*.tar");
    filter.add_pattern("*.tar.zst");
    filter
}

fn set_status(label: &gtk::Label, msg: &str) {
    label.set_label(msg);
}

/// Ejecuta una operación de disco fuera del hilo GTK y devuelve su resultado a la UI.
fn run_backup_task<F>(
    button: &gtk::Button,
    status: &gtk::Label,
    busy: &Rc<Cell<bool>>,
    progress: &str,
    task: F,
    on_success: impl FnOnce() + 'static,
)
where
    F: FnOnce() -> Result<String, String> + Send + 'static,
{
    if busy.get() {
        set_status(status, "Ya hay una operación de copia de seguridad en curso.");
        return;
    }
    busy.set(true);
    button.set_sensitive(false);
    set_status(status, progress);

    let status = status.clone();
    let busy = Rc::clone(busy);
    let button = button.clone();
    let (tx, rx) = std::sync::mpsc::channel::<Result<String, String>>();
    std::thread::spawn(move || {
        let _ = tx.send(task());
    });
    let mut on_success = Some(on_success);
    glib::timeout_add_local(std::time::Duration::from_millis(120), move || {
        match rx.try_recv() {
            Ok(Ok(message)) => {
                if let Some(on_success) = on_success.take() {
                    on_success();
                }
                set_status(&status, &message);
                busy.set(false);
                button.set_sensitive(true);
                glib::ControlFlow::Break
            }
            Ok(Err(error)) => {
                set_status(&status, &error);
                busy.set(false);
                button.set_sensitive(true);
                glib::ControlFlow::Break
            }
            Err(TryRecvError::Empty) => glib::ControlFlow::Continue,
            Err(TryRecvError::Disconnected) => {
                set_status(&status, "La operación terminó sin devolver un resultado.");
                busy.set(false);
                button.set_sensitive(true);
                glib::ControlFlow::Break
            }
        }
    });
}

/// Devuelve siempre un nombre acorde con el archivo Zstandard producido por BackupService.
fn zstd_backup_path(path: &Path) -> PathBuf {
    let Some(name) = path.file_name().and_then(|name| name.to_str()) else {
        return path.with_extension("tar.zst");
    };
    if name.to_ascii_lowercase().ends_with(".tar.zst") {
        return path.to_path_buf();
    }
    let lower = name.to_ascii_lowercase();
    let stem = if lower.ends_with(".tar.gz") {
        &name[..name.len() - ".tar.gz".len()]
    } else if lower.ends_with(".tar") {
        &name[..name.len() - ".tar".len()]
    } else {
        Path::new(name).file_stem().and_then(|s| s.to_str()).unwrap_or(name)
    };
    path.with_file_name(format!("{stem}.tar.zst"))
}

/// Dialogo de guardar backup (equivalente a _on_export).
fn on_export(btn: &gtk::Button, status: gtk::Label, busy: Rc<Cell<bool>>) {
    if busy.get() {
        set_status(&status, "Ya hay una operación de copia de seguridad en curso.");
        return;
    }
    let Some(window) = btn.root().and_downcast::<gtk::Window>() else {
        set_status(&status, "Error: no se pudo abrir el dialog (pagina sin root).");
        return;
    };

    let dialog = gtk::FileDialog::new();
    dialog.set_title("Guardar backup comprimido");

    let filter = tar_filter();
    let filters = gio::ListStore::new::<gtk::FileFilter>();
    filters.append(&filter);
    dialog.set_filters(Some(&filters));
    dialog.set_default_filter(Some(&filter));

    dialog.set_initial_name(Some("churros-backup.tar.zst"));
    let home = churros_services::home_dir();
    dialog.set_initial_folder(Some(&gio::File::for_path(&home)));

    let btn = btn.clone();
    dialog.save(Some(&window), None::<&gio::Cancellable>, move |result| {
        let Ok(file) = result else {
            return;
        };
        let Some(selected_path) = file.path() else {
            set_status(&status, "No se pudo determinar la ruta del backup.");
            return;
        };
        let path = zstd_backup_path(&selected_path);
        let path_for_task = path.clone();
        let path_for_message = path.display().to_string();
        run_backup_task(
            &btn,
            &status,
            &busy,
            "Exportando backup…",
            move || BackupService::export_to(&path_for_task.to_string_lossy())
                .map(|_| format!("Backup guardado en {path_for_message}"))
                .map_err(|e| format!("Error al exportar: {e}")),
            || {},
        );
    });
}

/// Dialogo de abrir backup (equivalente a _on_import).
fn on_import(btn: &gtk::Button, status: gtk::Label, busy: Rc<Cell<bool>>) {
    if busy.get() {
        set_status(&status, "Ya hay una operación de copia de seguridad en curso.");
        return;
    }
    let Some(window) = btn.root().and_downcast::<gtk::Window>() else {
        set_status(&status, "Error: no se pudo abrir el dialog (pagina sin root).");
        return;
    };

    let dialog = gtk::FileDialog::new();
    dialog.set_title("Seleccionar backup de ChurrOS");

    let filter = tar_filter();
    let filters = gio::ListStore::new::<gtk::FileFilter>();
    filters.append(&filter);
    dialog.set_filters(Some(&filters));
    dialog.set_default_filter(Some(&filter));

    let home = churros_services::home_dir();
    dialog.set_initial_folder(Some(&gio::File::for_path(&home)));

    let btn = btn.clone();
    dialog.open(Some(&window), None::<&gio::Cancellable>, move |result| {
        let Ok(file) = result else {
            return;
        };
        let Some(path) = file.path() else {
            return;
        };
        if !path.is_file() {
            set_status(&status, "El archivo seleccionado no existe o no es accesible.");
            return;
        }
        confirm_import(&btn, &path.to_string_lossy(), status, busy);
    });
}

/// Confirmacion de importacion (equivalente a _confirm_import).
fn confirm_import(btn: &gtk::Button, path: &str, status: gtk::Label, busy: Rc<Cell<bool>>) {
    let confirm = gtk::AlertDialog::builder()
        .message(
            "Esto reemplazara tu configuracion actual con la del archivo seleccionado. ¿Continuar?",
        )
        .modal(true)
        .buttons(["Cancelar", "Importar"])
        .build();

    let window = btn.root().and_downcast::<gtk::Window>();
    let path = path.to_string();
    let btn = btn.clone();

    confirm.choose(window.as_ref(), None::<&gio::Cancellable>, move |result| {
        let Ok(response) = result else {
            return;
        };
        if response != 1 {
            return;
        }

        run_backup_task(
            &btn,
            &status,
            &busy,
            "Importando backup…",
            move || BackupService::import_from(&path)
                .map(|_| "Configuración importada. Reinicia las apps para ver todos los cambios.".to_string())
                .map_err(|e| format!("Error al importar: {e}")),
            || {},
        );
    });
}

/// Confirmacion de restablecimiento (equivalente a _on_reset).
fn on_reset(btn: &gtk::Button, status: gtk::Label, busy: Rc<Cell<bool>>) {
    if busy.get() {
        set_status(&status, "Ya hay una operación de copia de seguridad en curso.");
        return;
    }
    let Some(parent) = btn.root().and_downcast::<gtk::Window>() else {
        set_status(&status, "Error: no se pudo abrir la confirmación de restablecimiento.");
        return;
    };

    let dialog = gtk::Window::builder()
        .transient_for(&parent)
        .modal(true)
        .resizable(false)
        .title("Restablecer")
        .default_width(520)
        .build();
    dialog.add_css_class("reset-confirm");
    if parent.has_css_class("light") {
        dialog.add_css_class("light");
    }

    let root = gtk::Box::new(gtk::Orientation::Vertical, 16);
    root.add_css_class("reset-confirm-surface");
    if parent.has_css_class("light") {
        root.add_css_class("light");
    }
    root.set_width_request(460);
    root.set_margin_top(28);
    root.set_margin_bottom(22);
    root.set_margin_start(28);
    root.set_margin_end(28);

    let heading = gtk::Label::new(Some("Restablecer a valores de fábrica"));
    heading.add_css_class("reset-heading");
    heading.set_wrap(true);
    heading.set_xalign(0.0);
    heading.set_max_width_chars(36);

    let body = gtk::Label::new(Some(
        "Se borraran tus ajustes personales (tema, wallpaper, tipografia, dotfiles de niri/foot/fuzzel/mako/waybar) y se restauraran los defaults de ChurrOS. ¿Continuar?",
    ));
    body.add_css_class("reset-body");
    body.set_wrap(true);
    body.set_wrap_mode(gtk::pango::WrapMode::WordChar);
    body.set_xalign(0.0);
    body.set_max_width_chars(48);

    let actions = gtk::Box::new(gtk::Orientation::Horizontal, 12);
    actions.set_halign(gtk::Align::End);
    actions.set_margin_top(12);

    let cancel = gtk::Button::with_label("Cancelar");
    let confirm = gtk::Button::with_label("Restablecer");
    confirm.add_css_class("destructive-action");
    actions.append(&cancel);
    actions.append(&confirm);

    root.append(&heading);
    root.append(&body);
    root.append(&actions);
    dialog.set_child(Some(&root));

    let dialog_cancel = dialog.clone();
    cancel.connect_clicked(move |_| {
        dialog_cancel.close();
    });

    let dialog_ok = dialog.clone();
    let status_for_reset = status.clone();
    let busy_for_reset = Rc::clone(&busy);
    confirm.connect_clicked(move |button| {
        dialog_ok.close();
        run_backup_task(
            button,
            &status_for_reset,
            &busy_for_reset,
            "Restableciendo ajustes…",
            || BackupService::reset_to_defaults_files()
                .map(|_| "Configuraciones restablecidas. Reinicia las apps para ver todos los cambios.".to_string())
                .map_err(|e| format!("Error al restablecer: {e}")),
            BackupService::apply_reset_runtime,
        );
    });

    dialog.present();
}

#[cfg(test)]
mod backup_path_tests {
    use super::zstd_backup_path;
    use std::path::Path;

    #[test]
    fn exported_backup_names_always_match_zstd_content() {
        assert_eq!(zstd_backup_path(Path::new("backup.tar")), Path::new("backup.tar.zst"));
        assert_eq!(zstd_backup_path(Path::new("backup.tar.gz")), Path::new("backup.tar.zst"));
        assert_eq!(zstd_backup_path(Path::new("backup.tar.zst")), Path::new("backup.tar.zst"));
        assert_eq!(zstd_backup_path(Path::new("backup.zip")), Path::new("backup.tar.zst"));
    }
}
