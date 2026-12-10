# GPU Computation

Check the allocated and visible devices, host driver, image userspace ABI and VRAM.
Run a computation on the GPU and check its result; listing devices or importing
Torch is insufficient. The GPU probe refuses CPU fallback. Its arithmetic test
does not cover every library, kernel, application, numerical behavior or renderer.

For a specific GRU/cuDNN workload, reuse its representative operation and expected
criteria. Use forward execution for inference; add backward execution only when
training belongs to the requested or previously qualified scope. Do not infer that
scope from the name GRU. Preserve precision and model settings.
Separate measured versions from unknown, irrelevant or bypassed checks; a failed
version query returning zero is not compatibility evidence. Record Torch's CUDA
build version as build metadata, not the host driver's version. Test only changed
capabilities within the approved allocation limits; do not replace drivers speculatively.
