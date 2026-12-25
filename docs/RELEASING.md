# Releasing Android Workspace

Only the repository owner can authorize a release. Review external changes before including them on the trusted default branch. The release workflow has no pull request trigger. The disposable worker has a private checkout and no device access, personal folders or host Docker socket.

## Build and test

1. Set the version in `src/desktop/__init__.py` and write `docs/releases/VERSION.md`. Use a numeric stable version or append `-preview.N` for an evaluation build. Review the history for private details.
2. Use the reviewed build host checkout and an immutable image prepared from `ci/runner/`. Run `python3 -B -m ci.runner.operate candidate --version VERSION --revision COMMIT --image IMAGE_DIGEST`. The operator checks the owner and branch, dispatches the workflow and registers a runner for that job attempt only.
3. Confirm the candidate job passed. Preserve its exact `candidate/assets` and `candidate/synthetic` directories from the job output. Verify all entries in `SHA256SUMS`. A failure in any format blocks publication.
4. Run the [Windows verifier](../packaging/windows/README.md) on the exact installer and ZIP with the matching build record, checksum list, per-user install check and screenshot export. Place the resulting report and screenshot directory under `native/` in the private handoff.
5. For a stable release, also collect the three matching live records required by `ci/acceptance.py` under `live/`. Each target needs two physical phones and attended verification. Previews omit this directory, use no real-device evidence and list open checks. Only synthetic images enter the gallery.

## Review and promote

Keep the previous published site under `previous/` for every release after the first. In a clean checkout of the candidate revision, run `python3 -B -m ci.publish review --version VERSION --revision COMMIT --root HANDOFF --output NEW_DIRECTORY` using the release image. Inspect the rendered pages, changes, images, downloads and notices. Approve the exact digest with `python3 -B -m ci.publish approve --root HANDOFF --output NEW_DIRECTORY --review-sha256 DIGEST`.

Put the private handoff including `approval.json` in the project-labelled `aw-approved-COMMIT` volume on the build host. Create the protected annotated tag `vVERSION` on that commit with the subject `Android Workspace VERSION DIGEST`. After pushing the tag, run the host operator in `publish` mode with the same arguments and `--run TAG_RUN_ID`. It verifies the tag, owner, passing run, approved site and artifact digests. The workflow uploads the exact files, verifies the draft and publishes GitHub Pages. Previews are always GitHub prereleases.

Verify anonymous access to downloads and the versioned gallery. Retain the published site for the next archive. Remove successful temporary workspaces after verification. Keep sanitized failure diagnostics private. Fleet deployment remains separate from public previews.
