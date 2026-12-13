# Your part, step by step (Windows 11 PC)

Deadline: **Tuesday 15 December 2026, 2:00 PM ET = 8:00 PM Lagos.** Aim to submit on
Monday 14 December.

Already done for you: code on https://codeberg.org/nwabu001/chronoscope (public, CI green),
live demo at https://chronoscope-6pv.pages.dev, Devpost text in `submission/DEVPOST.md`,
images in `docs/screenshot.png` and `submission/gallery/`.

**Status 13 December: parts A to C are done.** WSL (Ubuntu) is installed, SDP 8.0 is in
`~/qnx800`, the agent was built with `make qnx` and runs on a QNX OS 8.0.0 virtual machine
(`~/qnxvm`, address 192.168.122.79, root password `root`). Real recordings are in
`samples/qemu-*.ndjson` and a live screenshot is in `submission/gallery/qnx-target.png`.
What is left for you: **D (video)** and **E (Devpost)**. Part C stays below so you can
repeat it on camera.

To start the VM again after a reboot, in Ubuntu: `cd ~/qnxvm && mkqnximage --noprompt --run=-h`
(after `source ~/qnx800/qnxsdp-env.sh`), then copy and start the agent as in step C.

Time needed: 1 hour for the video, 20 minutes for Devpost.

---

## A. Get a Linux shell on this PC (WSL), about 20 minutes

QNX's `make`, `mkqnximage` and QEMU tools run on Linux. This PC has no WSL yet.

1. Open **PowerShell as Administrator** (Start → type PowerShell → right-click → Run as
   administrator) and run:

   ```powershell
   wsl --install -d Ubuntu-24.04
   ```

2. **Restart Windows** when it asks.
3. After the restart an Ubuntu window opens. Choose a Linux username and password (you
   will type this password for `sudo`).
4. In that Ubuntu window, install the tools:

   ```bash
   sudo apt update
   sudo apt install -y build-essential git python3 openssh-client qemu-system-x86 qemu-utils \
       net-tools bridge-utils libvirt-daemon-system
   ```

5. Check that hardware virtualisation reaches WSL (QEMU is far too slow without it):

   ```bash
   ls -l /dev/kvm
   ```

   If it says "No such file", enable virtualisation (VT-x) in the PC's BIOS and make sure
   "Virtual Machine Platform" is ticked in Windows Features, then restart.

## B. Install QNX SDP 8.0 (your myQNX account), about 30 to 60 minutes

1. In your normal browser, sign in (or register) at **qnx.com → myQNX**.
2. Request the **free non-commercial licence** for QNX SDP 8.0 (QNX "Everywhere" /
   non-commercial programme). You receive a licence key by email or in myQNX → Licenses.
