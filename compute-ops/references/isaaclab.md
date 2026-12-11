# IsaacLab And Isaac Sim

Check requirements for the exact Isaac Sim, IsaacLab, Torch, extension and asset releases.
A pip package and similarly labelled NGC image can have different extension
builds. Check installed identities and required stepping/sensors/assets through
the project entrypoint. Avoid imports that boot a simulator just to query metadata.

RTX rendering differs from CUDA computation. Historical non-RTX headless success
does not qualify camera/video rendering. A40 has RT cores; diagnose the actual
driver/runtime instead of rejecting every A40. Containers do not replace host
drivers. Never disable required sensors or bypass driver checks to obtain PASS.

If a native requirement remains untested, propose the smallest project test that
can check it without changing scientific settings. Use documentation for the
release in question; the latest guide may describe different requirements.

Sources: [Isaac Sim requirements](https://docs.isaacsim.omniverse.nvidia.com/latest/installation/requirements.html),
[A40 specifications](https://images.nvidia.com/content/Solutions/data-center/a40/nvidia-a40-datasheet.pdf).
