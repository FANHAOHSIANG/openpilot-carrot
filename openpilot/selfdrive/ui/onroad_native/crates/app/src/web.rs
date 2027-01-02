//! A single outstanding Web preview. The display thread never waits for the browser.
use std::sync::Mutex;

use raster::gles::Nv12Layout;

pub const LAYOUT: Nv12Layout = Nv12Layout { width: 536, height: 240, stride: 536, uv_offset: 536 * 240 };
const TIMEOUT: u64 = 350_000_000;

#[derive(Default)]
struct Slot {
    stamp: u64,
    bytes: Option<Vec<u8>>,
}

#[derive(Default)]
pub struct Preview(Mutex<Slot>);

impl Preview {
    // The lease timestamp is also a unique request id. Zero explicitly cancels a pending transfer.
    pub fn poll(&self, stamp: u64, out: &mut [u8], now: u64) -> bool {
        let Ok(mut slot) = self.0.lock() else { return false };
        if stamp == 0 || stamp > now || now - stamp >= TIMEOUT {
            *slot = Slot::default();
        } else if slot.stamp != stamp {
            *slot = Slot { stamp, bytes: None };
        } else if let Some(bytes) = slot.bytes.take() {
            slot.stamp = 0;
            if bytes.len() == out.len() {
                out.copy_from_slice(&bytes);
                return true;
            }
        }
        false
    }

    pub fn wanted(&self, now: u64) -> Option<u64> {
        let mut slot = self.0.try_lock().ok()?;
        if now.saturating_sub(slot.stamp) >= TIMEOUT && slot.stamp != 0 {
            *slot = Slot::default();
        }
        (slot.stamp != 0 && slot.bytes.is_none()).then_some(slot.stamp)
    }

    pub fn finish(&self, bytes: &[u8], stamp: u64) {
        if let Ok(mut slot) = self.0.try_lock()
            && stamp != 0
            && slot.stamp == stamp
            && slot.bytes.is_none()
            && bytes.len() == LAYOUT.bytes()
        {
            slot.bytes = Some(bytes.to_vec());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cancel_timeout_and_replacement_reject_late_web_frames() {
        let p = Preview::default();
        let mut out = vec![0; LAYOUT.bytes()];
        let image = vec![117; LAYOUT.bytes()];
        assert_eq!(p.wanted(1), None);
        assert!(!p.poll(2, &mut out, 2));
        assert_eq!(p.wanted(3), Some(2));
        p.poll(0, &mut [], 3);
        p.finish(&image, 2);
        assert_eq!(p.wanted(3), None);
        p.poll(4, &mut out, 4);
        p.finish(&image, 2);
        assert!(!p.poll(4, &mut out, 5));
        p.finish(&image, 4);
        assert!(p.poll(4, &mut out, 6));
        assert_eq!(out, image);
        assert_eq!(p.wanted(7), None);
        p.poll(8, &mut out, 8);
        p.finish(&image, 8);
        assert!(!p.poll(8, &mut out, TIMEOUT + 8));
        assert_eq!(p.wanted(TIMEOUT + 9), None);
    }
}
