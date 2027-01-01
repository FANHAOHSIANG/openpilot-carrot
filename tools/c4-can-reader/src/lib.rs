//! Receive-only bridge. All output objects own their data, even after the
//! incoming message buffer is recycled by the messaging layer.
#![deny(unsafe_code)]
use pyo3::{
    exceptions::PyValueError,
    prelude::*,
    types::{PyBytes, PyList},
};
#[allow(unsafe_code)] pub mod log_capnp { include!(concat!(env!("OUT_DIR"), "/log_capnp.rs")); }
#[allow(unsafe_code)] pub mod car_capnp { include!(concat!(env!("OUT_DIR"), "/car_capnp.rs")); }
#[allow(unsafe_code)] pub mod custom_capnp { include!(concat!(env!("OUT_DIR"), "/custom_capnp.rs")); }
#[allow(unsafe_code)] pub mod deprecated_capnp { include!(concat!(env!("OUT_DIR"), "/deprecated_capnp.rs")); }

fn invalid<T: std::fmt::Display>(e: T) -> PyErr {
    PyValueError::new_err(e.to_string())
}
#[pyfunction]
fn decode_can<'py>(py: Python<'py>, packets: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyList>> {
    use log_capnp::event;
    let result = PyList::empty(py);
    for item in packets.try_iter()? {
        let obj = item?;
        let mut bytes = obj.downcast::<PyBytes>()?.as_bytes();
        if bytes.len() > (1 << 20) { return Err(invalid("large CAN message")); }
        let reader = capnp::serialize::read_message_from_flat_slice_no_alloc(
            &mut bytes, capnp::message::ReaderOptions::new()
        ).map_err(invalid)?;
        if !bytes.is_empty() { return Err(invalid("trailing bytes")); }
        let root: event::Reader<'_> = reader.get_root().map_err(invalid)?;
        let event::Which::Can(can) = root.which().map_err(invalid)? else {
            return Err(invalid("not a received CAN event"));
        };
        let can = can.map_err(invalid)?;
        if can.len() > 4096 { return Err(invalid("large batch")); }
        let frames = PyList::empty(py);
        for f in can.iter() {
            let dat = f.get_dat().map_err(invalid)?;
            if dat.len() > 64 { return Err(invalid("nonstandard data length")); }
            frames.append((f.get_address(), PyBytes::new(py,dat), f.get_src()))?;
        }
        result.append((root.get_log_mono_time(), frames))?;
    }
    Ok(result)
}
#[pymodule]
fn _can_rx(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("API_VERSION", 1)?;
    m.add_function(wrap_pyfunction!(decode_can, m)?)?;
    Ok(())
}
