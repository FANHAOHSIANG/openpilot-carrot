//! C4 536 × 240 전체 화면. 왼쪽 476 은 도로와 글자, 오른쪽 60 은 기존 UI 와 같은 열이다.

use arrayvec::ArrayVec;
use scene::{Painter, Rect, Scene};

use super::{Frame, road};
use crate::layout::{Layout, Memory};
use crate::tokens::font::weight;
use crate::tokens::phase_label;
use crate::{Layer, Ui, drive, guide, road as on_road, safety, status};

#[derive(Default)]
pub(super) struct Parts {
    road: road::Parts,
    /// 지난 화면의 앞차 자리. 주행 상태 문구가 덮을 자리를 미리 비우는 데 쓴다
    lead: Option<on_road::lead_box::LeadPlace>,
    side_light: safety::side_light::SideLight,
    carrot_mark: drive::carrot_mark::CarrotMark,
    device_status: status::device_status::DeviceStatus,
    link_status: status::link_status::LinkStatus,
    compute_badge: status::compute_badge::ComputeBadge,
    plot: status::plot::Plot,
    speed_limit: guide::speed_limit::SpeedLimit,
    set_speed: drive::set_speed::SetSpeed,
    speed_reason: drive::speed_reason::SpeedReason,
    gap_bar: drive::gap_bar::GapBar,
    turn_guide: guide::turn_guide::TurnGuide,
    pub side_column: status::side_column::SideColumn,
}

/// `ShowModelView`: 영상과 도로 표시를 그릴지. `mici/onroad/augmented_road_view.py` `_road_view_mode`
fn view_parts(mode: i32) -> (bool, bool) {
    (matches!(mode, 0 | 1), matches!(mode, 0 | 2))
}

type Areas = ArrayVec<Rect, 12>;

/// 알림 카드에 자리를 다 내준 것은 그리지 않는다
const GONE: f32 = 0.01;

/// 도로 그림을 덜어낼 글자 자리.
fn hud_areas(ui: &Ui<'_>, layout: &Layout, lead: Option<&on_road::lead_box::LeadPlace>) -> Areas {
    let (width, height) = (ui.width(), ui.height());
    let mut areas = Areas::new();
    // 디버그 그래프는 넣지 않는다. 가까운 앞차 박스와 겹치면 박스까지 옅어진다.
    areas.extend(layout.speed.areas(ui));
    let navigation = &ui.now.navigation;
    if navigation.turn.as_ref().is_some_and(|turn| turn.turn_distance > 0.0) {
        areas.push(Rect::new(width - 140.0, height - 104.0, 180.0, 150.0));
    }
    if let Some((text, _)) = on_road::phase_label::resolve(ui) {
        let (x, size) = (on_road::phase_label::center_x(ui, lead), phase_label::C4.size);
        let w = ui.text_width(text, size, weight::VALUE) + 16.0;
        areas.push(Rect::new(x - w / 2.0, phase_label::c4::Y - size, w, size * 1.2));
    }
    areas
}

impl Parts {
    pub fn draw(&mut self, ui: &Ui<'_>, frame: &Frame<'_>, memory: &mut Memory, scene: &mut Scene) {
        let has = |layer| frame.layers.has(layer);
        if ui.now.drive.started {
            self.draw_body(ui, frame, memory, scene);
        } else if has(Layer::Standby) {
            status::standby::draw(ui, &mut Painter::new(scene));
        }
        if has(Layer::SideColumn) {
            self.side_column.draw(ui, &mut Painter::new(scene));
        }
    }

