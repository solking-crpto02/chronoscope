# Submission checklist

Deadline: **Tuesday 15 December 2026, 2:00 PM Eastern Time (8:00 PM in Lagos)**. Aim to
submit a day early; Devpost gets slow near the deadline.

## On your computer

- [ ] Install QNX SDP 8.0 with your myQNX account (free non-commercial licence).
- [ ] `source ~/qnx800/qnxsdp-env.sh` then `make qnx` in the repository. Fix any compile
      errors in `agent/src/platform_qnx.c` or `examples/rt-workload/rt_workload.c`
      (see CLAUDE.md for the likely spots).
- [ ] Boot the QEMU target with `mkqnximage --type=qemu --arch=x86_64 --build --run`.
- [ ] Copy and run the agent; connect the dashboard; run `rt-workload inversion`,
      `inherit`, `msgpass --fixed-priority` and `hog` and confirm each finding appears.
- [ ] Record one real run into `samples/` (see CLAUDE.md) and take a screenshot of the
      dashboard on the real target for the Devpost gallery (`docs/screenshot.png` currently
      shows the simulated showcase).
- [ ] `make test` passes.

## Code hosting (Codeberg)

- [x] Author rewritten to `nwabu001` on every commit.
- [x] Repository created at https://codeberg.org/nwabu001/chronoscope and pushed (private).
- [x] Repository made **public** on Codeberg (owner's decision, 2026-12-12, after being told
      that Codeberg's Terms of Use § 2 (1) 7 forbid sharing mostly AI-written projects and
      that this risks removal and suspension of the `nwabu001` account).
- [ ] Check the repository page shows the MIT licence and that the Actions tab
      (`.forgejo/workflows/ci.yml`) is green.
- [x] `<your-fork-url>` replaced in README.md and docs/CODELAB.md.

## Video

- [ ] Record following `submission/VIDEO_SCRIPT.md`; under 3 minutes; shows the agent
      running on the QNX 8.0 target; no copyrighted music; no third-party logos.
- [ ] Upload to YouTube and copy the link.

## Devpost

- [ ] Register for the hackathon on qnx.devpost.com (you must be 18 or older).
- [ ] Create the project, paste the text from `submission/DEVPOST.md`, choose the
      **Developer Tooling & Host Tools** category, and fill in the AI assistance section
      honestly.
- [ ] Add the repository link, video link and codelab link
      (https://codeberg.org/nwabu001/chronoscope/src/branch/main/docs/CODELAB.md) for the
      Best Codelab bonus. The rules ask for a public GitHub repository: if Devpost or the
      judges insist on GitHub, ask the organisers whether Codeberg is acceptable.
- [ ] Upload the logo (`submission/gallery/logo-512.png`) and screenshots
      (`docs/screenshot.png`, `submission/gallery/dashboard-full.png`; both show simulated
      data, so add one from the real QNX target too).
- [ ] State the QNX version (8.0), target (QEMU x86_64 or Raspberry Pi 4) and toolchain
      (qcc from SDP 8.0) in the build instructions field if Devpost asks.
- [ ] Read the official rules once more, then submit before the deadline.

## Optional

- [x] Static read-only demo on Cloudflare Pages: https://chronoscope-6pv.pages.dev
      (rebuild with `tools/build-static-demo.sh`). The live Docker demo is optional.
