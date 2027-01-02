//! Play private, decompressed segment.rlog + segment.qcamera.ts pairs. No network or publishers.
use components::{Eye, Layers};
use ingest::{
    Service, SnapshotBuilder,
    rlog::{self, Events},
};
use model::Device;
use platform::egl::Offscreen;
use raster::cpu::Canvas;
use replay::{
    Result, Video,
    studio::{Difference, Library, Studio, save_png},
};
use std::{fs, path::Path, rc::Rc};

fn main() -> Result<()> {
    let library = Library::open(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/../../assets")))?;
    let gl = Rc::new(Offscreen::new()?);
    let paths: Vec<_> = std::env::args().skip(1).collect();
    assert!(!paths.is_empty(), "supply decompressed rlogs");
    for (segment, path) in paths.iter().enumerate() {
        let bytes = fs::read(path)?;
        let mut events = Events::new(&bytes).collect::<std::result::Result<Vec<_>, _>>()?;
        events.sort_by_key(|e| e.logged_ns);
        let mut builder = SnapshotBuilder::new();
        let inputs = builder.inputs_mut();
        inputs.device = Device::C4;
        // loggerd reuses the same initData in each segment. Anchor it to monotonic time.
        let mut epoch_ns = 0;
        if let Some((init, at)) =
            events.iter().find_map(|e| rlog::start(e.bytes).map(|init| (init, e.logged_ns)))
        {
            epoch_ns = init.wall_ns.saturating_sub(at);
            inputs.files = init.files;
        }
        let start = events
            .iter()
            .find(|e| e.service == Some(Service::RoadCameraState))
            .ok_or("missing camera timing")?
            .logged_ns;
        let mut waiting = events.iter().peekable();
        let mut studio = Studio::new(&library, Some(&gl), Device::C4, "zh-CHT")?;
        let mut cpu = Canvas::default();
        let mut gpu = Canvas::default();
        let (mut count, mut checked, mut onroad, mut bsd, mut stopped, mut messages) = (0, 0, 0, 0, 0, 0);
        let (mut pre, mut source) = (0, 0);
        let mut high = 0.0_f32;
        for (i, image) in Video::open(Path::new(path).with_extension("qcamera.ts"))?.enumerate() {
            let image = image?;
            // Preview video is 20 fps. Use receipt time, with no future data.
            let now = start + i as u64 * 50_000_000;
            while let Some(e) = waiting.next_if(|e| e.logged_ns <= now) {
                if let Some(service) = e.service {
                    builder.apply(service, e.bytes, e.logged_ns)?;
                    messages += 1;
                }
            }
            let clock = &mut builder.inputs_mut().files.clock;
            let local = (epoch_ns + now) / 1_000_000_000 + 8 * 3600;
            clock.hour = ((local / 3600) % 24) as u8;
            clock.minute = ((local / 60) % 60) as u8;
            let s = builder.snapshot(now);
            pre += usize::from(s.pre.is_some());
            source += usize::from(s.steering_source.is_some());
            assert!(s.car.speed_kph.is_finite() && s.car.speed_kph >= 0.);
            high = high.max(s.car.speed_kph);
            onroad += usize::from(s.drive.started);
            let blind = s.car.blindspot.left.any() || s.car.blindspot.right.any();
            bsd += usize::from(blind);
            stopped += usize::from(s.drive.started && !s.car.lost && s.car.speed_kph < 0.1);
            studio.compose(s, i as f64 / 20., Some(Eye::Road), Layers::default());
            studio.paint_cpu(Some(&image), &mut cpu);
            assert_eq!((cpu.width, cpu.height), (536, 240));
            assert!(cpu.pixels.iter().any(|px| px[0] > 30 || px[1] > 30 || px[2] > 30));
            assert_eq!(studio.missing(), 0);
            if blind
                && bsd == 10
                && let Some(dest) = std::env::var_os("HUD_PRIVATE_PREVIEWS")
            {
                save_png(&Path::new(&dest).join(format!("{}-bsd.png", segment + 1)), &cpu)?;
            }
            if i % 100 == 50 {
                assert!(studio.paint_gpu(Some(&image), &mut gpu)?);
                let diff = Difference::between(&cpu, &gpu);
                assert!(diff.is_small(), "frame {i}, mean {} far {}", diff.mean, diff.far);
                checked += 1;
                if let Some(dest) = std::env::var_os("HUD_PRIVATE_PREVIEWS") {
                    save_png(&Path::new(&dest).join(format!("{}-{i}.png", segment + 1)), &cpu)?;
                }
            }
            count += 1;
        }
        assert!(count > 0 && onroad > 0 && checked > 0 && messages > 0);
        println!(
            "segment={} frames={count} driving={onroad} checked={checked} messages={messages} stopped={stopped} bsd={bsd} max_kph={high:.1} pre={pre} source={source}",
            segment + 1
        );
    }
    Ok(())
}
