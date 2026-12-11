# Container Recipes

Read the section for the container runtime in use. Site support for a runtime
does not establish that a particular project image works with it.

## Docker / OCI

Pin the base image to its digest. Record the recipe, build context, target
platform, payload and output image separately; changing a tag does not select a
different Dockerfile. Inspect the actual context and COPY/bind inputs, not just
`.gitignore` patterns.

The derivative starter uses a caller-supplied pinned base and an explicitly selected
payload. Change only what the application needs. Even a deny-by-default
`.dockerignore` includes secrets placed inside an allowed payload, so inspect its
contents before building. A valid Dockerfile alone does not verify the runtime.

When authorized, run the recipe's fixture tests and check the actual context and
build. Record installed dependencies, entrypoint and probes from the image. Verify
offline wheels/packages where used. Do not update dependencies to work around a
launch-argument or host-driver problem. Test exit handling and expected outputs
through the real entrypoint, without mounting replacement source code.

Before publishing, inspect image contents, attached provenance and history for
private paths, inputs and build arguments. Review security updates explicitly;
pinning an image does not remove the need to update it.

## Apptainer And Pyxis/Enroot

Use the project's selected runtime. Apptainer SIF hashes, OCI digests and Enroot
representations identify different artifacts and are not interchangeable. Keep
build and execution procedures separate; RIS documents Apptainer execution and
Podman builds. Permission to run a container does not grant build privileges.

Check the resolved runtime executable and version rather than hardcoding a private
Spack path. Set private HOME/temp/cache, read-only inputs and writable outputs
explicitly; inherited binds and environment variables can change imports and assets.
Do not use shared `/tmp` as the application's writable cache. Check cache ownership,
space and how concurrent writes are handled. Keep retained results outside scratch.
Reuse a verified local image with an immutable identity when it meets the current
requirements, rather than repeatedly pulling it in concurrent jobs.

## Promotion

Record syntax/mock tests, installed-payload checks, native CUDA, graphics and
application tests separately. Promote the exact image tested, not a fresh rebuild
under the same tag. CPU success does not establish simulation or video readiness.
Retest the capabilities affected by a change.

Sources: [Docker contexts](https://docs.docker.com/build/concepts/context/),
[build secrets](https://docs.docker.com/build/building/secrets/),
[provenance](https://docs.docker.com/build/metadata/attestations/slsa-provenance/),
[Apptainer caches](https://apptainer.org/docs/user/latest/build_env.html),
[RIS Podman](https://washu.atlassian.net/wiki/spaces/RUD/pages/2087682094).
