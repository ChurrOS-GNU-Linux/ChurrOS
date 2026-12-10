use gtk::prelude::*;

fn shortcuts_for_edition(edition: &str) -> (&'static str, &'static str, &'static [(&'static str, &'static str)]) {
    const XFCE: &[(&str, &str)] = &[
        ("Super", "Abrir el menú de aplicaciones"),
        ("Super + T", "Abrir la terminal"),
        ("Super + Q", "Cerrar la ventana actual"),
        ("Alt + Tab", "Cambiar de ventana"),
        ("Super + L", "Bloquear la pantalla"),
        ("Super + I", "Abrir Ajustes"),
        ("Super + C", "Abrir el centro de control"),
    ];
    const NIRI: &[(&str, &str)] = &[
        ("Super + Return", "Abrir la terminal (Foot)"),
        ("Super + Q", "Cerrar la ventana actual"),
        ("Super + Space", "Abrir el lanzador de aplicaciones"),
        ("Super + Shift + Space", "Abrir Fuzzel (lanzador alternativo)"),
        ("Super + P", "Abrir Ajustes"),
        ("Super + C", "Abrir el centro de control"),
        ("Super + Shift + F", "Alternar pantalla completa"),
        ("Super + Shift + /", "Mostrar todos los atajos"),
        ("Super + Flechas", "Mover el foco entre columnas y ventanas"),
        ("Super + Shift + Flechas", "Mover la columna o ventana"),
    ];

    if edition == "xfce" || edition == "server" {
        (
            "Atajos de teclado (XFCE)",
            "Puedes usar estos atajos o abrir el menú de aplicaciones para encontrar lo que necesitas:",
            XFCE,
        )
    } else {
        (
            "Atajos de teclado (Niri)",
            "ChurrOS se puede manejar con teclado. Super es la tecla Windows o Command según tu teclado. También puedes ver la lista completa con el último atajo:",
            NIRI,
        )
    }
}

pub fn build() -> gtk::Box {
    let container = gtk::Box::new(gtk::Orientation::Vertical, 10);
    container.set_valign(gtk::Align::Center);
    container.set_halign(gtk::Align::Center);

    let edition = churros_services::version::edition();
    let (title, description, shortcuts) = shortcuts_for_edition(&edition);

    let title_label = gtk::Label::new(Some(title));
    title_label.add_css_class("page-title");
    title_label.set_halign(gtk::Align::Center);

    let subtitle = gtk::Label::new(Some(description));
    subtitle.add_css_class("page-subtitle");
    subtitle.set_halign(gtk::Align::Center);
    subtitle.set_wrap(true);
    subtitle.set_justify(gtk::Justification::Center);

    let listbox = gtk::ListBox::new();
    listbox.add_css_class("boxed-list");
    listbox.set_margin_start(32);
    listbox.set_margin_end(32);
    listbox.set_selection_mode(gtk::SelectionMode::None);

    for (keys, action) in shortcuts {
        let row = gtk::ListBoxRow::new();
        row.set_activatable(false);
        row.set_selectable(false);
        row.add_css_class("shortcut-row");

        let row_box = gtk::Box::new(gtk::Orientation::Horizontal, 16);
        row_box.set_margin_top(8);
        row_box.set_margin_bottom(8);
        row_box.set_margin_start(16);
        row_box.set_margin_end(16);

        let action_lbl = gtk::Label::new(Some(action));
        action_lbl.set_halign(gtk::Align::Start);
        action_lbl.set_hexpand(true);
        action_lbl.set_wrap(true);
        action_lbl.add_css_class("shortcut-action");

        let keys_lbl = gtk::Label::new(Some(keys));
        keys_lbl.set_halign(gtk::Align::End);
        keys_lbl.set_selectable(true);
        keys_lbl.add_css_class("shortcut-keys");

        row_box.append(&action_lbl);
        row_box.append(&keys_lbl);
        row.set_child(Some(&row_box));
        listbox.append(&row);
    }

    container.append(&title_label);
    container.append(&subtitle);
    container.append(&listbox);

    container
}

#[cfg(test)]
mod tests {
    use super::shortcuts_for_edition;

    #[test]
    fn niri_shortcut_guide_matches_the_shipped_configuration() {
        let (_, _, entries) = shortcuts_for_edition("niri");
        let config = std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../archiso/airootfs/etc/skel/.config/niri/config.kdl"
        ))
        .expect("Niri config is part of the repository");
        let mappings = [
            ("Super + Return", "Mod+Return"),
            ("Super + Space", "Mod+Space"),
            ("Super + Shift + Space", "Mod+Shift+Space"),
            ("Super + P", "Mod+P"),
            ("Super + C", "Mod+C"),
            ("Super + Shift + F", "Mod+Shift+F"),
            ("Super + Shift + /", "Mod+Shift+Slash"),
        ];
        for (shown, configured) in mappings {
            assert!(
                entries.iter().any(|(keys, _)| *keys == shown),
                "[tour-shortcuts-niri] missing guide entry: {shown}"
            );
            assert!(
                config.contains(configured),
                "[tour-shortcuts-niri] guide shortcut is not configured: {configured}"
            );
        }
        assert!(
            !entries.iter().any(|(keys, _)| *keys == "Super + D"),
            "[tour-shortcuts-niri] Super + D is not bound in Niri"
        );
        assert!(
            !entries.iter().any(|(keys, _)| *keys == "Super + F"),
            "[tour-shortcuts-niri] Super + F maximizes the column, it is not fullscreen"
        );
    }

    #[test]
    fn xfce_shortcut_guide_matches_the_shipped_configuration() {
        let (_, _, entries) = shortcuts_for_edition("xfce");
        let config = std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../archiso/airootfs/etc/skel/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-keyboard-shortcuts.xml"
        ))
        .expect("XFCE keyboard configuration is part of the repository");
        for (shown, configured) in [
            ("Super", "Super_L"),
            ("Super + T", "&lt;Super&gt;t"),
            ("Super + Q", "&lt;Super&gt;q"),
            ("Super + L", "&lt;Super&gt;l"),
            ("Super + I", "&lt;Super&gt;i"),
            ("Super + C", "&lt;Super&gt;c"),
        ] {
            assert!(
                entries.iter().any(|(keys, _)| *keys == shown),
                "[tour-shortcuts-xfce] missing guide entry: {shown}"
            );
            assert!(
                config.contains(configured),
                "[tour-shortcuts-xfce] guide shortcut is not configured: {configured}"
            );
        }
    }
}
