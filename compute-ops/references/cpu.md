# CPU Analysis

Check the architecture, interpreter, dependencies, input mount and expected outputs.
Use an existing tested project check where available. The CPU probe performs a
small known calculation and can deliberately fail to test exit handling. It does
not test statistical methods or the application's full dependency set.

A CPU check inside a GPU allocation does not automatically qualify the CPU queue
or an image that expects GPU-specific host libraries. Preserve exact inputs and
required output checks; use an approved bounded native allocation for missing
evidence. Record actual command/image/platform and results, not just exit zero.
