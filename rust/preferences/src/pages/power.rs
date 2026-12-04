// ==========================================
// PowerPage — energía (perfil, batería, pantalla, suspensión)
// (equivalente a pages/power.py)
// ==========================================


use crate::widgets::group::Group;
use crate::widgets::navigation_row;
use crate::widgets::page::Page;

pub fn build(navigator: gtk::Stack) -> Page {
    let page = Page::new(
        Some(navigator.clone()),
        "Energía",
        Some("Ajusta consumo, pantalla y suspensión"),
        None,
    );

    // ============ Perfil ============
    let mut profile = Group::new("Perfil de energía");

    profile.add(&navigation_row::new(
        navigator.clone(),
        "Modo de energía",
        "power.svg",
        "power-profile",
        Some("Balanceado, ahorro o rendimiento"),
    ));

    page.add(profile.widget());

    // ============ Batería ============
    let mut battery = Group::new("Batería");

    battery.add(&navigation_row::new(
        navigator.clone(),
        "Estado de la batería",
        "power.svg",
        "battery",
        Some("Información sobre la batería"),
    ));

    page.add(battery.widget());

    // ============ Pantalla ============
    let mut display = Group::new("Pantalla");

    display.add(&navigation_row::new(
        navigator.clone(),
        "Apagar pantalla",
        "power.svg",
        "display-timeout",
        Some("Tiempo de espera de la pantalla"),
    ));

    page.add(display.widget());

    // ============ Suspensión ============
    let mut suspend = Group::new("Suspensión");

    suspend.add(&navigation_row::new(
        navigator.clone(),
        "Suspensión y tapa",
        "power.svg",
        "sleep",
        Some("Elige cuándo suspender y qué hacer al cerrar la tapa"),
    ));

    page.add(suspend.widget());

    page
}