3. Download **QNX Software Center for Linux** (a `.run` file). Save it to `Downloads`.
4. In Ubuntu, run the installer (Windows' Downloads folder is under `/mnt/c`):

   ```bash
   cd ~
   cp /mnt/c/Users/DELL/Downloads/qnx-setup-*.run .
   chmod +x qnx-setup-*.run
   ./qnx-setup-*.run
   ```

   It may need a graphical window; Windows 11 WSL shows Linux windows on its own. If it
   does not open, use its command-line mode (see the installer's `--help`).
5. In QNX Software Center: sign in with your myQNX account, add your licence key, then
   **Install → QNX Software Development Platform 8.0**, install location `~/qnx800`.
   Also install the **QNX OS 8.0 quick-start / mkqnximage** package if it is listed
   separately.
6. Check it works:

   ```bash
   source ~/qnx800/qnxsdp-env.sh
   qcc -V          # lists gcc_ntox86_64 among the targets
   which mkqnximage
   ```

## C. Build Chronoscope for QNX and run it, about 30 minutes

1. Get the code into Linux:

   ```bash
   cd ~ && git clone https://github.com/solking-crpto02/chronoscope.git && cd chronoscope
   make test        # agent + host tests on Linux; must say OK / passed
   ```

2. Cross-compile for QNX:

   ```bash
   source ~/qnx800/qnxsdp-env.sh
   make qnx
   ```

   This is the **first time the QNX code meets the real compiler**. If it stops with an
   error, copy the error and ask Claude in this folder to fix it (CLAUDE.md lists the
   likely spots: `procfs_status` field names, `_thread_name`, `_NTO_CHF_PRIVATE`,
   `pthread_setname_np`). Repeat `make qnx` until it prints
   `built agent/build/qnx-x86_64/chronoscope-agent`.

3. Build and boot the QNX virtual machine (**terminal 1**, leave it running):

   ```bash
   mkdir -p ~/qnxvm && cd ~/qnxvm
   mkqnximage --type=qemu --arch=x86_64 --build --run
   ```

   If it complains about networking or permissions, run it once with `sudo`, or follow
   the mkqnximage notes in the SDP documentation for Ubuntu hosts.

4. Open a **second Ubuntu window (terminal 2)** and copy the programs to the target
   (password `root`):

   ```bash
   source ~/qnx800/qnxsdp-env.sh
   export TARGET=$(cd ~/qnxvm && mkqnximage --getip)
   cd ~/chronoscope
   scp agent/build/qnx-x86_64/chronoscope-agent examples/rt-workload/build/qnx-x86_64/rt-workload root@$TARGET:/tmp/
   ```

5. Check the agent sees QNX (look for `"os":"QNX"`, the CPU count and probe priority 60):

   ```bash
   ssh root@$TARGET /tmp/chronoscope-agent --stdout --duration 2 | head -3
   ```

6. Start the agent and the dashboard:

   ```bash
   ssh root@$TARGET /tmp/chronoscope-agent --port 7878 &
   PYTHONPATH=host python3 -m chronoscope serve --agent $TARGET:7878
   ```

   Open http://127.0.0.1:8750 in your Windows browser (WSL forwards localhost). The top
   line should say QNX 8.0.0 with **no** "Simulated data" badge.

7. In a **third Ubuntu window**, run each fault and watch the findings appear (Ctrl+C
   between them):

   | Command | Expected on the dashboard |
   |---|---|
   | `ssh root@$TARGET /tmp/rt-workload inversion --cpu 0` | "Unbounded priority inversion" (critical) within ~10 s |
   | `ssh root@$TARGET /tmp/rt-workload inherit --cpu 0` | no inversion; logger-low boosted (yellow stripe) |
   | `ssh root@$TARGET /tmp/rt-workload msgpass --fixed-priority --cpu 0` | "stuck behind a low-priority QNX server" |
   | `ssh root@$TARGET /tmp/rt-workload hog --cpu 0` | latency over budget and missed periods, naming the priority-62 thread |

   If a finding does not appear, note which one and ask Claude to look at it.

8. Record one real run for the repository and push it:

   ```bash
   ssh root@$TARGET /tmp/rt-workload inversion --cpu 0 --duration 70 &
   PYTHONPATH=host python3 -m chronoscope record --agent $TARGET:7878 --duration 60 -o samples/qemu-inversion.ndjson
   ```

   Then take a screenshot of the dashboard on the real target (Windows: `Win+Shift+S`)
   and save it as `submission/gallery/qnx-target.png`. Ask Claude to mention the recording
   in the README, commit and push (or commit it yourself as `nwabu001`).

## D. Record the video, about 1 hour

Follow `submission/VIDEO_SCRIPT.md` (2:45 target, **3:00 hard limit**).

- Record the screen with the **Xbox Game Bar** (`Win+G` → Capture) or **Clipchamp**
  (built into Windows 11), with your own voice; **no music**, no third-party logos.
- It must show the agent running on the QNX 8.0 target (the QEMU window or `uname -a`
  in terminal 1 is good proof).
- Edit or trim in Clipchamp if needed, export 1080p.
- Upload to **YouTube** (Unlisted is fine unless the rules say Public), copy the link,
  and paste it into the `Demo video:` line of `submission/DEVPOST.md`.

## E. Submit on Devpost, about 20 minutes

1. Go to the QNX hackathon page on **devpost.com**, click **Join** / register (18+).
2. **Create project** → name **Chronoscope**, tagline from `DEVPOST.md`.
3. Paste each section of `submission/DEVPOST.md` into the matching field
   (Inspiration, What it does, How we built it, Challenges, Accomplishments, What we
   learned, What's next, Built with).
4. Rewrite the **AI assistance** paragraph so it says exactly what you did.
5. Category: **Developer Tooling & Host Tools**.
6. Links:
   - Code: https://github.com/solking-crpto02/chronoscope (mirror: https://codeberg.org/nwabu001/chronoscope)
   - Video: your YouTube link
   - Codelab: https://github.com/solking-crpto02/chronoscope/blob/main/docs/CODELAB.md
   - Demo: https://chronoscope-6pv.pages.dev
7. Images: thumbnail `submission/gallery/logo-512.png`; gallery
   `submission/gallery/qnx-target.png` (real target) first, then `docs/screenshot.png`
   and `submission/gallery/dashboard-full.png`.
8. If asked for build details: **QNX OS 8.0, QEMU x86_64 target (mkqnximage), qcc from
   QNX SDP 8.0**.
9. If the form insists on a GitHub link, use the Codeberg link and say in the description
   that the repository is hosted on Codeberg; if unsure, ask the organisers on the
   hackathon's discussion page before the deadline.
10. Read the official rules once more, then **Submit**. Check the confirmation email.

## If you run out of time

The minimum for a valid entry is: part C steps 1 to 6 working once (the agent running on
QNX 8.0), a short video showing it, and the Devpost form. The real recording, the extra
screenshot and the four fault runs make it stronger but are not all required.
