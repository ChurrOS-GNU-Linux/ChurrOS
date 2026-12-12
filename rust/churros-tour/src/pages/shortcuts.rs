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
    use std::collections::HashMap;

    /// What a guide row says, and the configured bindings that must do it.
    type Expected = [(
        &'static str,
        &'static str,
        &'static [(&'static str, &'static str)],
    )];

    fn read_repo_file(path: &str) -> String {
        let full = format!("{}/../../{path}", env!("CARGO_MANIFEST_DIR"));
        std::fs::read_to_string(&full).unwrap_or_else(|error| panic!("{full}: {error}"))
    }

    /// Every binding of the `binds { }` block of a Niri config.kdl: key -> action
    /// (the body between braces, without the final `;`).
    fn niri_binds(config: &str) -> HashMap<String, String> {
        let start = config
            .find("\nbinds {\n")
            .expect("[tour-shortcuts-niri] config.kdl has a binds block");
        let block = &config[start + "\nbinds {\n".len()..];
        let block = &block[..block.find("\n}").expect("[tour-shortcuts-niri] binds block is closed")];
        let mut binds = HashMap::new();
        for line in block.lines().map(str::trim) {
            if line.is_empty() || line.starts_with("//") {
                continue;
            }
            let key = line.split_whitespace().next().unwrap_or_default();
            let (Some(open), Some(close)) = (line.find('{'), line.rfind('}')) else {
                panic!("[tour-shortcuts-niri] unexpected line in Niri binds: {line}");
            };
            let action = line[open + 1..close].trim().trim_end_matches(';').trim();
            let previous = binds.insert(key.to_string(), action.to_string());
            assert!(previous.is_none(), "[tour-shortcuts-niri] duplicate Niri binding: {key}");
        }
        binds
    }

    /// Every string property of xfce4-keyboard-shortcuts.xml, keyed by its
    /// path: `commands/custom/<name>` runs a command, `xfwm4/custom/<name>`
    /// is a window manager action. Comments are dropped first, so a
    /// commented-out shortcut is not taken as configured.
    fn xfce_binds(config: &str) -> HashMap<String, String> {
        let mut text = config.to_string();
        while let Some(open) = text.find("<!--") {
            let close = text[open..]
                .find("-->")
                .expect("[tour-shortcuts-xfce] XML comment is closed");
            text.replace_range(open..open + close + "-->".len(), "");
        }
        let mut path: Vec<String> = Vec::new();
        let mut binds = HashMap::new();
        for line in text.lines().map(str::trim) {
            if line.starts_with("</property>") {
                path.pop();
                continue;
            }
            let Some(rest) = line.strip_prefix("<property name=\"") else {
                continue;
            };
            let (name, rest) = rest
                .split_once('"')
                .expect("[tour-shortcuts-xfce] property name is quoted");
            if let Some((_, value)) = rest.split_once(" value=\"") {
                let value = value
                    .strip_suffix("\"/>")
                    .expect("[tour-shortcuts-xfce] one property per line");
                let key = format!("{}/{name}", path.join("/"));
                let previous = binds.insert(key.clone(), value.to_string());
                assert!(
                    previous.is_none(),
                    "[tour-shortcuts-xfce] duplicate XFCE shortcut: {key}"
                );
            } else if !rest.ends_with("/>") {
                path.push(name.to_string());
            }
        }
        assert!(path.is_empty(), "[tour-shortcuts-xfce] unbalanced <property>");
        binds
    }

    /// The guide shows exactly the expected rows, in order, and each row's
    /// keys are configured with the action its description promises.
    fn assert_guide_matches(
        tag: &str,
        entries: &[(&str, &str)],
        expected: &Expected,
        binds: &HashMap<String, String>,
    ) {
        for (keys, description) in entries {
            let row = expected.iter().find(|(shown, _, _)| shown == keys);
            let Some((_, wanted, _)) = row else {
                panic!("[{tag}] guide entry has no checked binding: {keys}");
            };
            assert_eq!(
                description, wanted,
                "[{tag}] guide describes {keys} with the wrong action"
            );
        }
        for (shown, _, configured) in expected {
            assert!(
                entries.iter().any(|(keys, _)| keys == shown),
                "[{tag}] missing guide entry: {shown}"
            );
            for (key, action) in *configured {
                let actual = binds.get(*key).map(String::as_str);
                assert_eq!(
                    actual,
                    Some(*action),
                    "[{tag}] {shown}: {key} must run `{action}`, the configuration has {actual:?}"
                );
            }
        }
        let shown: Vec<&str> = entries.iter().map(|(keys, _)| *keys).collect();
        let wanted: Vec<&str> = expected.iter().map(|(keys, _, _)| *keys).collect();
        assert_eq!(
            shown, wanted,
            "[{tag}] guide rows are not in the checked order"
        );
    }

    #[test]
    fn niri_shortcut_guide_matches_the_shipped_configuration() {
        let (_, _, entries) = shortcuts_for_edition("niri");
        let binds = niri_binds(&read_repo_file(
            "archiso/airootfs/etc/skel/.config/niri/config.kdl",
        ));
        const EXPECTED: &Expected = &[
            (
                "Super + Return",
                "Abrir la terminal (Foot)",
                &[("Mod+Return", "spawn \"foot\"")],
            ),
            (
                "Super + Q",
                "Cerrar la ventana actual",
                &[("Mod+Q", "close-window")],
            ),
            (
                "Super + Space",
                "Abrir el lanzador de aplicaciones",
                &[(
                    "Mod+Space",
                    "spawn-sh \"noctalia msg panel-toggle launcher\"",
                )],
            ),
            (
                "Super + Shift + Space",
                "Abrir Fuzzel (lanzador alternativo)",
                &[("Mod+Shift+Space", "spawn \"fuzzel\"")],
            ),
            (
                "Super + P",
                "Abrir Ajustes",
                &[("Mod+P", "spawn \"churros-settings\"")],
            ),
            (
                "Super + C",
                "Abrir el centro de control",
                &[(
                    "Mod+C",
                    "spawn-sh \"noctalia msg panel-toggle control-center\"",
                )],
            ),
            (
                "Super + Shift + F",
                "Alternar pantalla completa",
                &[("Mod+Shift+F", "fullscreen-window")],
            ),
            (
                "Super + Shift + /",
                "Mostrar todos los atajos",
                &[("Mod+Shift+Slash", "show-hotkey-overlay")],
            ),
            (
                "Super + Flechas",
                "Mover el foco entre columnas y ventanas",
                &[
                    ("Mod+Left", "focus-column-left"),
                    ("Mod+Right", "focus-column-right"),
                    ("Mod+Up", "focus-window-up"),
                    ("Mod+Down", "focus-window-down"),
                ],
            ),
            (
                "Super + Shift + Flechas",
                "Mover la columna o ventana",
                &[
                    ("Mod+Shift+Left", "move-column-left"),
                    ("Mod+Shift+Right", "move-column-right"),
                    ("Mod+Shift+Up", "move-window-up"),
                    ("Mod+Shift+Down", "move-window-down"),
                ],
            ),
        ];
        assert_guide_matches("tour-shortcuts-niri", entries, EXPECTED, &binds);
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
        let binds = xfce_binds(&read_repo_file(
            "archiso/airootfs/etc/skel/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-keyboard-shortcuts.xml",
        ));
        const EXPECTED: &Expected = &[
            (
                "Super",
                "Abrir el menú de aplicaciones",
                &[("commands/custom/Super_L", "xfce4-popup-whiskermenu")],
            ),
            (
                "Super + T",
                "Abrir la terminal",
                &[("commands/custom/&lt;Super&gt;t", "xfce4-terminal")],
            ),
            (
                "Super + Q",
                "Cerrar la ventana actual",
                &[("xfwm4/custom/&lt;Super&gt;q", "close_window_key")],
            ),
            (
                "Alt + Tab",
                "Cambiar de ventana",
                &[("xfwm4/custom/&lt;Alt&gt;Tab", "cycle_windows_key")],
            ),
            (
                "Super + L",
                "Bloquear la pantalla",
                &[("commands/custom/&lt;Super&gt;l", "xflock4")],
            ),
            (
                "Super + I",
                "Abrir Ajustes",
                &[("commands/custom/&lt;Super&gt;i", "churros-settings")],
            ),
            (
                "Super + C",
                "Abrir el centro de control",
                &[("commands/custom/&lt;Super&gt;c", "churros-control-center")],
            ),
        ];
        assert_guide_matches("tour-shortcuts-xfce", entries, EXPECTED, &binds);
        // A key grabbed in both custom sections clashes: XFCE would not
        // reliably run the action the guide promises.
        for (shown, _, configured) in EXPECTED {
            for (key, _) in *configured {
                let name = key.rsplit_once("/custom/").expect("section path").1;
                let sections: Vec<&String> = binds
                    .keys()
                    .filter(|other| other.rsplit_once("/custom/").is_some_and(|(_, n)| n == name))
                    .collect();
                assert_eq!(
                    sections.len(),
                    1,
                    "[tour-shortcuts-xfce] {shown} is bound in more than one section: {sections:?}"
                );
            }
        }
        assert_eq!(
            shortcuts_for_edition("server"),
            shortcuts_for_edition("xfce"),
            "[tour-shortcuts-xfce] the server edition runs XFCE and must show its guide"
        );
    }
}
