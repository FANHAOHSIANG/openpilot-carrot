## Neural networks in openpilot
To view the architecture of the ONNX networks, you can use [netron](https://netron.app/)

`scarab.onnx` is the small driving model from [commaai/openpilot v1.0](https://github.com/commaai/openpilot/tree/8773a6b3f7a92479638e2e97829a10d067f61e27/openpilot/selfdrive/modeld/models), SHA-256 `962396e7909556af6a9c7bfb7ad6db01a8d2c8da0760379eb71efda004cb3548`. The checked-in graph supports compiler parity testing. The release stock path still uses the existing internal artifact; Scarab is available as an explicit selector choice and requires a synchronized road and wide-road camera pair. The selected external model keeps its configured priority.