    fn draw_body(&mut self, ui: &Ui<'_>, frame: &Frame<'_>, memory: &mut Memory, scene: &mut Scene) {
        let has = |layer| frame.layers.has(layer);
        self.plot.follow(ui);
        let layout = Layout::new(ui, memory);
        let projection = on_road::projection(ui, frame.eye(ui.device));
        let (video, road) = view_parts(ui.now.settings.show_model_view);
        let visible = !ui.now.shell.hide_road;
        if visible && video {
            self.road.draw_camera(ui, frame, &projection, &mut Painter::new(scene));
        }
        // 속도 이유는 원래 크기로 두고 그 위에 앞차를 그린다.
        let upper = 1.0 - layout.cards.above;
        if has(Layer::SpeedReason) && upper > GONE {
            self.speed_reason.draw(ui, &layout.speed, &mut Painter::new(scene).faded(upper));
        }
        self.lead = if visible && road {
            let areas =
                if frame.layers.picked { Areas::new() } else { hud_areas(ui, &layout, self.lead.as_ref()) };
            self.road.draw(ui, frame, &layout, projection, &areas, scene)
        } else {
            None
        };
        let p = &mut Painter::new(scene);
        let whole = 1.0 - layout.cards.full;
        if has(Layer::SideLight) && whole > GONE {
            self.side_light.draw(ui, &mut p.faded(whole));
        }
        if has(Layer::Alert) {
            safety::alert::draw_under(ui, &layout.cards, p);
        }
        // 큰 카드가 뜨면 위쪽 절반이 비킨다. 속도, 주행 모드, 차간 단계, 회전 안내는 남는다.
        if upper > GONE {
            self.draw_upper(ui, frame, &layout, &mut p.faded(upper));
        }
        // 두 줄로 길어진 드문 경고에만 속도도 비킨다.
        let speed = 1.0 - layout.cards.deep;
        if has(Layer::Speed) && speed > GONE {
            drive::speed::draw(ui, &layout.speed, &mut p.faded(speed));
        }
        if has(Layer::DriveMode) {
            drive::drive_mode::draw(ui, &layout.speed, p);
        }
        if has(Layer::GapBar) {
            self.gap_bar.draw(ui, &layout.speed, p);
        }
        if has(Layer::DriveMode)
            && !frame.layers.picked
            && ui.now.drive.alert.is_none()
            && !layout.speed.is_reason_covered
            && upper > 0.99
        {
            mac_inset(ui, p);
            let block = &layout.speed;
            let x = block.gap.as_ref().map_or(block.mode.right(), |g| g.rect.right()) + 8.0;
            let source = ui.now.steering_source.unwrap_or("--");
            let w = ui.text_width(source, 14.0, weight::TEXT);
            if x + w < 275.0 {
                ui.text(p, source, x, block.mode.y, crate::Look::text(14.0, scene::Rgba::hex(0x98defe)));
            }
        }
        if has(Layer::TurnGuide) {
            self.turn_guide.draw(ui, &layout, p);
        }
        if has(Layer::AutoSignal) {
            safety::auto_signal::draw(ui, &memory.cards, p);
        }
        if has(Layer::Alert) {
            safety::alert::draw(ui, &memory.cards, p);
        }
    }

    fn draw_upper(&mut self, ui: &Ui<'_>, frame: &Frame<'_>, layout: &Layout, p: &mut Painter<'_>) {
        let has = |layer| frame.layers.has(layer);
        if has(Layer::CarrotMark) {
            self.carrot_mark.draw(ui, p);
        }
        if has(Layer::Clock) {
            status::clock::draw(ui, p);
        }
        if has(Layer::DeviceStatus) {
            self.device_status.draw(ui, layout, p);
        }
        if has(Layer::ComputeBadge) {
            self.compute_badge.draw(ui, layout, p);
        }
        if has(Layer::LinkStatus) {
            self.link_status.draw(ui, layout, p);
        }
        if has(Layer::Plot) {
            self.plot.draw(ui, layout, p);
        }
        if has(Layer::SpeedLimit) {
            self.speed_limit.draw(ui, layout, p);
        }
        // 바뀐 순간의 빛이 옆의 글자를 덮지 않게 현재속도보다 먼저 그린다.
        if has(Layer::SetSpeed) {
            self.set_speed.draw(ui, &layout.speed, p);
        }
        if has(Layer::PhaseLabel) {
            on_road::phase_label::draw_on_screen(ui, self.lead.as_ref(), p);
        }
        if has(Layer::DriverMonitor) {
            safety::driver_monitor::draw(ui, layout, p);
        }
    }
}

