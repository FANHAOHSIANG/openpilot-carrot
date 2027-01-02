//! 1221 display regression cases that may not occur in a short road recording.
mod driving;
use components::{Eye, Layers};
use model::{Alert, AlertSize, AlertStatus, Device, MacInset, PreHud};
use raster::cpu::Canvas;
use replay::studio::{Library, Studio, save_png};
use std::path::Path;

#[test]
fn tw_c4_pre_mac_and_takeover_priority() {
    let lib = Library::open(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/../../assets"))).unwrap();
    let camera = driving::camera(190, 80);
    let render = |case: &str, extra: bool, turn: bool, alert: bool| {
        let mut s = driving::drive(true, turn);
        if extra {
            s.pre = Some(PreHud { source: "AMAP", distance: 800, cap: 110, target: 65, progress: 42 });
            s.steering_source = Some("MODEL");
            let mut mac = MacInset::default();
            mac.points.push((2.0, 15.0, 0xffcc99));
            s.mac = Some(mac);
        }
        if alert {
            s.drive.alert = Some(Alert {
                text1: "請立即接管".into(),
                text2: "注意前方路況".into(),
                size: AlertSize::Full,
                status: AlertStatus::Critical,
                ..Alert::default()
            });
        }
        let mut studio = Studio::new(&lib, None, Device::C4, "zh-CHT").unwrap();
        for t in 0..24 {
            studio.compose(&s, t as f64 / 20.0, Some(Eye::Road), Layers::default());
        }
        let mut out = Canvas::default();
        studio.paint_cpu(Some(&camera), &mut out);
        assert_eq!(studio.missing(), 0);
        if let Some(dir) = std::env::var_os("HUD_PRIVATE_PREVIEWS") {
            save_png(&Path::new(&dir).join(format!("{case}.png")), &out).unwrap();
        }
        out.pixels
    };
    assert_ne!(render("pre", true, false, false), render("plain", false, false, false));
    assert_ne!(render("turn-pre", true, true, false), render("turn", false, true, false));
    assert!(render("alert-pre", true, false, true) == render("alert", false, false, true));
}
