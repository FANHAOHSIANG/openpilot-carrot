//! Read only the local, already paired JetLink receiver's bounded display file.
use model::MacInset;
use serde_json::Value;

pub(super) fn parse(record: &Value, now: f64, light: bool) -> Option<MacInset> {
    let [stamp, id, payload] = record.as_array()?.as_slice() else { return None };
    id.as_u64()?;
    let stamp = stamp.as_f64()?;
    if !(0.0..0.75).contains(&(now - stamp)) {
        return None;
    }
    let mut inset = MacInset { stamp, light, ..Default::default() };
    let points = if let Some(obj) = payload.as_object() {
        if obj.len() != 2 {
            return None;
        }
        surface(obj.get("v")?.as_str()?, &mut inset)?;
        obj.get("p")?.as_array()?
    } else {
        payload.as_array()?
    };
    for item in points {
        let [kind, x, y] = item.as_array()?.as_slice() else { return None };
        let (x, y) = (x.as_f64()?, y.as_f64()?);
        if x.abs() > 12.0 || !(1.0..=60.0).contains(&y) {
            return None;
        }
        let color = match kind.as_str()? {
            "person" | "bicycle" | "motorcycle" => 0xffd47a,
            "cone" => 0xff923e,
            "crosswalk" => 0xffffff,
            "car" | "bus" | "truck" => 0x4ac6ee,
            _ => return None,
        };
        inset.points.try_push((x as f32, y as f32, color)).ok()?;
    }
    Some(inset)
}

// scene_cells.pack_surface: two counts followed by three-byte cells and six i16 values per span.
fn surface(s: &str, out: &mut MacInset) -> Option<()> {
    if s.is_empty() {
        return Some(());
    }
    if s.len() > 420 || !s.len().is_multiple_of(4) {
        return None;
    }
    let mut data = Vec::with_capacity(315);
    let mut acc = 0_u32;
    let mut bits = 0;
    let raw = s.trim_end_matches('=');
    if s.len() - raw.len() > 2 || raw.len() % 4 == 1 {
        return None;
    }
    for b in raw.bytes() {
        let v = match b {
            b'A'..=b'Z' => b - b'A',
            b'a'..=b'z' => b - b'a' + 26,
            b'0'..=b'9' => b - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => return None,
        };
        acc = (acc << 6) | u32::from(v);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            data.push((acc >> bits) as u8);
        }
    }
    let (n, m) = (usize::from(*data.first()?), usize::from(*data.get(1)?));
    if n > 72 || m > 8 || data.len() != 2 + 3 * n + 12 * m {
        return None;
    }
    let (cells, spans) = data[2..].split_at(3 * n);
    for c in cells.chunks_exact(3) {
        let x = c[0] as i8;
        if !(-17..=17).contains(&x) || !(2..=45).contains(&c[1]) || c[2] > 6 {
            return None;
        }
        out.cells.push((x, c[1], c[2]));
    }
    for span in spans.chunks_exact(12) {
        let v: [f32; 6] =
            std::array::from_fn(|i| f32::from(i16::from_be_bytes([span[i * 2], span[i * 2 + 1]])) / 10.0);
        for pt in v.chunks_exact(3) {
            if pt[0].abs() > 17.0 || !(2.0..=45.0).contains(&pt[1]) || !(-0.7..=6.0).contains(&pt[2]) {
                return None;
            }
        }
        if (0..3).map(|i| (v[i] - v[i + 3]).powi(2)).sum::<f32>() > 81.0 {
            return None;
        }
        out.spans.push([v[0], v[1], v[3], v[4]]);
    }
    Some(())
}

#[test]
fn local_scene_expires_and_rejects_out_of_bounds_geometry() {
    let scene = serde_json::json!([10,1,{"p":[["car",2,15]],"v":"AQAAAgA="}]);
    let view = parse(&scene, 10.1, false).unwrap();
    assert_eq!(view.cells.as_slice(), &[(0, 2, 0)]);
    assert_eq!(view.points.len(), 1);
    assert!(parse(&scene, 10.75, false).is_none());
    assert!(parse(&scene, 9.9, false).is_none());
    assert!(parse(&serde_json::json!([10, 1, [["car", 22, 15]]]), 10.1, false).is_none());
    assert!(parse(&serde_json::json!([10,1,{"p":[],"v":"////"}]), 10.1, false).is_none());
}