fn mac_inset(ui: &Ui<'_>, p: &mut Painter<'_>) {
    use scene::{Point, Rgba};
    let Some(view) = &ui.now.mac else { return };
    if (view.points.is_empty() && view.cells.is_empty() && view.spans.is_empty())
        || ui.now.navigation.turn.is_some()
        || ui.now.navigation.lanes.is_some()
        || ui.now.plot.is_some()
        || ui.now.car.blindspot.right.any()
        || ui.now.shell.hide_road
    {
        return;
    }
    let ink = Rgba::hex(if view.light { 0x1c3655 } else { 0xb2e5f2 });
    let panel = Rgba::hex(if view.light { 0xecf0f5 } else { 0x081421 });
    p.fill_rounded(Rect::new(385., 112., 84., 74.), 7., panel.alpha(0.86));
    ui.text(p, "M4", 394., 127., crate::Look::value(13., ink));
    let project = |x: f32, y: f32| {
        let depth = 1. - (y / 60.).powf(0.55);
        Point::new(427. + (x * (1.1 + 1.8 * depth)).clamp(-38., 38.), 135. + depth * 41.)
    };
    for &(x, y, h) in &view.cells {
        p.fill_circle(
            project(f32::from(x) + 0.5, f32::from(y) + 0.5),
            1.,
            Rgba::hex(0x16d6ec).alpha(if h > 0 { 0.9 } else { 0.4 }),
        );
    }
    for &[x, y, u, v] in &view.spans {
        for i in 0..=10 {
            let t = i as f32 * 0.1;
            p.fill_circle(project(x + t * (u - x), y + t * (v - y)), 1., Rgba::hex(0xbe91f8));
        }
    }
    p.fill_rect(Rect::new(424., 177., 7., 6.), ink);
    for &(x, y, c) in &view.points {
        p.fill_circle(project(x, y), 4. - y / 30., Rgba::hex(c));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Layers;
    use crate::road::Eye;
    use crate::screen::Screen;
    use crate::ui::testing::fonts;
    use model::{Device, Line, Point3, UiSnapshot};

    #[test]
    fn section_keeps_its_size_and_the_lead_is_painted_over_it() {
        use model::{Lead, SpeedOverride, SpeedOverrideKind};
        use scene::Item;

        let fonts = fonts();
        let mut now = UiSnapshot::default();
        (now.drive.started, now.drive.engaged) = (true, true);
        now.car.speed_kph = 93.0;
        now.car.set_speed_kph = Some(111.0);
        now.navigation.speed_override = Some(SpeedOverride {
            label: "section".into(),
            speed_kph: Some(110.0),
            kind: SpeedOverrideKind::Slowdown,
        });
        now.road.path = (0..33).map(|i| Point3 { x: i as f32 * 3.0, y: 0.0, z: 0.0 }).collect();
        let layers = Layers::only([Layer::SpeedReason, Layer::LeadBox]);
        for distance in [58.0, 9.5] {
            now.road.lead = Some(Lead { distance, ..Lead::default() });
            for mode in [0, 1, 2, 3] {
                now.settings.show_model_view = mode;
                let frame = Frame { snapshot: &now, time: 1.0, video: None, layers };
                let mut scene = Scene::default();
                Screen::new(Device::C4, "ko").compose(frame, &fonts, &mut scene);
                let mut items = scene.items.iter();
                let size = items.find_map(|item| match item {
                    Item::Text(text) => Some(text.size),
                    _ => None,
                });
                assert_eq!(size, Some(crate::tokens::speed_reason::C4.size));
                let frame_after_text = items.any(|item| matches!(item, Item::Mesh(_) | Item::Shape(_)));
                assert_eq!(frame_after_text, view_parts(mode).1);
            }
        }
    }

    #[test]
    fn the_view_setting_drops_the_video_or_the_road() {
        let fonts = fonts();
        let mut now = UiSnapshot::default();
        now.drive.started = true;
        let line: Line = (0..33).map(|i| Point3 { x: i as f32 * 3.0, y: 0.0, z: 1.2 }).collect();
        now.road.path = line;
        let mut drawn = |mode| {
            now.settings.show_model_view = mode;
            let mut scene = Scene::default();
            let frame =
                Frame { snapshot: &now, time: 1.0, video: Some(Eye::Road), layers: Layers::default() };
            Screen::new(Device::C4, "ko").compose(frame, &fonts, &mut scene);
            (scene.camera.is_some(), scene.vertices.len())
        };
        let [both, video, road, none] = [0, 1, 2, 3].map(&mut drawn);
        assert_eq!([both.0, video.0, road.0, none.0], [true, true, false, false]);
        assert!(both.1 > video.1 && road.1 > none.1, "{both:?} {video:?} {road:?} {none:?}");
    }
}
